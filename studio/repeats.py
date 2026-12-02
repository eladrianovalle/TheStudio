from __future__ import annotations

import argparse
import ast
import contextlib
import functools
import hashlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Iterator

import repeats_judge
from config_loading import tomllib
from impl_loop import project_config_root

EXIT_REFUSED = 2
EXIT_RETRY_LATER = 75
BATCH_SIZE = 40
RULE_TABLE = Path("studio") / "tests" / "test_enforced_rules.py"
CONFIG_FILE = Path(".studio") / "repeats.toml"
PENDING_LIST = "NOT_YET_ENFORCED"
ENFORCED_LIST = "ENFORCED"
MUST_FIX = "must_fix"
CONSIDER = "consider"
SECTION_LABELS = {MUST_FIX: "Must fix", CONSIDER: "Consider"}
REPO_VIEW = ("repo", "view", "--json", "id,nameWithOwner")

PULL_REQUESTS_QUERY = """query(
  $owner: String!, $name: String!, $cursor: String, $number: Int = 0,
  $nextSources: Boolean = false, $reviewsCursor: String, $commentsCursor: String
) {
  repository(owner: $owner, name: $name) {
    pullRequests(first: 50, after: $cursor, orderBy: {field: CREATED_AT, direction: ASC}) @skip(if: $nextSources) {
      pageInfo { hasNextPage endCursor }
      nodes { number ...ReviewSources }
    }
    pullRequest(number: $number) @include(if: $nextSources) { ...ReviewSources }
  }
}
fragment ReviewSources on PullRequest {
  reviews(first: 100, after: $reviewsCursor) {
    pageInfo { hasNextPage endCursor }
    nodes { id url body createdAt author { login } }
  }
  comments(first: 100, after: $commentsCursor) {
    pageInfo { hasNextPage endCursor }
    nodes { id url body createdAt author { login } }
  }
}"""
GRAPHQL_FIELDS = {
    "owner": "-f", "name": "-f", "cursor": "-f", "number": "-F",
    "nextSources": "-F", "reviewsCursor": "-f", "commentsCursor": "-f",
}

VERDICT_LINE = re.compile(r"(?m)^\W*(?:(?i:verdict)\W*(?i:approved|rejected)\b|(?:APPROVED|REJECTED)\W*$)")
SECTION_HEADING = re.compile(
    r"(?i)^\s{0,3}(?:#{1,6}\s*)?[*_]*\s*(must[ -]fix|consider)\s*(?:\([^)]*\))?\s*[*_]*\s*(?:(?::[*_]*|\s[\u2014\u2013-])\s*(.*?))?\s*$"
)
HORIZONTAL_RULE = re.compile(r"^\s{0,3}(?:-{3,}|\*{3,}|_{3,})\s*$")
REVIEW_TRAILER = re.compile(r"(?i)^\s*reviewed at (?:head|commit)\b")
OTHER_HEADING = re.compile(r"^\s{0,3}(?:#{1,6}\s|\*\*[^*]+\*\*\s*:?\s*$)")
LIST_ITEM = re.compile(r"^\s{0,3}(?:[-*+]|\d+[.)])\s+(.*)$")
NOTHING_TO_REPORT = re.compile(
    r"(?i)\(?(?:none|nothing|n/a)(?:\s+(?:new|else|outstanding|blocking|to report|from this diff))?[.!]?\)?"
)
FIRST_SENTENCE = re.compile(r"(?s)^(.*?(?:[.!](?=\s)|\n|$))")
CHECK_COMMAND_SPAN = re.compile(r"`(?:python3?|pytest|node|npm|npx|ruff|mypy|make)\b[^`]*`")
PARENTHETICAL = re.compile(r"\s*\([^()]*\)")
SENTENCE_BREAK = re.compile(r"(?<=\.)\s+")
CHECK_COMMANDS = r"§(?:(?:\s*(?:,|;|\band\b))+\s*§)*"
CHECKS_RUN_SENTENCE = re.compile(
    rf"(?i)(?:focused checks? passed(?: on [\w ]*?head)?(?::\s*{CHECK_COMMANDS})?"
    rf"|local verification:\s*(?:{CHECK_COMMANDS}(?:\s+passed with \d+ tests)?|\d+ tests passed)"
    rf"|verified\b(?!\s+that\b)[^:§]*?(?:\bwith\b|:)\s*{CHECK_COMMANDS})\.?"
)
CHECKS_SKIPPED_SENTENCE = re.compile(r"(?i)(?:i did not re-?run the focused (?:tests|suites)\b|not run;).*")
TOOL_MISSING_SENTENCE = re.compile(
    r"(?i)(?=.*\binstalled (?:here|in this (?:local )?environment)\b)(?:.*\bi could not run\b|ci should cover\b).*"
)
REVIEWER_PROCESS_SENTENCES = (CHECKS_RUN_SENTENCE, CHECKS_SKIPPED_SENTENCE, TOOL_MISSING_SENTENCE)
LIST_INTRODUCTION = re.compile(
    r"(?is)^(?:these(?:\s+(?:two|three|four|five|six|seven|eight|nine|ten|\d+))?|the following)"
    r"\s+(?:are|were|remain|still)\b.*|.*:$"
)
REPOSITORY_ID = re.compile(r"^[A-Za-z0-9_-]+$")

