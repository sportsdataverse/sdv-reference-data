"""MLB wall heights from lidar: a study that failed its own acceptance rule (sdv_reference/parks/_mlb_walls.py), so no
heights are kept. The fixture is the wall returns of three real surveys: Fenway Park 2013, PNC Park 2020 and Citizens
Bank Park 2015. The full check needs review/mlb_park_wall_heights/walls.parquet, which `_mlb_lidar --walls` writes."""

from functools import cache
from pathlib import Path

import numpy as np
import polars as pl
import pytest

from sdv_reference.parks import _mlb_outlines as outlines
from sdv_reference.parks import _mlb_walls as walls

FIXTURE = Path(__file__).parent / "fixtures" / "mlb_park_walls.parquet"
MLB = "https://www.mlb.com/"
PILOT = {3, 22}
# Heights the clubs and the league state on mlb.com, used only here, as a check. Each is (survey season, from bearing, to
# bearing, lowest and highest stated feet, page). The bearings were set from the pages' wording and the outlines before
# any of these parks but the two pilots was measured, and stop short of the places where a wall changes height.
STATED = {
    3: [
        (2013, -42, -14, 37.2, 37.2, "redsox/ballpark/facts-figures"),
        (2013, -4, 8, 17, 17, "redsox/ballpark/facts-figures"),
        (2013, 18, 33, 5, 5, "redsox/ballpark/facts-figures"),
        (2013, 36, 44, 3, 5, "redsox/ballpark/facts-figures"),
    ],
    22: [  # "no fence there is higher than 8 feet tall"
        (2023, -34, 34, 8, 8, "dodgers/news/dodger-stadium-is-an-improbable-home-run-park"),
    ],
    1: [  # right field: the home-run line is at 8 ft, "the wall itself ... will still stand 18 feet"
        (2018, -35, -10, 8, 8, "angels/news/angel-stadium-will-add-more-homers-in-2018-c267458738"),
        (2018, 22, 36, 18, 18, "angels/news/angel-stadium-will-add-more-homers-in-2018-c267458738"),
    ],
    2: [
        (2014, -42, -22, 7, 7.33, "news/orioles-push-back-camden-yards-left-field-fence"),
        (2024, -42, -22, 13, 13, "orioles/ballpark/ground-rules"),
    ],
    5: [
        (2019, -42, -20, 19, 19, "news/featured/progressive-field-guide-capacity-seating-chart-parking-and-more"),
        (2019, -4, 4, 9, 9, "news/featured/progressive-field-guide-capacity-seating-chart-parking-and-more"),
        (2019, 20, 42, 9, 9, "news/featured/progressive-field-guide-capacity-seating-chart-parking-and-more"),
    ],
    7: [(2020, -42, 42, 10, 10, "news/royals-moving-outfield-walls-at-kauffman-stadium")],  # "in most places"
    17: [
        (2017, -25, 25, 11.5, 11.5, "cubs/ballpark/information/history"),
        (2017, -44, -40, 15, 15, "cubs/ballpark/information/history"),
        (2017, 40, 44, 15, 15, "cubs/ballpark/information/history"),
    ],
    19: [(2013, 28, 38, 16.5, 16.5, "news/coors-field-outfield-walls-being-raised-c165840326")],  # the scoreboard
    31: [
        (2020, -42, -22, 6, 6, "pirates/ballpark/facts"),
        (2020, -4, 6, 10, 10, "pirates/ballpark/facts"),
        (2020, 22, 42, 21, 21, "pirates/ballpark/facts"),
    ],
    680: [(2021, -43, 43, 8, 8, "mariners/news/mariners-revise-outfield-wall-dimensions-in-2013/c-39366456")],
    2392: [(2018, -42, -30, 21, 21, "news/globe-life-field-home-run-robberies")],
    2394: [
        (2017, -4, 4, 8.5, 8.5, "news/tigers-changing-outfield-dimensions-at-comerica-park"),
        (2017, 30, 40, 8.5, 8.5, "news/tigers-changing-outfield-dimensions-at-comerica-park"),
    ],
    2395: [
        (2023, -5, 5, 10, 10, "news/giants-lead-mlb-in-homers-for-first-time-in-san-francisco"),
        (2023, 25, 42, 25, 25, "giants/history/ballpark"),
        (2010, -5, 5, 8, 8, "giants/history/ballpark"),
        (2010, 25, 42, 25, 25, "giants/history/ballpark"),
    ],
    2602: [
        (2022, -42, -22, 12, 12, "news/great-american-ball-park-dimensions-faq"),
        (2022, -5, 5, 8, 8, "news/great-american-ball-park-dimensions-faq"),
        (2022, 15, 42, 8, 8, "news/great-american-ball-park-dimensions-faq"),
    ],
    2681: [
        (2015, -42, -20, 10.5, 10.5, "phillies/ballpark/information/facts-figures-fun-features"),
        (2015, 0, 4, 6, 6, "phillies/ballpark/information/facts-figures-fun-features"),
        (2015, 20, 42, 13.25, 13.25, "phillies/ballpark/information/facts-figures-fun-features"),
    ],
    3312: [(2022, 18, 42, 21, 21, "news/globe-life-field-home-run-robberies")],
    3313: [(2014, -43, 43, 8, 8, "news/joey-gallo-yankee-stadium-fit")],
}


