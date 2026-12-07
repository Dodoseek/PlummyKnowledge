"""Release notes of an upgrade (ADR-041 §3 step 4): the CHANGELOG sections between the installed version and
the target. What an administrator must act on is printed in full (``Upgrade notes``, ``Security``,
``Deprecated``, ``Removed``, ``Changed``); additions and fixes only as a count, the release page has them."""

from __future__ import annotations

import re
from typing import Final

from plummy.domain.versions import InvalidVersionError, Version

_SECTION: Final = re.compile(r"(?m)^## \[(?P<name>[^\]]+)\][^\n]*$")
_GROUP: Final = re.compile(r"(?m)^### (?P<name>[^\n]+)$")
_LINKS: Final = re.compile(r"(?m)^\[[^\]]+\]: \S+$")
FULL_GROUPS: Final = ("Upgrade notes", "Security", "Deprecated", "Removed", "Changed")
UNRELEASED: Final = "Unreleased"


def _sections(text: str) -> list[tuple[str, str]]:
    matches = list(_SECTION.finditer(text))
    sections = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        links = _LINKS.search(text, match.end(), end)
        sections.append((match.group("name"), text[match.end() : links.start() if links else end]))
    return sections


def _groups(body: str) -> list[tuple[str, str]]:
    matches = list(_GROUP.finditer(body))
    return [
        (
            match.group("name").strip(),
            body[match.end() : matches[index + 1].start() if index + 1 < len(matches) else len(body)].strip(),
        )
        for index, match in enumerate(matches)
    ]


def _included(name: str, current: Version, target: Version) -> bool:
    if name == UNRELEASED:
        return target.is_dev  # a development target carries the unreleased changes
    try:
        version = Version.parse(name)
    except InvalidVersionError:
        return False
    return current < version <= target


def release_notes(changelog: str, current: Version, target: Version, *, repository_url: str) -> str:
    """Plain text, newest section first, as in the CHANGELOG."""
    lines: list[str] = []
    for name, body in _sections(changelog):
        if not _included(name, current, target):
            continue
        lines.append(f"== {name}")
        for group, entries in _groups(body):
            if not entries:
                continue
            if group in FULL_GROUPS:
                lines.append(f"-- {group}")
                lines.append(entries)
            else:
                count = sum(1 for line in entries.splitlines() if line.startswith("- "))
                lines.append(f"-- {group}: {count} entries")
        if name != UNRELEASED:
            lines.append(f"Full notes: {repository_url}/releases/tag/v{name}")
        lines.append("")
    if not lines:
        return f"No CHANGELOG sections between {current} and {target}.\n"
    return "\n".join(lines)
