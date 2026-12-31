"""Reduce USGS 3DEP lidar surveys of MLB parks to the two small snapshots _mlb_outlines.py reads.

uv run --group lidar python -m sdv_reference.parks._mlb_lidar [venue_id ...]   # network, about 5 s per survey

curated/mlb_park_surveys.csv lists the surveys. `ept:NAME` is a USGS survey in the public Entwine store on AWS
(s3://usgs-lidar-public), read by octree node, so a park costs 5-60 MB; `laz:PROJECT/FILE.laz` (several with `|`) is a
tile on rockyweb.usgs.gov, for surveys not yet in that store. Both are US government work in the public domain.

For each survey: crop to the park, convert to true feet, take the field's height as level zero, fit home plate and the
second-base direction, then write

raw/mlb_park_outlines/returns.parquet   returns 2.5-120 ft above the field, 230-480 ft out, nearest per 0.25 degree x 1 ft
raw/mlb_park_outlines/infields.parquet  mean laser brightness on a 2 ft grid over the infield
raw/mlb_park_outlines/surveys.parquet   the fitted frame, and when the survey was flown

With --walls, after the outlines are traced, it reads the accepted surveys again for the wall's top. That is a study whose
heights did not pass (_mlb_walls.py), so its output is not committed:

review/mlb_park_wall_heights/walls.parquet  every return from 2 ft before to 5 ft behind the wall, height above the track

The frame comes from the ground itself: grass and dirt reflect the laser differently, so the infield's regulation shapes
(95 ft arc, 13 ft home circle, 9 ft mound, 90 ft grass square) are fitted to the brightness, and the direction is then
turned to put the foul poles, where the survey shows them, on the foul lines. Published distances are never read.
"""

from __future__ import annotations

import datetime as dt
import io
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import polars as pl
import requests

from sdv_reference.parks._mlb_outlines import (
    BEARINGS,
    EDGE,
    FRAME_KEYS,
    INFIELD_STEP,
    RAW,
    ROOT,
    dirt,
    frame,
    infield_score,
    measure,
    poles,
    template_mask,
)
from sdv_reference.parks._mlb_walls import BEHIND_FT, MIN_TOP_FT, WALL_GAP_FT, WALLS

SURVEYS = ROOT / "curated" / "mlb_park_surveys.csv"
EPT = "https://s3-us-west-2.amazonaws.com/usgs-lidar-public"
LAZ = "https://rockyweb.usgs.gov/vdelivery/Datasets/Staged/Elevation/LPC/Projects"
FT = 0.3048
SURVEY_SCHEMA = {
    "venue_id": pl.Int32,
    "survey": pl.Utf8,
    "flown": pl.Date,
    "home_latitude": pl.Float64,
    "home_longitude": pl.Float64,
    "azimuth_deg": pl.Float64,
    "infield_score": pl.Float64,
    "returns_per_m2": pl.Float64,
    FRAME_KEYS[0]: pl.Float64,
    FRAME_KEYS[1]: pl.Float64,
}
HALF_M = 230  # half the side of the crop around the park


def _get(s: requests.Session, url: str) -> bytes:
    """The body, with patience: rockyweb answers a burst with 429, or with a 200 "please wait" page for the file."""
    for attempt in range(8):
        try:
            r = s.get(url, timeout=300)
            if r.status_code == 429 or r.status_code >= 500 or (url.endswith(".laz") and r.content[:4] != b"LASF"):
                raise requests.ConnectionError(f"{url}: HTTP {r.status_code}, not the file")
            r.raise_for_status()
            return r.content
        except (requests.ConnectionError, requests.Timeout) as e:
            err = e
            time.sleep(min(5 * 2**attempt, 120))
    raise err


def _tile(s: requests.Session, path: str) -> bytes:
    """A rockyweb tile, kept in review/lidar_tiles/ (not committed): they run to 180 MB and the server is slow."""
    f = ROOT / "review" / "lidar_tiles" / path.rsplit("/", 1)[-1]
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        part = f.with_suffix(".part")  # a write cut short must not pass for the tile on the next run
        part.write_bytes(_get(s, f"{LAZ}/{path}"))
        part.replace(f)
    return f.read_bytes()


def _columns(las, ok: np.ndarray, x: np.ndarray, y: np.ndarray, z_unit: float = 1.0) -> np.ndarray:
    return np.c_[
        x[ok],
        y[ok],
        np.asarray(las.z)[ok] * z_unit,
        np.asarray(las.intensity)[ok],
        np.asarray(las.gps_time)[ok],
        np.asarray(las.return_number)[ok],
    ]


