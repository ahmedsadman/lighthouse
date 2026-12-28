from datetime import UTC, datetime

import pytest

from lighthouse.pipeline.eligibility import (
    ClassifiedJob,
    Eligibility,
    UserProfile,
    authorized,
    evaluate,
    location_prefilter,
    remote_label,
)

AT = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
U = UserProfile(1, "BD", "Asia/Dhaka", frozenset({"BD"}), (("DE", "Berlin"), ("NL", None)))
EU_REQ = [{"scope": "bloc", "value": "eu", "kind": "existing_work_authorization"}]


def job(**kw):
    base = dict(
        relocation_support=None,
        visa_sponsorship=None,
        work_auth_requirements=[],
        work_mode="onsite",
        remote_scope_type=None,
        remote_scope_values=[],
        locations=[],
        source_tags=(),
    )
    base.update(kw)
    return ClassifiedJob(**base)


def remote_job(scope, values, **kw):
    return job(work_mode="remote", remote_scope_type=scope, remote_scope_values=values, **kw)


def test_relocation_berlin_sponsor():
    j = job(locations=[{"city": "Berlin", "country": "DE"}], visa_sponsorship="yes")
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_relocation_city_accent_case_insensitive():
    u = UserProfile(1, "BD", None, frozenset(), (("DE", "München"),))
    j = job(locations=[{"city": "MUNCHEN", "country": "DE"}], relocation_support=True)
    assert evaluate(j, u, AT) == Eligibility("relocation", None)


def test_relocation_wrong_city_hidden():
    j = job(locations=[{"city": "Hamburg", "country": "DE"}], visa_sponsorship="yes")
    assert evaluate(j, U, AT) is None


def test_relocation_country_level_job_matches_city_target():
    j = job(locations=[{"city": None, "country": "DE"}], relocation_support=True)
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_relocation_city_none_target_matches_any_city():
    j = job(locations=[{"city": "Utrecht", "country": "NL"}], relocation_support=True)
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_relocation_needs_support():
    j = job(locations=[{"city": "Berlin", "country": "DE"}], visa_sponsorship="not_mentioned")
    assert evaluate(j, U, AT) is None


def test_eu_authorization_excludes_bd_citizen():
    j = job(
        locations=[{"city": "Berlin", "country": "DE"}],
        relocation_support=True,
        work_auth_requirements=EU_REQ,
    )
    assert evaluate(j, U, AT) is None


def test_eu_authorization_allows_german_citizen():
    u = UserProfile(2, "BD", None, frozenset({"DE"}), (("DE", "Berlin"),))
    j = job(
        locations=[{"city": "Berlin", "country": "DE"}],
        relocation_support=True,
        work_auth_requirements=EU_REQ,
    )
    assert evaluate(j, u, AT) == Eligibility("relocation", None)


def test_authorized_rules():
    assert authorized(U, [])
    assert not authorized(U, EU_REQ)
    assert authorized(U, [{"scope": "country", "value": "BD"}])
    assert authorized(U, EU_REQ + [{"scope": "region", "value": "asia"}])
    assert authorized(U, [{"scope": "country", "value": "DE"}, {"scope": "country", "value": "BD"}])
    resident = UserProfile(3, "DE", None, frozenset(), ())
    assert authorized(resident, EU_REQ)
    assert authorized(resident, [{"scope": "country", "value": "DE"}])
    bare = UserProfile(4, None, None, frozenset(), ())
    assert not authorized(bare, EU_REQ)
    assert authorized(bare, [])


def test_arbeitnow_tag_counts_as_sponsorship():
    u = UserProfile(5, "BD", None, frozenset(), (("DE", None),))
    j = job(
        locations=[{"city": "Berlin", "country": "DE"}],
        visa_sponsorship="not_mentioned",
        source_tags=("arbeitnow_visa",),
    )
    assert evaluate(j, u, AT).match_kind == "relocation"


def test_remote_in_target_country_with_sponsorship_is_relocation():
    j = remote_job(
        "countries", ["DE"], locations=[{"city": None, "country": "DE"}], visa_sponsorship="yes"
    )
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_remote_in_target_country_without_sponsorship_falls_to_remote_rules():
    j = remote_job("countries", ["DE"], locations=[{"city": None, "country": "DE"}])
    assert evaluate(j, U, AT) is None


