from datetime import UTC, datetime

import pytest

from lighthouse.pipeline.eligibility import (
    ClassifiedJob,
    Eligibility,
    LocationFacts,
    UserProfile,
    authorized,
    evaluate,
    location_facts,
    location_keep,
    remote_label,
)

AT = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)
U = UserProfile(1, "BD", "Asia/Dhaka", frozenset({"BD"}), (("DE", "Berlin"), ("NL", None)))
EU_REQ = [{"scope": "bloc", "value": "eu", "kind": "existing_work_authorization"}]


def location_prefilter(location, looks_remote, user, title="", description=""):
    return location_keep(location_facts(title, location, description, looks_remote), user)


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
    j = remote_job("countries", ["DE"], locations=[{"city": None, "country": "DE"}], visa_sponsorship="yes")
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
    assert not location_prefilter("Paris, France", True, U)  # remote, but neither residence nor target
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


@pytest.mark.parametrize(
    "user, location",
    [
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
    ],
)
def test_prefilter_keeps_city_only_and_target_country_locations(user, location):
    assert location_prefilter(location, False, user)


@pytest.mark.parametrize(
    "user, location",
    [
        (DE_ONLY, "Paris, France"),
        (DE_ONLY, "Toronto, Canada"),
        (US_ONLY, "London, UK"),
        (US_ONLY, "Sydney, New South Wales, Australia"),
        (GB_ONLY, "Madrid, Spain"),
    ],
)
def test_prefilter_rejects_only_named_non_target_countries(user, location):
    assert not location_prefilter(location, False, user)


def test_prefilter_two_letter_aliases_are_case_sensitive():
    # "us" the pronoun names no country (so it passes for anyone); "US" the code names the United States
    assert not location_prefilter("Join us in Paris, France", False, DE_ONLY)  # France named
    assert location_prefilter("Work with us", False, DE_ONLY)
    assert not location_prefilter("Boston, US", False, DE_ONLY)


def test_prefilter_remote_needs_residence_target_or_wide_scope():
    assert not location_prefilter("Paris, France", True, DE_ONLY)
    assert location_prefilter("Dhaka, Bangladesh", True, DE_ONLY)  # residence


def test_prefilter_target_city_mentioned_with_other_country():
    u = UserProfile(23, "BD", None, frozenset(), (("DE", "Munich"),))
    assert location_prefilter("München or Zürich, Switzerland", False, u)
    assert not location_prefilter("Zürich, Switzerland", False, u)


# ─── Relocation location rules ──────────────────────────────────────────


def test_remote_in_target_country_scope_counts_as_job_location():
    j = remote_job("countries", ["DE"], locations=[], visa_sponsorship="yes")
    assert evaluate(j, U, AT) == Eligibility("relocation", None)


def test_remote_scope_countries_ignored_when_not_remote():
    j = job(
        work_mode="onsite",
        remote_scope_type="countries",
        remote_scope_values=["DE"],
        locations=[],
        visa_sponsorship="yes",
    )
    assert evaluate(j, U, AT) is None


@pytest.mark.parametrize(
    "target, job_city",
    [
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
    ],
)
def test_relocation_city_matching_is_loose(target, job_city):
    u = UserProfile(30, "BD", None, frozenset(), (("DE", target),))
    j = job(locations=[{"city": job_city, "country": "DE"}], relocation_support=True)
    assert evaluate(j, u, AT) == Eligibility("relocation", None)


def test_relocation_different_city_still_hidden():
    u = UserProfile(31, "BD", None, frozenset(), (("DE", "Munich"),))
    j = job(locations=[{"city": "Frankfurt am Main", "country": "DE"}], relocation_support=True)
    assert evaluate(j, u, AT) is None


# ─── Location facts (computed once per candidate) ───────────────────────


def facts(title="", location="Paris, France", description="", looks_remote=True) -> LocationFacts:
    """Facts for a job; the default location is a known one, so that the description is scanned."""
    return location_facts(title, location, description, looks_remote)


