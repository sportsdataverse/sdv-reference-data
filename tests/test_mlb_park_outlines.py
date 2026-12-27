"""mlb_park_outlines: offline, from the USGS lidar snapshots in raw/mlb_park_outlines/, checked against the distances
the parks post (which the tracing never reads), against second surveys of the same park, and against known wall moves."""

from functools import cache

import numpy as np
import polars as pl
import pytest

from sdv_reference import build as builder
from sdv_reference.parks import _mlb_outlines as outlines
from sdv_reference.parks import mlb as parks

FENWAY, CAMDEN, ORACLE = 3, 2, 2395

# outlines whose walls have moved since, with their last season, and those still standing at the last refresh
CLOSED = {(2, 2001): 2021, (2, 2022): 2024, (7, 2004): 2025, (2394, 2003): 2022, (2395, 2001): 2019}
OPEN = {
    (1, 2017),
    (3, 2001),
    (4, 2001),
    (5, 2001),
    (17, 2001),
    (19, 2001),
    (22, 2001),
    (31, 2001),
    (680, 2013),
    (2392, 2017),
    (2395, 2020),
    (2529, 2024),
    (2602, 2003),
    (2681, 2006),
    (3309, 2012),
    (3312, 2010),
    (3313, 2009),
    (4705, 2017),
}


@cache
def measured():
    return outlines.measure()


@cache
def table():
    return outlines.build()


def outline(venue_id, season):
    t = table().filter(
        (pl.col("venue_id") == venue_id) & (pl.col("valid_from") <= season) & (pl.col("valid_to") >= season)
    )
    assert t.height == len(outlines.BEARINGS), (venue_id, season)
    return t


def at(venue_id, season, bearing):
    return outline(venue_id, season).filter(pl.col("bearing_deg") == bearing)["distance_ft"].item()


def test_contract():
    t = table()
    assert outlines.validate(t) == []
    windows = {(v, lo): hi for v, lo, hi in t.select("venue_id", "valid_from", "valid_to").unique().rows()}
    assert set(windows) == CLOSED.keys() | OPEN
    assert {k: windows[k] for k in CLOSED} == CLOSED
    # the weekly refresh runs these tests, so a new season, or a wall moved in one, must not fail them
    assert all(windows[k] >= 2025 for k in OPEN)


def test_every_window_is_seasons_the_venue_was_listed():
    known = set(parks.build().select("venue_id", "season").rows())
    for v, lo, hi in table().select("venue_id", "valid_from", "valid_to").unique().rows():
        assert {(v, s) for s in range(lo, hi + 1)} <= known


def test_surveys_left_out():
    """Each has a reason in curated/mlb_park_surveys.csv or fails the posted-distance gate."""
    out = measured().filter(~pl.col("ok")).select("venue_id", "survey").rows()
    assert sorted(out) == [
        (3, "MA_CentralEastern_1_2021"),  # the left-field corner is hidden behind equipment
        (32, "WI_SEWRPC_2017"),  # the roof covers centre field
        (2680, "CA_SanDiegoCo_2_D24"),  # event seating on the field
        (2680, "CA_SanDiegoQL2_2014"),  # event seating on the field
        (2889, "MO_StLouis_2012"),
        (2889, "MO_StLouis_2017"),
        (3289, "NY_NewYorkCity"),
    ]


def test_foul_lines_and_center_match_the_posted_distances():
    m = measured().filter("ok")
    lines = np.abs(np.r_[m["left_line"], m["right_line"]])
    # observed: median 1.9 ft, 40 of 52 within 3, largest 5.6 (Oracle Park's right-field line, 2023 survey). 38 of the
    # 52 are the foul pole's own position
    assert np.median(lines) < 2.5 and (lines <= 3).mean() >= 0.7 and lines.max() <= outlines.MAX_MISS_FT
    # straightaway itself, not the nearest reading: every park but Fenway, whose 420 is in the triangle
    dims = {(r["venue_id"], r["season"]): r["center_ft"] for r in parks.build().iter_rows(named=True)}
    miss = [
        r["distance"][90] - dims[r["venue_id"], r["season"]] for r in m.iter_rows(named=True) if r["venue_id"] != FENWAY
    ]
    assert np.median(np.abs(miss)) < 1.5 and np.max(np.abs(miss)) < 4  # observed 0.9 and 3.9


def test_a_misplaced_frame_fails_the_gate():
    """The posted distances catch a home plate 15 ft off, so the check is not vacuous. They don't catch a turned park:
    test_home_plate_and_direction_sit_on_the_infield does."""
    r = pl.read_parquet(outlines.RAW / "returns.parquet").filter(
        (pl.col("venue_id") == 2602) & (pl.col("survey") == "OH_StatewideP3_6_B21") & (pl.col("height_dft") < 400)
    )
    theta, dist = r["bearing_cdeg"].to_numpy() / 100, r["range_dft"].to_numpy() / 10
    posted = parks.build().row(by_predicate=(pl.col("venue_id") == 2602) & (pl.col("season") == 2022), named=True)

    def worst(t, d):
        return np.nanmax(np.abs(list(outlines.misses(outlines.trace(t, d)[0], posted, 0.0).values())))

    assert worst(theta, dist) <= outlines.MAX_MISS_FT
    x, y = dist * np.sin(np.radians(theta)), dist * np.cos(np.radians(theta))
    for dx, dy in ((15, 0), (-15, 0), (0, 15), (0, -15)):
        assert worst(np.degrees(np.arctan2(x + dx, y + dy)), np.hypot(x + dx, y + dy)) > outlines.MAX_MISS_FT, (dx, dy)


