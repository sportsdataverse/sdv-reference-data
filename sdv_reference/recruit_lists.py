"""247Sports and On3 recruit lists, by recruiting class: the ids behind the recruit legs of {league}_player_aliases.

    uv run --frozen --with curl_cffi python -m sdv_reference.recruit_lists            # capture (manual, residential only)
    uv run --frozen --with curl_cffi python -m sdv_reference.recruit_lists --probe    # page 1 of one class per list
    uv run python -m sdv_reference.build cfb mbb                                      # offline: raw/ + curated/

Capture is NOT part of stage 10. Both hosts disallow crawling in robots.txt; the owner approved a one-off, low-rate
collection of their recruit ids on 2026-12-22. So it is run by hand, from a residential machine: the paged class lists
(no player page), one request at a time, DELAY seconds apart. A class already in raw/ is skipped, so a stopped run
resumes; any answer but a 200 stops it. Kept per recruit: the ids, name, position and committed school.

- `on3_recruits_{class}.csv.gz`: On3's industry list, the same columns as the football snapshots stage 10 makes;
- `sports247_recruits_{class}.csv.gz`: 247Sports' own list, for the classes where On3's list stops carrying the
  247 link (2022 on), and the recruits On3 does not list.
"""

from __future__ import annotations

import os
import sys
import time

import polars as pl

from sdv_reference import player_aliases as pa

DELAY = float(os.environ.get("SDV_REF_RECRUIT_DELAY", "2"))
LIST_247 = "https://ipa.247sports.com/rdb/v1/recruits/"
SITE_247 = "https://247sports.com/"
#: (source, league) -> (the site's sport key, recruiting classes). 1 = football, 2 = men's basketball on both sites
LISTS = {
    ("on3", "mbb"): (2, range(2014, 2027)),
    ("sports247", "cfb"): (1, range(2022, 2027)),
    ("sports247", "mbb"): (2, range(2022, 2027)),
}
PAGE = {"on3": 250, "sports247": 100}


def _rows_247(item: dict) -> dict:
    """One 247Sports recruit -> its id, name, position and school (signed, else committed)."""
    school = item.get("signedInstitution") or item.get("committedInstitution") or {}
    return {"sports247_player_id": item.get("key"),
            "name": " ".join(x.strip() for x in (item.get("firstName"), item.get("lastName")) if x and x.strip()) or None,
            "position": item.get("primaryPosition"), "institution_key": school.get("institutionKey"),
            "institution_name": school.get("name")}  # fmt: skip


#: source -> (url, the list's key in the body, row parser, the id column)
SOURCES = {
    "on3": (pa.ON3_LIST, "list", pa._on3_rows, "on3_person_key"),
    "sports247": (LIST_247, "players", _rows_247, "sports247_player_id"),
}


def _session():
    """A browser-like session: the 247 edge refuses plain requests."""
    from curl_cffi import requests as creq

    return creq.Session(impersonate="chrome", timeout=60)


def _guest_token(session) -> str:
    """The token 247Sports' home page gives every visitor as a cookie; its lists refuse a request without one. Never
    printed."""
    if not session.cookies.get("JWT"):
        session.get(SITE_247)
        time.sleep(max(DELAY, 1.0))
    token = session.cookies.get("JWT")
    if not token:
        raise RuntimeError("247sports.com gave no guest token; stopped")
    return token


def _page(session, source: str, sport: int, year: int, page: int, size: int) -> dict:
    params = {"sportKey": sport, "year": year, "page": page, ("limit" if source == "on3" else "pagesize"): size}
    headers = {"Accept": "application/json"}
    if source == "sports247":
        headers |= {"Referer": SITE_247, "Origin": SITE_247.rstrip("/"), "Authorization": f"Bearer {_guest_token(session)}"}
    r = session.get(SOURCES[source][0], params=params, headers=headers)
    if r.status_code != 200:
        raise RuntimeError(f"{source} sportKey={sport} year={year} page={page}: HTTP {r.status_code}; stopped")
    return r.json()


def class_list(session, source: str, sport: int, year: int) -> pl.DataFrame:
    """Every recruit of one class, one row per id."""
    _, key, parse, id_col = SOURCES[source]
    rows, page, pages = [], 1, 1
    while page <= pages:
        body = _page(session, source, sport, year, page, PAGE[source])
        pages, count = body["pagination"]["pageCount"], body["pagination"]["count"]
        rows += [parse(x) for x in body[key]]
        page += 1
        time.sleep(max(DELAY, 1.0))
    df = pl.DataFrame(rows, schema={k: pl.Utf8 for k in parse({})}, strict=False).unique()
    # the lists are live and a tie in their order can repeat a recruit on two pages and skip another
    if len(rows) != count or df[id_col].n_unique() != count:
        print(f"  {source} {year}: {count} listed, {len(rows)} rows, {df[id_col].n_unique()} ids", flush=True)
    assert len(rows) == count and df[id_col].n_unique() >= 0.99 * count, f"{source} {year}: the list shifted between pages"
    assert df[id_col].is_not_null().all() and df[id_col].is_unique().all(), f"{source} {year}: a recruit twice or with no id"
    return df


def fetch(probe: bool = False) -> None:
    session, n = _session(), 0
    for (source, league), (sport, years) in LISTS.items():
        for year in reversed(years):
            if probe:
                b = _page(session, source, sport, year, 1, PAGE[source])
                p = b["pagination"]
                print(f"{source} {league} {year}: {p['count']} recruits, {p['pageCount']} pages, {len(b[SOURCES[source][1]])} on "
                      f"page 1; {SOURCES[source][2](b[SOURCES[source][1]][0])}", flush=True)  # fmt: skip
                time.sleep(max(DELAY, 1.0))
                break
            name = f"{source}_recruits_{year}.csv.gz"
            if (pa.RAW / league / name).exists():
                continue
            t = time.time()
            df = class_list(session, source, sport, year)
            pa._snapshot(league, name, df, f"{SOURCES[source][0]}?sportKey={sport}&year={year} (every page; one-off capture, "
                         "owner decision 2026-12-22; not part of stage 10)")  # fmt: skip
            n += 1
            print(f"{league}/{name}: {df.height} recruits in {time.time() - t:.0f} s", flush=True)
    print(f"done: {n} files written", flush=True)


if __name__ == "__main__":
    fetch(probe="--probe" in sys.argv[1:])
