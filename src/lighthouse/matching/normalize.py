"""Title normalization (spec section 9.2)."""

import re
import unicodedata
from collections.abc import Iterable

from lighthouse.matching.vocab import BUILTIN_SYNONYMS, SENIORITY

_SPELLING = [
    (re.compile(r"\bfull[\s-]?stack\b"), "full-stack"),
    (re.compile(r"\bfront[\s-]?end\b"), "frontend"),
    (re.compile(r"\bback[\s-]?end\b"), "backend"),
    (re.compile(r"\bsr\."), "senior"),
]
# m/w/d, m/f/d, f/m/x, w/m/d, h/f ... with or without parentheses
_GENDER = re.compile(r"\(?(?<![a-z0-9/])(?:[mwfdxh]/){1,2}[mwfdxh](?![a-z0-9/])\)?")
_TOKEN = re.compile(r"(?<![a-z0-9+#])c\+\+|(?<![a-z0-9+#])c#|[a-z0-9]+(?:-[a-z0-9]+)*")


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def normalize(text: str) -> frozenset[str]:
    text = _fold(text)
    for pattern, repl in _SPELLING:
        text = pattern.sub(repl, text)
    text = _GENDER.sub(" ", text)
    words = (t.strip("-") for t in _TOKEN.findall(text))
    return frozenset(w for w in words if w and not w.isdigit() and w not in SENIORITY)


def chip_vocabulary(chips: Iterable[str]) -> set[str]:
    return set().union(*(normalize(c) for c in chips)) if chips else set()


def builtin_chips(title: str) -> list[str]:
    typed = title.strip()
    target = normalize(typed)
    result = [typed] if typed else []
    seen = {typed.lower()}
    if not target:
        return result
    for group in BUILTIN_SYNONYMS:
        if any(normalize(p) == target for p in group):
            for phrase in sorted(group):
                if phrase.lower() not in seen:
                    seen.add(phrase.lower())
                    result.append(phrase)
    return result
