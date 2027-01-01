# Contract: the `{league}_groups` tables

Every league builder produces the same four tables (eight leagues add a fifth, `team_aliases`, below). `sdv_reference.schema.validate()` enforces this contract,
and the publish step refuses anything that fails it.

## Leagues and season keys

| `league` | Season key | Example |
|---|---|---|
| `nfl`, `cfb`, `mlb`, `wnba`, `ncaa_baseball`, `ncaa_softball` | the single / starting year | CFB 2025 = fall 2025 |
| `nba`, `nhl`, `mbb`, `wbb` | the **ending** year | MBB 2025 = 2024-25 |
| `ncaa_mhockey`, `ncaa_whockey` | the **ending** year | 2026 = 2025-26 |

## Ids

- Every id column is **Utf8**, including ESPN's numeric ids (`"150"`, not `150`).
- `group_id` is SDV's own: `{league}:{slug}`, e.g. `cfb:big-ten`, `nfl:afc-east`, `mbb:maac`, `nhl:metropolitan`.
  - It names a **lineage**: one id across renames that keep continuity (Pac-10 → Pac-12 stays `cfb:pac-12`;
    American Athletic → American stays `cfb:american`).
  - A new body gets a new id: a new conference, or a merger that the sources themselves treat as new.
  - Each builder records its lineage calls in `groups.notes`.
- Leagues and subdivisions are groups too: `nfl:nfl`, `cfb:fbs`, `cfb:fcs`, `mbb:d1`.

## Tables

`groups`: one row per group lineage.

| column | type | |
|---|---|---|
| league | Utf8 | |
| group_id | Utf8 | `{league}:{slug}` |
| level | Utf8 | `league`, `subdivision`, `conference`, `division` |
| first_season, last_season | Int32 | seasons with at least one member |
| notes | Utf8 | lineage decisions, source caveats |

`group_seasons`: one row per group per season it existed.

| column | type | |
|---|---|---|
| league, group_id | Utf8 | |
| season | Int32 | |
| level | Utf8 | |
| name, short_name, abbreviation | Utf8 | **as of that season**, not today's |
| parent_group_id | Utf8 | as of that season (division → conference → subdivision → league) |
| n_teams | Int32 | members that season |

`group_aliases`: every name and id any source uses for a group, with its validity window.

| column | type | |
|---|---|---|
| league, group_id | Utf8 | |
| source | Utf8 | `espn`, `ncaa`, `cfbd`, `kenpom`, `torvik`, `sports_reference`, `fox`, `mlb`, `nhl`, `nflverse`, `nba_stats`, `wnba_stats`, `uscho`, `sdv` |
| source_id | Utf8 | the source's own id (ESPN group id, NCAA conf_id, CFBD id, MLB division id), when it has one |
| name_kind | Utf8 | `name`, `short_name`, `abbreviation`, `slug`, `code` |
| value | Utf8 | |
| valid_from, valid_to | Int32 | seasons (inclusive); null = unbounded |

`team_group_seasons`: one row per team per season, per id space. A league keyed on its own ids may repeat a team under
its ESPN id: `ncaa_baseball` and `ncaa_softball` keep every stats.ncaa.org row (`ncaa_org`) and add an `espn` copy
for each school their crosswalk (`ncaa_baseball_crosswalk`, `ncaa_softball_crosswalk`) maps, for every season of that
school (its non-D-I seasons too), with `ncaa_org_id=N` first in `notes`. Read one `team_id_source` at a time: ESPN
college-baseball and -softball ids reuse other schools' NCAA org ids.

`ncaa_softball`'s source (a Feb 2025 stats.ncaa.org scrape) ends at 2025, so its 2026 rows are derived: each 2025 school
takes its stats.ncaa.org baseball 2026 conference and division where its softball and baseball shared both in 2025
(NCAA conf_ids are cross-sport), else keeps 2025's; `curated/ncaa_softball_rollforward.csv` (cited) corrects the rest.
Each 2026 row's `notes` says which. Programs new in 2026 are missing. 2026 `sources_agree` compares the rows with
ESPN's core college-softball groups (eleven D-I conferences, `raw/ncaa_softball/espn/`); null outside them.

| column | type | |
|---|---|---|
| league, season | Utf8, Int32 | |
| team_id | Utf8 | the ESPN team id where ESPN covers the team; otherwise the league's own id (or both, as above) |
| team_id_source | Utf8 | `espn`, `mlb`, `nhl`, `ncaa_org`, `nba_stats`, … |
| team_name | Utf8 | as of that season |
| subdivision_id, conference_id, division_id | Utf8 | SDV group ids; null where the level doesn't apply |
| source | Utf8 | where the membership came from |
| sources_agree | Boolean | null when only one source covers the season |
| notes | Utf8 | |

## Invariants (checked by `validate`)

1. Columns and dtypes as above; no nulls in keys.
2. `group_seasons` has no duplicate `(group_id, season)`, and `team_group_seasons` has no duplicate
   `(team_id_source, team_id, season)`.
3. Every referenced group id exists in `groups`, and in `group_seasons` for that season.
4. Every `group_id` starts with `{league}:`.
5. Each `groups.first_season` / `last_season` matches `group_seasons`.

## Rules for builders

- **Membership comes from the most reliable per-season source**, and today's labels are never applied to the past.
  The research notes list which source is reliable where; ESPN, stats.ncaa.org, CFBD and Fox all back-apply today's names.
- **Cross-check** with a second source wherever one exists, and set `sources_agree`.
- **Keep season keys straight at every boundary.** Fox's `season` is the starting year, and NHL ids read `19171918`.
- **Assert real realignments** in tests, e.g.:
  - Texas/Oklahoma → SEC (CFB 2024, MBB 2025)
  - USC/UCLA → Big Ten
  - Nebraska → Big Ten 2011
  - Houston Astros → AL West 2013
  - the NFL's 2002 realignment
  - the NHL's 2014 realignment
  - Maryland → Big Ten 2014-15

## `team_aliases` (the fifth table: nfl, cfb, nba, wnba, mbb, wbb, mlb, nhl)

