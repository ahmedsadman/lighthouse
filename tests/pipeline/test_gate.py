from lighthouse.pipeline.gate import gate, looks_remote


def g(title="Engineer", desc="", flag=None, tags=()):
    return gate(title, desc, flag, tags)


def test_visa_sponsorship_passes():
    assert g(desc="We offer Visa Sponsorship for the right candidate") == ["relocation"]


def test_blue_card_passes():
    assert g(desc="EU Blue Card holders welcome") == ["relocation"]


def test_kennismigrant_passes():
    assert g(desc="Wij sponsoren een kennismigrant visum") == ["relocation"]


def test_accent_and_case_insensitive():
    assert g(desc="UMZUGSKOSTEN werden übernommen") == ["relocation"]


def test_negative_phrase_still_passes():
    assert g(desc="we do not offer visa sponsorship") == ["relocation"]


def test_remote_flag_passes():
    assert g(flag=True) == ["remote"]


def test_remote_phrase_passes():
    assert g(desc="You can work from anywhere") == ["remote"]


def test_arbeitnow_tag_passes():
    assert g(tags=("arbeitnow_visa",)) == ["relocation"]


def test_plain_onsite_fails():
    assert g(desc="Office in Berlin, five days a week") == []


def test_whole_phrase_only():
    assert g(desc="He was a remoteness expert; wfhx") == []


def test_both_paths():
    assert g(desc="Fully remote, relocation package included") == ["relocation", "remote"]


def test_looks_remote():
    assert looks_remote("100% remote")
    assert looks_remote("Remote-first company")
    assert not looks_remote("On-site only")


def test_german_compounds():
    assert g(desc="Visumunterstützung inklusive") == ["relocation"]
    assert g(desc="Umzugskostenübernahme und Umzugskostenzuschuss") == ["relocation"]
    assert g(desc="Hilfe bei der Aufenthaltserlaubnis") == ["relocation"]


def test_relocat_stems():
    assert g(desc="We can relocate candidates") == ["relocation"]
    assert g(desc="Relocatie mogelijk") == ["relocation"]


def test_hyphen_variants():
    assert g(desc="visa-sponsorship offered") == ["relocation"]
    assert g(desc="Blue-Card and bluecard") == ["relocation"]
    assert g(desc="H\u20111B transfers") == ["relocation"]
    assert g(desc="h1b and h-1b") == ["relocation"]
    assert g(desc="Fully\u2011remote") == ["remote"]


def test_new_phrases():
    for d in (
        "sponsors visas",
        "visa support",
        "visa assistance",
        "Blaue Karte",
        "Critical Skills permit",
        "sponsoring",
    ):
        assert g(desc=d) == ["relocation"], d


def test_non_english_remote():
    for d in ("Homeoffice möglich", "télétravail", "Fernarbeit", "thuiswerken", "trabajo remoto", "teletrabajo"):
        assert g(desc=d) == ["remote"], d


def test_false_or_none_flag_onsite_fails():
    assert g(desc="On-site in Munich", flag=False) == []
    assert g(desc="On-site in Munich", flag=None) == []
