from lighthouse.pipeline.dedup import dedup_key


def test_dedup_same_job_two_sources_equal():
    a = dedup_key("Kestrel Pay GmbH", "Sr. Backend Engineer", "Berlin, DE")
    b = dedup_key("Kestrel Pay", "Backend Engineer", "berlin de")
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
    assert dedup_key("Kestrel", "Senior", "Berlin") is None


def test_dedup_legal_suffix_variants():
    assert dedup_key("Acme B.V.", "Dev", "Delft") == dedup_key("Acme", "Dev", "Delft")
    assert dedup_key("Acme Inc.", "Dev", "Delft") == dedup_key("ACME", "Dev", "Delft")