`{league}_team_aliases`: every id and name another source uses for a team, keyed on the ESPN team id, with the seasons
it held. Built by `sdv_reference/team_aliases.py`; `validate_team_aliases()` enforces this contract. It consolidates
legs SDV already has, and asks no provider for anything: the Fox / Yahoo / Torvik columns of the published team
crosswalks (`{nba,wnba,mbb,wbb,cfb}_crosswalk`, snapshotted into `raw/team_aliases/{league}/` with provenance), nfl-raw's
Fox / Yahoo / CBS player crosswalks (the team pair on each player row), and curated maps. It also matches provider team
directories captured by hand (`sdv_reference/team_directories.py`, below).

| column | type | |
|---|---|---|
| league, team_id, team_id_source | Utf8 | the ESPN team id, as in `team_group_seasons` (`team_id_source` = `espn`) |
| source | Utf8 | `fox`, `yahoo`, `cbs`, `torvik`, `kenpom`, `ncaa`, `nba_stats`, `wnba_stats`, `mlb`, `nhl`, `cfbd`, `sports247`, `on3` |
| source_id | Utf8 | the source's own id (`25`, `nba.t.1`, `193`); null for a name-only source (KenPom, Torvik) |
| id_kind | Utf8 | `team` (the source's id for this sport's team: 247 `teamId`), or `school` (one id for every sport of a school: the stats.ncaa.org org id, 247 `institutionKey`, On3 `orgKey`) |
| name_kind, value | Utf8 | `name` / `abbreviation` and the source's own spelling, when it gives one; both null otherwise. An id with a name and an abbreviation is two rows |
| valid_from, valid_to | Int32 | the seasons (inclusive, the league's season key) the source shows this id or name on the team; a gap in the source splits the window. Both null for an undated curated map (CBS college football), checked over every season the team has |
| match_method | Utf8 | `deterministic` (a formula or shared key: Yahoo NBA / NFL `{lg}.t.{espn id}`, asserted on every row; CFBD ids are ESPN ids), `crosswalk` (carried from a published crosswalk leg), `curated` (a cited map in `curated/`); for a directory row, `alias` (`curated/team_directory_aliases.csv`), `exact_name` (normalized name), `dict` (`curated/team_directory_names.csv`) |
| evidence | Utf8 | the asset or file the row came from |

Sources by league:

| League | Sources |
|---|---|
| nfl | fox, yahoo, cbs (nfl-raw `players_{fox,yahoo,cbs}.json`) |
| cfb | fox, yahoo (`cfb_teams_crosswalk`, a name join: Yahoo's number is not the ESPN id), cbs (`curated/cfb_cbs_teams.csv`, sdv-py's `_CBS_TEAM_BY_ESPN`, undated), cfbd |
| nba | fox, yahoo (`nba_team_crosswalk`), nba_stats (`curated/nba_teams.csv`) |
| wnba | fox, yahoo (`wnba_team_crosswalk`; `wnba.t.N` is **not** the ESPN id), wnba_stats (`curated/wnba_teams.csv`) |
| mbb | fox, yahoo, torvik (`mbb_team_crosswalk`), kenpom (`curated/mbb_kenpom_teams.csv` over `raw/mbb/kenpom_team_info.csv.gz`), ncaa (this repo's `mbb_crosswalk`) |
| wbb | fox, yahoo, torvik (`wbb_team_crosswalk`), ncaa (`wbb_crosswalk`) |
| mlb, nhl | mlb / nhl (`curated/{mlb,nhl}_team_espn.csv`, per season from `team_group_seasons` notes); fox, yahoo, cbs (directories) |
| cfb, mbb, wbb (directories) | sports247 (`teamId`: cfb from football, mbb from basketball; `institutionKey`: cfb, mbb, wbb), on3 (`orgKey`: cfb from football, mbb and wbb from basketball) |
| nba (directory) | cbs |

A source id means something only within its source: Fox 25 is Ohio State, ESPN 25 is California.

Directory sources (247Sports, On3; Fox / Yahoo / CBS for MLB and NHL; CBS for the NBA) come from team directories
captured by hand into `raw/team_aliases/{source}/{file}.csv.gz` (`provenance.json`: URL, capture date, rows), one
request at a time from a residential machine. They are not part of stage 10: the Fox, CBS and 247 API hosts disallow
crawling, and the owner approved one-off low-rate snapshots (2026-11-03). A directory lists today's teams, so a
capture holds for one season of each league, its current season on the capture date (cfb 2026, mbb / wbb / nba / nhl
2027, mlb 2026 for the 2026-11-03 capture). A row is matched by curated alias, then exact normalized name (accents and
apostrophes folded) against ESPN's names (the college pool `curated/ncaa_espn_teams.csv` plus the league's
`team_group_seasons` names that season), then the curated name dictionary; a name that reaches two ESPN teams is not
matched. Rows left over (all-star teams, schools outside ESPN's D-I) go to the unmatched file with the reason.
Yahoo's MLB numbers equal the ESPN id on all 30 teams (NHL: 29 of 32), but they are matched by name, not assumed.

Invariants (checked by `validate_team_aliases`):
1. Columns and dtypes as above; no nulls in `league`, `team_id`, `team_id_source`, `source`, `id_kind`, `match_method`,
   `evidence`; each row has a `source_id` or a `value`; `name_kind` and `value` are both set or both null.
2. Every team-season a window covers is an ESPN team-season of `team_group_seasons`.
3. In any season, a `(source, id_kind, source_id)` is on one team, a team has at most one id per `(source, id_kind)`,
   and a name-only `(source, name_kind, value)` is on one team.

No fuzzy matching and no guessing. A row is dropped, and written to `{league}_team_aliases_unmatched.csv` (published
with the table) with its seasons and reason, when its source gives no ESPN team, its team-season is not in
`team_group_seasons` (an ESPN team outside the league that season, the NFL Pro Bowl rosters), or its id breaks
invariant 3 in any season (the whole id goes, every season). MBB / WBB Yahoo ids exist only for the seasons a
crosswalk was built after its Yahoo leg landed (2002, and 2003 for WBB), so they are not carried to other seasons.

## `player_aliases` (beside `team_aliases`: nfl, cfb, nba, wnba, mbb, wbb)

`{league}_player_aliases`: every player id another source uses for an ESPN athlete, with the ESPN team (the block the
match was made in) and the seasons it held. Built by `sdv_reference/player_aliases.py`; `validate_player_aliases()` and
the match-rate gate enforce this contract. Like `team_aliases`, it consolidates legs SDV has already matched and asks no
provider for anything; it re-matches no names. The legs are snapshotted into `raw/player_aliases/{league}/`, one file per
season, with provenance.

| column | type | |
|---|---|---|
| league, athlete_id, athlete_id_source | Utf8 | the ESPN athlete id (`athlete_id_source` = `espn`) |
| source | Utf8 | `fox`, `yahoo`, `cbs`, `kenpom`, `torvik`, `sports247`, `on3`, `ncaa`, `nba_stats`, `wnba_stats` |
| source_player_id | Utf8 | the source's own player id (`nba.p.5637`, `76284`); stats.ncaa.org roster ids are new every season |
| team_id | Utf8 | the ESPN team the athlete was on (an ESPN team-season of `team_group_seasons`) |
| source_team_id | Utf8 | the source's own team id when the leg gives one (the season's stats.ncaa.org team id; Fox / Yahoo / CBS NFL; the On3 school key of an On3 recruit's commitment), else null |
| valid_from, valid_to | Int32 | the seasons (inclusive, the league's season key) the id is on that team; a gap or a method change splits the window |
| match_method | Utf8 | the leg's own method (`exact_name`, `fuzzy_jw`, NCAA `name_jersey` / `name` / `last_jersey` / `jaro_winkler`, Torvik `name_jersey` / `name` / `last_jersey`, CFB rosters `name`, CFB recruits `name_position` / `name` / `roster_name`), `crosswalk` (a leg that names none), `propagated` (step 3 below), `person_key` (NCAA, step 4 below), `override` |
| match_confidence | Float64 | the leg's own confidence where it gives one (the lowest in the window); the NCAA tiers' ordinal scores 1.0 / 0.95 / 0.9 / 0.85; else null |
| evidence | Utf8 | the asset or file the row came from |

Sources by league:

| League | Sources (leg) |
|---|---|
| nfl | fox, yahoo, cbs (nfl-raw `players_{fox,yahoo,cbs}.json`, matched rows only) |
| cfb | cbs, yahoo (`cfb_players_crosswalk`, 2016-26; Fox and most Yahoo are null there: sportsdataverse-py#1019), fox, yahoo (`cfb_rosters_crosswalk`, 2026), ncaa (ncaa-mfb-football-raw; its academic-year key is shifted to the fall season), sports247, on3 (recruits, classes 2014 on: matched here, see below) |
| nba, wnba | nba_stats / wnba_stats, fox, yahoo (`{lg}_player_crosswalk`; `match_method` describes the Stats leg) |
| mbb | fox, yahoo, kenpom (`mbb_player_crosswalk`, 2004-27; `match_method` describes the Fox leg), torvik (barttorvik.com `getadvstats.php`, 2008-27, matched here: see below), ncaa (ncaa-mbb-hoops-raw, 2010-26), on3, sports247 (recruits, classes 2014 on: matched here, see below) |
| wbb | fox, yahoo (`wbb_player_crosswalk`, 2014-22, 2025-26), ncaa (ncaa-wbb-hoops-raw, 2010-27) |

The NCAA leg is the raw repos' stage-07 map (sdv-py `scrape/ncaa/espn_player_xwalk.py`): each stats.ncaa.org roster
row is compared only with the ESPN athletes of its (season, ESPN team) block, the NCAA team resolved through the NCAA
team crosswalk (football: the raw repo's stage-06 team map); then normalized full name (ASCII-folded, lower-cased,
apostrophes and punctuation dropped, Jr./Sr./II-IV dropped) + jersey, the name alone, last name + jersey, and last a
guarded Jaro-Winkler step: the one ESPN athlete left in the block scoring >= 0.92, which no other NCAA player also
reaches. Each tier joins only on a key unique on both sides, so a tie stays unmatched (`ambiguous`). The 0.92 floor was
checked on a labelled sample (2026-11-03: 35,682 NCAA players matched at a deterministic tier in MBB 2025-26 and WBB
2020-22 / 2025-26; ClaudeCowork `notes/2026-11-03-player-aliases-jw-threshold.md`): with each player's true athlete
removed from its block, the guarded step wrongly accepts a remaining unmatched athlete for 0.076% of players at 0.92
(0.098% at 0.88, 0.196% at 0.80), and any other athlete of the block for 0.27% (0.81% at 0.88, 4.9% at 0.80).

The Torvik leg is the one leg this repo matches itself, because no producer publishes one. `fetch('mbb')` snapshots
Torvik's public per-season player table (`raw/player_aliases/mbb/torvik_{season}.csv.gz`: `player_id`, `player_name`,
`team`, `number`; one request per season, paced, newest seasons refetched). The build blocks each Torvik player by
(season, ESPN team), resolving the team through `mbb_team_aliases`' Torvik team names that season, and compares it only
with the ESPN athletes of that season's `mbb_player_crosswalk`, using the NCAA leg's normalized name. The tiers are
name + jersey, then the name alone, then last name + jersey. Each tier joins only on a key unique on both sides, and
there is no fuzzy step: a tie or no candidate stays unmatched. Its rate counts Torvik players (a Torvik team with no
ESPN team is a miss). Step 3 below then drops a Torvik id that lands on two ESPN athletes: Torvik's early seasons
reuse one id for same-named players, and ESPN has duplicate athletes.

The CFB recruit legs (`sports247`, `on3`) are matched here, because no producer publishes them. `fetch('cfb')` snapshots,
per recruiting class, CFBD's `/recruiting/players` (`raw/player_aliases/cfb/cfbd_recruits_{class}.csv.gz`: CFBD's
recruit id, `athleteId` (the ESPN athlete id), name, `committedTo`, position) and On3's public industry-comparison list
(`on3_recruits_{class}.csv.gz`: the On3 person key, the 247 player id read from the 247 rating's link, name, position
and the college On3 records the recruit committed to). CFBD's recruit id is its own, not 247's, so the 247 id comes
from On3's record. The build blocks each On3 recruit by (class, ESPN team): the commitment's On3 school key through
`cfb_team_aliases`' On3 rows, and CFBD's `committedTo` through CFBD's team names (CFBD ids are ESPN ids). Then it
matches on normalized name + position, then the name alone, each only on a key unique on both sides; a tie stays
unmatched (`no unique name match`). CFBD leaves `athleteId` (and often `committedTo`) empty for many recruits, most in
the 2014-17 classes, and gives others a negative placeholder, which is no ESPN id and counts as empty. ESPN's own season
rosters (`espn_roster_{season}.csv.gz`, release `espn_cfb_rosters`, 2013 on) then fill and check the CFBD matches
(`roster_name`). A recruit's roster athlete is the only one of that name on the committed team in the class season or
the next, first on a roster in the class season or later:
- a recruit with no CFBD athlete takes it;
- so does one whose CFBD athlete ESPN never lists under the recruit's name (CFBD links some recruits to a teammate with
  the same surname);
- where there is no roster athlete, a CFBD athlete under another name stays, because most are nicknames. It is dropped
  (`CFBD's athlete is another player`) when another recruit is that athlete by name, or when the athlete was on a roster
  before the class;
- two recruits never share a roster athlete: one already matched to it under the same name keeps it, otherwise neither
  gets it.

Measured on the 2014-26 classes (2026-12-22): where CFBD and the rosters both name an athlete they agree on 98.0%. In
the other 2.0% (417), 288 of CFBD's athletes play under another name, 104 are on no ESPN roster and 25 are ESPN
duplicates of the same name (CFBD's is kept). The row's season is the class year and its team the committed school. Only recruits committed to a school the On3 directory
maps are candidates (the 2026-11-03 directory capture: 151 programs, FBS and some FCS), so the rate is over those;
the `sports247` rate counts only the candidates whose On3 record carries a 247 link (On3 lists fewer of them from the
2023 class on: 707 of 2,546 candidates in 2025).

The MBB recruit legs use the same rules on ESPN's rosters alone (`mbb_player_crosswalk`, every season published), as no
CFBD list exists for basketball: every match is `roster_name`. On3's lists (`raw/player_aliases/mbb/`, classes 2014-26,
captured 2026-12-22 by `sdv_reference/recruit_lists.py`) are a hand capture. The row's season is the class year + 1, the
ending year of the freshman season. Measured on those classes: 3,299 of 3,512 candidates matched (93.9%). Of the 213
others, 104 have no ESPN player of that name (nicknames, spellings) and 56 only on another team; the rest are on the
team but joined it before or two or more seasons after the class, or share the name with an ESPN duplicate. On3 links a
247 id to fewer recruits from the 2023 class on, as in football. The 2027 season (class 2026) gets its floor once it is
complete.

On top of the legs, the build, in order:
1. **Overrides.** `curated/player_overrides.csv` (`league, source, source_player_id, athlete_id, verified_by, note`)
   sets a provider id's athlete (including a leg's miss), or (blank `athlete_id`) leaves it unmatched. Each row is
   verified by hand, and the build fails on a row that no longer changes anything. An override still passes steps 2
   and 3's checks; if it breaks step 3's rules the build fails rather than dropping it.
