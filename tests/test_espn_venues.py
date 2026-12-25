"""espn_venues: offline, from raw/espn_venues/ + curated/, checked against known venue elevations and time zones."""

from functools import cache

import polars as pl

from sdv_reference import build as builder
from sdv_reference.leagues.mlb import read_json_gz
from sdv_reference.venues import espn

LARAMIE, CLUNE, PIT, MAGNESS = "2053", "2014", "2024", "444"


@cache
def table() -> pl.DataFrame:
    return espn.build()


def venue(venue_id: str) -> dict:
    t = table().filter(pl.col("venue_id") == venue_id)
    assert t.height == 1, venue_id
    return t.row(0, named=True)


def test_registered():
    assert "espn_venues" in builder.available()
    assert builder.module("espn_venues") is espn


def test_contract():
    t = table()
    assert espn.validate(t) == []
    assert dict(t.schema) == espn.SCHEMA
    hosted = t.filter(pl.col("n_games") > 0)
    assert hosted.height > 1700
    assert set(t["leagues"].str.split(",").explode().unique()) == set(espn.LEAGUES)
    assert t["first_season"].min() == 2001


def test_every_game_with_a_site_is_counted():
    """n_games sums to the schedules' games that have a venue or a (non-neutral) home venue; the one game at ESPN's
    template venue (763, "STADIUM_NAME") has none."""
    sched = read_json_gz(espn.RAW / "schedule_venues.json.gz")
    want = sum(
        g[-1]
        for lg in sched.values()
        for ss in lg.values()
        for g in ss["games"]
        if "763" not in g[:2] and (g[0] or (g[1] and not g[2]))
    )
    assert table()["n_games"].sum() == want


def test_known_elevations():
    # Arena-Auditorium (Laramie ~2,180 m), The Pit (Albuquerque ~1,500-1,600 m), Magness Arena (Denver ~1,600 m)
    assert 2100 < venue(LARAMIE)["elevation_m"] < 2300
    assert 1480 < venue(PIT)["elevation_m"] < 1650
    assert 1550 < venue(MAGNESS)["elevation_m"] < 1700
    # Clune Arena is pinned to the Academy, which sits ~250 m above ESPN's city (Colorado Springs, ~1,840 m)
    c = venue(CLUNE)
    assert c["geo_source"] == "curated_venue" and c["elevation_m"] > 2100
    # New Orleans arenas sit at or just below sea level
    nola = table().filter((pl.col("city") == "New Orleans") & (pl.col("n_games") > 0))
    assert nola.height >= 3 and nola["elevation_m"].max() < 20


def test_venues_abroad_are_where_the_games_were():
    """Accor Arena, Arena CDMX, London's and Prague's O2 Arenas, the 2020 WNBA site and Melbourne's cricket ground."""
    sites = {
        "10660": ("FR", "Europe/Paris", 48.8, 2.4),
        "5779": ("MX", "America/Mexico_City", 19.4, -99.1),
        "2590": ("GB", "Europe/London", 51.5, 0.0),
        "6029": ("CZ", "Europe/Prague", 50.1, 14.5),
        "7097": ("US", "America/New_York", 27.4, -82.5),
        "9119": ("AU", "Australia/Melbourne", -37.8, 145.0),
    }
    for venue_id, (country, tz, lat, lon) in sites.items():
        v = venue(venue_id)
        assert (v["country"], v["tz"]) == (country, tz), venue_id
        assert espn.haversine_km(lat, lon, v["latitude"], v["longitude"]) < 25, venue_id
    # Mexico City is the highest site abroad, at about 2,240 m
    assert 2200 < venue("5779")["elevation_m"] < 2300


def test_venues_are_at_the_building_not_the_middle_of_the_city():
    """Each of these sat 8 to 33 km away, at the middle of ESPN's city. Four are in another town than ESPN says:
    Roosevelt's field (not Chicago), New England's (not Portland), West Liberty's (not Wheeling), Concord's (not
    Princeton)."""
    sites = {
        "3844": ("Arlington Heights", "IL", 42.05, -87.97),
        "6135": ("Biddeford", "ME", 43.46, -70.39),
        "5886": ("West Liberty", "WV", 40.16, -80.60),
        "3667": ("Athens", "WV", 37.43, -81.00),
        "3802": ("New York", "NY", 40.873, -73.916),
        "2048": ("New Orleans", "LA", 29.94, -90.12),
        "2187": ("Charleston", "SC", 32.98, -80.07),
        "854": ("Denver", "CO", 39.68, -104.96),
        "2150": ("Philadelphia", "PA", 40.0, -75.24),
        "4883": ("Fort Worth", "TX", 32.67, -97.28),
    }
    for venue_id, (city, state, lat, lon) in sites.items():
        v = venue(venue_id)
        assert (v["city"], v["state"]) == (city, state), venue_id
        assert espn.haversine_km(lat, lon, v["latitude"], v["longitude"]) < 2, venue_id
    # the Montego Bay arena is abroad, so its elevation comes from the terrain tiles
    assert venue("5445")["elev_source"] == "terrain_tiles"


