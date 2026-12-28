"""Anchored title index (spec section 9.4). Correctness never depends on the anchor choice."""

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from lighthouse.matching.normalize import normalize
from lighthouse.matching.vocab import FILLER_WORDS, GENERIC_WORDS

Owner = tuple[int, int]  # (user_id, title_id)
GENERIC_RANK = 10**9


@dataclass(frozen=True)
class TitleIndex:
    entries: dict[str, list[tuple[frozenset[str], frozenset[Owner]]]]


def reduced_forms(words: frozenset[str]) -> set[frozenset[str]]:
    forms = {words}
    reduced = words - FILLER_WORDS
    if reduced != words and len(reduced) >= 2:
        forms.add(reduced)
    return forms


def build_index(chips: Iterable[tuple[int, int, str]], word_freq: Mapping[str, int]) -> TitleIndex:
    owners_by_words: dict[frozenset[str], set[Owner]] = {}
    for user_id, title_id, text in chips:
        words = normalize(text)
        if not words:
            continue
        for form in reduced_forms(words):
            owners_by_words.setdefault(form, set()).add((user_id, title_id))
    entries: dict[str, list[tuple[frozenset[str], frozenset[Owner]]]] = {}
    for words, owners in owners_by_words.items():
        anchor = min(
            words,
            key=lambda w: (GENERIC_RANK if w in GENERIC_WORDS else word_freq.get(w, 0), w),
        )
        entries.setdefault(anchor, []).append((words, frozenset(owners)))
    return TitleIndex(entries)


def match_title(text: str, index: TitleIndex) -> set[Owner]:
    words = normalize(text)
    matched: set[Owner] = set()
    for word in words:
        for variant, owners in index.entries.get(word, ()):
            if variant <= words:
                matched |= owners
    return matched


def count_words(titles: Iterable[str]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for title in titles:
        counts.update(normalize(title))
    return counts