2. **Team block.** A row is kept only when its (season, ESPN team) is an ESPN team-season of `team_group_seasons`; an
   NCAA basketball row only when its ESPN team is the one `ncaa_espn_team_crosswalk` gives its stats.ncaa.org team that
   season; an NFL row only when its provider team is that ESPN team in `nfl_team_aliases` that season.
3. **Cross-season stability.** A provider id is on one athlete in every season, and an athlete has at most one id of a
   source on a team in a season. An id that breaks either is dropped, every season (ESPN duplicate athletes and
   provider ids reassigned to another player both occur). A pair kept in one season is carried to the same provider
   id's unmatched rows in other seasons (`propagated`), on whatever ESPN team they show, which links a player across
   transfers; two carried ids landing on one athlete-team-season stay misses. The athlete links the NCAA leg's per-season
   ids the same way.
4. **Same person, another season (NCAA).** stats.ncaa.org gives a player a new roster id every season, so step 3 can't
   carry a match from one season to the next. The NCAA rosters also list a hometown and high school (football from 2023,
   basketball from 2022; `raw/player_aliases/{league}/people_ncaa_{season}.csv.gz`). An NCAA id still unmatched takes the
   ESPN athlete that the same normalized name + hometown + high school carries in other seasons (`person_key`). All three
   parts are needed (`N/A`, `Unknown School` and home schooling are no school), and these give nothing: a key on two
   roster ids in any season, a key on two athletes in the matched or dropped rows, two misses of one season landing on one
   athlete, an athlete that already has an NCAA id that season, an id that an override set or an earlier step dropped or
   matched, and a player whose name ESPN lists on that team that season only under another athlete id (ESPN gives some
   players a second id). A blank override withdraws a match this step makes. A miss the leg calls `ambiguous` can match
   this way, because the hometown and school settle what the name alone could not (9 football, 7 women's and 4
   men's rows). Measured 2026-12-22: 3,489 football rows, 72 women's and 47 men's, most of them football teams with no
   ESPN roster that season (`no_espn_players`). Hiding each
   matched row and predicting it from the player's other seasons gives the right athlete for 99.7% of football rows
   (65,508 of 65,689), 99.7% of women's and 99.6% of men's. Of the football rows whose athlete is on an ESPN roster that
   season, 133 of 137 are on the same team; the other four are listed under the same name on another team.
5. **Match-rate gate.** `{league}_player_aliases_rates.csv` (published) gives, per source and season, the leg's rows
   and how many reached the table (an ESPN-anchored leg counts every ESPN athlete row, so a missing provider id is a
   miss). The build fails when a season falls below its floor in `curated/player_match_floors.csv`, set era by era one
   point (rounded down) under the rate measured when the floor was added. Floors are never lowered to absorb a matcher
   regression; they are re-measured only when the leg's denominator changes under them with no match lost (CFB CBS on
   2026-11-25, twice: below). A season with no
   row is not gated: the ending-year 2027 seasons (NBA, MBB, WBB) just began, so their rates are still filling.
   CFB's CBS leg is gated on a narrower denominator: only the ESPN athletes with an ESPN box-score stat line that season
   (`espn_cfb_player_box`, snapshotted as `raw/player_aliases/cfb/espn_statline_{season}.csv.gz` since 2016). CBS box
   scores list only players with a stat line, and on 2026-11-13 `cfb_players_crosswalk` gained Fox/Yahoo-only rows that
   are mostly linemen, kickers and long snappers, so the all-rows rate fell (2026: 87.06%) with no CBS matcher change.
   The rates file carries both: `n_rows` / `n_matched` / `match_rate` over every row, and `n_rows_statline` /
   `n_matched_statline` / `match_rate_statline` over the stat-line athletes (null for every other leg). The gate reads
   `match_rate_statline` where it is set, and the build fails when a gated season has no stat-line snapshot.
   A team-season with no CBS id on any of its rows is one CBS has no box scores for (15 FCS team-seasons in 2018), so its
   athletes leave the stat-line counts (they stay in `n_rows`) and the build logs them. Such team-seasons may hold at
   most 5% of a season's stat-line rows: wider than that, it is a CBS fill that lost whole teams, and the build fails.
   The 2026-11-25 Fox/Yahoo re-run of 2017-25 added stat-line athletes CBS never matched (mostly one-game receivers,
   rushers, returners and defenders) and lost no CBS match, so the CBS floors were re-measured on it.