GitHub = Callable[[list[str]], object]


class Refusal(Exception):
    pass


class RetryLater(Exception):
    pass


@dataclass(frozen=True)
class Rule:
    key: str
    list_name: str
    sentence: str


@dataclass(frozen=True)
class Finding:
    finding_id: str
    pr: int
    url: str
    created_at: str
    section: str
    text: str


@dataclass
class Ingested:
    reviews_read: int = 0
    findings: list[Finding] = field(default_factory=list)
    fetched_source_ids: set[str] = field(default_factory=set)
    unparsed: list[tuple[int, str]] = field(default_factory=list)


def rule_key(sentence: str) -> str:
    return hashlib.sha256(sentence.encode("utf-8")).hexdigest()[:12]


def read_rule_table(path: Path) -> list[Rule]:
    if not path.is_file():
        return []
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as error:
        raise Refusal(f"{path} does not parse: {error}") from error
    assigned: dict[str, ast.expr | None] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            assigned[node.target.id] = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned[node.targets[0].id] = node.value
    pending = _pending_sentences(assigned.get(PENDING_LIST), path)
    enforced = _enforced_sentences(assigned.get(ENFORCED_LIST), path)
    rules = [Rule(rule_key(sentence), PENDING_LIST, sentence) for sentence in pending]
    rules += [Rule(rule_key(sentence), ENFORCED_LIST, sentence) for sentence in enforced]
    return rules


def _unreadable_table(path: Path, name: str, problem: str) -> Refusal:
    return Refusal(
        f"{path}: {name} {problem}, so its rules cannot be read without running the file. "
        "Fix the table before running repeats; reading it as empty would treat every rule as unlisted."
    )


def _string_value(node: ast.expr | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _pending_sentences(node: ast.expr | None, path: Path) -> list[str]:
    if not isinstance(node, ast.List):
        raise _unreadable_table(path, PENDING_LIST, "is not a list literal")
    sentences = []
    for element in node.elts:
        sentence = _string_value(element)
        if sentence is None:
            raise _unreadable_table(path, PENDING_LIST, "holds an entry that is not a string literal")
        sentences.append(sentence)
    return sentences


def _enforced_sentences(node: ast.expr | None, path: Path) -> list[str]:
    if not isinstance(node, ast.List):
        raise _unreadable_table(path, ENFORCED_LIST, "is not a list literal")
    sentences = []
    for element in node.elts:
        if not isinstance(element, ast.Call):
            raise _unreadable_table(path, ENFORCED_LIST, "holds an entry that is not a row call")
        keywords = {keyword.arg: keyword.value for keyword in element.keywords}
        first_argument = element.args[0] if element.args else None
        sentence = _string_value(keywords.get("rule", first_argument))
        if sentence is None:
            raise _unreadable_table(path, ENFORCED_LIST, "holds a row whose rule is not a string literal")
        sentences.append(sentence)
    return sentences


def load_reviewer_logins(checkout: Path) -> tuple[str, ...]:
    path = project_config_root(checkout) / CONFIG_FILE
    if not path.is_file():
        raise Refusal(
            f"No {path}. Write it with reviewer_logins = [\"<login>\"]: "
            "the accounts whose pull request reviews repeats reads."
        )
    try:
        with path.open("rb") as handle:
            settings = tomllib.load(handle)
    except tomllib.TOMLDecodeError as error:
        raise Refusal(f"{path} is not valid TOML: {error}") from error
    logins = settings.get("reviewer_logins")
    if not isinstance(logins, list) or not logins or not all(isinstance(login, str) and login for login in logins):
        raise Refusal(f"{path}: reviewer_logins must be a non-empty list of GitHub logins.")
    return tuple(login.lower() for login in logins)


def checkout_root(cwd: Path) -> Path:
    completed = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True,
    )
    if completed.returncode != 0:
        raise Refusal(f"{cwd} is not inside a git checkout; run repeats from the repository it should read.")
    return Path(completed.stdout.strip())