def test_facts_countries_from_location():
    assert facts(location="San Francisco, CA").countries == {"US"}
    assert facts(location="").countries == frozenset()
    assert facts(location="Remote").countries == frozenset()
    assert facts(location=None).countries == frozenset()


@pytest.mark.parametrize(
    "title, location",
    [
        ("Backend Engineer", "Worldwide"),
        ("Backend Engineer", "Remote - Anywhere"),
        ("Backend Engineer (Global)", "Remote"),
        ("Backend Engineer", "Remote, globally"),
        ("International Sales Engineer", "Remote"),
        ("Backend Engineer", "Any location"),
    ],
)
def test_facts_worldwide_words_in_title_or_location(title, location):
    assert facts(title, location).worldwide


@pytest.mark.parametrize(
    "description",
    [
        "You can work from anywhere.",
        "Live anywhere in the world.",
        "This position is remote worldwide.",
        "The role is Remote-Globally.",
        "We hire remote anywhere.",
        "It is a worldwide remote role.",
        "A globally remote team.",
        "We are a fully-distributed company.",
        "This job is location independent.",
        "Hiring regardless of your location.",
        "Hiring regardless of location.",
        "Apply from any country.",
        "Work from any location.",
        "Work in any time zone.",
        "Join from any timezone.",
    ],
)
def test_facts_worldwide_phrases_in_description(description):
    assert facts(description=description).worldwide


@pytest.mark.parametrize(
    "description",
    [
        "Our company is distributed by intention. We hire the best engineers we can find wherever they are.",
        "Work wherever you are.",
        "Work wherever you live.",
        "Wherever you're based, you are welcome.",
        "Wherever you’re based, you are welcome.",
        "Work from wherever suits you.",
        "We hire anywhere.",
        "We hire from anywhere.",
        "This is a remote role. We hire globally and work across multiple countries and time zones.",
        "We are hiring globally.",
        "We hire worldwide.",
        "We're hiring internationally for this role.",
    ],
)
def test_facts_more_worldwide_phrases(description):
    assert facts(location="Ireland", description=description).worldwide


@pytest.mark.parametrize(
    "description",
    [
        "We are a globally distributed team. This role is remote.",
        "We are a global leader in payments. This role is remote.",
        "This role is 100% remote.",
        "This role is fully remote.",
        "International customers love us; the role is remote.",
    ],
)
def test_facts_not_worldwide(description):
    assert not facts(description=description).worldwide


def test_facts_description_scope_ignored_for_onsite_jobs():
    f = facts(location="Paris, France", description="Work from anywhere. Remote within Europe.", looks_remote=False)
    assert not f.worldwide and f.regions == frozenset() and not f.utc_offset


def test_facts_mentioned_countries_and_major_cities():
    f = facts(
        location="San Francisco",
        description="We work in person in San Francisco, New York, and London.",
        looks_remote=False,
    )
    assert "US" in f.countries and f.mentioned == {"US", "GB"}
    assert facts(location="Paris, France", description="Teams in Germany.").mentioned == {"DE"}
    assert facts(location="Paris, France", description="Our office is near Reading.").mentioned == set()


def test_facts_description_not_scanned_when_location_unknown():
    f = facts(location="Remote", description="Work from anywhere. Offices in Germany.")
    assert f.mentioned == frozenset() and not f.worldwide  # unknown location is kept anyway


@pytest.mark.parametrize(
    "text, regions",
    [
        ("Remote (EMEA)", {"emea"}),
        ("Remote - Europe", {"europe"}),
        ("Remote, EU", {"eu"}),
        ("Remote EEA / Schengen", {"eea", "schengen"}),
        ("Remote - LATAM", {"latin_america"}),
        ("Remote - Latin America", {"latin_america"}),
        ("Remote - South America", {"latin_america"}),
        ("Remote - APAC", {"apac"}),
        ("Remote - Asia-Pacific", {"apac"}),
        ("Remote - Asia Pacific", {"apac"}),
        ("Remote - Asia", {"asia"}),
        ("Remote - MENA", {"middle_east"}),
        ("Remote - Middle East", {"middle_east"}),
        ("Remote - Africa", {"africa"}),
        ("Remote - ANZ", {"oceania"}),
        ("Remote - Oceania", {"oceania"}),
        ("Remote - North America", {"north_america"}),
        ("Remote - Americas", {"americas"}),
        ("Remote - US", set()),
    ],
)
def test_facts_regions_in_location(text, regions):
    assert facts(location=text).regions == regions