Invariants (checked by `validate_player_aliases`): columns and dtypes as above; no nulls except `source_team_id` and
`match_confidence`; every season a window covers is an ESPN team-season of `team_group_seasons`; step 3's two rules.
No guessing: everything not published, including the legs' own misses (`no_espn_team`, `no_espn_players`,
`ambiguous`, `no_candidate` for NCAA), goes to `{league}_player_aliases_unmatched.csv` with its seasons and reason.

## College hockey (`ncaa_mhockey`, `ncaa_whockey`)

D-I only, 1998-99 (season 1999) on, from USCHO's per-season D-I standings. `team_id` is the ESPN team id
(`team_id_source = "espn"`), mapped from USCHO's team slug by `curated/ncaa_hockey_espn_teams.csv`; it is usually the
school id, but ESPN gives some newer programs a separate id per gender (LIU: men 110133, women 2341), so the map is
per league. The root is the subdivision `{league}:d1`; independents have a null `conference_id`. The men's table is
cross-checked against ESPN's core groups from 2024-25 (ESPN's older trees are frozen); ESPN lists no women's groups,
so `sources_agree` is null for every women's row.

# Contract: `mlb_park_dimensions` (tag `mlb_parks`)

One row per MLB venue per season: every venue the MLB Stats API lists under `sportId=1` for the season (regular-season
parks, spring-training parks, neutral and international sites), with its fences, capacity, turf and roof as of that
season. Built by `sdv_reference/parks/mlb.py` from `venues?sportId=1&season=YYYY&hydrate=fieldInfo,location,xrefId`;
`sdv_reference.parks.mlb.validate()` enforces this contract.

