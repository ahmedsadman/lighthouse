from datetime import UTC, datetime

import pytest

from lighthouse.matching import geo

AT = datetime(2026, 12, 28, 9, 0, tzinfo=UTC)


def test_regions():
    assert {"eu", "europe", "eea", "schengen", "emea"} <= geo.regions_of("DE")
    assert "asia" in geo.regions_of("BD") and "apac" in geo.regions_of("BD")
    assert "emea" not in geo.regions_of("BD")


def test_gb_is_europe_not_eu():
    r = geo.regions_of("GB")
    assert {"europe", "emea"} <= r
    assert not ({"eu", "eea", "schengen"} & r)


def test_eea_and_schengen_extras():
    assert {"eea", "schengen"} <= geo.regions_of("NO")
    assert "eu" not in geo.regions_of("NO")
    assert "schengen" in geo.regions_of("CH") and "eea" not in geo.regions_of("CH")
    assert "eu" in geo.regions_of("IE") and "schengen" not in geo.regions_of("IE")


def test_mx_in_both_americas_groups():
    assert {"north_america", "latin_america", "americas"} <= geo.regions_of("MX")
    assert "north_america" in geo.regions_of("US")
    assert "middle_east" in geo.regions_of("AE") and "emea" in geo.regions_of("AE")
    assert "apac" not in geo.regions_of("AE")
    assert {"oceania", "apac"} <= geo.regions_of("AU")


def test_unknown_country_is_empty():
    assert geo.regions_of("ZZ") == frozenset()
    assert geo.regions_of("") == frozenset()
    assert geo.regions_of("de") >= {"eu"}


def test_country_names():
    names = geo.country_names("DE")
    assert "Germany" in names and "Deutschland" in names
    assert "UK" in geo.country_names("GB")
    assert "USA" in geo.country_names("US")
    assert geo.country_names("ZZ") == []


def test_find_country():
    assert geo.find_country("Deutschland") == "DE"
    assert geo.find_country("österreich") == "AT"
    assert geo.find_country("Narnia") is None


def test_utc_offset():
    assert geo.utc_offset_hours("Asia/Dhaka", AT) == 6
    assert geo.utc_offset_hours("Asia/Kolkata", AT) == 5.5
    assert geo.utc_offset_hours("Europe/Berlin", AT) == 1
    assert geo.utc_offset_hours("Not/AZone", AT) is None
    assert geo.utc_offset_hours(None, AT) is None
    assert geo.utc_offset_hours("", AT) is None


def test_egypt_middle_east_and_no_oz_alias():
    assert {"africa", "emea", "middle_east"} <= geo.regions_of("EG")
    assert "Oz" not in geo.country_names("AU")


def test_us_uk_aliases():
    assert {"US", "USA", "U.S."} <= set(geo.country_names("US"))
    assert {"UK", "U.K."} <= set(geo.country_names("GB"))


def test_countries_in():
    assert geo.countries_in("Berlin, Germany") == {"DE"}
    assert geo.countries_in("New York, US") == {"US"}
    assert geo.countries_in("talk to us") == set()
    assert geo.countries_in("London, UK or Dublin, Ireland") == {"GB", "IE"}
    assert geo.countries_in("Belfast, Northern Ireland") == {"GB"}
    assert geo.countries_in("Berlin") == set()
    assert geo.countries_in("Newark, New Jersey") == set()
    assert geo.countries_in("") == set()


def test_same_city():
    assert geo.same_city("Frankfurt", "Frankfurt am Main")
    assert geo.same_city("Den Haag", "the hague")
    assert geo.same_city("MUNCHEN", "Munich")
    assert not geo.same_city("Hamburg", "Berlin")
    assert set(geo.city_variants("Munich")) >= {"munich", "munchen", "muenchen"}


