# Runbook

`scripts/run_pipeline.sh [league ...]` runs every stage in order (all leagues when none are named).
A "league" here is any name `sdv_reference.build.available()` lists: the ten leagues, plus `mlb_parks`
(`sdv_reference/parks/mlb.py`, published to its own tag `mlb_parks`, not `{league}_groups`), `espn_venues`
(`sdv_reference/venues/espn.py`, published to the tag `venues`) and `mbb_crosswalk` /
`wbb_crosswalk` / `cfb_crosswalk` (`sdv_reference/crosswalks/`, tags of the same names; `cfb_crosswalk` uploads only its
own `cfb_espn_team_crosswalk.*` beside cfbfastR-cfb-data's assets; stage 30 also republishes one whenever its league
changed, since its conference columns come from the league's groups).

| Stage | Script | Frequency | Idempotency | Typical duration |
|---|---|---|---|---|
| 10 | `scripts/pipeline/10_fetch_sources.sh [league ...]` | weekly (see [Cadence](#cadence)); any time a season starts | refreshes only the newest seasons in `raw/{league}/` ([Refresh window](#refresh-window)); an unchanged source rewrites the same bytes; commit what changes | ~2 min for NHL + NBA; ~15 min for all leagues (~650 ESPN requests at ~1 req/s) |
| 20 | `scripts/pipeline/20_build_tables.sh [league ...]` | after every stage 10, and after any `curated/` change | offline, from `raw/` + `curated/` (same tables every run); refuses tables that fail `CONTRACT.md` | ~10 s for all leagues |
| 25 | `scripts/pipeline/25_commit_raw.sh` | after every stage 20 | exits 3 (clean stop, nothing to publish) when `raw/` is unchanged; otherwise runs `uv run pytest -q`, commits `raw/` to `main`, and writes `build/.changed_leagues` | ~1 min |
| 30 | `scripts/pipeline/30_publish_releases.sh [league ...]` | after stage 25 lands a change | uploads only the assets whose sha256 differs from the release's digest (`--clobber`); creates `{league}_groups` (or `mlb_parks`) once; with no arguments, only the leagues in `build/.changed_leagues` | ~1 min per league |

Stage 10 changes committed data; stage 25 lands it and stage 30 republishes only the leagues it changed. Run stages
individually when you only need to rebuild or republish.

## Refresh window

Every `fetch()` sends its per-season sources through `sdv_reference/refresh.py`:
- seasons already in `raw/` are kept;
- only the newest `SDV_REF_REFRESH_SEASONS` (default 2) seasons in `raw/` are fetched again, plus any season newer
  than `raw/`, up to the league's current season (`current_season()`: the calendar year, or next year from July for
  the ending-year leagues);
- a season the source doesn't have yet comes back empty and stays absent, with no error:
  - ESPN answers an unknown season with an empty group list;
  - the NHL lists a season in `standings-season` before it has standings;
  - the MLB Stats API returns no teams.
- a season missing from `raw/` that is older than the window is a gap in the source (ESPN has no NHL groups for
  1974-92), so it is never re-probed.

The published crosswalk releases (`{nba,wnba,mbb,wbb,cfb}_crosswalk`, read by team and player aliases) don't use
the window, because a release can be backfilled: the 2026-11-13 MBB 2004-24 and WBB 2007-13 / 2023-24 player
crosswalks were older than the window and never reached `raw/`. Instead, one GitHub API call per tag lists every
`{stem}_{season}.parquet` with its sha256 digest (`refresh.release_assets`), and a season is downloaded when it is
new or its digest differs from `raw/{team,player}_aliases/{league}/release_digests.json`, at any age. A run where
nothing was re-uploaded downloads nothing. The call is anonymous unless `$GITHUB_TOKEN` / `$GH_TOKEN` is set; a full
stage 10 makes 11 of them (cfb has three stems), under the 60/hour anonymous limit. To re-download every season,
delete the league's `release_digests.json`.

Overrides:
- `SDV_REF_REFRESH_SEASONS=1` halves the ESPN load, e.g. for an extra run on a season's opening week.
- `SDV_REF_REFRESH_SEASONS=200` re-walks everything (about 11,300 ESPN requests; only through `$SDV_API_PROXY`).

Snapshots keep no fetch timestamps and no in-season counters, so a weekly run shows a diff only when membership,
names or ids change. Specifically:
- NHL `gamesPlayed` is dropped.
- nflverse `games.csv` is cut to `game_id, season, away_team, home_team, div_game`.
- NBA/WNBA stats standings keep only the identity columns.
- Standings lists are sorted by team.

## Requests per stage-10 run with `raw/` already populated

"After" is measured: every HTTP request was counted (a `requests.Session.request` counter on `PYTHONPATH`) during real
stage-10 runs on 2026-09-27. "Before" is origin/main at `8a7872b`, computed from its code against the committed `raw/`.
The same computation predicted every measured "after" figure exactly.

| League | Sources | Before | After (window 2) |
|---|---|---|---|
| cfb | CFBD conferences + affiliations (all seasons, 1 call each); ESPN FBS/FCS tree; cfbfastR-cfb-data teams (local) | 2 (ESPN copied from the 2026-09-26 research cache: never refreshed, fails if that cache is gone) | 128: CFBD 2, ESPN 126 (2025-26) |
| mbb | ESPN D-I tree + site.web standings; sdv-py crosswalks (local git) | 0 (skip-if-exists: 2026-27 never refreshed; ceiling hardcoded at 2027) | 134 (2026-27) |
| wbb | same as mbb | 0 (same) | 134 (2026-27) |
| nfl | nflverse `games.csv` (all seasons, 1 call); ESPN tree + team objects | 55: GitHub 1, ESPN 54 (2026 only; ceiling hardcoded at 2026) | 109: GitHub 1, ESPN 108 (2025-26) |
| nba | stats.nba.com standings (local hoopR-nba-stats-raw copy); ESPN tree | 36 (2026-27; ceiling hardcoded at 2027) | 36 (2026-27) |
| wnba | stats.wnba.com standings (local wehoop copy); ESPN tree + team objects | 23 (2026 only; ceiling hardcoded at 2026) | 43 (2025-26) |
| mlb | MLB Stats API teams/leagues/divisions; ESPN tree | 344: Stats API 310 (every season 1901-2026), ESPN 34 | 40: Stats API 6, ESPN 34 |
| nhl | NHL web standings; NHL stats REST (all seasons, 1 call each x2); ESPN tree | 206: web 109 (every season), REST 2, ESPN 95 (26 + 69 empty re-probes of seasons ESPN lacks) | 31: web 3, REST 2, ESPN 26 |
| ncaa_baseball | baseballr-data `ncaa_team_lookup.parquet` (local) | 0 | 0 |
| ncaa_softball | softballR-data `ncaa_team_info.RDS` (local, Rscript); ESPN core college-softball tree, 2026+ (cross-check only) | 0 | 24 (ESPN, 2026) |
| mlb_parks | MLB Stats API `venues` with fieldInfo, one call per season 2001+ (http, no proxy) | n/a (new) | 2 (2025-26); a first fetch is 26 |
| espn_venues | the ESPN schedule releases (one parquet per league-season, refresh window), ESPN's scoreboard by month for the NFL and NHL (`site.web.api.espn.com`; the droplet is refused by `site.api`), ESPN core venue API for unnamed ids, Census Gazetteer (only cities not tried before), Wikidata (only when missing or `SDV_REF_VENUES_WIKIDATA=1`), USGS EPQS (only new points, 8 at a time), Terrain Tiles on AWS abroad | n/a (new) | 10 schedule files, 34 scoreboard months + a few lookups; a first fetch is ~130 files, ~230 scoreboard months, ~1,400 EPQS points (~45 min) |
| **all** | | **666**, 242 of them ESPN; new seasons need code edits in 5 leagues | **657** (mlb_parks 2), 641 of them ESPN; new seasons arrive by themselves |

Verified 2026-09-27:
- NHL + NBA were fetched twice in a row: 67 requests each run, and `git status raw/` was clean after the second.
- mbb's second run was byte-identical.
- Every league refreshed once, and all 10 builds are table-equal to origin/main's.
- The only first-run diffs are the one-time format changes above.

After the change there are more ESPN requests than before, because cfb, mbb and wbb now refresh their current seasons
and nfl/wnba refresh two seasons, not one. The number is bounded by the window, not the history. A full ESPN re-walk
of every season in `raw/` is about 11,300 requests.

## Ballpark outlines

`mlb_park_outlines` (CONTRACT.md) is part of `mlb_parks`: stage 20 builds it and stage 30 uploads it beside
`mlb_park_dimensions`. Its surveys are measured by hand, in no stage.

- Look at it alone: `uv run python -m sdv_reference.parks._mlb_outlines` writes `review/mlb_park_outlines/` (git-ignored).
- Add or re-measure a survey: add its row to `curated/mlb_park_surveys.csv`, then
  `uv run --group lidar python -m sdv_reference.parks._mlb_lidar <venue_id>` (5-10 s a survey from AWS; a rockyweb tile is
  up to 180 MB and is kept in `review/lidar_tiles/`). Land the changed `raw/mlb_park_outlines/` with a PR, from
  another worktree: stage 25 refuses to run while it is uncommitted. New surveys: https://apps.nationalmap.gov/lidar-explorer/, dataset
  "Lidar Point Cloud (LPC)".
- The row's columns: `season` when the file has no date or predates the park's MLB seasons; `latitude`, `longitude`,
  `azimuth` when the table's are wrong; `center_deg` when the posted centre-field distance is read off to one side; `bridge` (`from:to`, degrees) for a stretch to draw straight
  across; `rejected`, a reason not to use it.
- A wall move the posted distances miss goes in `curated/mlb_park_overrides.csv`, which also ends the outline's seasons.

## Wall heights: tried, not kept

The outline surveys also show the tops of the walls, so `sdv_reference/parks/_mlb_walls.py` measures the wall's height every
half degree. The rule for keeping the heights was committed before any park but the two pilots (Fenway Park and Dodger
Stadium) was measured: across the stretches of wall whose height the club or the league states on mlb.com, the median
miss is at most 1 ft and at least 90% are within 1.5 ft. **The result (2026-12-31) fails it**: over 34 stretches of 15 parks
(three of the parks in two surveys) the median miss is 0.4 ft, but only 26 (76%) are within 1.5 ft. No heights are kept,
for any park, and no table has them.

| park | survey | directions with a height | measured minus stated, ft | park's own test |
|---|---|---|---|---|
| Fenway Park (pilot) | 2013 | 66% | +0.6, -0.1, -0.6, -0.4 | too few directions |
| Dodger Stadium (pilot) | 2023 | 98% | +0.2 | passes |
| Angel Stadium | 2018 | 82% | -0.4, -1.3 | passes |
| Camden Yards | 2014 | 96% | -0.3 | passes |
| Camden Yards | 2024 | 93% | -0.5 | passes |
| Progressive Field | 2019 | 94% | **+2.2**, -0.1, -0.1 | fails |
| Kauffman Stadium | 2020 | 64% | -0.4 | too few directions |
| Wrigley Field | 2017 | 85% | **-3.2**, +0.3, **-3.0** | fails |
| Coors Field | 2013 | 88% | 0.0 | passes |
| PNC Park | 2020 | 82% | -1.0, -0.1, -0.3 | passes |
| T-Mobile Park | 2021 | 79% | -0.2 | passes |
| Minute Maid Park | 2018 | 44% | **-2.3** | fails |
| Comerica Park | 2017 | 90% | **+5.0**, -0.1 | fails |
| Oracle Park | 2010 | 59% | -1.4, **-1.6** | fails |
| Oracle Park | 2023 | 91% | -0.9, -1.2 | passes |
| Great American Ball Park | 2022, Ohio | 87% | -0.5, -0.2, -0.2 | passes |
| Great American Ball Park | 2022, Kentucky | 86% | -0.4, -0.2, -0.2 | passes |
| Citizens Bank Park | 2015 | 97% | **-1.7**, +0.1, **-2.2** | fails |
| Target Field | 2022 | 46% | +1.2 | too few directions |
| Yankee Stadium | 2014 | 82% | 0.0 | passes |

Misses run from left field to right. The stated heights, their pages and the bearings each covers are in
`tests/test_mlb_park_walls.py`; they are a check, never an input. Guaranteed Rate Field, Truist Park, Nationals Park and
Sutter Health Park were measured but have no stated height to check.

What the numbers do and don't say:

- The laser repeats itself: two surveys of one unchanged park differ by a median of 0.2 ft (Dodger Stadium) and 0.1 ft
  (Great American Ball Park), and Camden Yards' left field reads 6.8 ft before its 2022 rebuild and 12.5 after.
- So some misses may lie in the check, not the laser. Comerica's page gives 8.5 ft for center and 13 ft for right-center,
  and the survey reads 13.4 through dead center; a railing or a mesh top could explain others. None of that was verified, and it
  is hindsight: the bearings were set beforehand and stay. No one correction would rescue the result, which needs 31 of 34.
- A height is of the structure, not the home-run line, which can be painted lower (Angel Stadium's right field: 8 ft on
  an 18 ft wall). At Target Field the trace also reads 41 ft, which may be the stands overhanging the wall.
- A height holds for the survey's date only: Coors Field raised two walls in 2016 without changing a posted distance.

To try again: fix a new rule and better checks first (each stated height with the bearings it covers), then
`uv run --group lidar python -m sdv_reference.parks._mlb_lidar --walls` (about 10 minutes from AWS, plus one 53 MB
rockyweb tile) and `uv run pytest tests/test_mlb_park_walls.py`, whose last test then runs.

## Cadence

- **Stage 10, weekly, all leagues.** With the window, an off-season run costs ~15 minutes, and its diff is empty
  unless a source changed. In-season it catches mid-season realignment fixes and each new season on its own. New
  seasons appear when their source creates them:
  - CFB: once CFBD has a spell in the new season
  - NFL/ESPN: late summer
  - NHL: opening night, early October
  - NBA: October (ESPN has 2026-27 already)
  - MBB/WBB: ESPN's new tree, around October
  - MLB: January (Stats API)
  - MLB parks: when the Stats API lists the season's venues (January); fence moves land in the two refreshed seasons
  - WNBA: spring
  - NCAA baseball/softball: when baseballr-data / softballR-data refresh their files
  - MBB/WBB crosswalks: a new season needs its stats.ncaa.org team list in sdv-py's `ncaa_teamids_{league}.csv` and its
    schedule (or season stats) pages in ncaa-{league}-hoops-raw (the org ids); stage 10 snapshots both from the local
    checkouts, without a request to stats.ncaa.org. A new ESPN school goes into `curated/ncaa_espn_teams.csv` by hand
  - Team aliases (`raw/team_aliases/{league}/`, run by stage 10 after each league's own fetch): the seasons
    of each published team crosswalk (`{nba,wnba,mbb,wbb,cfb}_crosswalk`; every season the release lists, downloaded
    again only when its digest changes: [Refresh window](#refresh-window)) and
    nfl-raw's `origin/main` player crosswalks ($SDV_NFL_RAW_CHECKOUT, default `/mnt/sdv_repos/nfl-raw`). Stage 25 counts
    a change there as the league's, so stage 30 republishes `{league}_groups`
  - Team directories (`raw/team_aliases/{sports247,on3,fox,yahoo,cbs}/`): **not stage 10**. A one-off capture, at most
    once a season, by hand from a residential machine (owner decision 2026-11-03: the Fox, CBS and 247 API hosts
    disallow crawling): `uv run --frozen --with curl_cffi python -m sdv_reference.team_directories [source ...]`. It
    makes 11 requests, one at a time, `$SDV_REF_DIRECTORY_DELAY` seconds apart (default 2, never under 1), and appends
    the capture with its date. Then stage 20; resolve new misses in `curated/team_directory_names.csv` (a spelling ->
    ESPN id) or `curated/team_directory_aliases.csv` (an id; a blank ESPN id marks a non-ESPN school)
  - Player aliases (`raw/player_aliases/{league}/`, run by stage 10 after team aliases): every published season of
    each player crosswalk (`{nba,wnba,mbb,wbb}_player_crosswalk`, `cfb_{players,rosters}_crosswalk`; new or
    re-uploaded seasons only, by digest), nfl-raw's
    `players_*.json`, and every `{lg}/xwalk/espn_athlete_id/*.json` and `{lg}/rosters/parquet/*.parquet` (name, hometown and high school, for
    the seasons that list them) on `origin/main` of the NCAA raw repos
    ($SDV_NCAA_MBB_HOOPS_RAW, $SDV_NCAA_WBB_HOOPS_RAW, $SDV_NCAA_MFB_FOOTBALL_RAW; defaults `/mnt/sdv_repos/<repo>`).
    No stats.ncaa.org request. Men's basketball recruit lists (`raw/player_aliases/mbb/on3_recruits_{class}.csv.gz`)
    are **not stage 10**: once a year, add the new class to `CLASSES` in `sdv_reference/recruit_lists.py` and run
    `uv run --frozen python -m sdv_reference.recruit_lists` by hand from a residential machine (a class already in raw/
    is skipped; delete its file to read it again). It reads On3 only, as an ordinary client, one request every 2
    seconds, and stops at the first refusal. Never collect from 247Sports.
    A build that fails the match-rate gate names the (league, source, season): find what the source lost
    (`{league}_player_aliases_rates.csv`, the unmatched CSV's reasons) and fix the leg; never lower a floor.
    When a season completes, add its floor row (one point under its measured rate) to `curated/player_match_floors.csv`
    in a PR
  - NCAA baseball / softball crosswalks: one ESPN request each (the college-baseball / -softball team list) per
    stage 10; the NCAA side is the league's snapshot, so each rebuilds whenever its league changes, and stage 30
    republishes the league when its crosswalk changes (the league's ESPN-keyed rows come from it). Softball works the
    same way with `ncaa_softball` in the paths below. A new unmatched school lands in
    `build/ncaa_baseball_crosswalk/ncaa_baseball_espn_unmatched.csv`; resolve it in `curated/ncaa_baseball_espn_aliases.csv`
- **Stage 20** after every stage 10, gated by `uv run pytest -q` (the realignment assertions).
- **Stage 30** only for leagues whose `raw/` changed (stage 25 records them); `curated/` edits go through a PR and are
  published by hand with `30_publish_releases.sh <league>`. Before 2026-10-12 republishing every league re-uploaded ~1,300 assets, which
  tripped GitHub's per-account upload limit (403 "API rate limit exceeded" even while `gh api rate_limit` shows quota).
  - Don't use build hashes to detect a change. Byte order is not stable across builds: rows that tie on the output sort
    keys (`cfb`/`ncaa_*` group_aliases) and the example list in the `nhl:nhl` notes vary run to run on the same `raw/`.
  - Use `git diff --quiet raw/ curated/` instead.

Proposed cron line (not installed). It runs weekly on Mondays at 09:17 UTC; the droplet clock drifts, so keep it off
the hour:

```
17 9 * * 1 cd /mnt/sdv_repos/sdv-reference-data && mkdir -p logs && { git pull -q --ff-only && scripts/run_pipeline.sh; echo "EXIT=$?"; } >> logs/pipeline.log 2>&1
```

Watch it with `tail -f /mnt/sdv_repos/sdv-reference-data/logs/pipeline.log`; each stage logs `STAGE=… DURATION=… EXIT=…`.

A stage-10 failure (one league's source down or rate-limited, e.g. CFBD's 429 on 2026-11-09) no longer stops the run:
stage 10 puts the failed league's `raw/` (and its `raw/{team,player}_aliases/` dirs) back to the committed state,
stages 20-30 build and publish every league that did fetch in full, and the run exits with stage 10's code so the cron
alert fires.

The run's last lines say which way it went. `nothing to publish: raw/ unchanged upstream, run succeeded` is a quiet week
(`EXIT=0`). `nothing to publish, but stage 10 (fetch) failed: run fails with EXIT=1` is a real failure: the failed
leagues' `raw/` was reverted, which is why nothing changed, so read the `fetch failed:` line above it. A Decodo proxy
that refuses the run (a lapsed account answers `407 Proxy Authentication Required`, 2026-11-02 and 2026-11-23) no
longer fails every ESPN fetch: the first `ProxyError` switches that league's ESPN calls to direct, and the log says
`proxy unreachable (...)`. Renew the account when you see that line.

barttorvik.com refuses the droplet directly (`403 Forbidden`, 2026-11-25) but answers it through the decodo proxy and
answers a residential IP. So once a direct request fails, mbb's Torvik leg retries that season, and asks for the rest,
through `$SDV_API_PROXY` (the log says `direct request failed, retrying through $SDV_API_PROXY`). If that fails too, or
no proxy is set, it doesn't fail mbb's stage 10: the log says
`WARNING: torvik mbb {season}: barttorvik.com answered HTTP 403 [through $SDV_API_PROXY]; Torvik refresh skipped, keeping the committed ...`
and the leg builds from the committed `raw/player_aliases/mbb/torvik_*.csv.gz`. To refresh it by hand, run this with
`SDV_API_PROXY` set or from a residential box, then commit the changed `torvik_*.csv.gz` and `provenance.json`:

```bash
uv run python -c "from sdv_reference.player_aliases import _fetch_torvik; _fetch_torvik('mbb')"
```

Proposed in-season line (not installed): the NCAA raw repos rewrite each season's `{lg}/xwalk/espn_athlete_id/` every
night (03:00 / 03:30 droplet time), and the sdv-db nightly (10:00) re-ingests `{mbb,wbb}.ncaa_player_crosswalk` from
`{mbb,wbb}_player_aliases`. A daily mbb/wbb run between them keeps the current season's player aliases a day behind
the rosters instead of a week (~270 ESPN requests a day, the mbb/wbb trees). Monday is left to the weekly run:

```
47 8 * 1-4,11-12 0,2-6 cd /mnt/sdv_repos/sdv-reference-data && mkdir -p logs && ( git pull -q --ff-only && scripts/run_pipeline.sh mbb wbb; rc=$?; echo "EXIT=$rc"; exit $rc ) >> logs/pipeline.log 2>&1 || /mnt/sdv_repos/bin/cron_alert.sh sportsdataverse/sdv-reference-data ref-groups-hoops logs/pipeline.log
```

### Landing `raw/` changes

Raw snapshots are data, so they follow the org rule for data repos and land on `main` directly; code and `curated/`
changes go through PRs. Stage 25 is the gate: when `raw/` is unchanged it exits 3 and `run_pipeline.sh` stops cleanly
before publishing. Otherwise it runs `uv run pytest -q` (the realignment assertions), commits only `raw/` as
`chore(raw): refresh source snapshots YYYY-MM-DD (<leagues>)`, rebases on `origin/main`, pushes, and hands the changed
leagues to stage 30. Stage 20's `validate()` has already refused any table that breaks `CONTRACT.md`.