def test_facts_regions_in_title():
    assert facts(title="Backend Engineer (Remote, EMEA)", location="Remote").regions == {"emea"}


def test_facts_region_counts_only_in_a_remote_sentence():
    f = facts(description="Our HQ is in Europe. This role is remote across APAC.\nPerks!")
    assert f.regions == {"apac"}
    assert facts(description="We sell across Europe.\nThe job is remote.").regions == set()
    assert facts(description="- Remote\n- Europe").regions == set()  # list items split


def test_facts_utc_offset():
    assert facts(location="Remote (UTC+2)").utc_offset
    assert facts(location="Remote, GMT-5").utc_offset
    assert facts(description="Remote, overlapping UTC−3 to UTC+1 hours.").utc_offset
    assert not facts(description="Remote role. Meetings at 9am UTC+1.").utc_offset
    assert not facts(location="Remote (UTC)").utc_offset  # no offset


# ─── Per-user keep rule ─────────────────────────────────────────────────

BD_DE = UserProfile(40, "BD", None, frozenset({"BD"}), (("DE", None),))
BD_JP = UserProfile(41, "BD", None, frozenset({"BD"}), (("JP", None),))
DE_RESIDENT = UserProfile(42, "DE", None, frozenset({"DE"}), (("JP", None),))
NO_RESIDENCE = UserProfile(43, None, None, frozenset(), (("JP", None),))


@pytest.mark.parametrize(
    "location, user, kept",
    [
        ("San Francisco, CA", BD_DE, False),
        ("Remote - Germany", BD_DE, True),
        ("Remote (EMEA)", DE_RESIDENT, True),
        ("Remote (EMEA)", BD_DE, True),
        ("Remote (EMEA)", BD_JP, False),
        ("Remote (APAC)", BD_JP, True),
        ("Remote", BD_JP, True),
        ("Remote", BD_DE, True),
        ("Dhaka, Bangladesh", BD_JP, True),  # residence
        ("Remote, IN", BD_JP, False),
        ("Remote - Worldwide", BD_JP, True),
        ("Remote (UTC+2)", BD_JP, True),
        ("San Francisco, CA", NO_RESIDENCE, True),  # unknown residence: cannot exclude
    ],
)
def test_keep_remote(location, user, kept):
    assert location_keep(facts(location=location), user) is kept


def test_keep_remote_region_from_description_only_adds():
    f = facts(location="Paris, France", description="This role is fully remote across EMEA.")
    assert location_keep(f, BD_DE)
    assert not location_keep(f, BD_JP)
    # description regions never reject a job whose location is unknown
    assert location_keep(facts(location="Remote", description="Remote within Europe."), BD_JP)


def test_keep_remote_worldwide_phrase_in_description():
    f = facts(location="San Francisco, CA", description="Work from anywhere in the world.")
    assert location_keep(f, BD_JP)


def test_keep_remote_target_city_named():
    u = UserProfile(44, "BD", None, frozenset(), (("DE", "Munich"),))
    assert location_keep(facts(location="Remote: München or Zürich, Switzerland"), u)


@pytest.mark.parametrize(
    "location, user, kept",
    [
        ("London", GB_ONLY, True),
        ("Berlin, DE", US_ONLY, False),
        ("Dhaka, Bangladesh", DE_ONLY, False),  # residence does not count for onsite jobs
        ("Remote (EMEA)", BD_DE, True),  # no country named: unknown
        ("Berlin, Germany", DE_ONLY, True),
        ("San Francisco, CA; London, United Kingdom", GB_ONLY, True),  # every segment counts
        ("Kent", GB_ONLY, True),  # a small town alone is unknown
        ("Kent", US_ONLY, True),
    ],
)
def test_keep_onsite(location, user, kept):
    assert location_keep(facts(location=location, looks_remote=False), user) is kept