@cache
def measured(file=FIXTURE):
    return walls.measure(pl.read_parquet(file))


def errors(file=FIXTURE):
    """Every stated stretch of every survey of its season: (venue, survey, from, to, error, share with a height)."""
    out = []
    for s in measured(file).iter_rows(named=True):
        for season, lo, hi, low, high, _ in STATED.get(s["venue_id"], []):
            if season == s["season"]:
                part = np.array(s["height"])[(outlines.BEARINGS >= lo) & (outlines.BEARINGS <= hi)]
                mid = np.nanmedian(part) if np.isfinite(part).any() else np.nan
                out.append(
                    (s["venue_id"], s["survey"], lo, hi, mid - np.clip(mid, low, high), np.isfinite(part).mean())
                )
    return out


def heights(venue):
    return np.array(measured().row(by_predicate=pl.col("venue_id") == venue, named=True)["height"])


def test_stated_stretches():
    """Fenway and PNC read within a foot of what their clubs state, 3 to 37 ft. Citizens Bank Park reads two walls about
    2 ft low, one of the misses that failed the rule."""
    miss = {(e[0], e[2]): e[4] for e in errors()}
    assert max(abs(e) for (venue, _), e in miss.items() if venue in (3, 31)) < 1
    assert miss[2681, -42] == pytest.approx(-1.7, abs=0.1) and miss[2681, 20] == pytest.approx(-2.25, abs=0.1)
    assert abs(miss[2681, 0]) < 0.5


def test_no_height_where_the_outline_is_drawn_across_a_gap_or_a_pole_stands():
    for s in (
        outlines.measure()
        .join(measured().select("venue_id", "survey"), on=["venue_id", "survey"], how="semi")
        .iter_rows(named=True)
    ):
        gap = np.array(s["returns"]) == 0
        assert np.isnan(heights(s["venue_id"])[gap | (np.abs(outlines.BEARINGS) > walls.LINE_DEG)]).all()


def test_no_height_where_a_taller_wall_stands_just_behind(monkeypatch):
    """Fenway's wall steps down from 37 ft to 17 at -9 to -10.5 degrees; without this null the step reads as 15 ft."""
    step = (outlines.BEARINGS >= -10.5) & (outlines.BEARINGS <= -9)
    assert np.isnan(heights(3)[step]).all()
    monkeypatch.setattr(walls, "TALLER_SHARE", 2)
    row = walls.measure(pl.read_parquet(FIXTURE)).row(by_predicate=pl.col("venue_id") == 3, named=True)
    assert np.all((np.array(row["height"])[step] > 14) & (np.array(row["height"])[step] < 15.5))


def test_a_direction_needs_several_returns_and_neighbours_that_agree():
    """Fenway's own returns, thinned: one in ten leaves no direction with enough of them."""
    w = pl.read_parquet(FIXTURE).filter(pl.col("venue_id") == 3)
    full, thin = (walls.measure(x)["share"][0] for x in (w, w.gather_every(10)))
    assert full > 0.6 and thin < 0.05


@pytest.mark.skipif(not walls.WALLS.exists(), reason="needs the surveys: _mlb_lidar --walls")
def test_the_method_fails_its_rule():
    """The reason no heights are kept. When a better method passes, this fails: then turn it round and add a table."""
    held_out = np.abs([e[4] for e in errors(walls.WALLS) if e[0] not in PILOT])
    held_out = held_out[np.isfinite(held_out)]
    assert np.median(held_out) <= 1  # 0.4 ft
    assert (held_out <= walls.MAX_ERROR_FT).mean() < 0.9  # three in four
