"""Strict cross-source dedup key (spec 10.2)."""

import re

from lighthouse.matching.geo import fold
from lighthouse.matching.normalize import GENDER_RE

# Unambiguous legal-form suffixes only (co, company, as, se, sa can be part of a name), stripped when
# trailing; a name made only of suffixes falls back to itself.
_LEGAL_SUFFIXES = frozenset("gmbh inc llc ltd limited bv ab ag sas srl plc oy aps corp".split())


def _tokens(text: str) -> list[str]:
    return re.sub(r"[^\w]+", " ", fold(text)).split()


_SPELLING = [
    (re.compile(r"\bfull\s*-?\s*stack\b"), "full-stack"),
    (re.compile(r"\bfront\s*-?\s*end\b"), "frontend"),
    (re.compile(r"\bback\s*-?\s*end\b"), "backend"),
    (re.compile(r"\bsr\b\.?"), "senior"),
]
# Letters NFKD does not decompose (a smaller set than title matching folds).
_TRANSLATE = str.maketrans({"ß": "ss", "ø": "o", "ł": "l"})


def _title(title: str) -> str:
    """Light normalization: keeps seniority and level digits (distinct openings)."""
    text = fold(title.translate(_TRANSLATE))
    for pattern, repl in _SPELLING:
        text = pattern.sub(repl, text)
    text = GENDER_RE.sub(" ", text)
    words = re.sub(r"[^\w-]+", " ", text).split()
    return " ".join(sorted({w.strip("-") for w in words if w.strip("-")}))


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
    norm_title = _title(title)
    if not (norm_company and norm_location and norm_title):
        return None
    return f"{norm_company}|{norm_title}|{norm_location}"
