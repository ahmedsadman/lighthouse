"""scripts/build_cities.py on a tiny synthetic GeoNames file: no network."""

import gzip
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("build_cities", ROOT / "scripts" / "build_cities.py")
bc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bc)


def row(name, ascii_name, alternates, cc, population=20000, fcode="PPL"):
    cols = [""] * 19
    cols[0] = "1"
    cols[1], cols[2], cols[3] = name, ascii_name, ",".join(alternates)
    cols[7], cols[8], cols[14] = fcode, cc, str(population)
    return "\t".join(cols)


ROWS = [
    row(
        "München",
        "Muenchen",
        ["Munich", "Monaco di Baviera", "MUC", "Мюнхен", "munich-lower", "Mü1"],
        "DE",
        population=1_260_391,
    ),
    row("London", "London", ["Londres", "LDN", "Lon"], "GB", population=8_961_989, fcode="PPLC"),
    row("London", "London", [], "CA", population=422_324),
    row("Reading", "Reading", [], "GB", population=244_070),
    row("Vaduz", "Vaduz", [], "LI", population=5_197, fcode="PPLC"),
    row("Remote", "Remote", [], "US"),
    row("Ab", "Ab", [], "FR"),
    row("Georgia", "Georgia", ["Europe", "Worldwide"], "US"),
    row("St. Louis", "St. Louis", ["Saint-Louis"], "US"),
    row("Berlin", "Berlin", [], "DE"),
    row("North Canton", "North Canton", ["Berlin", "Nordkanton"], "US"),
]


def build_lines(tmp_path) -> list[list[str]]:
    src = tmp_path / "cities.txt"
    src.write_text("\n".join(ROWS) + "\n", encoding="utf-8")
    out = tmp_path / "cities.tsv.gz"
    bc.build(src, out)
    lines = gzip.decompress(out.read_bytes()).decode("utf-8").splitlines()
    assert lines == sorted(lines)
    return [line.split("\t") for line in lines]


def build(tmp_path) -> dict[str, str]:
    """Folded name -> countries."""
    return {cols[0]: cols[1] for cols in build_lines(tmp_path)}


def build_major(tmp_path) -> dict[str, str]:
    """Folded name -> countries where the name is a major city's (third column)."""
    rows = build_lines(tmp_path)
    assert all(len(cols) == 3 for cols in rows)
    return {cols[0]: cols[2] for cols in rows}


def test_names_and_latin_alternates(tmp_path):
    index = build(tmp_path)
    assert index["munchen"] == "DE"
    assert index["muenchen"] == "DE"
    assert index["munich"] == "DE"
    assert index["monaco di baviera"] == "DE"
    assert index["st louis"] == "US"
    assert index["saint louis"] == "US"


def test_rejected_alternates(tmp_path):
    index = build(tmp_path)
    assert "muc" not in index  # all caps
    assert "ldn" not in index  # all caps
    assert "lon" not in index  # shorter than 4
    assert "мюнхен" not in index  # not Latin
    assert "munich lower" not in index  # not capitalised
    assert "mu1" not in index  # digits


def test_ambiguous_names_list_every_country_sorted(tmp_path):
    assert build(tmp_path)["london"] == "CA,GB"


def test_alternate_names_do_not_extend_a_real_city_name(tmp_path):
    index = build(tmp_path)
    assert index["berlin"] == "DE"  # former name of North Canton, US: ignored
    assert index["nordkanton"] == "US"
    assert index["north canton"] == "US"


def test_dropped_keys(tmp_path):
    index = build(tmp_path)
    assert "remote" not in index  # deny list
    assert "ab" not in index  # too short
    assert "georgia" not in index  # country name
    assert "europe" not in index  # region word
    assert "worldwide" not in index


def test_manual_aliases(tmp_path):
    index = build(tmp_path)
    assert index["nyc"] == "US"
    assert index["bay area"] == "US"
    assert index["silicon valley"] == "US"


def test_output_is_deterministic(tmp_path):
    build(tmp_path)
    first = (tmp_path / "cities.tsv.gz").read_bytes()
    build(tmp_path)
    assert (tmp_path / "cities.tsv.gz").read_bytes() == first


def test_major_cities_marked_by_population_or_capital(tmp_path):
    major = build_major(tmp_path)
    assert major["munchen"] == "DE" and major["munich"] == "DE"  # >= 500,000, alternates too
    assert major["london"] == "GB"  # the Canadian London is not major
    assert major["londres"] == "GB"
    assert major["vaduz"] == "LI"  # national capital (PPLC)
    assert major["reading"] == ""
    assert major["berlin"] == ""
    assert major["nyc"] == "US"  # manual aliases count as major


def test_county_and_area_names_are_not_cities(tmp_path):
    assert "surrey" in bc.dropped_keys() and "kent" in bc.dropped_keys()
    assert bc.MANUAL_ALIASES["new england"] == "US"
