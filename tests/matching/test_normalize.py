import pytest

from lighthouse.matching import vocab
from lighthouse.matching.normalize import builtin_chips, chip_vocabulary, normalize


@pytest.mark.parametrize("raw,expected", [
    ("Senior Back-End Engineer, Payments", {"backend", "engineer", "payments"}),
    ("Sr. Full Stack Dev – Remote", {"full-stack", "dev", "remote"}),
    ("Backend Engineer (m/w/d)", {"backend", "engineer"}),
    ("Backend Engineer m/f/d", {"backend", "engineer"}),
    ("Engineer (f/m/x) / (h/f)", {"engineer"}),
    ("C++ Engineer II", {"c++", "engineer"}),
    ("C# Developer 3", {"c#", "developer"}),
    ("Développeur Backend 🚀", {"developpeur", "backend"}),
    ("Fullstack Front end Engineer", {"full-stack", "frontend", "engineer"}),
    ("-- Staff Engineer --", {"engineer"}),
    ("", set()),
])
def test_normalize(raw, expected):
    assert normalize(raw) == frozenset(expected)


def test_builtin_chips_includes_typed_and_group():
    chips = builtin_chips("  Software Developer ")
    assert chips[0] == "Software Developer"
    assert "software engineer" in chips and "swe" in chips
    assert len(chips) == len({c.lower() for c in chips})


def test_builtin_chips_no_group():
    assert builtin_chips("Underwater Basket Weaver") == ["Underwater Basket Weaver"]


def test_builtin_chips_matches_by_wordset():
    assert "swe" in builtin_chips("Senior Engineer Software")


def test_chip_vocabulary():
    assert chip_vocabulary(["Backend Engineer", "ICU Nurse (m/w/d)"]) == {"backend", "engineer", "icu", "nurse"}


def test_vocab_shapes():
    assert len(vocab.GENERIC_WORDS) >= 30
    assert {"engineer", "developer", "manager", "analyst"} <= vocab.GENERIC_WORDS
    assert 15 <= len(vocab.BUILTIN_SYNONYMS) <= 25
