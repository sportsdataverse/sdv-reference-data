"""On3 men's basketball recruit lists, by recruiting class: the ids behind the recruit legs of mbb_player_aliases.

    uv run --frozen python -m sdv_reference.recruit_lists            # capture (manual)
    uv run --frozen python -m sdv_reference.recruit_lists --probe    # page 1 of the newest class
    uv run python -m sdv_reference.build mbb                         # offline: raw/ + curated/

Capture is NOT part of stage 10: it is run by hand. It reads the paged class lists (no player page) with the same
plain client and User-Agent as stage 10's football lists, one request at a time, DELAY seconds apart. A class already
in raw/ is skipped, so a stopped run resumes; any answer but a 200 stops it. Same columns as the football snapshots;
the 247Sports id is the one On3's own list links to. 247Sports itself is not read: it refuses plain requests.
"""

from __future__ import annotations

import os
import sys
import time

import polars as pl
import requests

from sdv_reference import player_aliases as pa

DELAY = float(os.environ.get("SDV_REF_RECRUIT_DELAY", "2"))
LEAGUE = "mbb"
CLASSES = range(2014, 2027)
PAGE = 250
RECHECK_PAGE = 100  # another page size moves every page break, so a recruit lost at a break shows up


def _page(session, year: int, page: int, limit: int = PAGE) -> dict:
    params = {"sportKey": pa.RECRUIT_SPORT[LEAGUE], "year": year, "page": page, "limit": limit}
    r = session.get(pa.ON3_LIST, params=params, headers={**pa.UA, "Accept": "application/json"}, timeout=120)
    if r.status_code != 200:
        raise RuntimeError(f"on3 {LEAGUE} year={year} page={page}: HTTP {r.status_code}; stopped")
    return r.json()


def _read(session, year: int, limit: int = PAGE) -> tuple[list[dict], int]:
    """Every page of one class, and the number of recruits On3 says it has."""
    rows, page, pages = [], 1, 1
    while page <= pages:
        body = _page(session, year, page, limit)
        pages, count = body["pagination"]["pageCount"], body["pagination"]["count"]
        rows += [pa._on3_rows(x) for x in body["list"]]
        page += 1
        time.sleep(max(DELAY, 1.0))
    return rows, count


def class_list(session, year: int) -> pl.DataFrame:
    """Every recruit of one class, one row per On3 person. A list shorter than On3's own count is kept only when a
    second read with other page breaks returns the same recruits: then On3 counts someone it does not list."""
    rows, count = _read(session, year)
    if len(rows) != count:
        again, count2 = _read(session, year, RECHECK_PAGE)
        ids, ids2 = ({r["on3_person_key"] for r in x} for x in (rows, again))
        print(f"  on3 {year}: {count} counted, {len(rows)} listed; read again: {count2} counted, {len(again)} listed, "
              f"{len(ids ^ ids2)} recruits differ", flush=True)  # fmt: skip
        assert count2 == count and len(again) == len(rows) and ids == ids2, f"on3 {year}: shifted between reads"
        assert 0.99 * count <= len(rows) < count, f"on3 {year}: {len(rows)} rows for {count}"
    df = pl.DataFrame(rows, schema={k: pl.Utf8 for k in pa._on3_rows({})}, strict=False)
    ids = df["on3_person_key"]
    # the lists are live: a tie in their order can repeat a recruit on two pages and skip another
    assert ids.is_not_null().all() and ids.is_unique().all(), f"on3 {year}: a recruit twice or with no id"
    return df


def fetch(probe: bool = False) -> None:
    session, n = requests.Session(), 0
    if probe:
        b = _page(session, CLASSES[-1], 1)
        p = b["pagination"]
        print(f"on3 {LEAGUE} {CLASSES[-1]}: {p['count']} recruits, {p['pageCount']} pages; {pa._on3_rows(b['list'][0])}", flush=True)
        return
    for year in reversed(CLASSES):
        name = f"on3_recruits_{year}.csv.gz"
        if (pa.RAW / LEAGUE / name).exists():
            continue
        df = class_list(session, year)
        pa._snapshot(LEAGUE, name, df, f"{pa.ON3_LIST}?sportKey={pa.RECRUIT_SPORT[LEAGUE]}&year={year} (every page; "
                     "captured by hand, not part of stage 10)")  # fmt: skip
        n += 1
        print(f"{LEAGUE}/{name}: {df.height} recruits", flush=True)
    print(f"done: {n} files written", flush=True)


if __name__ == "__main__":
    fetch(probe="--probe" in sys.argv[1:])
