import re

VERDICT_LINE = re.compile(r"^[#*_\s]*VERDICT:[*_\s]*(APPROVED|REJECTED)\b", re.IGNORECASE)
FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


def extract_verdict(text: str) -> str:
    verdicts = set()
    open_fence = ""
    for line in text.splitlines():
        fence = FENCE.match(line)
        if open_fence:
            if fence and closes(open_fence, fence.group(1), line[fence.end():]):
                open_fence = ""
            continue
        if fence:
            open_fence = fence.group(1)
            continue
        verdict_line = VERDICT_LINE.match(line)
        if verdict_line:
            verdicts.add(verdict_line.group(1).upper())
    if len(verdicts) == 1:
        return verdicts.pop()
    return "UNKNOWN"


def closes(open_fence: str, candidate: str, rest: str) -> bool:
    return candidate[0] == open_fence[0] and len(candidate) >= len(open_fence) and not rest.strip()
