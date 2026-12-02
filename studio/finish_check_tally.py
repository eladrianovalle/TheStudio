#!/usr/bin/env python3
import argparse
import collections
import glob
import json
import os
import re
import subprocess
import sys

BLOCK_TEXT = "Stop hook feedback:\nFINISH-CHECK"
CONTEXT_TEXT = "FINISH-CHECK"

WRITING_TOOLS = {"Edit", "Write", "NotebookEdit", "MultiEdit"}

DELEGATING_TOOLS = {"Agent", "Task", "Workflow"}

WRITING_COMMAND = re.compile(
    r"git (commit|push|add|checkout|switch|rebase|merge|worktree|stash)"
    r"|gh (pr|issue) (create|comment|edit|close|merge|ready)"
    r"|sed -i|\btee\b|\brm\b|\bmv\b|\bcp\b|\bmkdir\b|\btouch\b"
)

REDIRECT_TO_FILE = re.compile(r"(?<![-=<>])\d*>>?\s*(?!&|/dev/null\b)[\w./~$]")
HEREDOC_BODY = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2[^\n]*\n).*?^\s*\3\s*$", re.S | re.M)
QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")


def redirects_to_a_file(command):
    unquoted = QUOTED.sub("_", HEREDOC_BODY.sub(r"\1", command))
    return bool(REDIRECT_TO_FILE.search(unquoted))


WINDOW = 30
NEEDED = 8


def read_records(path):
    records = []
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict):
                records.append(record)
    return records


def content_of(record):
    return (record.get("message") or {}).get("content")


def channel_of(record):
    content = content_of(record)
    if (
        record.get("type") == "user"
        and bool(record.get("isMeta"))
        and isinstance(content, str)
        and content.startswith(BLOCK_TEXT)
    ):
        return "block"
    attachment = record.get("attachment") or {}
    if (
        record.get("type") == "attachment"
        and attachment.get("type") == "hook_additional_context"
        and attachment.get("hookEvent") == "Stop"
        and isinstance(attachment.get("content"), list)
        and any(
            isinstance(entry, str) and entry.startswith(CONTEXT_TEXT)
            for entry in attachment["content"]
        )
    ):
        return "context"
    return None


def final_message_chars(records, index):
    for record in reversed(records[:index]):
        if record.get("type") != "assistant":
            continue
        content = content_of(record)
        if not isinstance(content, list):
            return 0
        return sum(
            len(block.get("text") or "")
            for block in content
            if isinstance(block, dict) and block.get("type") == "text"
        )
    return 0


def is_user_prompt(record):
    if record.get("type") != "user" or record.get("isMeta"):
        return False
    content = content_of(record)
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return not any(
            isinstance(block, dict) and block.get("type") == "tool_result" for block in content
        )
    return False


def is_queued_turn(record):
    attachment = record.get("attachment") or {}
    return record.get("type") == "attachment" and attachment.get("type") == "queued_command"


def ends_the_window(record):
    return is_user_prompt(record) or is_queued_turn(record) or channel_of(record) is not None


def tool_uses(record):
    if record.get("type") != "assistant":
        return []
    content = content_of(record)
    if not isinstance(content, list):
        return []
    return [block for block in content if isinstance(block, dict) and block.get("type") == "tool_use"]


def is_writing(tool_use):
    name = tool_use.get("name", "")
    if name in WRITING_TOOLS:
        return True
    if name == "Bash":
        command = (tool_use.get("input") or {}).get("command") or ""
        return bool(WRITING_COMMAND.search(command)) or redirects_to_a_file(command)
    return False


def grade_turn(records):
    uses = [use for record in records for use in tool_uses(record)]
    tokens_by_message = {}
    for position, record in enumerate(records):
        if record.get("type") != "assistant":
            continue
        message = record.get("message") or {}
        usage = message.get("usage") or {}
        tokens_by_message[message.get("id") or position] = usage.get("output_tokens") or 0
    output_tokens = sum(tokens_by_message.values())
    return {
        "ran_a_tool": bool(uses),
        "changed_something": any(is_writing(use) for use in uses),
        "delegated": any(use.get("name") in DELEGATING_TOOLS for use in uses),
        "output_tokens": output_tokens,
    }


def blocks_in(records):
    graded = []
    index = 0
    while index < len(records):
        channel = channel_of(records[index])
        if channel is None:
            index += 1
            continue
        end = index + 1
        while end < len(records) and not ends_the_window(records[end]):
            end += 1
        grade = grade_turn(records[index + 1:end])
        grade["timestamp"] = records[index].get("timestamp") or ""
        grade["cwd"] = records[index].get("cwd") or ""
        grade["channel"] = channel
        grade["final_chars"] = final_message_chars(records, index)
        graded.append(grade)
        index = end
    return graded


def project_dir_name(path):
    return re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(path))


def scan(projects_dir, excluded_prefix, since, min_final_chars=0, channel=None):
    blocks = []
    for transcript in glob.glob(os.path.join(projects_dir, "*", "*.jsonl")):
        project = os.path.basename(os.path.dirname(transcript))
        if project == excluded_prefix or project.startswith(excluded_prefix + "-"):
            continue
        for block in blocks_in(read_records(transcript)):
            if block["timestamp"][:10] < since:
                continue
            if block["final_chars"] < min_final_chars:
                continue
            if channel is not None and block["channel"] != channel:
                continue
            block["project"] = project
            blocks.append(block)
    blocks.sort(key=lambda block: block["timestamp"])
    return blocks