| column | type | |
|---|---|---|
| league | Utf8 | `mlb` |
| season | Int32 | the single year |
| venue_id | Int64 | MLB Stats API venue id (`venue.id` in MLB game feeds and schedules), a whole number as in `mlb_schedule`. It was text until 2026-12-22 |
| venue_name | Utf8 | **as of that season** (PacBell Park 2001-03, SBC Park 2004-05, AT&T Park 2006-18, Oracle Park 2019-) |
| retro_park_id | Utf8 | Retrosheet park id (`BOS07`), from the API's xref; null for most spring-training and minor-league parks |
| left_line_ft, left_ft, left_center_ft, center_ft, right_center_ft, right_ft, right_line_ft | Int32 | feet from home plate to the fence at MLB's seven markers, left-field pole to right-field pole. Each park publishes five to seven; the API gives no angles, and a park may re-label a marker (Oracle Park's `left_center_ft` is 364 through 2019, then the 399 ft deep left-centre) |
| capacity | Int32 | seats |
| turf_type | Utf8 | `Grass`, `Artificial Turf` |
| roof_type | Utf8 | `Open`, `Retractable`, `Dome` |
| azimuth_deg | Float64 | MLB's `azimuthAngle`: degrees clockwise from north of the line from home plate to centre field (Fenway 45, Progressive Field 0) |
| elevation_ft | Int32 | feet above sea level |
| latitude, longitude | Float64 | decimal degrees |
| notes | Utf8 | null unless a curated correction applies: which columns changed, from what, why, and the citation |

Invariants: no nulls in `league`, `season`, `venue_id`, `venue_name`; no duplicate `(venue_id, season)`; every fence
distance within 250-500 ft. Venues with no fence distance and no capacity (the API's `TBD`, `AL Stadium` and
`NL Stadium` placeholders) are left out.

Coverage is **2001 on**. The API answers every season from 1901, but for 1901-2000 it returns one undated record per
venue: no venue's fieldInfo differs between any two of those seasons (probed 2026-09-27: every season 1985-2026 and
every fifth season 1901-1980). Yankee Stadium I in 1925 carries its 1988-2008 fences and the Oakland Coliseum in 1970 its
post-1996 capacity, so those seasons are not fetched. Per-season records begin in 2001 (13 capacities change from
2000); fence changes appear from 2006. An early season can still carry fences MLB recorded
later.

