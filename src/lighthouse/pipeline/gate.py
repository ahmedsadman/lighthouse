"""Keyword gate (spec 10.1). Edit the phrase lists below to tune recall."""

import re

from lighthouse.matching.geo import fold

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

ARBEITNOW_VISA_TAG = "arbeitnow_visa"


_DASHES = re.compile("[\u2010-\u2015\u2212\ufe58\ufe63\uff0d-]+")


def _prep(text: str) -> str:
    """Fold, unify Unicode dashes, and treat hyphen and space as interchangeable."""
    return " ".join(_DASHES.sub(" ", fold(text)).split())


def _compile(phrases: tuple[str, ...], stems: tuple[str, ...] = ()) -> re.Pattern[str]:
    whole = "|".join(re.escape(_prep(p)) for p in sorted(phrases, key=len, reverse=True))
    parts = [rf"(?:{whole})(?!\w)"]
    parts += [re.escape(_prep(x)) for x in stems]
    return re.compile(rf"(?<!\w)(?:{'|'.join(parts)})")


_RELOCATION_RE = _compile(RELOCATION_PHRASES, RELOCATION_STEMS)
_REMOTE_RE = _compile(REMOTE_PHRASES)


def looks_remote(text: str) -> bool:
    return _REMOTE_RE.search(_prep(text)) is not None


def gate(
    title: str,
    description: str,
    source_remote_flag: bool | None,
    source_tags: tuple[str, ...],
) -> list[str]:
    """Return the matched paths, a subset of ["relocation", "remote"]; empty = fail."""
    text = _prep(f"{title}\n{description}")
    paths: list[str] = []
    if ARBEITNOW_VISA_TAG in source_tags or _RELOCATION_RE.search(text):
        paths.append("relocation")
    if source_remote_flag or _REMOTE_RE.search(text):
        paths.append("remote")
    return paths
