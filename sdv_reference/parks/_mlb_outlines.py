"""MLB outfield wall outlines (venue x season window x bearing), measured in USGS 3DEP airborne lidar.

uv run python -m sdv_reference.parks._mlb_outlines             # offline: raw/ + curated/ -> review/mlb_park_outlines/
uv run --group lidar python -m sdv_reference.parks._mlb_lidar  # network: re-measure raw/mlb_park_outlines/ (rare)

The lidar is US government work in the public domain. `_mlb_lidar.py` reduces each survey of a park to two small
snapshots in the park's own frame (feet from the back tip of home plate, bearing from the line to second base): the
raised returns around the outfield, and the infield's laser brightness, on which the frame was fitted. This module traces
the wall through the raised returns and gives each outline the run of seasons in which mlb_park_dimensions keeps the
survey season's fences. No published distance is used in the tracing, so the distances are an independent check on it.

Not published: PUBLISH is False until the owner approves the dataset, so build/mlb_parks/ (which stage 30 uploads whole)
never holds an outline file. See CONTRACT.md, mlb_park_outlines.
"""

from __future__ import annotations

import itertools
from pathlib import Path

import numpy as np
import polars as pl

from sdv_reference.parks import mlb

NAME = "mlb_park_outlines"
PUBLISH = False
ROOT = Path(__file__).resolve().parents[2]
RAW = ROOT / "raw" / NAME
BEARINGS = np.arange(-45, 45.01, 0.5)  # degrees, left-field line to right-field line
EDGE = 44.4  # the foul-side walls meet the lines: read the wall up to here and carry it on to the pole
MAX_HOLE_DEG = 5  # a longer stretch with no returns is left empty, and the survey is not used
DENT_FT = 4  # how far something must stand out from the wall to be drawn across
POLE_FT = 8  # a foul pole stands within this of the wall's end
RANGE_FT = (230, 480)  # MLB fences run 302 (Fenway's right-field line) to 440 ft
WALL_FT = (2.5, 40)  # heights that can be a wall: about 3 ft at the lowest, 37 at Fenway; above that is roof or deck
MIN_RUN_FT = 24  # a raised object shorter than this is a person, a cart or a screen, not a wall
FRAME_KEYS = ("left_pole_ft", "right_pole_ft")
INFIELD_STEP = 2.0  # feet, the infield snapshot's grid


def frame(xy: np.ndarray, at) -> tuple[np.ndarray, np.ndarray]:
    """East/north feet to the park's frame at (home x, home y, azimuth): feet right of, and along, the line from home
    plate to second base."""
    t = np.radians(at[2])
    dx, dy = xy[:, 0] - at[0], xy[:, 1] - at[1]
    return dx * np.cos(t) - dy * np.sin(t), dx * np.sin(t) + dy * np.cos(t)


def dirt(u: np.ndarray, w: np.ndarray, soft: float) -> np.ndarray:
    """1 on a regulation infield's dirt, 0 on its grass, with edges `soft` feet wide: the skin inside the 95 ft arc
    around the pitcher's plate, the 90 ft square's grass cut back 3 ft from the lines and 13 ft around the bases, the
    26 ft home circle and the 18 ft mound."""

    def step(x: np.ndarray) -> np.ndarray:
        return 1 / (1 + np.exp(-np.clip(x / soft, -40, 40)))

    first, third = (w + u) / 2**0.5, (w - u) / 2**0.5  # feet along each foul line
    lines, far = np.minimum(first, third), np.maximum(first, third)
    base = np.minimum(
        np.minimum(np.hypot(first - 90, third), np.hypot(first, third - 90)), np.hypot(first - 90, third - 90)
    )
    circles = np.maximum(step(13 - np.hypot(u, w)), step(9 - np.hypot(u, w - 59)))
    grass = step(np.minimum(lines - 3, 87 - far)) * (1 - np.maximum(circles, step(13 - base)))
    skin = step(95 - np.hypot(u, w - 60.5)) * step(lines + 3)
    return np.maximum(skin * (1 - grass), circles)


