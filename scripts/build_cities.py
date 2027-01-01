"""Build src/lighthouse/matching/data/cities.tsv.gz from GeoNames cities15000.

Usage:
    uv run python -I scripts/build_cities.py path/to/cities15000.txt
    uv run python -I scripts/build_cities.py --download   # fetches cities15000.zip from geonames.org

Output: one line per folded city name, `name<TAB>CC[,CC...]<TAB>MAJOR[,MAJOR...]` (countries sorted; MAJOR = the
countries where the name belongs to a major city, population >= 500,000 or a national capital, empty when none),
lines sorted, gzip mtime 0, so the same input always gives the same bytes.
City names: GeoNames (https://www.geonames.org/), CC BY 4.0.

The input is untrusted downloaded data: it is only parsed as tab-separated text, never executed.
"""

import argparse
import gzip
import io
import sys
import tempfile
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

from lighthouse.matching import geo

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "src" / "lighthouse" / "matching" / "data" / "cities.tsv.gz"
DOWNLOAD_URL = "https://download.geonames.org/export/dump/cities15000.zip"

# GeoNames "geoname" table columns (0-based).
COL_NAME, COL_ASCII, COL_ALTERNATES, COL_FEATURE, COL_COUNTRY, COL_POPULATION = 1, 2, 3, 7, 8, 14

# A major city: big enough (or a national capital) that naming it in a description means that place.
MAJOR_POPULATION = 500_000
CAPITAL_FEATURE = "PPLC"

MIN_KEY = 3
MIN_ALTERNATE = 4
# Characters allowed in an alternate name besides those below U+0250 (Latin, Latin-1, Latin Extended-A/B).
_LATIN_EXTRA = frozenset(" -'’.")

# Region words: places but not cities; the location filter handles them separately.
REGION_WORDS = frozenset(
    {
        "europe",
        "asia",
        "africa",
        "america",
        "americas",
        "north america",
        "south america",
        "latin america",
        "central america",
        "emea",
        "apac",
        "latam",
        "oceania",
        "middle east",
        "mena",
        "eea",
        "schengen",
        "anz",
        "asia pacific",
        "dach",
        "benelux",
        "nordics",
        "nordic",
        "scandinavia",
        "baltics",
        "balkans",
        "caribbean",
        "eastern europe",
        "western europe",
        "central europe",
        "southeast asia",
        "south asia",
        "east asia",
    }
)

# Words common in job locations that are also (alternate) names of some city somewhere: never a city here.
DENY = frozenset(
    {
        "remote",
        "hybrid",
        "onsite",
        "on site",
        "office",
        "home",
        "anywhere",
        "worldwide",
        "global",
        "flexible",
        "multiple",
        "various",
        "locations",
        "location",
        "distributed",
        "international",
        "nationwide",
        "headquarters",
        "field",
        "travel",
        "work",
        "usa",
        "us",
        "uk",
        "eu",
        # extensions: other location-field noise
        "virtual",
        "telecommute",
        "remote first",
        "hq",
        "campus",
        "any",
        "other",
        "none",
        "all",
        "area",
        "city",
        "metro",
        "greater",
        "region",
        "regional",
        "state",
        "county",
        "province",
        "country",
        "north",
        "south",
        "east",
        "west",
        "central",
        "downtown",
        "based",
        "flex",
        "home office",
        "work from home",
        "wfh",
        "united",
        "states",
        "kingdom",
        "national",
        "local",
        "time",
        "zone",
        "timezone",
        "from",
        "center",
        "centre",
        "hub",
        "valley",
    }
)

# Counties and areas that job locations name like cities, but where a same-named city elsewhere would decide the
# country ("Surrey" is a large city in Canada, "Kent" a town in the US): never a city here.
AREA_WORDS = frozenset(
    {
        "kent",
        "essex",
        "surrey",
        "sussex",
        "east sussex",
        "west sussex",
        "cornwall",
        "devon",
        "yorkshire",
        "lancashire",
        "hampshire",
        "berkshire",
        "middlesex",
        "hertfordshire",
        "oxfordshire",
        "cambridgeshire",
        "east bay",
        "thames valley",
        "highlands",
        "scottish highlands",
        "limburg",
    }
)

MANUAL_ALIASES = {"nyc": "US", "bay area": "US", "silicon valley": "US", "new england": "US"}