The API lags or misses some fence moves. `curated/mlb_park_overrides.csv` corrects them, one cited row per venue,
season range and column (an empty `valid_to` is open-ended), and the build refuses a correction that no longer changes
anything. Corrected so far: Camden Yards 2022 (recorded from 2023) and a 2017 key shift; Petco Park 2013-14 (recorded
from 2015); T-Mobile Park 2019- (reverts to the pre-2013 fences); Comerica Park 2023- (412 ft centre field, missing);
one-season 2022 errors at Rate Field and Progressive Field; Kauffman Stadium 2001-03 (the API has the fences
of 2004), Comerica Park 2001-02 (the fence of 2003) and Citizens Bank Park 2006- (left field, moved back 5 ft). Three
places are corrected from the lidar behind `mlb_park_outlines`: the direction of Target Field (129 -> 90) and Truist Park
(145 -> 158), and Sutter Health Park's location. Rogers Centre
has the club's 2023 distances: 368 ft at its "left center" marker and 359 at "right center" (the API keeps 375 and 375).
Its deeper power alleys, 381 and 372, have no column and are in `notes`; center field is 400 throughout (the API has 404
from 2011).

Seamheads' ballpark database is not used, even as a cross-check in tests: its licence forbids redistribution.

# Contract: `mlb_park_outlines` (tag `mlb_parks`)

The shape of each MLB outfield wall in fair territory: one row per park, season window and bearing, every half degree from
the left-field line to the right-field line (181 rows an outline). Built offline by `sdv_reference/parks/_mlb_outlines.py`
from `raw/mlb_park_outlines/` and `curated/mlb_park_surveys.csv`; `validate()` there enforces this contract, and
`mlb_parks` writes it beside `mlb_park_dimensions`.

| column | type | |
|---|---|---|
| league | Utf8 | `mlb` |
| venue_id | Int64 | MLB Stats API venue id, as in `mlb_park_dimensions` |
| valid_from, valid_to | Int32 | first and last season the outline holds for: the unbroken run of seasons in which `mlb_park_dimensions` keeps the survey season's seven distances. `valid_to` grows with each new season in `mlb_park_dimensions` |
| bearing_deg | Float64 | degrees from the line through home plate and second base: -45 the left-field line, 45 the right-field line |
| distance_ft | Float64 | feet from the back tip of home plate to the wall, level. At -45 and 45 it is the foul pole's where the survey shows the pole (`left_pole_ft`, `right_pole_ft`) |
| x_ft, y_ft | Float64 | the same point: feet to the right of, and along, the line to second base |
| returns | Int32 | laser returns on the wall within a degree of the bearing; 0 where the wall is drawn straight across a gap |
| survey, surveyed_on | Utf8, Date | the USGS survey, and the day it was flown (null for older files that carry no date) |
| left_pole_ft, right_pole_ft | Float64 | feet from home plate to each foul pole, null where the survey does not show it |
| home_latitude, home_longitude | Float64 | home plate, from the same survey (NAD83, within about 3 ft) |
| azimuth_deg | Float64 | degrees clockwise from north of the line from home plate to second base |

Invariants: no nulls outside `surveyed_on` and the pole columns; every outline has all 181 bearings; distances within
250-500 ft; a venue's season windows don't overlap.

**Source.** USGS 3DEP airborne lidar, a US government work in the public domain: no licence passes on to the table, and a
credit to the U.S. Geological Survey is a courtesy. Other sources were left out on their terms: MLB's own stadium drawings
and Statcast wall pages are MLB's property, open redrawings of them carry the same question, OpenStreetMap's licence
(ODbL) would bind the table, and Seamheads forbids redistribution.

**Method.** Dirt and grass reflect the laser differently, so the infield's regulation shapes place home plate, and the
foul poles, where they show, turn the park onto its foul lines. The wall is the nearest raised object at least 24 ft long
at each bearing. Posted distances are never used to trace or to place the park, so they check the result:

- a survey is used only if both lines and centre field land within 6 ft of the posted distances (26 of 33 do);
- in those 26, the 38 foul poles seen stand a median of 2.0 ft from the posted line distance (28 within 3 ft); where no
  pole shows, the 14 line readings come from the wall itself and miss by a median of 1.0 ft (largest 5.6);
- the wall straightaway misses the posted centre-field distance by a median of 0.9 ft (largest 3.9), leaving out Fenway,
  whose posted 420 is in its triangle, 11 degrees toward right, and measures 419;
- three parks have two surveys that pass, each with its own fitted frame: the walls differ by medians of 0.8, 1.0 and
  2.5 ft.

The distances would not catch a park turned a few degrees while its poles stayed put; the direction rests on the infield
fit and the poles. A pole stands on or just behind the wall, so an end read off a pole runs about 2 ft long. Read an
outline as good to about 3 ft, not as a survey of the padding. It has no wall heights: they were tried and missed the rule
set for them (RUNBOOK.md, "Wall heights"). It stops at the lines: foul ground is not measured.

**Coverage.** 23 outlines of 21 parks. Missing:

- Chase Field (2020), loanDepot park (2024) and Tropicana Field: roof shut when flown. American Family Field: roof over
  centre field;
- Rogers Centre (outside the US; the roof is shut in Toronto's open 2023 lidar and in the city's 2018 and 2023 to 2025 aerial
  photos) and Globe Life Field (flown while it was being built);
- Petco Park (temporary structures on the field in both surveys), Busch Stadium (objects hide the left-field corner in one
  survey, the other is too sparse), Citi Field (objects along the wall in 2014, and the fences have moved since);
- none of these had a newer survey in the USGS catalogue on 2026-12-31 but Tropicana Field: `FL_HillsboroughPinellas_B24`,
  flown in January 2025, after the storm of October 2024 took the roof off (two tiles, 0.9 and 1.4 GB, not read yet);
- seasons outside a window: Camden Yards from 2025, Comerica Park from 2023, Kauffman Stadium from 2026, and any season
  before the ones listed.

# Contract: the NCAA <-> ESPN basketball crosswalk (tags `mbb_crosswalk`, `wbb_crosswalk`)