def test_location_countries_required_examples():
    lc = geo.location_countries
    assert lc("San Francisco, CA") == {"US"}
    assert lc("Cambridge, MA") == {"US"}
    assert lc("Berlin, DE") == {"DE"}
    assert lc("Toronto, ON") == {"CA"}
    assert lc("London") == {"GB"}  # only major cities count without a hint; London, Ontario is not one
    assert lc("Remote") == set()
    assert lc("Remote - Germany") == {"DE"}
    assert lc("München") == {"DE"}
    assert lc("Austin, Texas") == {"US"}
    assert lc("Sydney, NSW") == {"AU"}
    assert lc("") == set()
    assert lc(None) == set()
    assert "BD" in lc("Hybrid - Dhaka")
    assert lc("NYC") == {"US"}
    assert lc("Multiple Locations") == set()


def test_location_countries_returns_frozenset():
    assert isinstance(geo.location_countries("London"), frozenset)
    assert isinstance(geo.location_countries(None), frozenset)


def test_location_countries_country_wins():
    assert geo.location_countries("London, UK") == {"GB"}
    assert geo.location_countries("Toronto, Canada or Remote US") == {"CA", "US"}


def test_subdivision_codes_only_uppercase_after_comma():
    assert geo.location_countries("Remote, NSW") == {"AU"}
    assert geo.location_countries("Remote, nsw") == set()
    assert geo.location_countries("Remote NSW") == set()
    assert geo.location_countries("Remote (ON)") == set()
    # A code that is also an ISO country counts as both.
    assert geo.location_countries("Remote, DE") == {"US", "DE"}
    assert geo.location_countries("Remote, TX 78701") == {"US"}


def test_subdivision_full_names():
    assert "CA" in geo.location_countries("Ontario")
    assert geo.location_countries("remote - québec") == {"CA"}
    assert geo.location_countries("New South Wales") == {"AU"}
    assert geo.location_countries("Newark, New Jersey") == {"US"}
    assert geo.location_countries("Albuquerque, New Mexico") == {"US"}
    assert geo.location_countries("Perth, WA") == {"AU"}


def test_georgia_state_and_country():
    assert geo.location_countries("Atlanta, Georgia") == {"US"}
    assert geo.location_countries("Tbilisi, Georgia") == {"GE"}
    assert geo.location_countries("Georgia") == {"US", "GE"}


def test_city_ngrams_longest_first():
    assert geo.location_countries("Hybrid - New York") == {"US"}
    assert geo.location_countries("Frankfurt am Main") == {"DE"}
    assert geo.location_countries("Bay Area") == {"US"}
    assert geo.location_countries("Silicon Valley / Remote") == {"US"}


def test_deny_words_and_noise():
    for text in ("Anywhere", "Worldwide", "On-site", "Office", "Home based", "Various", "Flexible", "Distributed"):
        assert geo.location_countries(text) == set(), text


def test_subdivision_table():
    _, names, codes = geo._subdivisions()
    assert sum(1 for c in codes.values() if "US" in c) == 51  # 50 states + DC
    assert codes["NSW"] == {"AU"} and codes["ON"] == {"CA"} and codes["DC"] == {"US"}
    assert codes["NT"] == {"CA", "AU"}
    assert codes["CA"] == {"US", "CA"}  # California, and Canada's ISO code
    assert names["georgia"] == {"US", "GE"}
    assert names["quebec"] == {"CA"}


def test_country_code_after_comma_is_a_hint():
    assert geo.location_countries("Paris, FR") == {"FR"}
    assert geo.location_countries("Remote, FR") == {"FR"}
    assert geo.location_countries("Remote, IN") == {"IN", "US"}  # Indiana too
    assert geo.location_countries("Paris, fr") == geo.location_countries("Paris")  # lowercase: no hint
    assert geo.location_countries("Remote FR") == set()  # not after a comma
    assert geo.location_countries("Remote, EU") == set()  # not a country code


def test_city_data_major_column():
    assert geo._city_index()["london"] == {"GB", "CA"}
    assert geo._major_index()["london"] == {"GB"}
    assert "reading" not in geo._major_index()


def test_major_city_countries():
    text = "We work in person five days a week in San Francisco, New York, and London."
    assert geo.major_city_countries(text) == {"US", "GB"}
    assert geo.major_city_countries("Our office is in München.") == {"DE"}
    assert geo.major_city_countries("Reading, Bath and Nice are lovely.") == set()  # minor names never count
    assert geo.major_city_countries("we love london and paris") == set()  # lowercase: not a place name here
    assert geo.major_city_countries("New York") == {"US"}  # longest name, not "York"
    assert geo.major_city_countries("") == set()
    assert geo.major_city_countries(None) == set()