def crop(source: str, lon: float, lat: float) -> np.ndarray:
    """Every return within HALF_M of (lon, lat): x and y in web-mercator metres divided by cos(lat), z in metres,
    intensity, gps time, return number."""
    import laspy
    from pyproj import Transformer

    s = requests.Session()
    s.mount("https://", requests.adapters.HTTPAdapter(pool_maxsize=12, max_retries=4))
    to_merc = Transformer.from_crs(4326, 3857, always_xy=True).transform
    cx, cy = to_merc(lon, lat)
    k = 1 / np.cos(np.radians(lat))
    kind, _, where = source.partition(":")
    if kind == "laz":
        parts = []
        for path in where.split("|"):
            las = laspy.read(io.BytesIO(_tile(s, path)))
            crs = las.header.parse_crs()
            subs = crs.sub_crs_list if crs.is_compound else [crs]
            z_unit = subs[1].axis_info[0].unit_conversion_factor if len(subs) > 1 else 1.0
            unit = subs[0].axis_info[0].unit_conversion_factor
            x0, y0 = Transformer.from_crs(4326, subs[0], always_xy=True).transform(lon, lat)
            near = (np.abs(las.x - x0) < 1.5 * HALF_M / unit) & (np.abs(las.y - y0) < 1.5 * HALF_M / unit)
            las = las[near]
            mx, my = to_merc(
                *Transformer.from_crs(subs[0], 4326, always_xy=True).transform(np.asarray(las.x), np.asarray(las.y))
            )
            x, y = (mx - cx) / k, (my - cy) / k
            parts.append(_columns(las, (np.abs(x) < HALF_M) & (np.abs(y) < HALF_M), x, y, z_unit))
        return np.concatenate(parts)
    root = f"{EPT}/{where}"
    get_json = lambda u: s.get(u, timeout=60).json()  # noqa: E731
    b = get_json(f"{root}/ept.json")["bounds"]
    h, size = HALF_M * k, b[3] - b[0]
    tree = get_json(f"{root}/ept-hierarchy/0-0-0-0.json")
    keys, stack = [], ["0-0-0-0"]
    while stack:
        key = stack.pop()
        d, i, j, m = map(int, key.split("-"))
        w = size / 2**d
        x, y = b[0] + i * w, b[1] + j * w
        if key not in tree or not (x < cx + h and x + w > cx - h and y < cy + h and y + w > cy - h):
            continue
        if tree[key] == -1:  # the hierarchy continues in its own file
            tree.update(get_json(f"{root}/ept-hierarchy/{key}.json"))
        if tree[key]:
            keys.append(key)
        stack += [f"{d + 1}-{2 * i + p}-{2 * j + q}-{2 * m + r}" for p in (0, 1) for q in (0, 1) for r in (0, 1)]

    def node(key: str) -> np.ndarray:
        las = laspy.read(io.BytesIO(_get(s, f"{root}/ept-data/{key}.laz")))
        x, y = (np.asarray(las.x) - cx) / k, (np.asarray(las.y) - cy) / k
        return _columns(las, (np.abs(x) < HALF_M) & (np.abs(y) < HALF_M), x, y)

    with ThreadPoolExecutor(12) as pool:
        return np.concatenate(list(pool.map(node, keys)))


def to_feet(p: np.ndarray, lat: float) -> np.ndarray:
    """Ground feet: web mercator is a sphere's projection, 0.3% long or short of the ellipsoid (a foot at the wall)."""
    e2 = 0.00669437999014
    w = np.sqrt(1 - e2 * np.sin(np.radians(lat)) ** 2)
    out = p.copy()
    out[:, 0] *= 1 / w / FT
    out[:, 1] *= (1 - e2) / w**3 / FT
    out[:, 2] /= FT
    return out


def _brightness(p: np.ndarray, level: float) -> tuple[np.ndarray, np.ndarray]:
    """(xy, brightness) of the first returns near the field's level, each flight line put on one scale."""
    g = p[(np.abs(p[:, 2] - level) < 2.5) & (p[:, 5] == 1)]
    order = np.argsort(g[:, 4])
    line = np.empty(len(g), int)
    line[order] = np.r_[0, np.cumsum(np.diff(g[order, 4]) > 5)]
    out = np.full(len(g), np.nan)
    for i in np.unique(line):
        m = line == i
        if m.sum() >= 200:
            lo, mid, hi = np.percentile(g[m, 3], [10, 50, 90])
            out[m] = np.clip((g[m, 3] - mid) / max(hi - lo, 1), -1.5, 1.5)
    ok = ~np.isnan(out)
    return g[ok, :2], out[ok]


