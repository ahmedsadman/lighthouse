"""Title normalization (spec section 9.2)."""

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

from lighthouse.matching.vocab import BUILTIN_SYNONYMS, SENIORITY

_SPELLING = [
    (re.compile(r"\bfull\s*-?\s*stack\b"), "full-stack"),
    (re.compile(r"\bfront\s*-?\s*end\b"), "frontend"),
    (re.compile(r"\bback\s*-?\s*end\b"), "backend"),
    (re.compile(r"\bsr\."), "senior"),
]
# m/w/d, m/f/d, f/m/x, w/m/d, h/f ... with or without parentheses
GENDER_RE = re.compile(r"\(?(?<![a-z0-9/])(?:[mwfdxh]/){1,2}[mwfdxh](?![a-z0-9/])\)?")
_TOKEN = re.compile(r"(?<![a-z0-9+#])(?:c\+\+|c#|f#)|[a-z0-9]+(?:-[a-z0-9]+)*")


# Letters that NFKD does not decompose into base letter + combining mark.
_TRANSLATE = str.maketrans({"ß": "ss", "ø": "o", "ł": "l", "æ": "ae", "œ": "oe", "đ": "d"})
_KEEP_WHOLE = frozenset({"full-stack"})


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text.lower().translate(_TRANSLATE))
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


@lru_cache(maxsize=65536)  # titles repeat across sources and runs; the result is immutable
def normalize(text: str) -> frozenset[str]:
    text = _fold(text)
    for pattern, repl in _SPELLING:
        text = pattern.sub(repl, text)
    text = GENDER_RE.sub(" ", text)
    words: set[str] = set()
    for raw in _TOKEN.findall(text):
        token = raw.strip("-")
        words.add(token)
        if "-" in token and token not in _KEEP_WHOLE:
            words.update(token.split("-"))
    return frozenset(w for w in words if w and not w.isdigit() and w not in SENIORITY)


def chip_key(phrase: str) -> str:
    """Canonical `title_chips.chip_normalized`: sorted normalized words ("" when nothing remains)."""
    return " ".join(sorted(normalize(phrase)))


def chip_vocabulary(chips: Iterable[str]) -> set[str]:
    return set().union(*(normalize(c) for c in chips)) if chips else set()


def builtin_chips(title: str) -> list[str]:
    typed = title.strip()
    target = normalize(typed)
    result = [typed] if typed else []
    seen = {target}
    if not target:
        return result
    for group in BUILTIN_SYNONYMS:
        if any(normalize(p) == target for p in group):
            for phrase in sorted(group):
                key = normalize(phrase)
                if key not in seen:
                    seen.add(key)
                    result.append(phrase)
    return result
