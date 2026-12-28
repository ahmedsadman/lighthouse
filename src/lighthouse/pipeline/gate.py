"""Keyword gate (spec 10.1). Edit the phrase lists below to tune recall."""

import re

from lighthouse.matching.geo import fold
from lighthouse.sources.base import ARBEITNOW_VISA_TAG

RELOCATION_PHRASES: tuple[str, ...] = (
    "visa sponsorship",
    "sponsor visas",
    "sponsors visas",
    "sponsoring",
    "visa support",
    "visa assistance",
    "visa sponsor",
    "bluecard",
    "blaue karte",
    "relocatie",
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
    "homeoffice",
    "teletravail",
    "fernarbeit",
    "thuiswerken",
    "remoto",
    "teletrabajo",
)

# Prefix stems: leading word boundary only, so German compounds
# ("Visumunterstuetzung", "Umzugskostenuebernahme") and "relocat*" match.
RELOCATION_STEMS: tuple[str, ...] = (
    "visum",
    "umzug",
    "relocat",
    "aufenthaltserlaubnis",
    "arbeitserlaubnis",
    "visumsponsor",
)

_DASHES = re.compile("[\u2010-\u2015\u2212\ufe58\ufe63\uff0d-]+")


def prep(text: str) -> str:
    """Fold, unify Unicode dashes, and treat hyphen and space as interchangeable."""
    return " ".join(_DASHES.sub(" ", fold(text)).split())


def join_prepped(*parts: str) -> str:
    """`prep` of the parts joined by newlines, built from already prepared parts."""
    return " ".join(p for p in parts if p)


def _compile(phrases: tuple[str, ...], stems: tuple[str, ...] = ()) -> re.Pattern[str]:
    whole = "|".join(re.escape(prep(p)) for p in sorted(phrases, key=len, reverse=True))
    parts = [rf"(?:{whole})(?!\w)"]
    parts += [re.escape(prep(x)) for x in stems]
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})")


_RELOCATION_RE = _compile(RELOCATION_PHRASES, RELOCATION_STEMS)
_REMOTE_RE = _compile(REMOTE_PHRASES)


def remote_match(prepped: str) -> bool:
    """`looks_remote` for text already passed through `prep`."""
    return _REMOTE_RE.search(prepped) is not None


def looks_remote(text: str) -> bool:
    return remote_match(prep(text))


def gate_prepped(prepped: str, source_remote_flag: bool | None, source_tags: tuple[str, ...]) -> list[str]:
    """`gate` for the title and description already prepared (`join_prepped(prep(title), prep(description))`)."""
    paths: list[str] = []
    if ARBEITNOW_VISA_TAG in source_tags or _RELOCATION_RE.search(prepped):
        paths.append("relocation")
    if source_remote_flag or _REMOTE_RE.search(prepped):
        paths.append("remote")
    return paths


def gate(
    title: str,
    description: str,
    source_remote_flag: bool | None,
    source_tags: tuple[str, ...],
) -> list[str]:
    """Return the matched paths, a subset of ["relocation", "remote"]; empty = fail."""
    return gate_prepped(prep(f"{title}\n{description}"), source_remote_flag, source_tags)
