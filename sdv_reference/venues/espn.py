"""ESPN venues: one row per ESPN venue id, with its location, ground elevation and time zone.

uv run python -m sdv_reference.venues.espn fetch   # network: refresh raw/espn_venues/
uv run python -m sdv_reference.build espn_venues    # offline: raw/espn_venues/ + curated/ -> build/espn_venues/

ESPN venue ids are one id space across ESPN's sports, so this is a single cross-league table; `leagues` lists the
leagues whose games it has hosted. LEAGUES names them, and where each one's schedule comes from; a league is added
by adding it there.

Sources, each snapshotted in raw/espn_venues/ so the build is offline:

- **Which venues, and their names and cities:** the SportsDataverse schedule releases (one parquet per season; the
  NFL and NHL ones carry no ESPN venue id, so those two come from ESPN's scoreboard), as (venue, home venue, neutral
  site, name, city, state, indoor) counts per league and season. The college football release is CFBD's, whose venue
  ids are ESPN's; it names no city, so ESPN's core venue API gives it. A game
  whose own venue is missing (common before 2015, nearly every WBB game before 2010) is at its home team's
  venue unless it is at a neutral site. Venues no schedule names with a city are looked up once in ESPN's core venue
  API.
  curated/espn_venue_extras.csv adds the stadiums of games that every schedule lists elsewhere or nowhere.
- **Where each venue is:** in order, a curated pin (curated/espn_venue_overrides.csv), the venue's Wikidata item
  (CC0) when one of its ESPN names matches the item's label or an alias within MATCH_KM of its city (NAMESAKE_KM for a
  common name), the US Census Gazetteer place (or county subdivision) for its city, and a curated place (curated/espn_venue_places.csv:
  abroad, and towns the Gazetteer doesn't name). `geo_source` says which; a Wikidata point is the building, the
  others are a city's internal point.
- **Elevation:** the USGS 3DEP Elevation Point Query Service at the point (US and territories). Abroad, where 3DEP
  returns a coarse fallback, the Terrain Tiles on AWS (SRTM and national elevation models) at a building's point, or
  the curated value at a city's.
- **Time zone:** the IANA zone at the point (timezonefinder, offline).
- **Indoors:** whether the playing surface is under a roof, fixed or retractable. ESPN's own flag misses about 60
  venues, so `roofs()` corrects it: a venue with basketball is indoors, and curated/espn_venue_roofs.csv settles the
  rest (domes and rinks ESPN has outdoors, open-air stadiums it has indoors, basketball played outside).
- **NFL stadium codes:** nflverse's `stadium_id`, from curated/espn_venue_nfl_stadiums.csv, joins the table to
  nflverse schedules and play-by-play.
"""

from __future__ import annotations

import gzip
import io
import json
import math
import os
import re
import struct
import sys
import time
import unicodedata
import zipfile
from pathlib import Path
from typing import NamedTuple

import polars as pl
import requests

from sdv_reference.leagues.mlb import read_json_gz, write_json_gz

NAME = "espn_venues"
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "raw" / NAME
OVERRIDES = ROOT / "curated" / "espn_venue_overrides.csv"
EXTRAS = ROOT / "curated" / "espn_venue_extras.csv"
PLACES = ROOT / "curated" / "espn_venue_places.csv"
ROOFS = ROOT / "curated" / "espn_venue_roofs.csv"
NFL_STADIUMS = ROOT / "curated" / "espn_venue_nfl_stadiums.csv"
UA = {
    "User-Agent": "sportsdataverse sdv-reference-data venue build (https://github.com/sportsdataverse)"
}
RELEASES = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"


class League(NamedTuple):
    """Where one league's schedule comes from."""

    path: str  # ESPN's sport and league, as "sport/league"
    first: int  # first season with a schedule
    ending_year: bool  # the season is numbered by the year it ends in
    tag: str | None = None  # schedule release; None reads ESPN's scoreboard, a month at a time (`months`)
    file: str = "{league}_schedule_{season}"
    months: tuple[int, ...] = ()  # the season's months, in order; January starts the next year


LEAGUES = {
    "mbb": League(
        "basketball/mens-college-basketball", 2002, True, "espn_mens_college_basketball_schedules"
    ),
    "wbb": League(
        "basketball/womens-college-basketball", 2002, True, "espn_womens_college_basketball_schedules"
    ),
    "nba": League("basketball/nba", 2002, True, "espn_nba_schedules"),
    "wnba": League("basketball/wnba", 2002, False, "espn_wnba_schedules"),
    "cfb": League(
        "football/college-football", 2001, False, "cfb_schedules", "cfb_schedules_{season}"
    ),
    "nfl": League("football/nfl", 2002, False, months=(8, 9, 10, 11, 12, 1, 2)),
    # September twice: a season's first games, and the end of the 2020 playoffs
    "nhl": League("hockey/nhl", 2011, True, months=(9, 10, 11, 12, 1, 2, 3, 4, 5, 6, 7, 8, 9)),
}
BASKETBALL = ["mbb", "wbb", "nba", "wnba"]
GAZETTEER = "https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/2024_Gaz_{}_national.zip"
WIKIDATA = "https://query.wikidata.org/sparql"
# every item that is (a subclass of) a sports venue, in the US, with coordinates
SPARQL = """SELECT ?item ?itemLabel ?coord ?alias WHERE {
  ?item wdt:P31/wdt:P279* wd:Q1076486 ; wdt:P17 wd:Q30 ; wdt:P625 ?coord .
  OPTIONAL { ?item skos:altLabel ?alias FILTER(LANG(?alias) = "en") }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}"""
