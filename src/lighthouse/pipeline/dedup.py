"""Strict cross-source dedup key (spec 10.2)."""

import re

from lighthouse.matching.geo import fold
from lighthouse.matching.normalize import normalize

_LEGAL_SUFFIXES = frozenset(
    "gmbh inc llc ltd limited bv ab ag sa sas srl plc oy as aps corp co company se".split()
)


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^\w]+", " ", fold(text)).split()


def _company(company: str) -> str:
    tokens = _tokens(company)
    stripped = list(tokens)
    while stripped:
        if stripped[-1] in _LEGAL_SUFFIXES:
            stripped.pop()
        elif stripped[-2:] == ["b", "v"]:
            del stripped[-2:]
        else:
            break
    return " ".join(stripped or tokens)


def dedup_key(company: str | None, title: str, location: str | None) -> str | None:
    """None when company/location are missing: never merge on partial data."""
    if not company or not location:
        return None
    norm_company = _company(company)
    norm_location = " ".join(_tokens(location))
    norm_title = " ".join(sorted(normalize(title)))
    if not (norm_company and norm_location and norm_title):
        return None
    return f"{norm_company}|{norm_title}|{norm_location}"
