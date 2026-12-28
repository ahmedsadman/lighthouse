from datetime import UTC, datetime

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