# the same for venues abroad, asked by name: a whole country's venues are too many for one query
SPARQL_ABROAD = """SELECT ?item ?name ?coord WHERE {{
  VALUES ?name {{ {names} }}
  ?item rdfs:label|skos:altLabel ?name ; wdt:P625 ?coord ; wdt:P31/wdt:P279* wd:Q1076486 .
}}"""
WIKIDATA_BATCH = 40
TERRAIN = "https://s3.amazonaws.com/elevation-tiles-prod/skadi/{ns}/{ns}{ew}.hgt.gz"
EPQS = "https://epqs.nationalmap.gov/v1/json"
EPQS_WORKERS = 8
MATCH_KM = 40.0  # a Wikidata venue this far from its ESPN city is a namesake, not the same building
NAMESAKE_KM = 15.0  # the same for a common name ESPN tells apart by its place: "Alumni Field (Westfield, MA)"
SCHEDULE_COLS: dict[str, pl.DataType] = {
    "venue_id": pl.Utf8,
    "home_venue_id": pl.Utf8,
    "away_venue_id": pl.Utf8,
    "neutral_site": pl.Boolean,
    "venue_full_name": pl.Utf8,
    "venue_address_city": pl.Utf8,
    "venue_address_state": pl.Utf8,
    "venue_indoor": pl.Boolean,
}
ELEV_M = (
    -30.0,
    3000.0,
)  # venues run from New Orleans (~-2 m) to Mexico City (~2,240 m)
US = set(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
    "PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
THREEDEP = ("US", "PR", "VI", "GU")  # where the USGS elevation service has 3DEP data
TERRITORY = {
    "PR": "PR",
    "Puerto Rico": "PR",
    "VI": "VI",
    "Virgin Islands": "VI",
    "GU": "GU",
}

SCHEMA: dict[str, pl.DataType] = {
    "venue_id": pl.Utf8,
    "venue_name": pl.Utf8,
    "city": pl.Utf8,
    "state": pl.Utf8,
    "country": pl.Utf8,
    "latitude": pl.Float64,
    "longitude": pl.Float64,
    "geo_source": pl.Utf8,
    "wikidata_id": pl.Utf8,
    "elevation_m": pl.Float64,
    "elev_source": pl.Utf8,
    "tz": pl.Utf8,
    "indoor": pl.Boolean,
    "leagues": pl.Utf8,
    "first_season": pl.Int32,
    "last_season": pl.Int32,
    "n_games": pl.Int32,
    "n_neutral_games": pl.Int32,
    "notes": pl.Utf8,
    "nfl_stadium_id": pl.Utf8,
}
GEO_SOURCES = {
    "curated_venue",
    "wikidata",
    "census_place",
    "census_cousub",
    "curated_place",
}


# ---------------------------------------------------------------- names
def norm_place(s: str | None) -> str | None:
    """A city name folded for matching: ASCII, lower case, St./Ft./Mt. spelled out, punctuation dropped."""
    if s is None:
        return None
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace("-", " ").replace("/", " ").replace("'", "").replace(",", " ")
    s = re.sub(r"\bste\.?(?=\s)", "sainte", s)
    s = re.sub(r"\bst\.?(?=\s)", "saint", s)
    s = re.sub(r"\bft\.?(?=\s)", "fort", s)
    s = re.sub(r"\bmt\.?(?=\s)", "mount", s)
    return re.sub(r"\s+", " ", s.replace(".", " ")).strip()


def norm_venue(s: str | None) -> str | None:
    """A venue name folded for matching: ASCII, lower case, '&' as 'and', punctuation, a leading 'the' and the place
    ESPN adds to a common name ("Memorial Stadium (Norman, OK)") dropped."""
    if s is None:
        return None
    s = re.sub(r"[\u2010-\u2015]", "-", re.sub(r"\s*\([^)]*\)\s*$", "", s) or s)
    s = (
        unicodedata.normalize("NFKD", s)
        .encode("ascii", "ignore")
        .decode()
        .lower()
        .replace("&", " and ")
    )
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"^the ", "", s)


_GAZ_SUFFIX = re.compile(
    r"\s+(city and borough|consolidated government \(balance\)|metropolitan government \(balance\)|"
    r"metro government \(balance\)|unified government \(balance\)|unified government|urban county|"
    r"city \(balance\)|\(balance\)|municipality|zona urbana|comunidad|city|town|township|village|"
    r"borough|cdp|plantation|charter township|gore|grant|location|purchase|unorganized territory|"
    r"ccd|ut|city of|county)$",
    re.IGNORECASE,
)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 6371.0 * math.asin(math.sqrt(a))


def country_of(state: str | None) -> str | None:
    """ISO country for an ESPN state value that is a US state or territory; None for anything else."""
    if state in US:
        return "US"
    return TERRITORY.get(state)


