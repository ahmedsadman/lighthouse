from lighthouse.pipeline.dedup import dedup_key


def test_dedup_same_job_two_sources_equal():
    a = dedup_key("Kestrel Pay GmbH", "Sr. Backend Engineer", "Berlin, DE")
    b = dedup_key("Kestrel Pay", "Senior Backend Engineer", "berlin de")
    assert a is not None and a == b


def test_dedup_different_location_differs():
    assert dedup_key("Kestrel Pay", "Backend Engineer", "Berlin") != dedup_key(
        "Kestrel Pay", "Backend Engineer", "Munich"
    )


def test_dedup_missing_company_none():
    assert dedup_key(None, "Backend Engineer", "Berlin") is None
    assert dedup_key("  ", "Backend Engineer", "Berlin") is None


def test_dedup_missing_location_or_title_none():
    assert dedup_key("Kestrel", "Backend Engineer", None) is None
    assert dedup_key("Kestrel", "Backend Engineer", " , ") is None
    assert dedup_key("Kestrel", " / ", "Berlin") is None


def test_dedup_legal_suffix_variants():
    assert dedup_key("Acme B.V.", "Dev", "Delft") == dedup_key("Acme", "Dev", "Delft")
    assert dedup_key("Acme Inc.", "Dev", "Delft") == dedup_key("ACME", "Dev", "Delft")


def test_dedup_seniority_and_level_distinguish():
    k = lambda t: dedup_key("Acme", t, "Berlin")  # noqa: E731
    assert k("Backend Engineer") != k("Senior Backend Engineer")
    assert k("Engineer I") != k("Engineer II")
    assert k("Data Engineer 2") != k("Data Engineer 3")
    assert k("Full Stack Dev") == k("Fullstack Dev (m/w/d)")


def test_dedup_suffix_only_company_falls_back():
    assert dedup_key("GmbH", "Dev", "Berlin") == "gmbh|dev|berlin"


def test_dedup_ambiguous_suffixes_kept():
    # "co", "company", "as", "se", "sa" can be part of a name: never stripped
    assert dedup_key("Acme Co", "Dev", "Delft") != dedup_key("Acme", "Dev", "Delft")
    assert dedup_key("The Trading Company", "Dev", "Delft") != dedup_key("The Trading", "Dev", "Delft")
    assert dedup_key("Nordic AS", "Dev", "Oslo") != dedup_key("Nordic", "Dev", "Oslo")
    assert dedup_key("Acme SE", "Dev", "Berlin") != dedup_key("Acme", "Dev", "Berlin")
    assert dedup_key("Acme SA", "Dev", "Madrid") != dedup_key("Acme", "Dev", "Madrid")
    assert dedup_key("Acme GmbH", "Dev", "Berlin") == dedup_key("Acme", "Dev", "Berlin")
