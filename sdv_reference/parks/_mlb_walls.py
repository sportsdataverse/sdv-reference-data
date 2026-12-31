"""MLB outfield wall heights, measured in the same USGS lidar surveys as the outlines (_mlb_outlines.py).

uv run python -m sdv_reference.parks._mlb_walls                        # offline: raw/ -> review/mlb_park_wall_heights/
uv run --group lidar python -m sdv_reference.parks._mlb_lidar --walls  # network: re-measure walls.parquet (rare)

Built for review only: nothing here is published (parks.mlb.write() does not call it).

An aircraft's laser lands on a wall's top edge as well as on the track in front of it, so the wall's height is the level
of the highest returns that several others support, within 2 ft of the traced face, above the track 3 to 15 ft in front.

THE ACCEPTANCE RULE, written after the two pilot parks (Fenway Park and Dodger Stadium, two surveys each) and before any
other park was measured. The heights clubs and the league state are the check, never an input
(tests/test_mlb_park_walls.py lists them with their sources).

- A direction has no height (null) when any of these holds: the outline has no return there (it is drawn across a gap);
  it is within a degree of a foul line, where the pole stands; fewer than MIN_RETURNS returns within half a degree stand
  more than 2 ft above the track; the highest foot-thick band that holds a fifth of them holds fewer than MIN_BAND;
  fewer than 3 of the 5 directions around it agree with it within STEP_FT; or a good share of the returns just behind
  stand TALLER_FT above it (the trace then rests on something low in front of the real wall).
- A stretch is a run of directions for which a height is stated. Its error is the median measured height minus the stated
  one, or the distance to the nearer end where a range is stated.
- The method passes if, over the stretches outside the pilot parks, the median absolute error is at most 1 ft and at
  least 90% are within MAX_ERROR_FT. If it does not, no heights are kept for any park.
- A park passes if MIN_SHARE of its 181 directions have a height and no stretch of its own is off by more than
  MAX_ERROR_FT.

What a height is NOT: the home-run line. Where a yellow line is painted below the top of a taller structure, the laser
sees the structure (Angel Stadium's right field: the line is at 8 ft on an 18 ft wall).
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import polars as pl

from sdv_reference.parks import _mlb_outlines as outlines

NAME = "mlb_park_wall_heights"
WALL_GAP_FT = (-2.0, 2.0)  # returns this close to the traced face can be the wall's top
BEHIND_FT = 5.0  # and up to here are looked at for something taller standing behind
MIN_TOP_FT = 2.0  # the lowest MLB wall is 3 ft
MAX_TOP_FT = 42.0  # the highest is 37: above it is a light tower or a pole
LINE_DEG = 44.0  # beyond it the foul poles stand in the window
HALF_DEG = 0.5  # returns within this of a direction are its own: 3 ft along the wall
MIN_RETURNS = 3
MIN_BAND = 2
BAND_SHARE = 0.2
STEP_FT = 1.5
TALLER_FT, TALLER_SHARE = 8.0, 0.3
MAX_ERROR_FT = 1.5
MIN_SHARE = 0.7


def tops(theta: np.ndarray, gap: np.ndarray, height: np.ndarray, seen: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(wall height in feet or NaN, returns near the face) at each of outlines.BEARINGS. `seen` is the outline's count of
    returns per bearing."""
    bearings = outlines.BEARINGS
    out, used = np.full(len(bearings), np.nan), np.zeros(len(bearings), int)
    face = (gap >= WALL_GAP_FT[0]) & (gap <= WALL_GAP_FT[1]) & (height > MIN_TOP_FT) & (height < MAX_TOP_FT)
    behind = (gap > WALL_GAP_FT[1]) & (gap <= BEHIND_FT)
    for k, a in enumerate(bearings):
        here = np.abs(theta - a) <= HALF_DEG
        z = np.sort(height[here & face])[::-1]
        used[k] = len(z)
        if abs(a) > LINE_DEG or not seen[k] or len(z) < MIN_RETURNS:
            continue
        need = max(MIN_BAND, int(np.ceil(BAND_SHARE * len(z))))
        start = np.flatnonzero(z[: len(z) - need + 1] - z[need - 1 :] <= 1)
        if not len(start):
            continue
        top = np.median(z[(z <= z[start[0]]) & (z >= z[start[0]] - 1)])
        back = height[here & behind]
        if len(back) >= 2 and (back > top + TALLER_FT).mean() >= TALLER_SHARE:
            continue
        out[k] = top
    around = np.lib.stride_tricks.sliding_window_view(np.pad(out, 2, constant_values=np.nan), 5)
    with np.errstate(invalid="ignore"):
        lonely = (np.abs(around - out[:, None]) <= STEP_FT).sum(1) < 3
    return np.where(lonely, np.nan, out), used


SCHEMA: dict[str, pl.DataType] = {
    "league": pl.Utf8,
    "venue_id": pl.Int64,
    "season": pl.Int32,
    "bearing_deg": pl.Float64,
    "wall_height_ft": pl.Float64,
    "height_returns": pl.Int32,
    "survey": pl.Utf8,
    "surveyed_on": pl.Date,
}
KEYS = ["venue_id", "survey", "bearing_deg"]


def measure() -> pl.DataFrame:
    """One row per accepted outline survey: the height at each bearing and the share of bearings with one."""
    walls = pl.read_parquet(outlines.RAW / "walls.parquet")
    out = []
    for s in outlines.measure().filter("ok").iter_rows(named=True):
        w = walls.filter((pl.col("venue_id") == s["venue_id"]) & (pl.col("survey") == s["survey"]))
        height, used = tops(
            w["bearing_cdeg"].to_numpy() / 100,
            w["gap_dft"].to_numpy() / 10,
            w["height_dft"].to_numpy() / 10,
            np.array(s["returns"]),
        )
        out.append(
            {
                **{c: s[c] for c in ("venue_id", "survey", "season", "flown", "returns_per_m2")},
                "height": height.tolist(),
                "height_returns": used.tolist(),
                "share": float(np.isfinite(height).mean()),
            }
        )
    return pl.DataFrame(out)