def _graphql(github: GitHub, owner: str, name: str, **fields: str) -> dict:
    arguments = ["api", "graphql", "-f", f"query={PULL_REQUESTS_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}"]
    for key, value in fields.items():
        arguments += [GRAPHQL_FIELDS[key], f"{key}={value}"]
    return github(arguments)["data"]["repository"]


def _is_read_only(arguments: list[str]) -> bool:
    if tuple(arguments) == REPO_VIEW:
        return True
    if arguments[:4] != ["api", "graphql", "-f", f"query={PULL_REQUESTS_QUERY}"] or len(arguments) % 2:
        return False
    seen = set()
    for flag, assignment in zip(arguments[4::2], arguments[5::2]):
        key, separator, _value = assignment.partition("=")
        if not separator or GRAPHQL_FIELDS.get(key) != flag or key in seen:
            return False
        seen.add(key)
    return {"owner", "name"} <= seen


def call_gh(checkout: Path, arguments: list[str]) -> object:
    if not _is_read_only(arguments):
        raise RuntimeError(f"repeats only reads GitHub; refused to run gh {' '.join(arguments[:2])}.")
    completed = subprocess.run(["gh", *arguments], cwd=checkout, capture_output=True, text=True)
    if completed.returncode != 0:
        if "rate limit" in completed.stderr.lower():
            raise RetryLater(f"GitHub's rate limit stopped the fetch: {completed.stderr.strip()}")
        raise RuntimeError(f"gh {' '.join(arguments[:2])} failed: {completed.stderr.strip()}")
    return json.loads(completed.stdout)


def repository_identity(github: GitHub) -> tuple[str, str]:
    identity = github(list(REPO_VIEW))
    repository_id = identity["id"]
    if not REPOSITORY_ID.match(repository_id):
        raise RuntimeError(f"gh returned a repository id that is not safe as a directory name: {repository_id!r}")
    return repository_id, identity["nameWithOwner"]


def fetch_pull_requests(github: GitHub, name_with_owner: str) -> Iterator[dict]:
    owner, name = name_with_owner.split("/", 1)
    fields = {}
    while True:
        page = _graphql(github, owner, name, **fields)["pullRequests"]
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return
        fields["cursor"] = page["pageInfo"]["endCursor"]


def fetch_sources(github: GitHub, name_with_owner: str, pull_request: dict) -> Iterator[dict]:
    owner, name = name_with_owner.split("/", 1)
    page = pull_request
    active = ("reviews", "comments")
    while active:
        cursors = {}
        for connection in active:
            results = page[connection]
            yield from results["nodes"]
            if results["pageInfo"]["hasNextPage"]:
                cursors[connection] = results["pageInfo"]["endCursor"]
        if not cursors:
            return
        active = tuple(cursors)
        page = _graphql(
            github, owner, name, number=str(pull_request["number"]), nextSources="true",
            **{f"{connection}Cursor": cursor for connection, cursor in cursors.items()},
        )["pullRequest"]