Keyed on the **NCAA school** (`ncaa_org_id`, stats.ncaa.org's org id). ESPN college team ids are school-level too (one
id for a school's men's and women's programs, and its football team), so one school key serves every sport; college
baseball is excluded, because ESPN's baseball team ids are a separate id system. Built by
`sdv_reference/crosswalks/_ncaa_espn.py` (moved from sdv-py's `tools/crosswalk/`); `validate()` enforces this contract.
Each tag holds three tables, in parquet and csv; the last two are identical in both tags.

`ncaa_espn_team_crosswalk`: one row per stats.ncaa.org team-season of that league. Its first 13 columns are exactly
sdv-py's `ncaa_espn_team_crosswalk(league=)`, which reads this asset.

| column | type | |
|---|---|---|
| season | Utf8 | `YYYY-YY` (`2025-26`), stats.ncaa.org's label |
| ncaa_team_id | Int64 | stats.ncaa.org's team id, new every season |
| ncaa_org_id | Int64 | the school's stats.ncaa.org org id, stable across seasons and sports |
| ncaa_team, ncaa_conference | Utf8 | stats.ncaa.org's name; the conference's NCAA label that season (from `{league}_groups`), else stats.ncaa.org's |
| conference_id | Utf8 | SDV group id that season (`mbb:big-ten`) |
| espn_team_id | Utf8 | null only when unresolved |
| espn_display_name, espn_location, espn_mascot, espn_abbreviation | Utf8 | ESPN's names (today's) |
| espn_conference_name, espn_conference_id | Utf8 | that season's, from `{league}_groups` |
| match_method | Utf8 | `alias`, `exact`, `dict`, `org` (the school's id from its other seasons), `ambiguous`, `unmatched` |

`ncaa_espn_schools`: one row per `ncaa_org_id`: its latest `ncaa_team`, `espn_team_id` and `espn_display_name`.
`ncaa_espn_school_seasons`: one row per `(ncaa_org_id, sport, season)` the school played D-I basketball (`sport` =
`mbb`/`wbb`), with that season's `ncaa_team_id` and `espn_team_id`.

Invariants: every row of the NCAA team list is kept (never dropped); no duplicate `(season, ncaa_team_id)`; an ESPN id
is on at most one team per season; each school resolves to one ESPN id and each ESPN id to one school (the build fails
otherwise). There is no fuzzy matching: a new name is resolved by `curated/ncaa_espn_aliases.csv` (each row verified by
hand) or by its school's id from other seasons. Coverage ends where the NCAA team list does
(`raw/{league}_crosswalk/ncaa_teamids.csv.gz`, from sdv-py's bundled `ncaa_teamids_{league}.csv`): 2009-10 to 2026-27.

# Contract: the ESPN team-season crosswalk for college football (tag `cfb_crosswalk`)

`cfb_espn_team_crosswalk`: one row per ESPN team-season of `cfb_team_group_seasons` (every division), with that
season's subdivision and conference and each provider's team id valid that season. Built by
`sdv_reference/crosswalks/cfb.py` from `cfb_team_aliases` (above); `validate()` enforces this contract. It shares the
`cfb_crosswalk` tag with cfbfastR-cfb-data's `cfb_teams_crosswalk_{season}`, which is a name outer-join (`norm_key`)
copied into every season, and is meant to replace it as the season-aware source of truth. Nothing is matched here: every
id is a `cfb_team_aliases` row that already passed that contract.

| column | type | |
|---|---|---|
| season | Int32 | the fall year |
| espn_team_id | Utf8 | the hub |
| subdivision_id, conference_id | Utf8 | SDV group ids that season (`cfb:fbs`, `cfb:big-ten`), from `cfb_team_group_seasons` |
| cfbd_team_id | Utf8 | CFBD's id (the ESPN id) for team-seasons whose membership came from CFBD |
| fox_team_id, yahoo_team_id | Utf8 | from `cfb_teams_crosswalk_{season}`, so only the seasons cfb-data published (2004-26 except 2005 and 2011) |
| cbs_team_id | Utf8 | `curated/cfb_cbs_teams.csv`; that map is undated in `cfb_team_aliases`, so it fills every season the team is in the hub |
| sports247_team_id, sports247_school_id, on3_school_id | Utf8 | the team directories (`sdv_reference/team_directories.py`), for the seasons they were captured in |

Invariants: one row per ESPN team-season, none dropped; each id on at most one ESPN team per season; a provider id
`cfb_team_aliases` carries that has no column here fails the build.

# Contract: the NCAA <-> ESPN college-baseball crosswalk (tag `ncaa_baseball_crosswalk`)

Keyed on the **NCAA school** (`ncaa_team_id` = stats.ncaa.org's org id, the `team_id` of `ncaa_baseball_groups`). ESPN's
college-baseball team ids are a separate id system from its football/basketball school ids (Alabama is 148 in
baseball, 333 elsewhere), so this is its own map. Built by `sdv_reference/crosswalks/ncaa_baseball.py`; `validate()`
enforces this contract. D-I only, 2010 on (the `ncaa_baseball` lookup snapshot).

`ncaa_baseball_espn_team_crosswalk`: one row per stats.ncaa.org D-I team-season.

| column | type | |
|---|---|---|
| season | Int64 | the spring year (`2026`) |
| ncaa_team_id | Int64 | the school's stats.ncaa.org org id, stable across seasons (filled by `ncaa_baseball` when the source leaves it blank) |
| ncaa_season_team_id | Int64 | stats.ncaa.org's per-season team id |
| ncaa_team, ncaa_conference | Utf8 | stats.ncaa.org's name and conference label that season |
| conference_id | Utf8 | SDV group id that season (`ncaa_baseball:sec`); null for an independent |
| espn_team_id | Utf8 | ESPN college-baseball team id; null only when unresolved |
| espn_display_name, espn_location, espn_mascot, espn_abbreviation | Utf8 | ESPN's names (today's) |
| match_method | Utf8 | `alias`, `exact`, `school_hint` (the school's ESPN basketball name, from `{mbb,wbb}_crosswalk`, looked up in the baseball list), `org` (the school's id from its other seasons), `ambiguous`, `unmatched` |

`ncaa_baseball_espn_schools`: one row per `ncaa_team_id`: latest `ncaa_team`, `first_season`, `last_season`,
`espn_team_id`, `espn_display_name`. `ncaa_baseball_espn_unmatched.csv`: the schools with no ESPN id, for triage.

Invariants: as the basketball crosswalk (every D-I team-season kept, unique `(season, ncaa_team_id)`, an ESPN id on at
most one team per season, one ESPN id per school and one school per ESPN id), plus every ESPN id is in the snapshot of
ESPN's team list (`raw/ncaa_baseball_crosswalk/espn_teams.csv.gz`, 437 teams on 2026-10-12). No fuzzy matching: a new
name is resolved by `curated/ncaa_baseball_espn_aliases.csv` (each row verified by hand).

# Contract: the NCAA <-> ESPN college-softball crosswalk (tag `ncaa_softball_crosswalk`)

The baseball crosswalk's build, contract and file layout (`ncaa_softball_espn_team_crosswalk`,
`ncaa_softball_espn_schools`, `ncaa_softball_espn_unmatched.csv`), over the `ncaa_softball` league's D-I team-seasons
(1982-2025) and ESPN's college-softball team list (`raw/ncaa_softball_crosswalk/espn_teams.csv.gz`, 446 teams on
2026-11-02). ESPN's softball ids are a third id system (Alabama: 560 in softball, 148 in baseball, 333 in
football/basketball). Built by `sdv_reference/crosswalks/ncaa_softball.py`. `ncaa_season_team_id` is null: the
softball source has no per-season team id. New names are resolved by `curated/ncaa_softball_espn_aliases.csv`, which
also picks the id with games where ESPN lists a school twice (Clemson, Le Moyne, Wofford).