@pytest.mark.parametrize(
    "scope,values,label",
    [
        ("worldwide", [], "worldwide"),
        ("regions", ["apac"], "your_region"),
        ("regions", ["europe"], None),
        ("countries", ["US"], None),
        ("countries", ["BD", "US"], "your_region"),
        ("timezones", [[3, 8]], "your_region"),
        ("timezones", [[6, 6]], "your_region"),
        ("timezones", [[-8, -4]], None),
        ("unspecified", [], "unspecified"),
        (None, [], "unspecified"),
    ],
)
def test_remote_labels(scope, values, label):
    assert remote_label(remote_job(scope, values), U, AT) == label


def test_remote_excluded_by_work_authorization():
    assert evaluate(remote_job("worldwide", [], work_auth_requirements=EU_REQ), U, AT) is None


def test_remote_shown_returns_eligibility():
    assert evaluate(remote_job("worldwide", []), U, AT) == Eligibility("remote", "worldwide")


def test_onsite_without_relocation_is_none():
    assert evaluate(job(locations=[{"city": "Berlin", "country": "DE"}]), U, AT) is None


def test_fractional_timezone_overlap():
    kolkata = UserProfile(6, "IN", "Asia/Kolkata", frozenset(), ())
    assert remote_label(remote_job("timezones", [[5.5, 5.5]]), kolkata, AT) == "your_region"
    assert remote_label(remote_job("timezones", [[6, 8]]), kolkata, AT) is None


def test_incomplete_profile_never_raises():
    bare = UserProfile(9, None, None, frozenset(), ())
    assert evaluate(remote_job("regions", ["europe"]), bare, AT) == Eligibility("remote", "your_region")
    assert evaluate(remote_job("countries", ["US"]), bare, AT) == Eligibility("remote", "your_region")
    assert evaluate(remote_job("timezones", [[1, 2]]), bare, AT) == Eligibility("remote", "your_region")
    assert evaluate(remote_job("unspecified", []), bare, AT).remote_label == "unspecified"
    assert evaluate(remote_job("worldwide", []), bare, AT).remote_label == "worldwide"


def test_unknown_timezone_known_residence_timezone_scope_is_your_region():
    u = UserProfile(7, "BD", None, frozenset(), ())
    assert remote_label(remote_job("timezones", [[-8, -4]]), u, AT) == "your_region"
    u2 = UserProfile(8, "BD", "Bad/Zone", frozenset(), ())
    assert remote_label(remote_job("timezones", [[-8, -4]]), u2, AT) == "your_region"


def test_malformed_timezone_values_do_not_raise():
    assert remote_label(remote_job("timezones", [["x"], [1], None]), U, AT) == "your_region"


def test_prefilter():
    assert location_prefilter("Berlin, Germany", False, U)
    assert location_prefilter(None, False, U)
    assert location_prefilter("", False, U)
    assert location_prefilter("Paris, France", True, U)
    assert not location_prefilter("Paris, France", False, U)
    assert location_prefilter("Deutschland", False, U)
    assert location_prefilter("Amsterdam, Netherlands", False, U)
    assert location_prefilter("Berlin", False, U)
    assert not location_prefilter("Germanyville", False, U)


def test_unknown_residence_known_timezone_uses_overlap():
    u = UserProfile(10, None, "Asia/Dhaka", frozenset(), ())
    assert remote_label(remote_job("timezones", [[-8, -4]]), u, AT) is None
    assert remote_label(remote_job("timezones", [[3, 8]]), u, AT) == "your_region"


def test_uninterpretable_requirements_do_not_exclude():
    assert authorized(U, [{"scope": "weird", "value": "x"}])
    assert authorized(U, [{"scope": "country", "value": 5}])
    assert not authorized(U, [{"scope": "weird", "value": "x"}, {"scope": "country", "value": "US"}])


def test_region_scope_authorization_for_resident():
    resident = UserProfile(11, "DE", None, frozenset(), ())
    assert authorized(resident, [{"scope": "region", "value": "europe"}])
    assert not authorized(U, [{"scope": "region", "value": "europe"}])


def test_empty_scope_values_are_your_region():
    assert remote_label(remote_job("countries", []), U, AT) == "your_region"
    assert remote_label(remote_job("regions", []), U, AT) == "your_region"


def test_prefilter_alias_and_accented_city():
    gb = UserProfile(12, None, None, frozenset(), (("GB", None),))
    assert location_prefilter("London, UK", False, gb)
    ch = UserProfile(13, None, None, frozenset(), (("CH", "Zürich"),))
    assert location_prefilter("Zurich", False, ch)
