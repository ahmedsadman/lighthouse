"""Keyword gate (spec 10.1). Edit the phrase lists below to tune recall."""

import re

from lighthouse.matching.geo import fold

RELOCATION_PHRASES: tuple[str, ...] = (
    "visa sponsorship",
    "sponsor visas",
    "sponsor visa",
    "we sponsor",
    "sponsorship available",
    "relocation package",
    "relocation assistance",
    "relocation support",
    "relocation bonus",
    "relocation allowance",
    "help you relocate",
    "relocate you",
    "immigration support",
    "work permit support",
    "blue card",
    "h-1b",
    "h1b",
    "skilled worker visa",
    "highly skilled migrant",
    "kennismigrant",
    "critical skills",
    "global talent visa",
    "moving costs",
    "visum",
    "umzugskosten",
    "umzugshilfe",
)

REMOTE_PHRASES: tuple[str, ...] = (
    "remote",
    "fully remote",
    "100% remote",
    "work from anywhere",
    "work from home",
    "wfh",
    "distributed team",
    "remote-first",
    "anywhere in the world",
    "home office",
    "telecommute",
)

ARBEITNOW_VISA_TAG = "arbeitnow_visa"


def _compile(phrases: tuple[str, ...]) -> re.Pattern[str]:
    alts = "|".join(re.escape(fold(p)) for p in sorted(phrases, key=len, reverse=True))
    return re.compile(rf"(?<!\w)(?:{alts})(?!\w)")


_RELOCATION_RE = _compile(RELOCATION_PHRASES)
_REMOTE_RE = _compile(REMOTE_PHRASES)


def looks_remote(text: str) -> bool:
    return _REMOTE_RE.search(fold(text)) is not None


def gate(
    title: str,
    description: str,
    source_remote_flag: bool | None,
    source_tags: tuple[str, ...],
) -> list[str]:
    """Return the matched paths, a subset of ["relocation", "remote"]; empty = fail."""
    text = fold(f"{title}\n{description}")
    paths: list[str] = []
    if ARBEITNOW_VISA_TAG in source_tags or _RELOCATION_RE.search(text):
        paths.append("relocation")
    if source_remote_flag or _REMOTE_RE.search(text):
        paths.append("remote")
    return paths