# Contract: `espn_venues` (tag `venues`)

One row per ESPN venue id: every venue a game in a covered league's ESPN schedule was played at, and every venue a
team in those schedules called home. ESPN venue ids are one id space across ESPN's sports, so the table is shared by
every league; `leagues` says which leagues used the venue. Covered: `mbb`, `wbb`, `nba`, `wnba` (schedule seasons 2002
on), `cfb` (2001 on), `nfl` (2002 on; ESPN names 11% of the sites before 2006) and `nhl` (2011 on). MLB's parks are in
`mlb_parks`, keyed on the Stats API's ids. ESPN names no PWHL venues.
Built by `sdv_reference/venues/espn.py`; `sdv_reference.venues.espn.validate()` enforces this contract.

A schedule row whose own venue is missing (about 12% of MBB games before 2015, nearly every WBB game before 2010)
counts toward its home team's venue unless the game is at a neutral site; a neutral-site game with no venue is not
counted anywhere.

Five stadiums that no schedule names, because ESPN lists their games at another stadium or at none, come from
`curated/espn_venue_extras.csv`. They have ESPN's id, the seasons of those games and `n_games` 0.

| column | type | |
|---|---|---|
| venue_id | Utf8 | ESPN venue id (`venue.id` in ESPN schedules and game summaries; the schedules' `home_venue_id` / `away_venue_id`) |
| venue_name | Utf8 | the newest name ESPN used for it in a schedule (or its core API name when no schedule names it) |
| city, state | Utf8 | ESPN's, modal over the venue's games; `state` is a US/Canadian postal code or a country name abroad; cities ESPN leaves out or gets wrong are set in `curated/espn_venue_overrides.csv` |
| country | Utf8 | ISO 3166 alpha-2 (`US`, `PR`, `VI`, `CA`, `BS`, ...) |
| latitude, longitude | Float64 | decimal degrees, from `geo_source` |
| geo_source | Utf8 | `curated_venue` (a pin in `curated/espn_venue_overrides.csv`), `wikidata` (the building: its Wikidata item, matched on one of the venue's ESPN names within 40 km of its city, or 15 km for a name ESPN tells apart by its place, such as "Tiger Stadium (LA)"), `census_place` / `census_cousub` (the city's 2024 US Census Gazetteer internal point), `curated_place` (`curated/espn_venue_places.csv`: abroad, and towns the Gazetteer doesn't name) |
| wikidata_id | Utf8 | the matched item (`Q...`) when `geo_source` is `wikidata` |
| elevation_m | Float64 | metres above sea level at the point |
| elev_source | Utf8 | `usgs_epqs` (USGS 3DEP Elevation Point Query Service), `terrain_tiles` (Terrain Tiles on AWS, abroad, where 3DEP has no data) or `curated` |
| tz | Utf8 | IANA time zone at the point (`America/Denver`, `America/Indiana/Indianapolis`, `Pacific/Honolulu`) |
| indoor | Boolean | whether the playing surface is under a roof; a retractable roof counts, open or closed. ESPN's flag (newest season), except that every venue a basketball league used is indoors, and `curated/espn_venue_roofs.csv` overrides both. One ESPN id can cover two buildings, and has one answer: `2068` is Richmond's football stadium (91 games, outdoors) and its basketball arena; `2221` is FIU's arena (36 games, indoors) and the deck of the USS Carl Vinson (one game, 2011) |
| leagues | Utf8 | comma-separated leagues whose schedules name the venue (`mbb,nba,wbb`) |
| first_season, last_season | Int32 | league season keys (ending year for `mbb`/`wbb`/`nba`/`nhl`, starting year for `cfb`/`nfl`, calendar year for `wnba`) of the first and last schedule naming the venue |
| n_games | Int32 | games played there, over every covered league and season |
| n_neutral_games | Int32 | of which ESPN marks neutral-site (it does not mark the 2020 bubbles, nor NFL games abroad before 2014) |
| notes | Utf8 | the curated row's note when `geo_source` is curated, else null |
| nfl_stadium_id | Utf8 | the code nflverse files the stadium's NFL games under (`stadium_id` in its schedules and play-by-play, `DEN00`), from `curated/espn_venue_nfl_stadiums.csv`; null for a venue nflverse has no code for (Croke Park and Berlin's Olympic Stadium among them). Several venues can share a code: ESPN has two ids for some stadiums, and nflverse files both of Buffalo's under `BUF00`. Six stadiums closed by 2002 (`BOS99`, `CIN99`, `DEN99`, `DET99`, `PIT99`, `SEA98`) are not in the table. nflverse files some games abroad under the home team's own code, so place a game by its ESPN venue, not by its code |

Invariants: `venue_id` unique; every venue with `n_games > 0` has a location, an elevation, a time zone and a
country; `elevation_m` between -30 and 3,000; `geo_source` one of the five values.