def test_keep_onsite_ignores_worldwide_and_regions():
    f = facts(title="Global Account Executive", location="Paris, France (EMEA)", looks_remote=False)
    assert not location_keep(f, DE_RESIDENT)


# ─── Remote "unspecified" scope with stated foreign countries (spec 6) ──


def test_unspecified_scope_with_only_foreign_locations_is_hidden():
    j = remote_job("unspecified", [], locations=[{"city": "San Francisco", "country": "US"}])
    assert remote_label(j, U, AT) is None
    assert evaluate(j, U, AT) is None


def test_unspecified_scope_with_residence_or_target_location_is_kept():
    residence = remote_job(
        "unspecified", [], locations=[{"city": None, "country": "US"}, {"city": None, "country": "BD"}]
    )
    assert remote_label(residence, U, AT) == "unspecified"
    target = remote_job("unspecified", [], locations=[{"city": "Berlin", "country": "de"}])
    assert remote_label(target, U, AT) == "unspecified"


def test_unspecified_scope_without_countries_or_residence_is_unchanged():
    assert (
        remote_label(remote_job("unspecified", [], locations=[{"city": "Somewhere", "country": None}]), U, AT)
        == "unspecified"
    )
    bare = UserProfile(45, None, None, frozenset(), (("DE", None),))
    j = remote_job("unspecified", [], locations=[{"city": "San Francisco", "country": "US"}])
    assert remote_label(j, bare, AT) == "unspecified"


def test_other_scopes_ignore_locations():
    j = remote_job("worldwide", [], locations=[{"city": "San Francisco", "country": "US"}])
    assert remote_label(j, U, AT) == "worldwide"


# ─── Description mentions (onsite and remote) ───────────────────────────

GB_ONLY_JP_RESIDENT = UserProfile(46, "BD", None, frozenset({"BD"}), (("GB", None),))
MERCOR = "We work in person five days a week in San Francisco, New York, and London."


@pytest.mark.parametrize("location", ["San Francisco", "*HQ - San Francisco, CA"])
def test_keep_onsite_when_description_names_a_target_city_country(location):
    f = facts(location=location, description=MERCOR, looks_remote=False)
    assert location_keep(f, GB_ONLY_JP_RESIDENT)
    assert not location_keep(f, BD_JP)


def test_keep_when_description_names_a_target_country():
    f = facts(location="Paris, France", description="We also hire in Germany.", looks_remote=False)
    assert location_keep(f, BD_DE)
    assert not location_keep(f, BD_JP)
    assert location_keep(facts(location="Paris, France", description="We also hire in Germany."), BD_DE)


def test_mentioned_residence_does_not_keep():
    f = facts(location="Paris, France", description="We also have a team in Bangladesh.")
    assert not location_keep(f, BD_JP)


def test_minor_city_name_in_description_does_not_count():
    f = facts(location="Paris, France", description="Our second office is in Reading.", looks_remote=False)
    assert not location_keep(f, GB_ONLY_JP_RESIDENT)


def test_keep_when_description_names_the_target_city():
    u = UserProfile(47, "BD", None, frozenset(), (("DE", "Munich"),))
    f = facts(location="Paris, France", description="Some roles sit in our München office.", looks_remote=False)
    assert location_keep(f, u)


def test_keep_elastic_style_worldwide_remote():
    f = facts(
        location="Ireland",
        description="Our company is distributed by intention. We hire the best "
        "engineers we can find wherever they are. Remote role.",
    )
    assert f.worldwide and location_keep(f, BD_DE)


# ─── Review fixes ───────────────────────────────────────────────────────


def test_dotted_capital_i_region_names_do_not_crash():
    assert facts(title="Sales Manager MİDDLE EAST", location="Remote", description="x").regions == {"middle_east"}
    f = facts(location="Paris, France", description="This role is remote across AFRİCA and ASİA.")
    assert f.regions == {"africa", "asia"}
