import pytest

from lighthouse.matching import vocab
from lighthouse.matching.normalize import builtin_chips, chip_key, chip_vocabulary, normalize


@pytest.mark.parametrize(
    "raw,expected",
    [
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
        ("Straße Ingenieur", {"strasse", "ingenieur"}),
        ("Søren Łódź Æon Œuvre Đorđe", {"soren", "lodz", "aeon", "oeuvre", "dorde"}),
        ("Software-Engineer", {"software-engineer", "software", "engineer"}),
        ("Full - Stack Developer", {"full-stack", "developer"}),
        ("Front - End Developer", {"frontend", "developer"}),
        ("F# Developer", {"f#", "developer"}),
        ("", set()),
    ],
)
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
    assert len(vocab.BUILTIN_SYNONYMS) >= 15


def test_builtin_chips_no_duplicate_wordsets():
    chips = builtin_chips("Accountant")
    sets = [normalize(c) for c in chips]
    assert len(sets) == len(set(sets)) and len(chips) >= 2


def test_no_staff_phrases_in_synonyms():
    assert not any("staff" in p for g in vocab.BUILTIN_SYNONYMS for p in g)


@pytest.mark.parametrize("raw", ["工程师", "\ud800", "\ud800 engineer", "ﬁ ligature"])
def test_normalize_never_raises(raw):
    assert isinstance(normalize(raw), frozenset)


def test_chip_key_is_sorted_normalized_words():
    assert chip_key("Senior Back-End Developer") == "backend developer"
    assert chip_key("Developer backend") == chip_key("backend developer")
    assert chip_key("Senior") == ""
