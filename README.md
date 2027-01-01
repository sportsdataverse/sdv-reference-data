# **sdv-reference-data** <a href='https://py.sportsdataverse.org'><img alt="sportsdataverse-py logo" src='https://raw.githubusercontent.com/sportsdataverse/sportsdataverse-py/main/docs/static/img/sdv-py-logo.png' align="right" width="20%" min-width="100px"/></a>

**Conferences, divisions, team names, ids and venues for SportsDataverse leagues, season by season.**

<!-- badges: start -->

[![License: CC BY 4.0](https://img.shields.io/badge/License-CC%20BY%204.0-blue.svg?style=for-the-badge)](https://github.com/sportsdataverse/sdv-reference-data/blob/main/LICENSE)
[![Contributors](https://img.shields.io/github/contributors/sportsdataverse/sdv-reference-data?style=for-the-badge)](https://github.com/sportsdataverse/sdv-reference-data/graphs/contributors)
[![GitHub stars](https://img.shields.io/github/stars/sportsdataverse/sdv-reference-data?logo=github&style=for-the-badge)](https://github.com/sportsdataverse/sdv-reference-data)
[![X Follow](https://img.shields.io/twitter/follow/SportsDataverse?color=blue&label=%40SportsDataverse&logo=x&style=for-the-badge)](https://x.com/SportsDataverse)

<!-- badges: end -->

This repository records what the leagues looked like in each season: which conference, division and subdivision each team
was in, what each group was called at the time, and every name and id that other sources use for it. It also builds the
tables of ballparks and venues.

The finished tables are published as releases on
[sportsdataverse-data](https://github.com/sportsdataverse/sportsdataverse-data/releases). The sources they were built from
are saved here, so a build needs no network.

## **Pipeline diagram**

```mermaid
flowchart LR
    S[league sites, ESPN,<br/>published crosswalks] -->|10 fetch| R[raw/]
    H[hand-checked rows<br/>with their sources] --> C[curated/]
    R -->|20 build| B[tables, checked<br/>against CONTRACT.md]
    C --> B
    B -->|30 publish| P[sportsdataverse-data releases]
```

## **What it produces**

| League | Seasons | Published as |
|---|---|---|
| College football | 1869–2026 | `cfb_groups` |
| Men's / women's college basketball | 2002–2027 | `mbb_groups`, `wbb_groups` |
| NFL | 1970–2026 | `nfl_groups` |
| NBA | 1971–2027 | `nba_groups` |
| WNBA | 1997–2026 | `wnba_groups` |
| MLB | 1901–2026 | `mlb_groups` |
| NHL | 1918–2027 | `nhl_groups` |
| Men's / women's D-I college hockey | 1999–2027 | `ncaa_mhockey_groups`, `ncaa_whockey_groups` |
| College baseball | 2010–2026 | `ncaa_baseball_groups` |
| College softball | 1982–2026 (2026 derived: see CONTRACT.md) | `ncaa_softball_groups` |
| Provider team ids and names (Fox, Yahoo, CBS, 247Sports, On3, KenPom, Torvik, NCAA, NBA / WNBA Stats, MLB, NHL, CFBD) keyed on the ESPN team id, NFL / CFB / NBA / WNBA / MBB / WBB / MLB / NHL | by source (CONTRACT.md) | `{league}_team_aliases` in `{league}_groups` |
| MLB park dimensions (venue × season) | 2001–2026 | `mlb_parks` |
| MLB outfield wall outlines (21 parks, by season window) | 2001–2026 | `mlb_parks` |
| ESPN venues: location, elevation, time zone (one row per venue; NBA, WNBA, MBB, WBB, NFL, NHL, CFB) | 2001–2027 | `venues` |
| NCAA school ↔ ESPN team, men's / women's college basketball | 2009-10–2026-27 | `mbb_crosswalk`, `wbb_crosswalk` |
| ESPN team-season ↔ provider team ids (CFBD, Fox, Yahoo, CBS, 247Sports, On3), college football | 1869–2026 | `cfb_crosswalk` (`cfb_espn_team_crosswalk`) |
| NCAA school ↔ ESPN team, D-I college baseball | 2010–2026 | `ncaa_baseball_crosswalk` |
| NCAA school ↔ ESPN team, D-I college softball | 1982–2025 | `ncaa_softball_crosswalk` |

Tags are releases of [sportsdataverse-data](https://github.com/sportsdataverse/sportsdataverse-data). Each
`{league}_groups` tag holds these tables, in parquet and csv:
- `{league}_groups`
- `{league}_group_seasons`
- `{league}_group_aliases`
- `{league}_team_group_seasons`, plus one file per season
- `{league}_team_aliases` (nfl, cfb, nba, wnba, mbb, wbb, mlb, nhl): each provider's id and name for each team, with
  season windows, plus `{league}_team_aliases_unmatched.csv`
- `{league}_player_aliases` (nfl, cfb, nba, wnba, mbb, wbb): each provider's player id (Fox, Yahoo, CBS, KenPom, Torvik, 247Sports and On3 recruit ids (CFB, MBB),
  stats.ncaa.org, NBA / WNBA Stats) for each ESPN athlete, with the ESPN team and season window, plus
  `{league}_player_aliases_unmatched.csv` and the per-season match rates `{league}_player_aliases_rates.csv`

`mlb_parks` holds `mlb_park_dimensions`: each MLB venue's fence distances, capacity, turf, roof and location by season,
and `mlb_park_outlines`: the shape of the outfield wall at 21 parks, a point every half degree, measured in USGS lidar.
`venues` holds `espn_venues`: every ESPN venue a covered league played at, with its latitude/longitude (the building's
Wikidata point where one matches, a hand-checked point for some, else its city's), ground elevation (USGS 3DEP, Terrain
Tiles abroad), IANA time zone, whether it is indoors, and the leagues and seasons it hosted.
`{mbb,wbb}_crosswalk` hold the stats.ncaa.org ↔ ESPN team crosswalk, keyed on the NCAA school (CONTRACT.md).
`cfb_crosswalk` gets `cfb_espn_team_crosswalk`: one row per ESPN team-season with each provider's team id that season, read
off `cfb_team_aliases`' season windows.
`ncaa_baseball_crosswalk` and `ncaa_softball_crosswalk` are the same for college baseball and softball, whose ESPN team
ids are separate id systems; `ncaa_{baseball,softball}_team_group_seasons` repeat each school they map under the ESPN
id (`team_id_source` `espn`).

### **Columns and ids**

[CONTRACT.md](CONTRACT.md) defines the columns, the SDV group ids (`{league}:{slug}`, one per lineage) and each league's
season key. The ending year is used for NBA, NHL, college basketball and college hockey.

## **Usage**

### **Load a table**

This needs `pip install pandas pyarrow`, which `uv sync` here does not add.

```python
import pandas as pd

url = (
    "https://github.com/sportsdataverse/sportsdataverse-data/releases/download/"
    "cfb_groups/cfb_team_group_seasons.parquet"
)
teams = pd.read_parquet(url)
bc = teams[(teams["season"] == 2010) & (teams["team_name"] == "Boston College")]
bc[["subdivision_id", "conference_id", "division_id"]].values.tolist()
# [['cfb:fbs', 'cfb:acc', 'cfb:acc-atlantic']]
```

### **Rebuild the tables**

```sh
uv run python -m sdv_reference.build   # offline, from raw/ and curated/
uv run pytest
```

This publishes nothing. `scripts/run_pipeline.sh cfb` does the whole run for one league: fetch, build, commit the new
sources and **publish**.

## **Repository layout**

<!-- BEGIN GENERATED: layout -->

```
sdv-reference-data/
├── curated/
├── raw/
│   ├── cfb/
│   ├── espn_venues/
│   ├── mbb/
│   ├── mbb_crosswalk/
│   ├── mlb/
│   ├── mlb_parks/
│   ├── nba/
│   ├── ncaa_baseball/
│   └── … 12 more
├── scripts/   # bash drivers (the daily/weekly entry points)
│   ├── pipeline/
│   └── run_pipeline.sh
├── sdv_reference/
│   ├── crosswalks/
│   ├── leagues/
│   ├── parks/
│   └── venues/
└── tests/   # test suite
    ├── test_cfb.py
    ├── test_cfb_crosswalk.py
    ├── test_espn.py
    ├── test_espn_venues.py
    ├── test_mbb.py
    ├── test_mlb.py
    ├── test_mlb_parks.py
    ├── test_nba.py
    ├── test_ncaa_baseball.py
    ├── test_ncaa_baseball_crosswalk.py
    ├── test_ncaa_espn_crosswalk.py
    ├── test_ncaa_hockey.py
    ├── test_ncaa_softball.py
    ├── test_ncaa_softball_crosswalk.py
    ├── test_nfl.py
    ├── test_nhl.py
    └── … 10 more
```

<!-- END GENERATED: layout -->

## **Reports & explainers**

- [CONTRACT.md](CONTRACT.md): columns, ids and season keys. A build that breaks it fails.
- [RUNBOOK.md](RUNBOOK.md): how to run each stage, and what to do when one fails.

<!-- BEGIN GENERATED: reports -->

| Report | What it is | Last updated |
|---|---|---|
| _none yet_ | — | — |

<!-- END GENERATED: reports -->

### **How the tables are built**

- `sdv_reference/leagues/{league}.py` has a `fetch()` that snapshots the league's sources into `raw/{league}/`
  (`sdv_reference/parks/{league}.py` into `raw/{league}_parks/`, `sdv_reference/crosswalks/{league}.py` into
  `raw/{league}_crosswalk/`, from the local sportsdataverse-py and ncaa-{league}-hoops-raw checkouts; `sdv_reference/team_aliases.py`
  into `raw/team_aliases/{league}/`, from the published team crosswalks and the local nfl-raw checkout;
  `sdv_reference/team_directories.py`, run by hand and not by stage 10, into `raw/team_aliases/{source}/`, from the
  247Sports, On3, Fox, Yahoo and CBS team directories;
  and `sdv_reference/player_aliases.py` into `raw/player_aliases/{league}/`, from the published player crosswalks and the
  local nfl-raw and ncaa-{mbb,wbb}-hoops-raw / ncaa-mfb-football-raw checkouts).
  The snapshots are committed for provenance. A re-fetch keeps the seasons already there and refreshes only the newest
  two plus any new one (RUNBOOK.md, Refresh window), so it is cheap enough to run weekly. The published
  crosswalk releases are the exception: every season a release lists is kept, and a season is downloaded again
  only when its digest changes.
- Its `build()` reads only `raw/` and hand-curated, cited rows in `curated/`, so builds are offline and reproducible.
- Current names are never applied to past seasons. ESPN, stats.ncaa.org and CFBD all show today's labels for every
  season, so historical names come from dated curated rows.
- Each league is cross-checked against a second source where one exists (`sources_agree`), and tested against real
  realignments.

## **Automation & status**

There are no workflows here. The pipeline runs by hand or from a server's schedule, as [RUNBOOK.md](RUNBOOK.md) describes.

<!-- BEGIN GENERATED: status -->

| workflow | schedule | last run |
|---|---|---|
| _none_ | — | — |

| release tag | assets | size | last publish |
|---|---:|---:|---|
| [`cfb_groups`](https://github.com/sportsdataverse/sportsdataverse-data/releases/tag/cfb_groups) | 329 | 101.7 MB | 2026-12-22 |

<!-- END GENERATED: status -->

## **Consumers**

- [sportsdataverse-py](https://github.com/sportsdataverse/sportsdataverse-py), and the R packages, load the releases.
- [baseballr](https://github.com/BillPetti/baseballr) loads the baseball groups and `mlb_parks`.
- [fastRhockey](https://github.com/sportsdataverse/fastRhockey) loads the hockey groups.

## **Stage inventory**

| Stage | Script | What it does |
|---|---|---|
| 10 | `scripts/pipeline/10_fetch_sources.sh` | Saves the newest seasons of each source into `raw/` |
| 20 | `scripts/pipeline/20_build_tables.sh` | Builds the tables offline and checks them against the contract |
| 25 | `scripts/pipeline/25_commit_raw.sh` | Runs the tests and commits new sources to `main` |
| 30 | `scripts/pipeline/30_publish_releases.sh` | Uploads only the files that changed |
| all | `scripts/run_pipeline.sh` | Runs the stages in order |

## **Maintainer setup**

```sh
uv sync
uv run pytest
```

Some sources refuse a server's address. Fetching then goes through the proxy in `SDV_API_PROXY`. Publishing needs a GitHub
token in `GH_TOKEN`.
[RUNBOOK.md](RUNBOOK.md) lists what each stage needs.

## **The SportsDataverse**

`sdv-reference-data` is part of the [SportsDataverse](https://sportsdataverse.org/), a set of
open-source packages for sports data. It builds the reference tables: groups, names, ids, parks and venues.

| Package | Sport / Scope |
|---|---|
| [**cfbfastR**](https://cfbfastR.sportsdataverse.org/) | College football |
| [**hoopR**](https://hoopR.sportsdataverse.org/) | Men's basketball (NBA and NCAA) |
| [**wehoop**](https://wehoop.sportsdataverse.org/) | Women's basketball (WNBA and NCAA) |
| [**fastRhockey**](https://fastRhockey.sportsdataverse.org/) | Hockey (NHL and PWHL) |
| [**baseballr**](https://billpetti.github.io/baseballr/) | Baseball (MLB, MiLB, NCAA) |
| [**softballR**](https://github.com/sportsdataverse/softballR) | College softball |
| [**oddsapiR**](https://oddsapiR.sportsdataverse.org/) | Sports betting odds |
| [**recruitR**](https://recruitR.sportsdataverse.org/) | College football recruiting |
| [**usfootballR**](https://usfootballR.sportsdataverse.org/) | US soccer |
| [**cfbseedR**](https://cfbseedR.sportsdataverse.org/) · [**cfb4th**](https://cfb4th.sportsdataverse.org/) | CFB playoff simulation · fourth-down decisions |
| [**cfbplotR**](https://cfbplotR.sportsdataverse.org/) · [**sdvplotR**](https://sdvplotR.sportsdataverse.org/) · [**sportyR**](https://sportyR.sportsdataverse.org/) | Logos, colors, tables · playing surfaces |
| [**sportsdataverse-R**](https://r.sportsdataverse.org/) | Umbrella R metapackage |
| [**sportsdataverse-py**](https://py.sportsdataverse.org/) · [**sportsdataverse.js**](https://js.sportsdataverse.org/) | Python and Node.js |

See the full ecosystem at [sportsdataverse.org](https://sportsdataverse.org/).

## **Follow the [SportsDataverse](https://x.com/SportsDataverse) on X and star this repo**

[![X Follow](https://img.shields.io/twitter/follow/SportsDataverse?color=blue&label=%40SportsDataverse&logo=x&style=for-the-badge)](https://x.com/SportsDataverse)

[![GitHub stars](https://img.shields.io/github/stars/sportsdataverse/sdv-reference-data.svg?color=eee&logo=github&style=for-the-badge&label=Star%20sdv--reference--data&maxAge=2592000)](https://github.com/sportsdataverse/sdv-reference-data)

## **Our Authors**

- [Saiem Gilani](https://x.com/saiemgilani)
  <a href="https://x.com/saiemgilani" target="blank"><img src="https://img.shields.io/twitter/follow/saiemgilani?color=blue&label=%40saiemgilani&logo=x&style=for-the-badge" alt="@saiemgilani" /></a>
  <a href="https://github.com/saiemgilani" target="blank"><img src="https://img.shields.io/github/followers/saiemgilani?color=eee&logo=Github&style=for-the-badge" alt="@saiemgilani" /></a>

## **Citations**

To cite this data in publications, please use:

```bibtex
@misc{sdv_reference_data,
  author = {Gilani, Saiem},
  title = {sdv-reference-data: reference tables for the SportsDataverse},
  url = {https://github.com/sportsdataverse/sdv-reference-data},
  year = {2026}
}
```

## **License**

The data in this repository and its releases is licensed under the [Creative Commons Attribution 4.0 International license (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/); see [LICENSE](LICENSE). You may share and adapt SportsDataverse's part of it for any purpose, including commercially, as long as you give credit. Suggested credit: "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0."

The license covers SportsDataverse's rights in the data: how it was collected, cleaned, joined and modeled. It doesn't grant rights a source holds itself, such as league or team names and logos or a provider's own terms, and it doesn't cover betting lines or odds that appear in the data.

How this applies to private research, commercial use and upstream providers' terms: see [DATA-USE.md](https://github.com/sportsdataverse/sportsdataverse-data/blob/main/DATA-USE.md).
