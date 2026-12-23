# sdv-reference-data

Season-by-season reference data for SportsDataverse leagues. For each league it records:
- which conference, division and subdivision each team was in, season by season;
- what each group was called, abbreviated and parented at the time;
- every name and id other sources use for it.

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
| ESPN venues: location, elevation, time zone (one row per venue; NBA, WNBA, MBB, WBB, NFL, NHL, CFB) | 2001–2027 | `venues` |
| NCAA school ↔ ESPN team, men's / women's college basketball | 2009-10–2025-26 | `mbb_crosswalk`, `wbb_crosswalk` |
| ESPN team-season ↔ provider team ids (CFBD, Fox, Yahoo, CBS, 247Sports, On3), college football | 1869–2026 | `cfb_crosswalk` (`cfb_espn_team_crosswalk`) |
| NCAA school ↔ ESPN team, D-I college baseball | 2010–2026 | `ncaa_baseball_crosswalk` |
| NCAA school ↔ ESPN team, D-I college softball | 1982–2025 | `ncaa_softball_crosswalk` |

Tags are releases of [sportsdataverse-data](https://github.com/sportsdataverse/sportsdataverse-data). Each
`{league}_groups` tag holds four tables, in parquet and csv:
- `{league}_groups`
- `{league}_group_seasons`
- `{league}_group_aliases`
- `{league}_team_group_seasons`, plus one file per season
- `{league}_team_aliases` (nfl, cfb, nba, wnba, mbb, wbb, mlb, nhl): each provider's id and name for each team, with
  season windows, plus `{league}_team_aliases_unmatched.csv`
- `{league}_player_aliases` (nfl, cfb, nba, wnba, mbb, wbb): each provider's player id (Fox, Yahoo, CBS, KenPom, Torvik, 247Sports and On3 recruit ids (CFB, MBB),
  stats.ncaa.org, NBA / WNBA Stats) for each ESPN athlete, with the ESPN team and season window, plus
  `{league}_player_aliases_unmatched.csv` and the per-season match rates `{league}_player_aliases_rates.csv`

`mlb_parks` holds `mlb_park_dimensions`: each MLB venue's fence distances, capacity, turf, roof and location by season.
`venues` holds `espn_venues`: every ESPN venue a covered league played at, with its latitude/longitude (the building's
Wikidata point where one matches, a hand-checked point for some, else its city's), ground elevation (USGS 3DEP, Terrain
Tiles abroad), IANA time zone, whether it is indoors, and the leagues and seasons it hosted.
`{mbb,wbb}_crosswalk` hold the stats.ncaa.org ↔ ESPN team crosswalk, keyed on the NCAA school (CONTRACT.md).
`cfb_crosswalk` gets `cfb_espn_team_crosswalk`: one row per ESPN team-season with each provider's team id that season, read
off `cfb_team_aliases`' season windows.
`ncaa_baseball_crosswalk` and `ncaa_softball_crosswalk` are the same for college baseball and softball, whose ESPN team
ids are separate id systems; `ncaa_{baseball,softball}_team_group_seasons` repeat each school they map under the ESPN
id (`team_id_source` `espn`).

[CONTRACT.md](CONTRACT.md) defines the columns, the SDV group ids (`{league}:{slug}`, one per lineage) and each league's
season key. The ending year is used for NBA, NHL, college basketball and college hockey.

## How it's built

- `sdv_reference/leagues/{league}.py` has a `fetch()` that snapshots the league's sources into `raw/{league}/`
  (`sdv_reference/parks/{league}.py` into `raw/{league}_parks/`, `sdv_reference/crosswalks/{league}.py` into
  `raw/{league}_crosswalk/`, from the local sdv-py and ncaa-{league}-hoops-raw checkouts; `sdv_reference/team_aliases.py`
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

```sh
scripts/run_pipeline.sh cfb        # fetch -> build -> publish one league (RUNBOOK.md)
uv run python -m sdv_reference.build
uv run pytest
```

The research behind the source choices is in ClaudeCowork `notes/2026-09-26-conference-reference/`, and the design
in `specs/2026-09-26-sdv-identity-reference-design.md`.

## License

The data in this repository and its releases is licensed under the [Creative Commons Attribution 4.0 International license (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/); see [LICENSE](LICENSE). You may share and adapt SportsDataverse's part of it for any purpose, including commercially, as long as you give credit. Suggested credit: "Data: SportsDataverse (sportsdataverse.org), CC BY 4.0."

The license covers SportsDataverse's rights in the data: how it was collected, cleaned, joined and modeled. It doesn't grant rights a source holds itself, such as league or team names and logos or a provider's own terms, and it doesn't cover betting lines or odds that appear in the data.

How this applies to private research, commercial use and upstream providers' terms: see [DATA-USE.md](https://github.com/sportsdataverse/sportsdataverse-data/blob/main/DATA-USE.md).