# ---------------------------------------------------------------- fetch (network)
def _place(address: dict | None) -> tuple[str | None, str | None]:
    """(city, state) of an ESPN address; abroad, where ESPN gives no state, the country stands in for it."""
    a = address or {}
    country = a.get("country")
    return a.get("city") or None, a.get("state") or (country if country != "USA" else None) or None


def _scoreboard_games(league: str, season: int) -> pl.DataFrame:
    """One season's games from ESPN's scoreboard, with the schedule releases' column names."""
    from sdv_reference.espn import get_json

    lg = LEAGUES[league]
    start = season - lg.ending_year
    rows: dict[str, dict] = {}
    for i, m in enumerate(lg.months):
        year = start + (1 in lg.months[: i + 1])
        js = get_json(
            f"https://site.web.api.espn.com/apis/site/v2/sports/{lg.path}/scoreboard?dates={year}{m:02d}&limit=1000",
            pause=0.5,
        )
        for ev in js.get("events", []):
            if ev["season"]["year"] != season:
                continue
            comp = ev["competitions"][0]
            v = comp.get("venue") or {}
            city, state = _place(v.get("address"))
            sides = {
                c["homeAway"]: ((c.get("team") or {}).get("venue") or {}).get("id")
                for c in comp["competitors"]
            }
            rows[ev["id"]] = {
                "venue_id": v.get("id"),
                "home_venue_id": sides.get("home"),
                "away_venue_id": sides.get("away"),
                "neutral_site": comp.get("neutralSite"),
                "venue_full_name": v.get("fullName"),
                "venue_address_city": city,
                "venue_address_state": state,
                "venue_indoor": v.get("indoor"),
            }
    return pl.DataFrame(list(rows.values()), schema=SCHEDULE_COLS)


def _schedule_rows(league: str, season: int, session: requests.Session) -> dict | None:
    """One season's schedule as {"games": [[venue_id, home_venue_id, neutral_site, name, city, state, indoor,
    games], ...], "team_venues": [every home and away team's venue id]}, or None when the release has no such
    season. home_venue_id is kept only where the game's own venue_id is missing (it then locates the game)."""
    lg, cols = LEAGUES[league], SCHEDULE_COLS
    if lg.tag is None:
        d = _scoreboard_games(league, season)
        if d.is_empty():
            return None
    else:
        file = lg.file.format(league=league, season=season)
        r = session.get(f"{RELEASES}/{lg.tag}/{file}.parquet", timeout=120)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        d = pl.read_parquet(io.BytesIO(r.content))
        if "venue_full_name" not in d.columns and "venue" in d.columns:
            d = d.rename({"venue": "venue_full_name"})
    d = d.select(
        [
            (pl.col(c) if c in d.columns else pl.lit(None)).cast(t).alias(c)
            for c, t in cols.items()
        ]
    ).with_columns(
        pl.col("venue_id", "home_venue_id", "away_venue_id").str.replace(r"\.0$", "")
    )
    teams = sorted(
        set(d["home_venue_id"].drop_nulls()) | set(d["away_venue_id"].drop_nulls())
    )
    keys = [c for c in cols if c != "away_venue_id"]
    agg = (
        d.with_columns(
            pl.when(pl.col("venue_id").is_null())
            .then(pl.col("home_venue_id"))
            .alias("home_venue_id")
        )
        .group_by(keys)
        .agg(pl.len().alias("games"))
        .sort(keys, nulls_last=True)
    )
    return {"games": [list(r) for r in agg.iter_rows()], "team_venues": teams}


def _fetch_schedules(out: dict) -> None:
    from sdv_reference.refresh import current_season, seasons_to_fetch

    s = requests.Session()
    for league, lg in LEAGUES.items():
        have = out.setdefault(league, {})
        last = current_season(lg.ending_year)
        for y in seasons_to_fetch(range(lg.first, last + 1), map(int, have)):
            rows = _schedule_rows(league, y, s)
            if rows is None:
                continue
            have[str(y)] = rows
            print(
                f"{league} {y}: {sum(r[-1] for r in rows['games'])} games", flush=True
            )


def _fetch_core(sched: dict, core: dict) -> None:
    """ESPN's core venue record for every venue id that no schedule gives a name, city and state: a team's home seen
    only as an id, college football's venues (no city in their schedule release) and NBA games abroad (no country)."""
    from sdv_reference.espn import get_json

    named = {
        r[0]
        for lg in sched.values()
        for ss in lg.values()
        for r in ss["games"]
        if r[0] and r[3] and r[4] and r[5]
    }
    ids: dict[str, str] = {}
    for league, seasons in sched.items():
        for ss in seasons.values():
            for vid in [v for r in ss["games"] for v in r[:2]] + ss["team_venues"]:
                if vid and vid not in named and vid not in core:
                    ids.setdefault(vid, league)
    for vid, league in sorted(ids.items()):
        try:
            js = get_json(
                f"https://sports.core.api.espn.com/v2/sports/{LEAGUES[league].path.replace('/', '/leagues/')}/venues/{vid}",
                pause=0.5,
            )
        except requests.HTTPError as e:
            if e.response is None or e.response.status_code != 404:
                raise  # a transient failure must not be cached as a venue with no name or city
            js = {}  # ESPN has no record for this id
        city, state = _place(js.get("address"))
        core[vid] = {
            "name": js.get("fullName"),
            "city": city,
            "state": state,
            "indoor": js.get("indoor"),
        }
    print(f"espn core venues: {len(ids)} looked up", flush=True)