def template_mask(u: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Where the template says anything: 20 ft past the arc, not the foul ground, where parks differ."""
    return (np.hypot(u, w - 65) < 115) & (np.minimum(w + u, w - u) > -14) | (np.hypot(u, w) < 20)


def infield_score(xy: np.ndarray, bright: np.ndarray, at, soft: float = 0.8) -> float:
    """How well the regulation infield at `at` explains the brightness, as a correlation after removing a slow drift
    across the infield (each survey pass has its own gain). Dirt is darker than grass in the near infrared."""
    u, w = frame(xy, at)
    m = template_mask(u, w)
    if m.sum() < 300:
        return 0.0
    c = xy[m] / 100 - np.mean(xy[m] / 100, 0)
    q, _ = np.linalg.qr(np.c_[np.ones(len(c)), c, c**2, c[:, 0] * c[:, 1]])
    a, b = dirt(u[m], w[m], soft), bright[m]
    a, b = a - q @ (q.T @ a), b - q @ (q.T @ b)
    return float(-(a @ b) / np.sqrt((a @ a) * (b @ b) + 1e-12))


def poles(theta: np.ndarray, r: np.ndarray, h: np.ndarray) -> list[tuple[float, float] | None]:
    """(bearing, range) of the left and right foul poles, or None: the tall thin thing standing by itself within 4
    degrees of the line, with returns at least 12 ft apart in height above 25 ft and nothing as tall 5-12 ft away."""
    out = []
    for side in (-1, 1):
        m = (np.abs(theta - 45 * side) < 4) & (r > 290) & (r < 370) & (h > 25)
        t, d, z = np.radians(theta[m]), r[m], h[m]
        x, y = d * np.sin(t), d * np.cos(t)
        best = None
        for i in range(len(x)):
            gap = np.hypot(x - x[i], y - y[i])
            core = gap < 3
            if (
                core.sum() >= 3
                and np.ptp(z[core]) > 12
                and ((gap > 5) & (gap < 12)).sum() <= 0.1 * core.sum()
                and (best is None or core.sum() > best[0])
            ):
                best = (core.sum(), np.median(x[core]), np.median(y[core]))
        out.append(
            None if best is None else (float(np.degrees(np.arctan2(best[1], best[2]))), float(np.hypot(*best[1:])))
        )
    return out


def solid(theta: np.ndarray, r: np.ndarray, link_ft: float) -> np.ndarray:
    """Which raised returns belong to something at least MIN_RUN_FT long: single-linkage clusters on a link_ft grid."""
    if not len(r):
        return np.zeros(0, bool)
    t = np.radians(theta)
    i = np.floor(r * np.sin(t) / link_ft).astype(int)
    j = np.floor(r * np.cos(t) / link_ft).astype(int)
    i, j = i - i.min() + 1, j - j.min() + 1
    label = np.zeros((i.max() + 2, j.max() + 2), int)
    label[i, j] = np.arange(1, len(i) + 1)
    on = label > 0
    while True:  # spread each cluster's largest label through its 8-connected cells
        p = np.pad(label, 1)
        new = np.max(
            [p[1 + a : p.shape[0] - 1 + a, 1 + b : p.shape[1] - 1 + b] for a in (-1, 0, 1) for b in (-1, 0, 1)],
            axis=0,
        )
        new = np.where(on, new, 0)
        if (new == label).all():
            break
        label = new
    mine = label[i, j]
    order = np.argsort(mine)
    _, start = np.unique(mine[order], return_index=True)
    keep = np.zeros(len(r), bool)
    for idx in np.split(order, start[1:]):
        extent = max(np.ptp(i[idx]), np.ptp(j[idx])) * link_ft
        keep[idx] = extent >= MIN_RUN_FT
    return keep


def _path(theta: np.ndarray, r: np.ndarray, weight: np.ndarray, ends: tuple, half: float = 0.35) -> np.ndarray:
    """The wall's rough range at each bearing: the cheapest path across the field that rests on raised returns, does
    not pass through any, and jumps only where many bearings agree (a notch in the wall, not a gap in the returns)."""
    lo, hi = RANGE_FT
    n = hi - lo
    up = np.zeros((len(BEARINGS), n))
    for k, a in enumerate(BEARINGS):
        d = np.abs(theta - a) <= half
        np.maximum.at(up[k], (r[d] - lo).astype(int), weight[d])
    passed = np.minimum(np.c_[np.zeros(len(BEARINGS)), np.cumsum(up, 1)[:, :-1]], 4)
    value = up - passed
    for k, pole in ((0, ends[0]), (-1, ends[1])):  # the wall meets the line at the pole
        if pole is not None:
            value[k, np.abs(np.arange(n) + lo + 0.5 - pole) > POLE_FT] = -99
    dist = np.abs(np.arange(n)[:, None] - np.arange(n)[None, :])
    step = np.where(dist <= 3, 0.09, 0.3) * dist
    best, back = value[0].copy(), []
    for k in range(1, len(BEARINGS)):
        # no jumps in the last three degrees: beside the poles the foul-side wall runs along the line
        edge = min(k, len(BEARINGS) - 1 - k) <= 6
        total = best[None, :] - (step if edge else np.minimum(step, 4.0))
        b = total.argmax(1)
        back.append(b)
        best = total[np.arange(n), b] + value[k]
    path = [int(best.argmax())]
    for b in back[::-1]:
        path.append(int(b[path[-1]]))
    return lo + np.array(path[::-1]) + 0.5


def trace(
    theta: np.ndarray, r: np.ndarray, ends: tuple = (None, None), bridge: tuple | None = None
) -> tuple[np.ndarray, np.ndarray]:
    """(range in feet, returns used) at each of BEARINGS: a robust straight line through the wall's nearest returns
    within 1 degree of the bearing (up to 4 where the survey is thin; `returns used` counts those within 1 degree, so 0
    marks a bridged stretch). `ends` are the foul poles' ranges where the survey shows them; `bridge` is a pair of
    bearings to draw straight across, where a reviewer saw the trace leave the wall. NaN where there is no wall to
    read."""
    ok = (np.abs(theta) <= EDGE) & (r >= RANGE_FT[0]) & (r < RANGE_FT[1])
    theta, r = theta[ok], r[ok]
    for side, pole in ((-1, ends[0]), (1, ends[1])):  # beside a pole, what stands well in front of it is foul-side wall
        if pole is not None:
            ok = (theta * side < 42.5) | (r > pole - 6)
            theta, r = theta[ok], r[ok]
    # returns 5 ft apart make a wall; up to 12 ft apart, a thin fence seen by a sparse survey (or two people); a lone
    # return is most likely a person or a screen
    weight = np.where(solid(theta, r, 5.0), 1.0, np.where(solid(theta, r, 12.0), 0.8, 0.15))
    path = _path(theta, r, weight, ends)
    on = np.abs(r - np.interp(theta, BEARINGS, path)) <= 5
    theta, r = theta[on], r[on]
    slot = np.round(theta / 0.25).astype(int)  # the face: the nearest return in each quarter degree
    order = np.lexsort((r, slot))
    first = order[np.r_[True, np.diff(slot[order]) > 0]] if len(order) else order
    theta, r = theta[first], r[first]
    out, used = np.full(len(BEARINGS), np.nan), np.zeros(len(BEARINGS), int)
    for k, (a, p) in enumerate(zip(BEARINGS, path, strict=False)):
        for span in (1.0, 2.0, 4.0) if abs(a) < EDGE else (2.0, 4.0):
            d = np.abs(theta - a) <= span
            if d.sum() >= 4:
                break
        near = theta[d] - a
        used[k] = (np.abs(near) <= 1).sum()
        # a stretch with no returns is bridged only between returns on both sides of it
        if d.sum() < 4 or (used[k] == 0 and abs(a) < EDGE and not (near.min() < 0 < near.max())):
            continue
        x, y = np.radians(theta[d] - a) * p, r[d]
        design, w = np.c_[np.ones_like(x), x], np.ones_like(x)
        for _ in range(6):  # least absolute deviations by reweighting
            c = np.linalg.lstsq(design * w[:, None], y * w, rcond=None)[0]
            w = 1 / np.sqrt(np.maximum(np.abs(y - design @ c), 0.3))
        out[k] = c[0]
    # a dent toward the plate narrower than MIN_RUN_FT is something standing against the wall: draw across it
    pad = np.pad(out, 6, mode="edge")
    wide = np.lib.stride_tricks.sliding_window_view(pad, 7)
    closed = np.fmin.reduce(np.lib.stride_tricks.sliding_window_view(np.fmax.reduce(wide, axis=1), 7), axis=1)
    out[closed - out > DENT_FT] = np.nan
    if bridge:
        out[(bridge[0] < BEARINGS) & (bridge[1] > BEARINGS)] = np.nan
    for k, pole in ((0, ends[0]), (-1, ends[1])):
        if pole is not None:  # the wall meets the line at the pole, which the survey shows better than the corner
            out[k], used[k] = pole, max(used[k], 1)
        elif not np.isfinite(out[k]):
            out[k] = out[1 if k == 0 else -2]
    # and so with short holes in the trace (a step in the wall, seen by few returns)
    x, y = out * np.sin(np.radians(BEARINGS)), out * np.cos(np.radians(BEARINGS))
    good = np.flatnonzero(np.isfinite(out))
    for a, b in itertools.pairwise(good):
        if b - a > 1 and (b - a <= MAX_HOLE_DEG * 2 or (bridge and BEARINGS[a] == bridge[0])):
            for k in range(a + 1, b):  # where the ray at this bearing meets the segment
                dx, dy, t = x[b] - x[a], y[b] - y[a], np.radians(BEARINGS[k])
                out[k] = (x[a] * dy - y[a] * dx) / (np.sin(t) * dy - np.cos(t) * dx)
                used[k] = 0
    return out, used


SCHEMA: dict[str, pl.DataType] = {
    "league": pl.Utf8,
    "venue_id": pl.Int64,
    "valid_from": pl.Int32,
    "valid_to": pl.Int32,
    "bearing_deg": pl.Float64,
    "distance_ft": pl.Float64,
    "x_ft": pl.Float64,
    "y_ft": pl.Float64,
    "returns": pl.Int32,
    "survey": pl.Utf8,
    "surveyed_on": pl.Date,
    "left_pole_ft": pl.Float64,
    "right_pole_ft": pl.Float64,
    "home_latitude": pl.Float64,
    "home_longitude": pl.Float64,
    "azimuth_deg": pl.Float64,
}
KEYS = ["venue_id", "valid_from", "bearing_deg"]
# A survey is used only if it agrees with the distances the park posts: a misplaced home plate or a trace that follows the
# wrong wall cannot match both lines and centre field at once.
MAX_MISS_FT = 6.0
MAX_BRIDGED = 0.15  # of the bearings may lie in stretches with no returns
CENTER_DEG = 5  # a posted centre-field distance is read this close to straightaway, unless the survey's row says else


def surveys() -> pl.DataFrame:
    """raw surveys with the season each one shows: a survey flown in November or December shows the season just played,
    one from January or later the season about to start (or under way)."""
    listed = pl.read_csv(ROOT / "curated" / "mlb_park_surveys.csv", infer_schema_length=0).select(
        pl.col("venue_id").cast(pl.Int32),
        "survey",
        pl.col("center_deg").cast(pl.Float64),
        "bridge",
        "rejected",
        first_season=pl.col("valid_from").cast(pl.Int32),
        season_shown=pl.col("season").cast(pl.Int32),
    )
    df = pl.read_parquet(RAW / "surveys.parquet").join(listed, on=["venue_id", "survey"], how="inner", validate="1:1")
    if df.height != listed.height:
        raise ValueError(f"{listed.height} surveys listed, {df.height} in raw/{NAME}/: run _mlb_lidar")
    return df.with_columns(season=pl.coalesce("season_shown", pl.col("flown").dt.year())).sort("venue_id", "survey")


def window(venue: pl.DataFrame, season: int) -> tuple[int, int]:
    """The run of seasons around `season` in which the venue keeps all seven of that season's posted distances."""
    fences = list(mlb.DISTANCES.values())
    rows = {r["season"]: tuple(r[c] for c in fences) for r in venue.iter_rows(named=True)}
    lo = hi = season
    while rows.get(lo - 1) == rows[season]:
        lo -= 1
    while rows.get(hi + 1) == rows[season]:
        hi += 1
    return lo, hi


def misses(distance: np.ndarray, posted: dict, center_deg: float) -> dict[str, float]:
    """Measured minus posted feet at the left-field line, centre field (the closest reading within CENTER_DEG of
    `center_deg`) and the right-field line."""
    mid = distance[np.abs(BEARINGS - center_deg) <= CENTER_DEG] - posted["center_ft"]
    return {
        "left_line": float(distance[0] - posted["left_line_ft"]),
        "center": float(mid[np.nanargmin(np.abs(mid))]) if np.isfinite(mid).any() else float("nan"),
        "right_line": float(distance[-1] - posted["right_line_ft"]),
    }


def measure() -> pl.DataFrame:
    """One row per survey: its trace, its season window and its misses against the posted distances."""
    returns = pl.read_parquet(RAW / "returns.parquet")
    parks = mlb.build()
    out = []
    for s in surveys().iter_rows(named=True):
        r = returns.filter((pl.col("venue_id") == s["venue_id"]) & (pl.col("survey") == s["survey"]))
        r = r.filter(pl.col("height_dft").is_between(WALL_FT[0] * 10, WALL_FT[1] * 10))
        distance, used = trace(
            r["bearing_cdeg"].to_numpy() / 100,
            r["range_dft"].to_numpy() / 10,
            (s["left_pole_ft"], s["right_pole_ft"]),
            tuple(map(float, s["bridge"].split(":"))) if s["bridge"] else None,
        )
        venue = parks.filter(pl.col("venue_id") == s["venue_id"])
        posted = venue.row(by_predicate=pl.col("season") == s["season"], named=True)
        lo, hi = window(venue, s["season"])
        lo = max(lo, s["first_season"] or lo)  # a wall move the posted distances miss
        out.append(
            {
                **s,
                "valid_from": lo,
                "valid_to": hi,
                "bearing_deg": BEARINGS.tolist(),
                "distance": distance.tolist(),
                "returns": used.tolist(),
                "bridged": float((used == 0).mean()),
                **misses(distance, posted, s["center_deg"] or 0.0),
            }
        )
    return pl.DataFrame(out).with_columns(
        ok=pl.max_horizontal(pl.col("left_line", "center", "right_line").abs().fill_nan(99)).le(MAX_MISS_FT)
        & (pl.col("bridged") <= MAX_BRIDGED)
        & pl.col("distance").list.eval(pl.element().is_not_nan()).list.all()
        & pl.col("rejected").is_null()
    )


def build() -> pl.DataFrame:
    """mlb_park_outlines: each venue's outlines from its accepted surveys, the densest where two cover the same seasons."""
    best = (
        measure().filter("ok").sort("returns_per_m2", descending=True).unique(["venue_id", "valid_from"], keep="first")
    )
    df = (
        best.with_columns(league=pl.lit("mlb"), surveyed_on="flown")
        .explode("bearing_deg", "distance", "returns", empty_as_null=False)
        .with_columns(distance_ft=pl.col("distance").round(1), t=pl.col("bearing_deg").radians())
        .with_columns(
            x_ft=(pl.col("distance_ft") * pl.col("t").sin()).round(1),
            y_ft=(pl.col("distance_ft") * pl.col("t").cos()).round(1),
        )
    )
    return df.select(pl.col(c).cast(t) for c, t in SCHEMA.items()).sort(KEYS)


def validate(df: pl.DataFrame) -> list[str]:
    """Problems with the table; an empty list means it meets the contract."""
    if dict(df.schema) != SCHEMA:
        return [f"schema {dict(df.schema)} != {SCHEMA}"]
    problems = []
    optional = {"surveyed_on", "left_pole_ft", "right_pole_ft"}
    problems += [f"{c}: {n} nulls" for c in SCHEMA if c not in optional and (n := df[c].null_count())]
    if df.select(KEYS).is_duplicated().any():
        problems.append(f"duplicate {KEYS}")
    for key, one in df.group_by("venue_id", "valid_from", maintain_order=True):
        if one["bearing_deg"].to_list() != BEARINGS.tolist():
            problems.append(f"{key}: bearings are not -45 to 45 by 0.5")
    lo, hi = mlb.FENCE_FT
    if n := df.filter(~pl.col("distance_ft").is_between(lo, hi)).height:
        problems.append(f"distance_ft: {n} values outside {lo}-{hi} ft")
    windows = df.select("venue_id", "valid_from", "valid_to").unique().sort("venue_id", "valid_from")
    late = windows.filter(pl.col("valid_from") <= pl.col("valid_to").shift(1).over("venue_id"))
    if late.height or windows.filter(pl.col("valid_to") < pl.col("valid_from")).height:
        problems.append(f"overlapping or empty season windows: {late.rows()}")
    return problems


def write(out_dir: Path) -> list[Path]:
    """Build, validate and write mlb_park_outlines.{parquet,csv} into out_dir."""
    df = build()
    if problems := validate(df):
        raise ValueError("mlb_park_outlines fails the contract:\n  " + "\n  ".join(problems))
    out_dir.mkdir(parents=True, exist_ok=True)
    files = [out_dir / f"{NAME}.parquet", out_dir / f"{NAME}.csv"]
    df.write_parquet(files[0])
    df.write_csv(files[1])
    n = df.select("venue_id", "valid_from").unique()
    print(f"{NAME}: {n.height} outlines of {n['venue_id'].n_unique()} parks", flush=True)
    return files


if __name__ == "__main__":
    write(ROOT / "review" / NAME)
