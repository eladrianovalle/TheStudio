from __future__ import annotations

import sys
from pathlib import Path

NOT_SERVED = ("studio-update",)
UNKNOWN_NAME_EXIT = 3
BAD_USAGE_EXIT = 64
PROMPT_PERMISSION = "Bash(${CLAUDE_PLUGIN_ROOT}/bin/studio prompt:*)"
BANG_LINE = "bang-line"
FALLBACK = "fallback"
PROMPT_CALLS = {
    BANG_LINE: '!`"${{CLAUDE_PLUGIN_ROOT}}/bin/studio" prompt {name}`',
    FALLBACK: "Run `studio prompt {name}` and follow what it prints.",
}
ARGUMENTS_LINE = "User arguments: $ARGUMENTS"
ALLOWED_TOOLS_KEY = "allowed-tools:"


def served_names(engine_dir: Path) -> list[str]:
    names = [path.stem for path in (Path(engine_dir) / "commands").glob("*.md")]
    return sorted(name for name in names if name not in NOT_SERVED)


def split_frontmatter(text: str) -> tuple[list[str], str]:
    lines = text.split("\n")
    if lines[0] != "---" or "---" not in lines[1:]:
        return [], text
    end = lines.index("---", 1)
    return lines[1:end], "\n".join(lines[end + 1:])


def served_body(engine_dir: Path, name: str) -> str:
    text = (Path(engine_dir) / "commands" / f"{name}.md").read_text(encoding="utf-8")
    return split_frontmatter(text)[1]


def plugin_frontmatter(frontmatter: list[str]) -> list[str]:
    granted = []
    has_allowed_tools = False
    for line in frontmatter:
        if line.startswith(ALLOWED_TOOLS_KEY):
            has_allowed_tools = True
            line = f"{line.rstrip()}, {PROMPT_PERMISSION}"
        granted.append(line)
    if not has_allowed_tools:
        granted.append(f"{ALLOWED_TOOLS_KEY} {PROMPT_PERMISSION}")
    return granted


def plugin_command_file(name: str, engine_text: str, command_form: str) -> str:
    frontmatter = plugin_frontmatter(split_frontmatter(engine_text)[0])
    prompt_call = PROMPT_CALLS[command_form].format(name=name)
    return "\n".join(["---", *frontmatter, "---", prompt_call, "", ARGUMENTS_LINE, ""])


def _name_from(arguments: list[str]) -> str | None:
    names = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--to" and index + 1 < len(arguments):
            index += 2
            continue
        if argument.startswith("--to="):
            index += 1
            continue
        if argument.startswith("-"):
            return None
        names.append(argument)
        index += 1
    return names[0] if len(names) == 1 else None


def run(engine_dir: Path, arguments: list[str]) -> int:
    name = _name_from(arguments)
    if name is None:
        print("usage: studio prompt <name> [--to <tag>]", file=sys.stderr)
        return BAD_USAGE_EXIT
    served = served_names(engine_dir)
    if name not in served:
        print(f"studio prompt: this release serves no '{name}'. It serves: {', '.join(served)}", file=sys.stderr)
        return UNKNOWN_NAME_EXIT
    sys.stdout.write(served_body(engine_dir, name))
    return 0
