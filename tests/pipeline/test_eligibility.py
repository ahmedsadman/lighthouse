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
    assert location_prefilter("Germanyville", False, U)  # names no known country: doubt -> keep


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


# ─── Location pre-filter: reject only positive mentions of non-target countries ──

DE_ONLY = UserProfile(20, "BD", None, frozenset({"BD"}), (("DE", None),))
US_ONLY = UserProfile(21, "BD", None, frozenset({"BD"}), (("US", None),))
GB_ONLY = UserProfile(22, "BD", None, frozenset({"BD"}), (("GB", None),))


@pytest.mark.parametrize("user, location", [
    (DE_ONLY, "Berlin"),
    (DE_ONLY, "München"),
    (DE_ONLY, "Hamburg, DE"),
    (US_ONLY, "San Francisco, CA"),
    (US_ONLY, "New York, US"),
    (US_ONLY, "Austin, TX, USA"),
    (US_ONLY, "Seattle, U.S."),
    (US_ONLY, "Newark, New Jersey"),
    (US_ONLY, "Atlanta, Georgia"),
    (US_ONLY, "Santa Fe, New Mexico"),
    (GB_ONLY, "London"),
    (GB_ONLY, "Manchester, UK"),
    (GB_ONLY, "Edinburgh, U.K."),
])
def test_prefilter_keeps_city_only_and_target_country_locations(user, location):
    assert location_prefilter(location, False, user)


@pytest.mark.parametrize("user, location", [
    (DE_ONLY, "Paris, France"),
    (DE_ONLY, "Toronto, Canada"),
    (US_ONLY, "London, UK"),
    (US_ONLY, "Sydney, New South Wales, Australia"),
    (GB_ONLY, "Madrid, Spain"),
])
def test_prefilter_rejects_only_named_non_target_countries(user, location):
    assert not location_prefilter(location, False, user)


def test_prefilter_two_letter_aliases_are_case_sensitive():
    # "us" the pronoun names no country (so it passes for anyone); "US" the code names the United States
    assert not location_prefilter("Join us in Paris, France", False, DE_ONLY)  # France named
    assert location_prefilter("Work with us", False, DE_ONLY)
    assert not location_prefilter("Boston, US", False, DE_ONLY)


def test_prefilter_remote_still_passes():
    assert location_prefilter("Paris, France", True, DE_ONLY)


def test_prefilter_target_city_mentioned_with_other_country():
    u = UserProfile(23, "BD", None, frozenset(), (("DE", "Munich"),))
    assert location_prefilter("München or Zürich, Switzerland", False, u)
    assert not location_prefilter("Zürich, Switzerland", False, u)


# ─── Relocation location rules ──────────────────────────────────────────


def test_remote_in_target_country_scope_counts_as_job_location():
    j = remote_job("countries", ["DE"], locations=[], visa_sponsorship="yes")
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_remote_scope_countries_ignored_when_not_remote():
    j = job(work_mode="onsite", remote_scope_type="countries", remote_scope_values=["DE"], locations=[],
            visa_sponsorship="yes")
    assert evaluate(j, U, AT) is None


@pytest.mark.parametrize("target, job_city", [
    ("Frankfurt", "Frankfurt am Main"),
    ("Frankfurt am Main", "Frankfurt"),
    ("Munich", "München"),
    ("München", "Munich"),
    ("Cologne", "Köln"),
    ("Vienna", "Wien"),
    ("Zurich", "Zürich"),
    ("Lisbon", "Lisboa"),
    ("Prague", "Praha"),
    ("Warsaw", "Warszawa"),
    ("Rome", "Roma"),
    ("Milan", "Milano"),
    ("Florence", "Firenze"),
    ("The Hague", "Den Haag"),
    ("Brussels", "Bruxelles"),
    ("Brussels", "Brussel"),
    ("Gothenburg", "Göteborg"),
    ("Copenhagen", "København"),
    ("Naples", "Napoli"),
    ("Geneva", "Genève"),
])
def test_relocation_city_matching_is_loose(target, job_city):
    u = UserProfile(30, "BD", None, frozenset(), (("DE", target),))
    j = job(locations=[{"city": job_city, "country": "DE"}], relocation_support=True)
    assert evaluate(j, u, AT) == Eligibility("relocation", None)


def test_relocation_different_city_still_hidden():
    u = UserProfile(31, "BD", None, frozenset(), (("DE", "Munich"),))
    j = job(locations=[{"city": "Frankfurt am Main", "country": "DE"}], relocation_support=True)
    assert evaluate(j, u, AT) is None