def test_a_common_name_matches_only_near_its_city():
    """Tiger Stadium (LA) is LSU's; Alumni Field (Westfield, MA) is not the field 33 km away in Amherst."""
    assert venue("3958")["geo_source"] == "wikidata"
    assert venue("6144")["geo_source"] == "census_place"


def test_espns_template_venue_is_dropped():
    assert table().filter(pl.col("venue_id") == "763").is_empty()


def test_time_zones_follow_the_point():
    t = table().filter(pl.col("n_games") > 0)
    tz = lambda city, state: set(
        t.filter((pl.col("city") == city) & (pl.col("state") == state))["tz"]
    )  # noqa: E731
    assert tz("Honolulu", "HI") == {"Pacific/Honolulu"}
    assert tz("West Lafayette", "IN") == {"America/Indiana/Indianapolis"}
    assert tz("Laramie", "WY") == {"America/Denver"}
    assert tz("Pensacola", "FL") <= {
        "America/Chicago"
    }  # the Florida panhandle is Central
    assert tz("Tallahassee", "FL") == {"America/New_York"}


def city_points() -> dict[str, tuple[float, float]]:
    """City and state -> (lat, lon) as the build uses it: the curated place where there is one, else the Census point."""
    points = {k: (v[1], v[2]) for k, v in read_json_gz(espn.RAW / "census_places.json.gz").items() if v}
    for r in pl.read_csv(espn.PLACES, infer_schema_length=0).iter_rows(named=True):
        points[f"{r['city']}|{r['state']}"] = (float(r["latitude"]), float(r["longitude"]))
    return points


def test_wikidata_matches_are_near_their_city():
    """A matched building is within MATCH_KM of its city's point: never a namesake in another state."""
    points = city_points()
    wd = table().filter(pl.col("geo_source") == "wikidata")
    assert wd.height > 300
    far = []
    for r in wd.iter_rows(named=True):
        hit = points.get(f"{r['city']}|{r['state']}")
        assert hit, (r["venue_id"], r["city"], r["state"])
        km = espn.haversine_km(*hit, r["latitude"], r["longitude"])
        if km > espn.MATCH_KM:
            far.append((r["venue_id"], r["venue_name"], round(km)))
    assert far == []


@cache
def espn_flags() -> pl.DataFrame:
    """The table before `roofs()`: `indoor` as ESPN has it."""
    return espn.venue_base(
        read_json_gz(espn.RAW / "schedule_venues.json.gz"),
        read_json_gz(espn.RAW / "espn_core_venues.json.gz"),
    )


def flips(base: pl.DataFrame, curated: dict[str, bool]) -> dict[str, bool]:
    """venue_id -> indoor, where `roofs()` disagrees with ESPN."""
    d = espn.roofs(base, curated).join(base.select("venue_id", was="indoor"), on="venue_id")
    return dict(d.filter(pl.col("indoor").ne_missing(pl.col("was"))).select("venue_id", "indoor").rows())


def test_known_roofs():
    indoor = {
        "7065": "SoFi Stadium",
        "3714": "Fargodome",
        "2145": "Gold Dome, Centenary's arena",
        "3419": "The Palace of Auburn Hills",
        "2465": "ORACLE Arena",
        "1846": "Rexall Place, Edmonton",
        "3687": "AT&T Stadium: a retractable roof counts",
        "3950": "Superior Dome",
    }
    outdoor = {
        "3736": "Giants Stadium",
        "3724": "Floyd Casey Stadium",
        "2068": "Robins Stadium: one ESPN id with the Robins Center",
        "4205": "Petco Park: basketball outdoors",
        "7380": "USS Abraham Lincoln: basketball on the flight deck",
        "3798": "Lambeau Field",
    }
    assert {v: venue(v)["indoor"] for v in indoor | outdoor} == dict.fromkeys(indoor, True) | dict.fromkeys(outdoor, False)


