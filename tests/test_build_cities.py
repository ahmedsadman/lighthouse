"""scripts/build_cities.py on a tiny synthetic GeoNames file: no network."""

import gzip
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_spec = importlib.util.spec_from_file_location("build_cities", ROOT / "scripts" / "build_cities.py")
bc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bc)


def row(name, ascii_name, alternates, cc, population=20000):
    cols = [""] * 19
    cols[0] = "1"
    cols[1], cols[2], cols[3] = name, ascii_name, ",".join(alternates)
    cols[8], cols[14] = cc, str(population)
    return "\t".join(cols)


ROWS = [
    row("München", "Muenchen", ["Munich", "Monaco di Baviera", "MUC", "Мюнхен", "munich-lower", "Mü1"], "DE"),
    row("London", "London", ["Londres", "LDN", "Lon"], "GB"),
    row("London", "London", [], "CA"),
    row("Remote", "Remote", [], "US"),
    row("Ab", "Ab", [], "FR"),
    row("Georgia", "Georgia", ["Europe", "Worldwide"], "US"),
    row("St. Louis", "St. Louis", ["Saint-Louis"], "US"),
    row("Berlin", "Berlin", [], "DE"),
    row("North Canton", "North Canton", ["Berlin", "Nordkanton"], "US"),
]


def build(tmp_path) -> dict[str, str]:
    src = tmp_path / "cities.txt"
    src.write_text("\n".join(ROWS) + "\n", encoding="utf-8")
    out = tmp_path / "cities.tsv.gz"
    bc.build(src, out)
    lines = gzip.decompress(out.read_bytes()).decode("utf-8").splitlines()
    assert lines == sorted(lines)
    return dict(line.split("\t") for line in lines)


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
