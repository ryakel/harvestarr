"""Commit messages in Angular's format, and the version that follows from them.

    python scripts/release.py check BASE HEAD    exit 1 if a commit or $PR_TITLE is written otherwise
    python scripts/release.py next [VERSION]     the next version and its notes, for GitHub Actions

Needs nothing but Python and git. See docs/releasing.md.
"""

import os
import re
import subprocess
import sys
from dataclasses import dataclass

FIRST = (0, 1, 0)
HEADINGS = {"feat": "Features", "fix": "Bug Fixes", "perf": "Performance", "revert": "Reverts"}
SILENT = ("build", "ci", "docs", "refactor", "test")  # change nothing for users
HEADER = re.compile(
    rf"(?P<type>{'|'.join([*HEADINGS, *SILENT])})"
    r"(\((?P<scope>[\w./-]+)\))?(?P<bang>!)?: (?P<text>\S.*)"
)
BREAKING = re.compile(r"^BREAKING[ -]CHANGE: (.+(?:\n.+)*)", re.MULTILINE)
VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")

Version = tuple[int, int, int]


@dataclass(frozen=True)
class Change:
    type: str
    scope: str | None
    text: str
    breaking: str | None  # what breaks
    sha: str = ""


def read(message: str, sha: str = "") -> Change | None:
    header, _, body = message.strip().partition("\n")
    found = HEADER.fullmatch(header)
    if found is None:
        return None
    note = BREAKING.search(body)
    breaking = " ".join(note[1].split()) if note else found["text"] if found["bang"] else None
    return Change(found["type"], found["scope"], found["text"], breaking, sha)


def parse(text: str) -> Version:
    found = VERSION.fullmatch(text.removeprefix("v"))
    if found is None:
        raise ValueError(f"{text!r} is not a version such as 1.2.3")
    return int(found[1]), int(found[2]), int(found[3])


def following(last: Version | None, changes: list[Change]) -> Version | None:
    """The next version, or None if nothing changed for users."""
    if last is None:
        return FIRST
    major, minor, patch = last
    breaking = any(change.breaking for change in changes)
    if breaking and major:
        return major + 1, 0, 0
    # Before 1.0.0, a breaking change is a minor version. Going to 1.0.0 is asked for by hand.
    if breaking or any(change.type == "feat" for change in changes):
        return major, minor + 1, 0
    if any(change.type in HEADINGS for change in changes):
        return major, minor, patch + 1
    return None


def notes(last: Version | None, changes: list[Change]) -> str:
    if last is None:
        return "The first release.\n"
    sections = [("Breaking Changes", [(c, c.breaking) for c in changes if c.breaking])]
    for kind, heading in HEADINGS.items():
        sections.append((heading, [(c, c.text) for c in changes if c.type == kind]))
    lines = []
    for heading, rows in sections:
        if rows:
            lines += [f"### {heading}", ""]
            lines += [
                f"- {f'**{change.scope}:** ' if change.scope else ''}{text} ({change.sha[:7]})"
                for change, text in rows
            ]
            lines.append("")
    return "\n".join(lines) or "No changes for users.\n"


def git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def commits(span: str) -> list[tuple[str, str]]:
    out = git("log", "--no-merges", "--format=%H%x00%B%x1e", span)
    rows = (row.strip().split("\0", 1) for row in out.split("\x1e") if row.strip())
    return [(sha, message) for sha, message in rows]


def last_release() -> Version | None:
    tags = [tag for tag in git("tag", "--merged", "HEAD").split() if tag.startswith("v")]
    return max((parse(tag) for tag in tags if VERSION.fullmatch(tag[1:])), default=None)


def check(base: str, head: str) -> int:
    messages = [(sha[:7], message) for sha, message in commits(f"{base}..{head}")]
    if title := os.environ.get("PR_TITLE"):
        messages.append(("Pull request title", title))
    wrong = [(where, message) for where, message in messages if read(message) is None]
    for where, message in wrong:
        print(f"{where}: {message.strip().splitlines()[0]}")
    if wrong:
        print(
            f"\nWrite these as 'type(scope): text', type being {', '.join([*HEADINGS, *SILENT])}."
        )
        print("The scope is optional. See docs/releasing.md.")
    return bool(wrong)


def plan(wanted: str) -> int:
    last = last_release()
    span = f"v{'.'.join(map(str, last))}..HEAD" if last else "HEAD"
    changes = [change for sha, message in commits(span) if (change := read(message, sha))]
    if wanted:
        version = parse(wanted)
        if last and version <= last:
            print(f"{wanted} is not newer than the last release", file=sys.stderr)
            return 1
    else:
        version = following(last, changes)
    name = ".".join(map(str, version)) if version else ""
    text = notes(last, changes)
    title = f"## {name}" if name else "## Nothing to release"
    for variable, content in (
        ("GITHUB_OUTPUT", f"version={name}\nminor={name.rpartition('.')[0]}\n"),
        ("GITHUB_STEP_SUMMARY", f"{title}\n\n{text}"),
    ):
        if path := os.environ.get(variable):
            with open(path, "a", encoding="utf-8") as file:
                file.write(content)
    with open("release-notes.md", "w", encoding="utf-8") as file:
        file.write(text)
    print(f"{title}\n\n{text}")
    return 0


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["check", base, head]:
            sys.exit(check(base, head))
        case ["next", *rest] if len(rest) < 2:
            sys.exit(plan(rest[0].strip() if rest else ""))
        case _:
            sys.exit(__doc__)