def test_every_venue_says_whether_it_is_indoors():
    assert table()["indoor"].null_count() == 0


def test_basketball_is_indoors_except_where_curated():
    outside = table().filter(
        (pl.col("indoor") == False)
        & (pl.col("leagues").str.split(",").list.set_intersection(espn.BASKETBALL).list.len() > 0)
    )
    assert set(outside["venue_id"]) == {"2068", "4205", "7380"}


def test_a_roof_is_never_put_on_a_football_stadium_by_the_basketball_rule_alone():
    """ESPN shares some ids between a school's stadium and its arena (2068), so a football venue the rule moves indoors
    is a dome or belongs in the curated file. The Fargodome is the one dome so far."""
    ruled = flips(espn_flags(), espn.curated_roofs())
    football = espn_flags().filter(pl.col("leagues").str.contains("cfb|nfl"))["venue_id"]
    assert {v for v in ruled if v in set(football)} - set(espn.curated_roofs()) == {"3714"}


def test_every_curated_roof_is_needed():
    """A row the table would get right without it (ESPN fixed its flag, or the venue is gone) is stale: delete it."""
    curated = espn.curated_roofs()
    without = dict(espn.roofs(espn_flags(), {}).select("venue_id", "indoor").rows())
    assert {v: without.get(v) for v in curated} == {v: not indoor for v, indoor in curated.items()}
    rows = pl.read_csv(espn.ROOFS, infer_schema_length=0)
    assert not rows["venue_id"].is_duplicated().any() and rows["note"].null_count() == 0


def test_stadiums_no_schedule_names():
    """Five stadiums ESPN has ids for, though the schedules list their games elsewhere or nowhere: they carry the
    seasons they hosted, count no games, and sit at the ground elevation of their city (Calgary ~1,050 m, Regina
    ~577 m, Denver ~1,580 m)."""
    want = {
        "1009": ("America/Edmonton", "nhl", 2011, 2011, 1050, 1150),
        "3804": ("America/New_York", "cfb", 2008, 2009, 20, 80),
        "3845": ("America/Regina", "nhl", 2020, 2020, 550, 600),
        "4112": ("America/Los_Angeles", "cfb", 2002, 2004, 0, 15),
        "4259": ("America/Denver", "nhl", 2016, 2016, 1570, 1600),
    }
    assert set(espn.extras()["venue_id"]) == set(want)
    for vid, (tz, league, first, last, low, high) in want.items():
        v = venue(vid)
        assert (v["tz"], v["leagues"], v["first_season"], v["last_season"]) == (tz, league, first, last)
        assert v["n_games"] == 0 and v["indoor"] is False
        assert low < v["elevation_m"] < high


def test_every_extra_venue_is_needed():
    """A row for a venue that a schedule names by now is stale: delete it."""
    sched = read_json_gz(espn.RAW / "schedule_venues.json.gz")
    named = {
        v for lg in sched.values() for ss in lg.values() for g in ss["games"] for v in g[:2] if v
    } | {v for lg in sched.values() for ss in lg.values() for v in ss["team_venues"]}
    rows = espn.extras()
    assert not set(rows["venue_id"]) & named
    assert not rows["venue_id"].is_duplicated().any() and rows["note"].null_count() == 0


# games whose venue and nflverse code disagree: nflverse files a game abroad under the home team's code, or one of the
# two is wrong about the site (2006_11_OAK_KC and 2010_10_HOU_JAX have the wrong ESPN game, and ESPN lists the Colts'
# 2006 and 2007 games at the stadium that opened in 2008)
OTHER_SITE = {
    ("CLE00", "5534"): 1,
    ("IND00", "7696"): 1,
    ("IND99", "3812"): 18,
    ("JAX00", "2455"): 1,
    ("JAX00", "3970"): 1,
    ("JAX00", "5534"): 1,
    ("KAN00", "3948"): 1,
    ("LAX01", "8748"): 1,
    ("MIA00", "1353"): 1,
    ("NYC01", "5534"): 1,
    ("PIT00", "4737"): 1,
}