def test_countries_named_is_uncached_countries_in():
    text = "Join us in Berlin, Germany or anywhere in the US."
    assert geo.countries_named(text) == geo.countries_in(text) == {"DE", "US"}
    assert geo.countries_named(text, geo.fold(text)) == {"DE", "US"}
    assert not hasattr(geo.countries_named, "cache_info")


def test_fold_ascii_fast_path_matches_unicode_path():
    assert geo.fold("  Hello World ") == "hello world"
    assert geo.fold("München ZÜRICH") == "munchen zurich"


@pytest.mark.parametrize(
    "text, countries",
    [
        ("San Francisco, CA; London, United Kingdom", {"US", "GB"}),
        ("Toronto, Canada; Austin, TX", {"CA", "US"}),
        ("Remote, US/CA", {"US", "CA"}),
        ("Remote - Australia & NZ", {"AU", "NZ"}),
        ("London | Berlin", {"GB", "DE"}),
        ("Berlin or Paris, France", {"DE", "FR"}),
        ("London, UK and Remote", {"GB"}),  # a segment of workplace words only is skipped
        ("Hybrid / Berlin", {"DE"}),
        ("Berlin\nMunich", {"DE"}),
    ],
)
def test_location_segments_are_unioned(text, countries):
    assert geo.location_countries(text) == countries


@pytest.mark.parametrize("text", ["Berlin; Multiple Locations", "London or Anywhere", "Paris, France / Kent"])
def test_an_unknown_segment_makes_the_location_unknown(text):
    assert geo.location_countries(text) == set()


@pytest.mark.parametrize(
    "text, countries",
    [
        ("Bosnia and Herzegovina", {"BA"}),
        ("Sarajevo, Bosnia & Herzegovina", {"BA"}),
        ("Trinidad and Tobago", {"TT"}),
        ("Port of Spain, Trinidad & Tobago", {"TT"}),
        ("Antigua and Barbuda", {"AG"}),
        ("St. Kitts and Nevis", {"KN"}),
        ("Saint Kitts & Nevis", {"KN"}),
        ("Heard Island and McDonald Islands", {"HM"}),
        ("Trinidad and Tobago; Berlin", {"TT", "DE"}),
    ],
)
def test_country_names_with_and_are_not_split(text, countries):
    assert geo.location_countries(text) == countries


def test_contradicting_subdivision_code_is_unioned_with_the_country_name():
    assert geo.location_countries("Panama City, FL") == {"PA", "US"}
    assert geo.location_countries("Lebanon, NH") == {"LB", "US"}
    assert geo.location_countries("Berlin, Germany, DE") == {"DE"}  # consistent code: country only
    assert geo.location_countries("Austin, TX, USA") == {"US"}


def test_new_england_and_nz():
    assert geo.location_countries("Boston, MA / New England") == {"US"}
    assert geo.location_countries("NZ") == {"NZ"}
    assert geo.location_countries("Auckland, NZ") == {"NZ"}


@pytest.mark.parametrize(
    "text",
    [
        "Kent",
        "Essex",
        "Surrey",
        "Cornwall",
        "East Bay",
        "Thames Valley",
        "Scottish Highlands",
        "Baden-Württemberg",
        "Limburg",
        "Colonia, Alemania",
        "Cambridge",
        "Zurich",
    ],
)
def test_minor_city_alone_is_unknown(text):
    assert geo.location_countries(text) == set()


def test_major_or_hinted_cities_still_resolve():
    lc = geo.location_countries
    assert lc("San Francisco") == {"US"}
    assert "BD" in lc("Hybrid - Dhaka")
    assert lc("Austin, Texas") == {"US"}
    assert "GB" in lc("London")
    assert lc("München") == {"DE"}
    assert lc("Cambridge, MA") == {"US"}
    assert lc("Surrey, BC") == {"CA"}