def _says_nothing(text: str) -> bool:
    first_sentence = FIRST_SENTENCE.match(text.strip("*_ ")).group(1).strip()
    return bool(NOTHING_TO_REPORT.fullmatch(first_sentence))


def _reviewer_process_only(text: str) -> bool:
    skeleton = PARENTHETICAL.sub("", CHECK_COMMAND_SPAN.sub("§", text.strip("*_ ")))
    sentences = SENTENCE_BREAK.split(" ".join(skeleton.split()))
    return all(
        any(pattern.fullmatch(sentence) for pattern in REVIEWER_PROCESS_SENTENCES)
        for sentence in sentences
    )


def _is_housekeeping(text: str) -> bool:
    return _says_nothing(text) or _reviewer_process_only(text)


def split_findings(body: str) -> dict[str, list[str]] | None:
    if not VERDICT_LINE.search(body):
        return None
    sections: dict[str, list[str]] = {}
    current_section = None
    current_lines: list[str] = []
    section_has_list = False
    section_list_indent = 0
    after_blank_line = False

    def close_finding() -> None:
        text = "\n".join(current_lines).strip()
        if current_section is not None and text and not _is_housekeeping(text):
            sections[current_section].append(text)
        current_lines.clear()

    for line in body.splitlines():
        heading = SECTION_HEADING.match(line)
        if heading:
            close_finding()
            current_section = MUST_FIX if heading.group(1).lower().startswith("must") else CONSIDER
            sections.setdefault(current_section, [])
            section_has_list = False
            after_blank_line = False
            inline_content = heading.group(2)
            if inline_content and _says_nothing(inline_content):
                current_section = None
            elif inline_content:
                current_lines.append(inline_content)
            continue
        if OTHER_HEADING.match(line) or VERDICT_LINE.match(line) or HORIZONTAL_RULE.match(line) or REVIEW_TRAILER.match(line):
            close_finding()
            current_section = None
            continue
        if current_section is None:
            continue
        if not line.strip():
            after_blank_line = True
            continue
        item = LIST_ITEM.match(line)
        paragraph_after_list = after_blank_line and section_has_list and not line[0].isspace()
        indent = len(line) - len(line.lstrip())
        nested_item = item and section_has_list and current_lines and indent > section_list_indent
        after_blank_line = False
        if nested_item:
            current_lines.append(line.strip())
        elif item:
            if not section_has_list and LIST_INTRODUCTION.fullmatch("\n".join(current_lines).strip()):
                current_lines.clear()
            close_finding()
            if not section_has_list:
                section_list_indent = indent
            section_has_list = True
            current_lines.append(item.group(1).rstrip())
        elif paragraph_after_list:
            close_finding()
            current_section = None
        else:
            current_lines.append(line.strip())
    close_finding()
    return sections


def ingest(github: GitHub, name_with_owner: str, reviewer_logins: tuple[str, ...], since: date | None) -> Ingested:
    ingested = Ingested()
    for pull_request in fetch_pull_requests(github, name_with_owner):
        for source in fetch_sources(github, name_with_owner, pull_request):
            author = (source.get("author") or {}).get("login")
            if author is None or author.lower() not in reviewer_logins:
                continue
            if since is not None and source["createdAt"][:10] < since.isoformat():
                continue
            ingested.fetched_source_ids.add(source["id"])
            sections = split_findings(source["body"] or "")
            if sections is None:
                continue
            ingested.reviews_read += 1
            if not sections:
                ingested.unparsed.append((pull_request["number"], source["url"]))
                continue
            for section, texts in sections.items():
                for text in texts:
                    finding_id = f"{source['id']}:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"
                    ingested.findings.append(Finding(
                        finding_id=finding_id,
                        pr=pull_request["number"],
                        url=source["url"],
                        created_at=source["createdAt"],
                        section=section,
                        text=text,
                    ))
    return ingested


def default_state_root() -> Path:
    return Path.home() / ".local" / "state" / "studio" / "repeats"


@contextlib.contextmanager
def ledger_lock(directory: Path) -> Iterator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "ledger.lock").open("w") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise RetryLater(f"another repeats run holds {directory / 'ledger.lock'}.") from error
        yield