def windows_met(blocks):
    if len(blocks) < WINDOW:
        return 0, 0, 0
    counts = [
        sum(block["changed_something"] for block in blocks[start:start + WINDOW])
        for start in range(len(blocks) - WINDOW + 1)
    ]
    return sum(count >= NEEDED for count in counts), len(counts), min(counts)


def describe_filters(min_final_chars, channel):
    filters = []
    if channel is not None:
        filters.append(f"channel {channel} only")
    if min_final_chars > 0:
        filters.append(f"final message at least {min_final_chars} characters")
    if not filters:
        return None
    return "  filtered: " + ", ".join(filters)


def report(blocks, since, min_final_chars=0, channel=None):
    lines = []
    total = len(blocks)
    projects = len({block["project"] for block in blocks})
    lines.append(f"Blocked stops outside this repo since {since}: {total}, in {projects} project directories.")
    filter_line = describe_filters(min_final_chars, channel)
    if filter_line is not None:
        lines.append(filter_line)
    if total == 0:
        return "\n".join(lines)
    lines.append(
        f"  earliest {blocks[0]['timestamp'][:10]}, latest {blocks[-1]['timestamp'][:10]}"
        " (Claude Code deletes old transcripts, so the earliest is where the surviving record starts)"
    )
    ran = sum(block["ran_a_tool"] for block in blocks)
    changed = sum(block["changed_something"] for block in blocks)
    silent = total - ran
    tokens_after_silent = sum(block["output_tokens"] for block in blocks if not block["ran_a_tool"])
    lines.append(f"  followed by any tool call:         {ran}")
    lines.append(f"  followed by a concrete change:     {changed}")
    delegated_only = sum(block["delegated"] and not block["changed_something"] for block in blocks)
    lines.append(f"  delegated to an agent, no change of its own: {delegated_only}  (not counted as a change)")
    lines.append(f"  followed by no tool call at all:   {silent}  ({tokens_after_silent} output tokens spent on those turns)")
    met, windows, worst = windows_met(blocks)
    if windows:
        first = sum(block["changed_something"] for block in blocks[:WINDOW])
        last = sum(block["changed_something"] for block in blocks[-WINDOW:])
        lines.append(f"Windows of {WINDOW} consecutive blocks with at least {NEEDED} changes: {met} of {windows}.")
        lines.append(f"  first window: {first}   last window: {last}   worst window: {worst}")
    else:
        lines.append(f"Fewer than {WINDOW} blocks, so the criterion cannot be checked yet.")
    per_project = collections.Counter(block["project"] for block in blocks)
    lines.append("Per project directory (count, changed):")
    for project, count in per_project.most_common():
        changed_here = sum(block["changed_something"] for block in blocks if block["project"] == project)
        lines.append(f"  {count:5d} {changed_here:5d}  {project}")
    return "\n".join(lines)


def this_repo_root():
    try:
        return subprocess.run(
            ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return os.getcwd()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="""Grade the finish-check hook from Claude Code's own transcripts.

The hook (`finish_check.py`) checks the first stop of every turn: it used to
refuse that stop, and now hands its paragraph back as additional context.
Whether that check buys anything is the question `specs/shipped-finish-check.md`
asks: does the assistant go on to *do* something in the turn that follows, or
just stop again? Nothing in Studio records the answer, but Claude Code does. Every
transcript under `~/.claude/projects/<project>/<session>.jsonl` holds each
check in one of two forms:

- a refused stop ("block"): a user record flagged `isMeta` whose text starts
  with the hook's own paragraph;
- a context note ("context"): a `hook_additional_context` attachment from the
  Stop hook whose content list holds the FINISH-CHECK paragraph.

The graded window ends at the next real user prompt, a queued turn, the next
finish-check record in either the block or the context channel, or the end of
the transcript.

This script reads those transcripts and prints, for every check outside the
Studio source repo, whether the following turn ran any tool and whether it ran
one that changes something: an edit, a write, a commit, a push, a pull request.
It then checks the spec's pass criterion over every window of 30 consecutive
checks. It writes nothing anywhere.

Two filters sit next to `--since`: `--channel block|context` keeps one form
only (default: both), and `--min-final-chars N` keeps only checks whose final
assistant message had at least N characters of text. The report names any
active filter on the line after its first.

Run it from the Studio source checkout, which it excludes from the count:

    python studio/finish_check_tally.py --since 2026-09-29
    python studio/finish_check_tally.py --since <date> --channel block --min-final-chars 600
""",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--since", default="0000-00-00", help="only blocks on or after this date (YYYY-MM-DD)")
    parser.add_argument(
        "--projects-dir",
        default=os.path.expanduser("~/.claude/projects"),
        help="where Claude Code keeps transcripts",
    )
    parser.add_argument(
        "--exclude",
        default=None,
        help="a repo whose transcripts are left out; default: the repo this is run from",
    )
    parser.add_argument(
        "--min-final-chars",
        type=int,
        default=0,
        help="only checks whose final message had at least this many characters of text",
    )
    parser.add_argument(
        "--channel",
        choices=["block", "context"],
        default=None,
        help="only checks in this form; default: both",
    )
    args = parser.parse_args(argv)
    excluded = project_dir_name(args.exclude or this_repo_root())
    blocks = scan(args.projects_dir, excluded, args.since, args.min_final_chars, args.channel)
    print(report(blocks, args.since, args.min_final_chars, args.channel))
    return 0


if __name__ == "__main__":
    sys.exit(main())