def _search(xy: np.ndarray, bright: np.ndarray, azimuth: float) -> tuple[float, float, float]:
    """The best home plate position on a 3 ft raster of the whole crop, for directions around `azimuth`."""
    from scipy.signal import fftconvolve

    step, n, m = 3.0, 400, 121
    i, j = ((xy.T + n * step / 2) / step).astype(int)
    ok = (i >= 0) & (i < n) & (j >= 0) & (j < n)
    total, count = np.zeros((n, n)), np.zeros((n, n))
    np.add.at(total, (j[ok], i[ok]), bright[ok] + 2)
    np.add.at(count, (j[ok], i[ok]), 1)
    g, has = np.where(count > 0, total / np.maximum(count, 1), 0), (count > 0) * 1.0
    k = (np.arange(m) - m // 2) * step
    grid = np.stack(np.meshgrid(k, k), -1).reshape(-1, 2)
    corr = lambda a, b: fftconvolve(a, b[::-1, ::-1], mode="same")  # noqa: E731
    best = (-2.0, 0.0, 0.0, 0.0)
    for t in np.arange(azimuth - 9, azimuth + 9.1, 3):
        u, w = frame(grid, (0, 0, t))
        mask = template_mask(u, w).reshape(m, m) * 1.0
        tmpl = dirt(u, w, 1.5).reshape(m, m) * mask
        num = np.maximum(corr(has, mask), 1)
        sg, st = corr(g, mask), corr(has, tmpl)
        cov = corr(g, tmpl) - sg * st / num
        var = np.maximum(corr(g * g, mask) - sg**2 / num, 1e-9) * np.maximum(corr(has, tmpl * tmpl) - st**2 / num, 1e-9)
        r = np.where(num > 0.6 * mask.sum(), -cov / np.sqrt(var), -1)
        jj, ii = np.unravel_index(r.argmax(), r.shape)
        best = max(best, (r[jj, ii], (ii + 0.5) * step - n * step / 2, (jj + 0.5) * step - n * step / 2, t))
    return best[1:]


def register(p: np.ndarray, level: float, azimuth: float) -> tuple[np.ndarray, float, list]:
    """((home x, home y, azimuth), infield score, poles): the park's frame in the survey, and how well it fits."""
    from scipy.optimize import minimize

    xy, bright = _brightness(p, level)
    at = np.array(_search(xy, bright, azimuth))
    near = np.hypot(*(xy - at[:2]).T) < 230
    xy, bright = xy[near], bright[near]
    pick = np.random.default_rng(0).permutation(len(xy))[:20000]
    xy, bright = xy[pick], bright[pick]

    def fit(q0: np.ndarray, turn: float | None) -> np.ndarray:
        free = 2 if turn is not None else 3
        full = lambda q: np.r_[q, turn] if turn is not None else q  # noqa: E731
        q = q0[:free]
        for soft in (2.0, 0.8):
            simplex = np.vstack([q, q + np.diag([2, 2, 1.5])[:free, :free]])
            q = minimize(
                lambda v: -infield_score(xy, bright, full(v), soft),
                q,
                method="Nelder-Mead",
                options={"initial_simplex": simplex, "xatol": 0.02, "fatol": 1e-5},
            ).x
        return full(q)

    at = fit(at, None)
    tall = p[p[:, 2] - level > 20]

    def see_poles() -> list:
        u, w = frame(tall[:, :2], at)
        return poles(np.degrees(np.arctan2(u, w)), np.hypot(u, w), tall[:, 2] - level)

    found = see_poles()
    for _ in range(2):  # turn to the poles, refit the plate, and measure the poles again from there
        if not any(found):
            break
        off = np.mean([f[0] - 45 * side for side, f in zip((-1, 1), found, strict=True) if f])
        at = fit(at, at[2] + off)
        found = see_poles()
    return at, infield_score(xy, bright, at, 0.8), found


def _level(p: np.ndarray) -> float:
    """The field's height: the largest flat thing here."""
    near = p[np.hypot(p[:, 0], p[:, 1]) < 200, 2]
    n, edge = np.histogram(near, bins=np.arange(near.min(), near.max() + 1, 0.5))
    return edge[n.argmax()] + 0.25


def _in_park(p: np.ndarray, at, level: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(bearing, range, height above the field) of every return, in the park's frame."""
    u, w = frame(p[:, :2], at)
    r, theta = np.hypot(u, w), np.degrees(np.arctan2(u, w))
    # the field is crowned and drains to the walls by up to 2 ft: fit it as a quadratic and measure heights from that
    basis = lambda a, b: np.c_[np.ones_like(a), a / 1e2, b / 1e2, a * a / 1e4, a * b / 1e4, b * b / 1e4]  # noqa: E731
    fld = (np.abs(p[:, 2] - level) < 2.5) & (r < 300) & (w > np.abs(u) * 0.9)
    a, z = basis(u[fld], w[fld]), p[fld, 2]
    ok = np.ones(len(z), bool)
    for _ in range(5):
        c = np.linalg.lstsq(a[ok], z[ok], rcond=None)[0]
        e = z - a @ c
        ok = np.abs(e) < max(0.25, 2.5 * e[ok].std())
    return theta, r, p[:, 2] - basis(u, w) @ c


def _scales(lat: float) -> tuple[float, float]:
    """Degrees east and north per foot at the plate, as to_feet() measures them."""
    e2 = 0.00669437999014
    s = np.sqrt(1 - e2 * np.sin(np.radians(lat)) ** 2)
    k = 1 / np.cos(np.radians(lat))
    return np.degrees(FT * s * k / 6378137), np.degrees(FT * s**3 / (1 - e2) / 6378137)


def _centre(survey: dict, park: dict) -> tuple[float, float]:
    return float(survey["longitude"] or park["longitude"]), float(survey["latitude"] or park["latitude"])


def reduce(survey: dict, park: dict) -> tuple[dict, pl.DataFrame, pl.DataFrame]:
    lon, lat = _centre(survey, park)
    p = to_feet(crop(survey["source"], lon, lat), lat)
    level = _level(p)
    at, score, found = register(p, level, float(survey["azimuth"] or park["azimuth_deg"]))
    theta, r, h = _in_park(p, at, level)
    m = (np.abs(theta) <= 48) & (r >= 230) & (r < 480) & (h > 2.5) & (h < 120)
    key = {"venue_id": int(survey["venue_id"]), "survey": survey["survey"]}
    returns = (
        pl.DataFrame({"bearing": theta[m], "range": r[m], "height": h[m]})
        .with_columns(b=(pl.col("bearing") * 4).floor(), f=pl.col("range").floor(), tall=pl.col("height") > 40)
        .sort("range")
        .group_by("b", "f", "tall", maintain_order=True)
        .agg(pl.col("bearing", "range", "height").first())
        .sort("b", "f", "tall")
        # 45 occupied feet past the first return is more than the trace can use
        .filter(pl.col("f").rank("dense").over("b") <= 45)
        .select(
            pl.lit(key["venue_id"], pl.Int32).alias("venue_id"),
            pl.lit(key["survey"]).alias("survey"),
            bearing_cdeg=(pl.col("bearing") * 100).round().cast(pl.Int16),
            range_dft=(pl.col("range") * 10).round().cast(pl.Int16),
            height_dft=(pl.col("height") * 10).round().cast(pl.Int16),
        )
    )
    xy, bright = _brightness(p, level)
    u, w = frame(xy, at)
    m = (np.abs(u) < 125) & (w > -30) & (w < 170)
    infield = (
        pl.DataFrame({"u": np.floor(u[m] / INFIELD_STEP), "w": np.floor(w[m] / INFIELD_STEP), "x": bright[m]})
        .group_by("u", "w")
        .agg(pl.col("x").mean())
        .sort("u", "w")
        .select(
            pl.lit(key["venue_id"], pl.Int32).alias("venue_id"),
            pl.lit(key["survey"]).alias("survey"),
            pl.col("u", "w").cast(pl.Int8),
            bright_pct=(pl.col("x") * 100).round().cast(pl.Int16),
        )
    )
    gps = np.median(p[:, 4])  # adjusted standard GPS time; older files count seconds of the week and carry no date
    flown = (dt.datetime(1980, 1, 6) + dt.timedelta(seconds=gps + 1e9)).date() if abs(gps) > 604800 else None
    east, north = _scales(lat)
    home_lon, home_lat = lon + at[0] * east, lat + at[1] * north
    row = {
        **key,
        "flown": flown,
        "home_latitude": round(float(home_lat), 7),
        "home_longitude": round(float(home_lon), 7),
        "azimuth_deg": round(float(at[2]) % 360, 2),
        "infield_score": round(float(score), 3),
        "returns_per_m2": round(len(p) / (2 * HALF_M) ** 2, 1),
        **{k_: (None if f is None else round(float(f[1]), 1)) for k_, f in zip(FRAME_KEYS, found, strict=False)},
    }
    return row, returns, infield


def wall_returns(survey: dict, park: dict, measured: dict) -> pl.DataFrame:
    """The returns on and just behind the traced wall, with their heights above the ground in front of it. `measured` is
    the survey's row of _mlb_outlines.measure(): the frame and the trace are the committed ones, not fitted again."""
    lon, lat = _centre(survey, park)
    p = to_feet(crop(survey["source"], lon, lat), lat)
    east, north = _scales(lat)
    at = (
        (measured["home_longitude"] - lon) / east,
        (measured["home_latitude"] - lat) / north,
        measured["azimuth_deg"],
    )
    theta, r, h = _in_park(p, at, _level(p))
    wall = np.array(measured["distance"])
    gap = r - np.interp(theta, BEARINGS, np.where(np.isfinite(wall), wall, 1e4))
    # the warning track in front of the wall is not on the field's curve: read it on the spot
    track = (gap > -15) & (gap < -3) & (np.abs(h) < 4)
    t, z = theta[track], h[track]
    ground = np.array([np.median(z[d]) if (d := np.abs(t - a) <= 1).sum() >= 5 else np.nan for a in BEARINGS])
    m = (np.abs(theta) <= EDGE) & (gap >= WALL_GAP_FT[0]) & (gap <= BEHIND_FT)
    height = h[m] - np.interp(theta[m], BEARINGS, ground)
    return (
        pl.DataFrame({"bearing": theta[m], "gap": gap[m], "height": height})
        .filter(pl.col("height").is_between(MIN_TOP_FT, 160))
        .select(
            pl.lit(measured["venue_id"], pl.Int32).alias("venue_id"),
            pl.lit(measured["survey"]).alias("survey"),
            bearing_cdeg=(pl.col("bearing") * 100).round().cast(pl.Int16),
            gap_dft=(pl.col("gap") * 10).round().cast(pl.Int16),
            height_dft=(pl.col("height") * 10).round().cast(pl.Int16),
        )
        .sort("bearing_cdeg", "gap_dft", "height_dft")
    )


def _merge(f: Path, new: pl.DataFrame, listed: pl.DataFrame) -> None:
    """Write one parquet file, keeping the other surveys in it and dropping those no longer listed."""
    keys = ["venue_id", "survey"]
    f.parent.mkdir(parents=True, exist_ok=True)
    if f.exists():
        old = pl.read_parquet(f).join(listed, on=keys, how="semi")
        new = pl.concat([old.join(new.select(keys).unique(), on=keys, how="anti"), new])
    new.sort(keys, maintain_order=True).write_parquet(f, compression_level=19)


def main(args: list[str]) -> None:
    from sdv_reference.parks import mlb

    only = [a for a in args if a != "--walls"]
    park = {r["venue_id"]: r for r in mlb.build().sort("season").iter_rows(named=True)}
    todo = pl.read_csv(SURVEYS, infer_schema_length=0)
    if only:
        todo = todo.filter(pl.col("venue_id").is_in(only))
    listed = pl.read_csv(SURVEYS, infer_schema_length=0).select(pl.col("venue_id").cast(pl.Int32), "survey")
    if "--walls" in args:  # after the outlines: only surveys whose outline is good enough to say where the wall is
        good = {(r["venue_id"], r["survey"]): r for r in measure().filter("ok").iter_rows(named=True)}
        for s in todo.iter_rows(named=True):
            if row := good.get((int(s["venue_id"]), s["survey"])):
                found = wall_returns(s, park[row["venue_id"]], row)
                print(row["venue_id"], row["survey"], found.height, flush=True)
                _merge(WALLS, found, listed)
        return
    for s in todo.iter_rows(named=True):
        row, returns, infield = reduce(s, park[int(s["venue_id"])])
        print(row, returns.height, flush=True)
        for name, out in (
            ("surveys", pl.DataFrame([row], schema=SURVEY_SCHEMA)),
            ("returns", returns),
            ("infields", infield),
        ):
            _merge(RAW / f"{name}.parquet", out, listed)


if __name__ == "__main__":
    main(sys.argv[1:])