def read_ledger(path: Path) -> dict[str, dict]:
    findings: dict[str, dict] = {}
    if not path.is_file():
        return findings
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("row") == "finding":
            findings[row["finding_id"]] = row
    return findings


def append_rows(path: Path, rows: list[dict]) -> None:
    if not rows:
        return
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")


def is_live(row: dict | None) -> bool:
    return row is not None and not row.get("invalidated", False)


def invalidation_rows(ledger: dict[str, dict], ingested: Ingested) -> list[dict]:
    current_ids = {finding.finding_id for finding in ingested.findings}
    rows = []
    for finding_id, row in ledger.items():
        source_id = finding_id.split(":", 1)[0]
        if is_live(row) and source_id in ingested.fetched_source_ids and finding_id not in current_ids:
            rows.append({"row": "finding", "finding_id": finding_id, "invalidated": True})
    return rows


def findings_to_judge(findings: list[Finding], ledger: dict[str, dict], rules: list[Rule]) -> list[Finding]:
    current_rule_keys = {rule.key for rule in rules}
    pending: dict[str, Finding] = {}
    for finding in findings:
        row = ledger.get(finding.finding_id)
        if not is_live(row) or (row["rule_key"] is not None and row["rule_key"] not in current_rule_keys):
            pending.setdefault(finding.finding_id, finding)
    return list(pending.values())


def finding_row(finding: Finding, assigned_rule_key: str | None) -> dict:
    return {
        "row": "finding",
        "finding_id": finding.finding_id,
        "pr": finding.pr,
        "url": finding.url,
        "created_at": finding.created_at,
        "section": finding.section,
        "text": finding.text,
        "rule_key": assigned_rule_key,
        "class_id": None,
        "judge_model": repeats_judge.JUDGE_MODEL,
        "prompt_sha": repeats_judge.PROMPT_SHA,
    }


def judge_pending(
    pending: list[Finding], rules: list[Rule], ask: repeats_judge.Ask, ledger_path: Path,
) -> int:
    rules_payload = [{"rule_key": rule.key, "list": rule.list_name, "sentence": rule.sentence} for rule in rules]
    unjudged = 0
    for start in range(0, len(pending), BATCH_SIZE):
        batch = pending[start:start + BATCH_SIZE]
        findings_payload = [
            {"finding_id": finding.finding_id, "section": finding.section, "text": finding.text}
            for finding in batch
        ]
        assignments = repeats_judge.judge_batch(rules_payload, findings_payload, ask, ledger_path.parent)
        if assignments is None:
            unjudged += len(batch)
            continue
        append_rows(ledger_path, [finding_row(finding, assignments[finding.finding_id]) for finding in batch])
    return unjudged


@dataclass
class RuleTally:
    rule: Rule
    hits: list[Finding] = field(default_factory=list)

    @property
    def prs_with_must_fix(self) -> int:
        return len({hit.pr for hit in self.hits if hit.section == MUST_FIX})

    @property
    def prs(self) -> int:
        return len({hit.pr for hit in self.hits})

    def findings_in(self, section: str) -> int:
        return sum(1 for hit in self.hits if hit.section == section)


def rank_pending_rules(rules: list[Rule], findings: list[Finding], ledger: dict[str, dict]) -> list[RuleTally]:
    tallies = {rule.key: RuleTally(rule) for rule in rules if rule.list_name == PENDING_LIST}
    for finding in findings:
        row = ledger.get(finding.finding_id)
        if is_live(row) and row["rule_key"] in tallies:
            tallies[row["rule_key"]].hits.append(finding)
    return sorted(tallies.values(), key=lambda tally: (-tally.prs_with_must_fix, -tally.prs))


def _table_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _quoted(text: str) -> str:
    return "\n".join(f"  > {line}" if line else "  >" for line in text.splitlines())