def _gazetteer(kind: str) -> list[dict]:
    """The 2024 Census Gazetteer `kind` file ('place' or 'cousubs') as rows."""
    r = requests.get(GAZETTEER.format(kind), headers=UA, timeout=300)
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        text = z.read(z.namelist()[0]).decode("utf-8", errors="replace")
    lines = text.splitlines()
    head = [h.strip() for h in lines[0].split("\t")]
    return [
        dict(zip(head, (v.strip() for v in ln.split("\t"))))
        for ln in lines[1:]
        if ln.strip()
    ]


def _fetch_census(cities: set[tuple[str, str]]) -> dict:
    """For each (city, state) to place: the best Gazetteer place, else county subdivision, as
    {"city|state": [name, lat, lon, kind]}. Best = exact name over an alias (the first part of a hyphenated
    name), then active over inactive, then the larger land area."""
    want: dict[tuple, list[str]] = {}  # spellings that fold together ("FAIRFAX", "Fairfax") share one key
    for c, s in cities:
        want.setdefault((norm_place(c), STATE_ALIAS.get(s, s)), []).append(f"{c}|{s}")
    out: dict[str, list] = {}
    for kind, label in (("place", "census_place"), ("cousubs", "census_cousub")):
        best: dict[str, tuple] = {}
        for r in _gazetteer(kind):
            full = r["NAME"]
            base = _GAZ_SUFFIX.sub("", full)
            keys = {norm_place(base): 0, norm_place(full): 0}
            b = norm_place(base)
            if b.startswith("urban "):
                keys[b[6:]] = 0
            if b.endswith(" city"):
                keys[b[:-5]] = 0
            if re.search(r"[-/]", base):
                keys.setdefault(norm_place(re.split(r"[-/]", base)[0]), 1)
            rank = (0 if r.get("FUNCSTAT") == "A" else 1, -float(r["ALAND"]))
            for k, alias in keys.items():
                for tag in want.get((k, r["USPS"]), []):
                    if tag in out:
                        continue
                    cand = (
                        (alias, *rank),
                        [full, float(r["INTPTLAT"]), float(r["INTPTLONG"]), label],
                    )
                    if tag not in best or cand[0] < best[tag][0]:
                        best[tag] = cand
        out.update({t: v[1] for t, v in best.items()})
    print(f"census: {len(out)} of {sum(map(len, want.values()))} cities placed", flush=True)
    return out


def _sparql(query: str) -> list[dict]:
    """The query's result rows. The query service sometimes cuts a long response off mid-stream (an unparseable
    body), so it is asked up to three times."""
    for attempt in range(3):
        r = requests.post(
            WIKIDATA,
            data={"query": query, "format": "json"},
            headers={**UA, "Accept": "application/sparql-results+json"},
            timeout=600,
        )
        r.raise_for_status()
        try:
            return json.loads(r.text, strict=False)["results"]["bindings"]
        except (ValueError, KeyError):
            if attempt == 2:
                raise
            time.sleep(30)
    raise AssertionError("unreachable")


def _wkt_point(wkt: str) -> tuple[float, float] | None:
    """(lat, lon) of a WKT "Point(lon lat)"; None for a point off Earth or an unknown value."""
    m = re.match(r"Point\(([-\d.eE]+) ([-\d.eE]+)\)", wkt)
    return (round(float(m[2]), 5), round(float(m[1]), 5)) if m else None


def _fetch_wikidata() -> list[list]:
    """[qid, label, [aliases], lat, lon] for every US sports venue on Wikidata with coordinates."""
    items: dict[str, list] = {}
    for b in _sparql(SPARQL):
        qid = b["item"]["value"].rsplit("/", 1)[-1]
        pt = _wkt_point(b["coord"]["value"])
        if not pt:
            continue
        it = items.setdefault(qid, [qid, b["itemLabel"]["value"], [], *pt])
        if "alias" in b and b["alias"]["value"] not in it[2]:
            it[2].append(b["alias"]["value"])
    print(f"wikidata: {len(items)} US sports venues", flush=True)
    return sorted(
        ([q, lbl, sorted(al), la, lo] for q, lbl, al, la, lo in items.values()),
        key=lambda x: x[0],
    )


def _fetch_wikidata_abroad(names: set[str], cache: dict) -> None:
    """Add to `cache` {venue name: [[qid, lat, lon], ...]} for every name not in it; [] when Wikidata has no sports
    venue under that exact English name."""
    todo = sorted(n for n in names if n not in cache)
    for i in range(0, len(todo), WIKIDATA_BATCH):
        batch = todo[i : i + WIKIDATA_BATCH]
        quoted = " ".join(f"{json.dumps(n, ensure_ascii=False)}@{lang}" for n in batch for lang in ("en", "mul"))
        hits: dict[str, set] = {n: set() for n in batch}
        for b in _sparql(SPARQL_ABROAD.format(names=quoted)):
            pt = _wkt_point(b["coord"]["value"])
            if pt:
                hits[b["name"]["value"]].add((b["item"]["value"].rsplit("/", 1)[-1], *pt))
        cache.update({n: [list(h) for h in sorted(v)] for n, v in hits.items()})
    print(f"wikidata: {sum(bool(cache[n]) for n in todo)} of {len(todo)} new venue names abroad found", flush=True)


