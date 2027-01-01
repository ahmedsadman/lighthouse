import pytest

from lighthouse.matching.index import build_index, count_words, match_title, reduced_forms

CHIPS = [
    (1, 1, "software engineer"),
    (1, 2, "backend engineer"),
    (1, 3, "full stack developer"),
    (2, 4, "software engineer"),
    (2, 5, "data engineer"),
    (3, 6, "registered nurse"),
    (3, 6, "ICU nurse"),
]
FREQ = {
    "engineer": 41000,
    "software": 12000,
    "developer": 9000,
    "data": 3000,
    "backend": 2500,
    "nurse": 1800,
    "full-stack": 1500,
    "registered": 900,
    "icu": 120,
}


def test_matches_from_spec_demo():
    idx = build_index(CHIPS, FREQ)
    assert match_title("Senior Backend Software Engineer, Payments", idx) == {(2, 4), (1, 1), (1, 2)}
    assert match_title("ICU Registered Nurse - Night Shift", idx) == {(3, 6)}
    assert match_title("Software Engineering Manager", idx) == set()
    assert match_title("Marketing Manager", idx) == set()


def test_shared_chip_stored_once():
    assert len(build_index(CHIPS, FREQ).entries["software"]) == 1


def test_anchor_never_generic_without_freq():
    assert "engineer" not in build_index([(1, 1, "data engineer")], {}).entries


def test_filler_reduction():
    idx = build_index([(1, 1, "backend development engineer")], {})
    assert match_title("Backend Engineer", idx) == {(1, 1)}


def test_filler_not_reduced_below_two():
    assert match_title("Engineer", build_index([(1, 1, "development engineer")], {})) == set()


def test_reduced_forms():
    w = frozenset({"backend", "development", "engineer"})
    assert reduced_forms(w) == {w, frozenset({"backend", "engineer"})}
    w2 = frozenset({"development", "engineer"})
    assert reduced_forms(w2) == {w2}


def test_empty_chip_ignored():
    assert build_index([(1, 1, "Senior (m/w/d)")], {}).entries == {}


def test_count_words():
    c = count_words(["Senior Backend Engineer", "Backend Developer"])
    assert c["backend"] == 2 and c["engineer"] == 1 and "senior" not in c


TITLES = [
    "Senior Backend Software Engineer, Payments",
    "ICU Registered Nurse - Night Shift",
    "Software Engineering Manager",
    "Marketing Manager",
    "Data Engineer",
    "Full Stack Developer",
    "Backend Development Engineer",
    "Registered Nurse",
    "Nurse",
    "Software Engineer II",
]


def _anchors(idx):
    return {words: a for a, lst in idx.entries.items() for words, _ in lst}


@pytest.mark.parametrize("freq", [{}, {w: 10**6 - f for w, f in FREQ.items()}])
def test_anchor_choice_never_changes_results(freq):
    base = build_index(CHIPS, FREQ)
    other = build_index(CHIPS, freq)
    assert _anchors(base) != _anchors(other) or freq == {}
    for t in TITLES:
        assert match_title(t, base) == match_title(t, other)


def test_anchor_choice_differs_between_freqs():
    inverted = {w: 10**6 - f for w, f in FREQ.items()}
    assert _anchors(build_index(CHIPS, FREQ)) != _anchors(build_index(CHIPS, inverted))
    assert _anchors(build_index(CHIPS, FREQ)) != _anchors(build_index(CHIPS, {}))


def test_generic_never_anchor_even_if_freq_favors_it():
    idx = build_index([(1, 1, "data engineer")], {"engineer": 1, "data": 999})
    assert list(idx.entries) == ["data"]


def test_alphabetical_tie_break():
    idx = build_index([(1, 1, "zebra apple")], {"zebra": 5, "apple": 5})
    assert list(idx.entries) == ["apple"]


def test_merged_owners_on_shared_entry():
    [(words, owners)] = build_index(CHIPS, FREQ).entries["software"]
    assert words == frozenset({"software", "engineer"})
    assert owners == frozenset({(1, 1), (2, 4)})


def test_hyphen_spelling_variants_match_each_other():
    idx = build_index([(1, 1, "full-stack developer"), (2, 2, "software engineer")], {})
    assert match_title("Fullstack Developer", idx) == {(1, 1)}
    assert match_title("Full Stack Developer", idx) == {(1, 1)}
    assert match_title("Software-Engineer", idx) == {(2, 2)}
    idx2 = build_index([(1, 1, "fullstack developer")], {})
    assert match_title("Full-Stack Developer", idx2) == {(1, 1)}