def render_report(
    name_with_owner: str, has_table: bool, ingested: Ingested, ranking: list[RuleTally], unjudged: int,
) -> str:
    lines = [
        "# Unenforced rules ranked by review evidence",
        "",
        f"Repository: {name_with_owner}. Reviews read: {ingested.reviews_read}. "
        f"Unparsed reviews: {len(ingested.unparsed)}.",
        "",
        "Assignments are not yet measured: no results file scores the judge that filed these findings, "
        "so read each hit as a lead to check, not a settled count.",
        "",
    ]
    if unjudged:
        lines += [f"Findings not judged yet: {unjudged}. Run `repeats report` again to judge them.", ""]
    if not has_table:
        lines += [f"This repository has no rule table at `{RULE_TABLE.as_posix()}`, so there are no listed rules to rank.", ""]
    lines += [
        "## Ranking",
        "",
        "| Rank | Rule | PRs with a Must fix | PRs | Must fix findings | Consider findings |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for rank, tally in enumerate(ranking, start=1):
        lines.append(
            f"| {rank} | {_table_cell(tally.rule.sentence)} | {tally.prs_with_must_fix} | {tally.prs} "
            f"| {tally.findings_in(MUST_FIX)} | {tally.findings_in(CONSIDER)} |"
        )
    lines += ["", "## Hits", ""]
    for rank, tally in enumerate(ranking, start=1):
        if not tally.hits:
            continue
        lines += [f"### {rank}. {tally.rule.sentence}", ""]
        for hit in sorted(tally.hits, key=lambda hit: (hit.pr, hit.created_at)):
            lines.append(f"- {SECTION_LABELS[hit.section]} on [PR #{hit.pr}]({hit.url}):")
            lines.append(_quoted(hit.text))
        lines.append("")
    if ingested.unparsed:
        lines += ["## Unparsed reviews", ""]
        lines += [f"- [PR #{pr}]({url})" for pr, url in ingested.unparsed]
        lines.append("")
    return "\n".join(lines)


def report(
    cwd: Path,
    since: date | None = None,
    github: GitHub | None = None,
    ask: repeats_judge.Ask = repeats_judge.ask_claude,
    state_root: Path | None = None,
) -> tuple[Path, int]:
    checkout = checkout_root(cwd)
    reviewer_logins = load_reviewer_logins(checkout)
    table_path = checkout / RULE_TABLE
    rules = read_rule_table(table_path)
    if github is None:
        github = functools.partial(call_gh, checkout)
    repository_id, name_with_owner = repository_identity(github)
    directory = (state_root or default_state_root()) / repository_id
    if directory.resolve().is_relative_to(checkout.resolve()):
        raise Refusal(f"Repeats state must be outside the checkout. Check the location of {directory}.")
    with ledger_lock(directory):
        ledger_path = directory / "ledger.jsonl"
        ingested = ingest(github, name_with_owner, reviewer_logins, since)
        ledger = read_ledger(ledger_path)
        append_rows(ledger_path, invalidation_rows(ledger, ingested))
        pending = findings_to_judge(ingested.findings, ledger, rules)
        unjudged = judge_pending(pending, rules, ask, ledger_path)
        ranking = rank_pending_rules(rules, ingested.findings, read_ledger(ledger_path))
        report_path = directory / "report.md"
        report_path.write_text(
            render_report(name_with_owner, table_path.is_file(), ingested, ranking, unjudged), encoding="utf-8",
        )
    return report_path, unjudged


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "repeats", help="Rank the rules still enforced only in prose by how often PR reviews catch them.",
    )
    actions = parser.add_subparsers(dest="repeats_command", required=True)
    report_parser = actions.add_parser("report", help="Read PR reviews, judge new findings, write report.md.")
    report_parser.add_argument(
        "--since", type=date.fromisoformat, default=None, help="Read only reviews written on or after this date (YYYY-MM-DD).",
    )


def run(args: argparse.Namespace) -> int:
    try:
        report_path, unjudged = report(Path.cwd(), args.since)
    except Refusal as refusal:
        print(refusal, file=sys.stderr)
        return EXIT_REFUSED
    except RetryLater as retry:
        print(f"{retry} Progress is saved; run again later.", file=sys.stderr)
        return EXIT_RETRY_LATER
    print(report_path)
    if unjudged:
        print(f"{unjudged} findings are not judged yet. Progress is saved; run again later.", file=sys.stderr)
        return EXIT_RETRY_LATER
    return 0