_EPQS_FAILED = object()


def _epqs_one(lat: float, lon: float) -> float | None | object:
    """Ground elevation (m) at one point; None where 3DEP has no data (it answers -1000000); _EPQS_FAILED when the
    service keeps timing out (the point is left uncached, so the next fetch asks again)."""
    for attempt in range(5):
        try:
            r = requests.get(
                EPQS, params={"x": lon, "y": lat, "units": "Meters", "wkid": 4326}, headers=UA, timeout=90
            )
            r.raise_for_status()
            v = float(r.json()["value"])
            return None if v < -1000 else round(v, 1)
        except (requests.RequestException, ValueError, KeyError):
            time.sleep(2**attempt)
    return _EPQS_FAILED


def _fetch_epqs(points: list[tuple[float, float]], cache: dict) -> None:
    """EPQS for every point not in `cache`, EPQS_WORKERS at a time (one point takes seconds to answer)."""
    from concurrent.futures import ThreadPoolExecutor

    todo = [p for p in points if _key(*p) not in cache]
    failed = 0
    with ThreadPoolExecutor(EPQS_WORKERS) as pool:
        for i, ((lat, lon), v) in enumerate(zip(todo, pool.map(lambda p: _epqs_one(*p), todo))):
            if v is _EPQS_FAILED:
                failed += 1
                continue
            cache[_key(lat, lon)] = v
            if i % 100 == 99:
                write_json_gz(RAW / "epqs.json.gz", cache)
                print(f"epqs: {i + 1} of {len(todo)}", flush=True)
    print(f"epqs: {len(todo) - failed} new points, {failed} failed (re-run fetch to retry)", flush=True)