def test_two_surveys_of_one_park_agree():
    """Different aircraft, years and frames fitted from scratch: observed medians 0.6, 0.8, 1.0 and 2.5 ft (Fenway's 2021 survey is
    not used for the table, for its left-field corner, but the rest of its wall can be compared)."""
    m = measured()
    pairs = [
        (FENWAY, "MA_CentralEastern_1_2021", "MA_NE_CMGP_Sandy_Z19_A1_2015"),
        (22, "CA_LosAngeles_1_B23", "CA_LosAngeles_2016"),
        (2602, "KY_Western_1_A22", "OH_StatewideP3_6_B21"),
        (3312, "MN_CentralMissRiver_4_B22", "MN_FullState"),
    ]
    for venue, a, b in pairs:
        one, two = (
            np.array(
                m.row(by_predicate=(pl.col("venue_id") == venue) & (pl.col("survey") == s), named=True)["distance"]
            )
            for s in (a, b)
        )
        assert np.nanmedian(np.abs(one - two)) < 3, venue


def test_known_shapes_and_wall_moves():
    # the Green Monster is one straight wall, 310 ft down the line
    f = outline(FENWAY, 2013).filter(pl.col("bearing_deg").is_between(-43, -20))
    slope, cut = np.polyfit(f["x_ft"].to_numpy(), f["y_ft"].to_numpy(), 1)
    assert np.abs(f["y_ft"] - (slope * f["x_ft"] + cut)).max() < 2
    # Oracle Park: centre field came in from 399 to 391 ft for 2020
    assert at(ORACLE, 2019, 0.0) == pytest.approx(399, abs=2)
    assert at(ORACLE, 2020, 0.0) == pytest.approx(391, abs=2)
    # Camden Yards: the left-field wall went back up to 26 ft for 2022; right field did not move
    assert 20 < at(CAMDEN, 2022, -30.0) - at(CAMDEN, 2021, -30.0) < 30
    assert at(CAMDEN, 2022, 30.0) == pytest.approx(at(CAMDEN, 2021, 30.0), abs=2)


def test_home_plate_and_direction_sit_on_the_infield():
    """The stored frame explains the infield's brightness better than one 4 ft or 3 degrees away, in every survey used."""
    cells = pl.read_parquet(outlines.RAW / "infields.parquet")
    for s in measured().filter("ok").iter_rows(named=True):
        c = cells.filter((pl.col("venue_id") == s["venue_id"]) & (pl.col("survey") == s["survey"]))
        xy = (c.select("u", "w").to_numpy() + 0.5) * outlines.INFIELD_STEP
        bright = c["bright_pct"].to_numpy() / 100
        best = outlines.infield_score(xy, bright, (0, 0, 0))
        for off in ((4, 0, 0), (-4, 0, 0), (0, 4, 0), (0, -4, 0), (0, 0, 3), (0, 0, -3)):
            assert outlines.infield_score(xy, bright, off) < best, (s["venue_id"], s["survey"], off, best)


def test_published_beside_the_dimensions(tmp_path):
    """`mlb_parks` writes both tables, and neither helper module is a league of its own."""
    assert {f.name for f in parks.write(tmp_path)} == {
        f"{t}.{x}" for t in ("mlb_park_dimensions", "mlb_park_outlines") for x in ("parquet", "csv")
    }
    assert not [n for n in builder.available() if "outline" in n or "lidar" in n]


def test_directions_agree_with_the_dimensions_table():
    """The API's azimuths are the true ones cut to whole degrees, except the two corrected from these surveys."""
    d = table().select("venue_id", "valid_to", "azimuth_deg").unique()
    d = d.join(parks.build(), left_on=["venue_id", "valid_to"], right_on=["venue_id", "season"], suffix="_table")
    off = ((d["azimuth_deg"] - d["azimuth_deg_table"] + 180) % 360 - 180).abs()
    assert d.height == 23 and off.max() < 1.2


def test_write(tmp_path):
    files = outlines.write(tmp_path)
    assert pl.read_parquet(files[0]).equals(table()) and files[1].exists()


def test_validate_reports_problems():
    t = table()
    assert "duplicate" in outlines.validate(pl.concat([t, t.head(1)]))[0]
    assert "outside" in outlines.validate(t.with_columns(distance_ft=pl.lit(120.0)))[0]
    later = t.with_columns(valid_to=pl.lit(2030, pl.Int32))
    assert any("overlapping" in p for p in outlines.validate(later))


def test_a_survey_with_nothing_raised_is_left_empty_not_an_error():
    distance, used = outlines.trace(np.array([]), np.array([]))
    assert np.isnan(distance).all() and not used.any()