def key_of(name: str) -> str:
    """Fold like geo matching does, then collapse runs of non-word characters to one space."""
    return geo.fold_words(name)


def is_good_alternate(name: str) -> bool:
    return (
        len(name) >= MIN_ALTERNATE
        and all(ord(c) < 0x250 or c in _LATIN_EXTRA for c in name)
        and name[0].isupper()
        and not name.isupper()
        and not any(c.isdigit() for c in name)
    )


def dropped_keys() -> frozenset[str]:
    countries = {key_of(n) for code in geo.country_list() for n in geo.country_names(code["code"])}
    return frozenset(countries | REGION_WORDS | AREA_WORDS | DENY)


def is_major(cols: list[str]) -> bool:
    population = cols[COL_POPULATION].strip() if len(cols) > COL_POPULATION else ""
    return cols[COL_FEATURE].strip() == CAPITAL_FEATURE or (
        population.isdigit() and int(population) >= MAJOR_POPULATION
    )


def parse(lines) -> dict[str, tuple[set[str], set[str]]]:
    """Folded name -> (countries, countries where it is a major city's name). A key that is some city's own name
    (name or ASCII name) only lists the countries of cities with that own name: alternate names (often former
    names: "Berlin" for North Canton, Ohio; "Perth" for Perth Amboy) only count for keys no city is actually
    called."""
    drop = dropped_keys()
    primary: dict[str, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))
    alternate: dict[str, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))

    def add(target: dict[str, tuple[set[str], set[str]]], name: str, country: str, major: bool) -> None:
        key = key_of(name)
        if len(key) >= MIN_KEY and key not in drop:
            countries, majors = target[key]
            countries.add(country)
            if major:
                majors.add(country)

    for line in lines:
        cols = line.rstrip("\r\n").split("\t")
        if len(cols) <= COL_COUNTRY or not cols[COL_COUNTRY].strip():
            continue
        country = cols[COL_COUNTRY].strip().upper()
        major = is_major(cols)
        add(primary, cols[COL_NAME], country, major)
        add(primary, cols[COL_ASCII], country, major)
        for name in cols[COL_ALTERNATES].split(","):
            if is_good_alternate(name.strip()):
                add(alternate, name.strip(), country, major)
    index = {key: value for key, value in alternate.items() if key not in primary}
    index.update(primary)
    for key, country in MANUAL_ALIASES.items():
        countries, majors = index.setdefault(key, (set(), set()))
        countries.add(country)
        majors.add(country)
    return index


def write(index: dict[str, tuple[set[str], set[str]]], out: Path) -> None:
    text = "".join(
        sorted(f"{key}\t{','.join(sorted(ccs))}\t{','.join(sorted(majors))}\n" for key, (ccs, majors) in index.items())
    )
    buf = io.BytesIO()
    with gzip.GzipFile(filename="", mode="wb", fileobj=buf, compresslevel=9, mtime=0) as gz:
        gz.write(text.encode("utf-8"))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(buf.getvalue())


def build(src: Path, out: Path) -> dict[str, tuple[set[str], set[str]]]:
    with open(src, encoding="utf-8") as f:
        index = parse(f)
    write(index, out)
    return index


def download(dest_dir: Path) -> Path:
    zip_path = dest_dir / "cities15000.zip"
    with urllib.request.urlopen(DOWNLOAD_URL, timeout=120) as resp:
        zip_path.write_bytes(resp.read())
    txt_path = dest_dir / "cities15000.txt"
    with zipfile.ZipFile(zip_path) as zf:  # read the one member as data; never extract paths from the archive
        txt_path.write_bytes(zf.read("cities15000.txt"))
    return txt_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("src", nargs="?", type=Path, help="path to cities15000.txt")
    parser.add_argument("--download", action="store_true", help=f"download {DOWNLOAD_URL} first")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    if bool(args.src) == args.download:
        parser.error("give either a cities15000.txt path or --download")
    with tempfile.TemporaryDirectory() as tmp:
        src = download(Path(tmp)) if args.download else args.src
        index = build(src, args.out)
    ambiguous = sum(1 for ccs, _ in index.values() if len(ccs) > 1)
    major = sum(1 for _, majors in index.values() if majors)
    print(
        f"{len(index)} keys, {ambiguous} in more than one country, {major} major -> {args.out} "
        f"({args.out.stat().st_size} bytes)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