def _terrain_m(tile: bytes, lat: float, lon: float) -> float | None:
    """Ground elevation (m) at a point of a 1-degree SRTM tile. Abroad the tiles hold surface heights, so the roof of
    the arena itself is in them: the 20th percentile of the 300 m around the point is the ground beside it."""
    n = math.isqrt(len(tile) // 2)
    row, col = round((math.floor(lat) + 1 - lat) * (n - 1)), round((lon - math.floor(lon)) * (n - 1))
    reach = max(1, round(150 / (111_320 / (n - 1))))
    cells = []
    for r in range(max(0, row - reach), min(n, row + reach + 1)):
        a = 2 * (r * n + max(0, col - reach))
        b = 2 * (r * n + min(n - 1, col + reach) + 1)
        cells += struct.unpack(f">{(b - a) // 2}h", tile[a:b])
    cells = sorted(c for c in cells if c > -1000)
    return float(cells[len(cells) // 5]) if cells else None


def _fetch_terrain(points: list[tuple[float, float]], cache: dict) -> None:
    """Terrain Tiles elevation for every point not in `cache`."""
    todo = [p for p in points if _key(*p) not in cache]
    tiles: dict[tuple[int, int], list[tuple[float, float]]] = {}
    for lat, lon in todo:
        tiles.setdefault((math.floor(lat), math.floor(lon)), []).append((lat, lon))
    for (la, lo), pts in sorted(tiles.items()):
        ns, ew = f"{'N' if la >= 0 else 'S'}{abs(la):02d}", f"{'E' if lo >= 0 else 'W'}{abs(lo):03d}"
        r = requests.get(TERRAIN.format(ns=ns, ew=ew), headers=UA, timeout=300)
        r.raise_for_status()
        tile = gzip.decompress(r.content)
        for p in pts:
            cache[_key(*p)] = _terrain_m(tile, *p)
    print(f"terrain tiles: {len(todo)} new points", flush=True)


def fetch() -> None:
    """Refresh raw/espn_venues/: schedules (refresh window), core lookups, Census places, Wikidata, then EPQS for
    every US point the build would use and the Terrain Tiles for those abroad."""
    p = RAW / "schedule_venues.json.gz"
    sched = read_json_gz(p) if p.exists() else {}
    _fetch_schedules(sched)
    write_json_gz(p, sched)
    p = RAW / "espn_core_venues.json.gz"
    core = read_json_gz(p) if p.exists() else {}
    try:
        _fetch_core(sched, core)
    finally:  # keep the lookups that succeeded; a failed id is never added, so the next fetch retries it
        write_json_gz(p, core)
    base = venue_base(sched, core)
    cities = {
        (c, s) for c, s in base.select("city", "state").unique().iter_rows() if c and s
    }
    # Census and Wikidata change slowly: look up only cities not tried before (an unmatched city is kept as null),
    # and re-query Wikidata only when its snapshot is missing or SDV_REF_VENUES_WIKIDATA=1
    p = RAW / "census_places.json.gz"
    census = read_json_gz(p) if p.exists() else {}
    new = {(c, s) for c, s in cities if f"{c}|{s}" not in census}
    if new:
        found = _fetch_census(new)
        census.update({f"{c}|{s}": found.get(f"{c}|{s}") for c, s in new})
        write_json_gz(p, census)
    p = RAW / "wikidata_venues.json.gz"
    if not p.exists() or os.environ.get("SDV_REF_VENUES_WIKIDATA") == "1":
        write_json_gz(p, _fetch_wikidata())
    p = RAW / "wikidata_abroad.json.gz"
    names = read_json_gz(p) if p.exists() else {}
    abroad = base.filter(pl.col("city").is_not_null() & ~pl.col("state").is_in(sorted(US)).fill_null(False))
    _fetch_wikidata_abroad(set(abroad["names"].explode(empty_as_null=False).drop_nulls()), names)
    write_json_gz(p, names)
    todo = locate(base).filter(
        pl.col("latitude").is_not_null() & pl.col("elevation_m").is_null()
    )
    for file, wanted, get in (
        ("epqs", pl.col("country").is_in(THREEDEP), _fetch_epqs),
        ("terrain", ~pl.col("country").is_in(THREEDEP), _fetch_terrain),
    ):
        p = RAW / f"{file}.json.gz"
        cache = read_json_gz(p) if p.exists() else {}
        get(sorted(set(todo.filter(wanted).select("latitude", "longitude").iter_rows())), cache)
        write_json_gz(p, cache)


# ---------------------------------------------------------------- build (offline)
STATE_ALIAS = {"Puerto Rico": "PR"}


def _key(lat: float, lon: float) -> str:
    return f"{lat:.4f},{lon:.4f}"


def roofs(base: pl.DataFrame, curated: dict[str, bool]) -> pl.DataFrame:
    """`base` with `indoor` corrected: the curated answer, else indoors when a basketball league used the venue, else
    ESPN's flag. ESPN has dozens of basketball arenas outdoors, the Palace of Auburn Hills and Oracle Arena among them.
    Hockey gives no such rule: the NHL also plays in open-air stadiums."""
    basketball = pl.col("leagues").str.split(",").list.set_intersection(BASKETBALL).list.len() > 0
    return base.with_columns(
        pl.coalesce(
            pl.col("venue_id").replace_strict(curated, default=None, return_dtype=pl.Boolean),
            pl.when(basketball).then(pl.lit(True)),
            pl.col("indoor"),
        ).alias("indoor")
    )


def curated_roofs() -> dict[str, bool]:
    """venue_id -> indoor, from curated/espn_venue_roofs.csv."""
    df = pl.read_csv(ROOFS, schema={"venue_id": pl.Utf8, "indoor": pl.Boolean, "note": pl.Utf8})
    return dict(df.select("venue_id", "indoor").rows())


def nfl_stadiums() -> dict[str, str]:
    """venue_id -> nflverse's `stadium_id`, from curated/espn_venue_nfl_stadiums.csv."""
    df = pl.read_csv(NFL_STADIUMS, infer_schema_length=0)
    return dict(df.select("venue_id", "nfl_stadium_id").rows())


def extras() -> pl.DataFrame:
    """Venues ESPN has an id for and a covered league played at, though every schedule lists the game elsewhere or
    nowhere, from curated/espn_venue_extras.csv. The name, city, state and roof are ESPN's."""
    text = ("venue_id", "league", "name", "city", "state", "note")
    return pl.read_csv(
        EXTRAS,
        schema_overrides={
            **dict.fromkeys(text, pl.Utf8),
            "first_season": pl.Int32,
            "last_season": pl.Int32,
            "indoor": pl.Boolean,
        },
    )


def venue_base(sched: dict, core: dict) -> pl.DataFrame:
    """One row per venue id: names seen (newest first), modal city and state, ESPN's newest indoor flag, leagues, seasons
    and games hosted. A game with no venue of its own is at its home team's venue unless it is neutral.
    curated/espn_venue_extras.csv adds venues that hosted a game but that no schedule names, with no games counted."""
    rows = [
        dict(
            league=x["league"],
            season=season,
            venue_id=x["venue_id"],
            games=0,
            neutral=0,
            own=True,
            name=x["name"],
            city=x["city"],
            state=x["state"],
            indoor=x["indoor"],
        )
        for x in extras().iter_rows(named=True)
        for season in (x["first_season"], x["last_season"])
    ]
    for league, seasons in sched.items():
        for season, ss in seasons.items():
            for vid, home, neutral, name, city, state, indoor, games in ss["games"]:
                site = vid or (home if not neutral else None)
                if site:
                    rows.append(
                        dict(
                            league=league,
                            season=int(season),
                            venue_id=site,
                            games=games,
                            neutral=games if neutral else 0,
                            own=vid is not None,
                            name=name,
                            city=city,
                            state=state,
                            indoor=indoor,
                        )
                    )
            # every team's home venue, even one no game in the schedule is placed at
            for team_vid in ss["team_venues"]:
                rows.append(
                    dict(
                        league=league,
                        season=int(season),
                        venue_id=team_vid,
                        games=0,
                        neutral=0,
                        own=False,
                        name=None,
                        city=None,
                        state=None,
                        indoor=None,
                    )
                )
    d = pl.DataFrame(
        rows,
        schema={
            "league": pl.Utf8,
            "season": pl.Int32,
            "venue_id": pl.Utf8,
            "games": pl.Int32,
            "neutral": pl.Int32,
            "own": pl.Boolean,
            "name": pl.Utf8,
            "city": pl.Utf8,
            "state": pl.Utf8,
            "indoor": pl.Boolean,
        },
    )
    named = d.filter(pl.col("own") & pl.col("name").is_not_null())
    names = named.group_by("venue_id").agg(
        pl.col("name")
        .sort_by("season", descending=True)
        .unique(maintain_order=True)
        .alias("names"),
        pl.col("indoor").sort_by("season", descending=True).drop_nulls().first(),
    )
    cs = (
        named.filter(pl.col("city").is_not_null())
        .group_by("venue_id", "city", "state")
        .agg(pl.col("games").sum())
        .sort(["venue_id", "games", "city"], descending=[False, True, False])
        .unique("venue_id", keep="first", maintain_order=True)
        .drop("games")
    )
    base = (
        d.group_by("venue_id")
        .agg(
            pl.col("league").unique().sort().str.join(",").alias("leagues"),
            pl.col("season").min().alias("first_season"),
            pl.col("season").max().alias("last_season"),
            pl.col("games").sum().alias("n_games"),
            pl.col("neutral").sum().alias("n_neutral_games"),
        )
        .join(names, on="venue_id", how="left")
        .join(cs, on="venue_id", how="left")
    )
    cored = pl.DataFrame(
        [
            {
                "venue_id": k,
                "c_name": v["name"],
                "c_city": v["city"],
                "c_state": v["state"],
                "c_indoor": v["indoor"],
            }
            for k, v in core.items()
        ],
        schema={
            "venue_id": pl.Utf8,
            "c_name": pl.Utf8,
            "c_city": pl.Utf8,
            "c_state": pl.Utf8,
            "c_indoor": pl.Boolean,
        },
    )
    base = (
        base.join(cored, on="venue_id", how="left")
        .with_columns(
            pl.coalesce(
                pl.col("names"), pl.concat_list(pl.col("c_name")).list.drop_nulls()
            ).alias("names"),
            pl.coalesce("city", "c_city").alias("city"),
            pl.coalesce("state", "c_state").alias("state"),
            pl.coalesce("indoor", "c_indoor").alias("indoor"),
        )
        .drop("c_name", "c_city", "c_state", "c_indoor")
        # ESPN's template text: a site nobody filled in, not a venue
        .filter((pl.col("names").list.first() != "STADIUM_NAME").fill_null(True))
    )
    ov = pl.read_csv(OVERRIDES, infer_schema_length=0)
    fixes = {c: {r["venue_id"]: r[c] for r in ov.iter_rows(named=True) if r[c]} for c in ("city", "state")}
    return base.with_columns(
        pl.col("venue_id").replace_strict(fix, default=pl.col(c), return_dtype=pl.Utf8).alias(c)
        for c, fix in fixes.items()
    ).sort("venue_id")


def wikidata_by_name() -> dict[str, list[tuple[str, float, float]]]:
    """Folded venue name -> the Wikidata items with that label or alias, as (item, latitude, longitude)."""
    p = RAW / "wikidata_abroad.json.gz"
    abroad = read_json_gz(p) if p.exists() else {}
    by_name: dict[str, list[tuple[str, float, float]]] = {}
    for qid, label, aliases, lat, lon in read_json_gz(RAW / "wikidata_venues.json.gz"):
        for n in {norm_venue(label), *(norm_venue(a) for a in aliases)}:
            if n:
                by_name.setdefault(n, []).append((qid, lat, lon))
    for name, found in abroad.items():
        by_name.setdefault(norm_venue(name), []).extend(tuple(h) for h in found)
    return by_name


def wikidata_hits(names: list[str] | None, lat: float, lon: float, by_name: dict) -> dict[str, tuple[float, float]]:
    """The Wikidata items a venue's names match near its city: item -> (latitude, longitude). More than one is usually
    an arena and the one it replaced, which only curated/espn_venue_overrides.csv can tell apart."""
    return {
        q: (la, lo)
        for n in (names or [])
        for q, la, lo in by_name.get(norm_venue(n), [])
        if haversine_km(lat, lon, la, lo) <= (NAMESAKE_KM if n.endswith(")") else MATCH_KM)
    }


def locate(base: pl.DataFrame) -> pl.DataFrame:
    """`base` with latitude, longitude, geo_source, wikidata_id, country and (curated only) elevation_m."""
    census = read_json_gz(RAW / "census_places.json.gz")
    by_name = wikidata_by_name()
    places = {
        (r["city"], r["state"]): r
        for r in pl.read_csv(PLACES, infer_schema_length=0).iter_rows(named=True)
    }
    ov = {
        r["venue_id"]: r
        for r in pl.read_csv(OVERRIDES, infer_schema_length=0).iter_rows(named=True)
    }
    out = []
    for r in base.iter_rows(named=True):
        city, state = r["city"], r["state"]
        rec = dict(
            r,
            latitude=None,
            longitude=None,
            geo_source=None,
            wikidata_id=None,
            country=country_of(state),
            elevation_m=None,
            notes=None,
        )
        city_pt = None
        if (city, state) in places:
            p = places[(city, state)]
            city_pt = (float(p["latitude"]), float(p["longitude"]), "curated_place")
            rec.update(
                country=p["country"],
                notes=p["note"],
                elevation_m=float(p["elevation_m"]) if p["elevation_m"] else None,
            )
        elif census.get(f"{city}|{state}"):
            _, lat, lon, kind = census[f"{city}|{state}"]
            city_pt = (lat, lon, kind)
        if city_pt:
            rec.update(
                latitude=round(city_pt[0], 5),
                longitude=round(city_pt[1], 5),
                geo_source=city_pt[2],
            )
            hits = wikidata_hits(r["names"], city_pt[0], city_pt[1], by_name)
            if hits:
                qid = min(
                    hits, key=lambda q: haversine_km(city_pt[0], city_pt[1], *hits[q])
                )
                rec.update(
                    latitude=hits[qid][0],
                    longitude=hits[qid][1],
                    geo_source="wikidata",
                    wikidata_id=qid,
                )
                rec["elevation_m"] = None  # the building's own point, not the curated city value
        if r["venue_id"] in ov and ov[r["venue_id"]]["latitude"]:
            o = ov[r["venue_id"]]
            rec.update(
                latitude=float(o["latitude"]),
                longitude=float(o["longitude"]),
                geo_source="curated_venue",
                wikidata_id=None,
                country=o["country"] or rec["country"],
                notes=o["note"],
                elevation_m=float(o["elevation_m"]) if o["elevation_m"] else None,
            )
        out.append(rec)
    return pl.DataFrame(out, infer_schema_length=None)


def build() -> pl.DataFrame:
    """espn_venues, offline from raw/espn_venues/ and curated/."""
    from timezonefinder import TimezoneFinder

    base = venue_base(
        read_json_gz(RAW / "schedule_venues.json.gz"),
        read_json_gz(RAW / "espn_core_venues.json.gz"),
    )
    df = locate(roofs(base, curated_roofs()))
    epqs = read_json_gz(RAW / "epqs.json.gz")
    p = RAW / "terrain.json.gz"
    terrain = read_json_gz(p) if p.exists() else {}
    tf = TimezoneFinder()
    elev, src, tz = [], [], []
    for lat, lon, e, country in df.select("latitude", "longitude", "elevation_m", "country").iter_rows():
        if lat is None:
            elev.append(None), src.append(None), tz.append(None)
            continue
        tz.append(tf.timezone_at(lat=lat, lng=lon))
        if e is not None:
            elev.append(e), src.append("curated")
        else:
            service, cache = ("usgs_epqs", epqs) if country in THREEDEP else ("terrain_tiles", terrain)
            v = cache.get(_key(lat, lon))
            elev.append(v), src.append(service if v is not None else None)
    df = df.with_columns(
        pl.Series("elevation_m", elev, pl.Float64),
        pl.Series("elev_source", src, pl.Utf8),
        pl.Series("tz", tz, pl.Utf8),
        pl.col("names").list.first().alias("venue_name"),
        pl.col("venue_id")
        .replace_strict(nfl_stadiums(), default=None, return_dtype=pl.Utf8)
        .alias("nfl_stadium_id"),
    )
    return df.select([pl.col(c).cast(t) for c, t in SCHEMA.items()]).sort("venue_id")


def validate(df: pl.DataFrame) -> list[str]:
    """Problems with the table; an empty list means it meets the contract."""
    if dict(df.schema) != SCHEMA:
        return [f"schema {dict(df.schema)} != {SCHEMA}"]
    problems = []
    if df["venue_id"].is_duplicated().any():
        problems.append("duplicate venue_id")
    hosted = df.filter(pl.col("n_games") > 0)
    for c in ("latitude", "elevation_m", "tz", "country"):
        bad = hosted.filter(pl.col(c).is_null())
        if bad.height:
            problems.append(
                f"{c}: {bad.height} venues with games have none, e.g. "
                f"{bad.select('venue_id', 'venue_name', 'city', 'state').head(8).rows()}"
            )
    if not set(df["geo_source"].drop_nulls()) <= GEO_SOURCES:
        problems.append(
            f"unknown geo_source {set(df['geo_source'].drop_nulls()) - GEO_SOURCES}"
        )
    lo, hi = ELEV_M
    bad = df.filter(~pl.col("elevation_m").is_between(lo, hi))
    if bad.height:
        problems.append(
            f"elevation_m outside {lo}-{hi}: {bad.select('venue_id', 'venue_name', 'elevation_m').rows()}"
        )
    return problems


def write(out_dir: Path) -> list[Path]:
    """Build, validate and write build/espn_venues/espn_venues.{parquet,csv}."""
    df = build()
    problems = validate(df)
    if problems:
        raise ValueError(f"{NAME} fails the contract:\n  " + "\n  ".join(problems))
    out_dir.mkdir(parents=True, exist_ok=True)
    files = [out_dir / f"{NAME}.parquet", out_dir / f"{NAME}.csv"]
    df.write_parquet(files[0])
    df.write_csv(files[1])
    src = dict(df.group_by("geo_source").len().rows())
    print(
        f"{NAME}: {df.height} venues ({df.filter(pl.col('n_games') > 0).height} with games), geo {src}",
        flush=True,
    )
    return files


if __name__ == "__main__":
    if sys.argv[1:] == ["fetch"]:
        fetch()