def test_nfl_stadium_codes_are_the_ones_their_games_carry():
    """Every NFL game of 2006 to 2026, joined to nflverse's schedule on ESPN's game id (counts taken 2026-12-25)."""
    games = pl.read_csv(espn.ROOT / "tests" / "fixtures" / "nfl_stadium_games.csv", schema_overrides={"venue_id": pl.Utf8})
    assert games["games"].sum() == 5703
    codes = dict(table().select("venue_id", "nfl_stadium_id").rows())
    off = {(s, v): n for s, v, n in games.select("stadium_id", "venue_id", "games").rows() if codes[v] != s}
    assert off == OTHER_SITE
    # the rest are stadiums of 1999 to 2005, before ESPN names the site of most games
    older = {c for v, c in codes.items() if c and v not in set(games["venue_id"])}
    assert older == {"BRG00", "CHI99", "PHI99", "PHO99", "SAN00", "SEA99"}


def test_every_nfl_stadium_row_is_a_venue():
    rows = pl.read_csv(espn.NFL_STADIUMS, infer_schema_length=0)
    assert not rows["venue_id"].is_duplicated().any()
    assert set(rows["venue_id"]) <= set(table()["venue_id"])
    assert rows["nfl_stadium_id"].str.contains(r"^[A-Z]{3}\d{2}$").all()


def test_a_namesake_city_is_corrected():
    """ESPN puts the Civic Center of Anderson, SC in Indiana, and Saint Peter's stadium in Springfield, MO."""
    anderson, saint_peters = venue("3434"), venue("3778")
    assert (anderson["state"], anderson["tz"]) == ("SC", "America/New_York")
    assert 200 < anderson["elevation_m"] < 260
    assert (saint_peters["city"], saint_peters["state"], saint_peters["tz"]) == (
        "Jersey City",
        "NJ",
        "America/New_York",
    )


def test_an_arena_is_not_put_where_the_one_it_replaced_stood():
    """Wikidata has the old and the new building under one name. Each is within 200 m of the building in use, by the
    location Wikidata gives the item that was open in the seasons the venue hosted."""
    want = {
        "1830": (40.750501, -73.993453),  # Madison Square Garden, open since 1968
        "2228": (47.666222, -117.422778),  # Spokane Arena, since 1995
        "3830": (39.180833, -86.525556),  # Indiana's Memorial Stadium, since 1960
        "4043": (35.186389, -80.912778),  # Charlotte Coliseum, 1988 to 2007
        "11938": (42.772972, -78.792194),  # Highmark Stadium, 2026
        "3883": (42.773611, -78.786944),  # the old one, 1973 to 2025
        "4102": (40.829569, -73.926392),  # Yankee Stadium, since 2009
    }
    for vid, (lat, lon) in want.items():
        v = venue(vid)
        assert espn.haversine_km(v["latitude"], v["longitude"], lat, lon) < 0.2, vid


def test_two_buildings_of_one_name_are_settled_by_hand():
    """A venue whose names match Wikidata items over 300 m apart needs a pin in curated/espn_venue_overrides.csv: the
    nearest to the middle of the city was the wrong building for five of seven."""
    base = espn.venue_base(
        read_json_gz(espn.RAW / "schedule_venues.json.gz"), read_json_gz(espn.RAW / "espn_core_venues.json.gz")
    )
    points, by_name = city_points(), espn.wikidata_by_name()
    clash = set()
    for r in base.iter_rows(named=True):
        point = points.get(f"{r['city']}|{r['state']}")
        if point:
            at = list(espn.wikidata_hits(r["names"], *point, by_name).values())
            if any(espn.haversine_km(*a, *b) > 0.3 for a in at for b in at):
                clash.add(r["venue_id"])
    pins = pl.read_csv(espn.OVERRIDES, infer_schema_length=0).filter(pl.col("latitude").is_not_null())
    assert {"1830", "2228", "3830", "4043", "11938"} <= clash
    assert clash <= set(pins["venue_id"])


def test_name_folding():
    assert espn.norm_venue("The Pit") == "pit"
    assert espn.norm_venue("Arena-Auditorium") == "arena auditorium"
    assert espn.norm_venue("Gallagher-Iba Arena") == espn.norm_venue(
        "Gallagher Iba Arena"
    )
    assert (
        espn.norm_venue("Bud Walton Arena & Fieldhouse")
        == "bud walton arena and fieldhouse"
    )
    assert espn.norm_venue("Rice-Eccles Stadium") == espn.norm_venue("Rice\u2013Eccles Stadium")
    assert espn.norm_venue("Tiger Stadium (LA)") == "tiger stadium"
    assert espn.norm_place("St. Louis") == "saint louis"
    assert espn.norm_place("Ft. Worth") == "fort worth"
