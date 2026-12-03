"""Build and validate leagues' {league}_groups tables into build/{league}/, each {league}_parks table into
build/{league}_parks/, each {league}_crosswalk into build/{league}_crosswalk/, and each {provider}_venues table
(sdv_reference/venues/) into build/{provider}_venues/.

    uv run python -m sdv_reference.build            # every league and parks module
    uv run python -m sdv_reference.build cfb nhl mlb_parks

Each league module in sdv_reference/leagues/ exposes build() -> dict of the four tables (see CONTRACT.md), and
sdv_reference/team_aliases.py adds the fifth, {league}_team_aliases, for the leagues it covers (and
sdv_reference/player_aliases.py {league}_player_aliases beside it); each
module in sdv_reference/parks/ and sdv_reference/crosswalks/ exposes write(out_dir), which builds, validates and
writes its own tables.
"""

from __future__ import annotations

import importlib
import pkgutil
import sys
from pathlib import Path
from types import ModuleType

from sdv_reference import crosswalks, leagues, parks, player_aliases, team_aliases, venues
from sdv_reference.schema import write_league

OUT = Path(__file__).resolve().parent.parent / "build"


def available() -> list[str]:
    """Every buildable name: leagues, then `{league}_parks`, then `{league}_crosswalk` (after the leagues: a crosswalk
    reads its league's groups). A leading underscore marks a shared helper module."""
    def mods(pkg: ModuleType) -> list[str]:
        return sorted(m.name for m in pkgutil.iter_modules(pkg.__path__) if not m.name.startswith("_"))

    return (
        mods(leagues)
        + [f"{m}_parks" for m in mods(parks)]
        + [f"{m}_crosswalk" for m in mods(crosswalks)]
        + [f"{m}_venues" for m in mods(venues)]
    )


def module(name: str) -> ModuleType:
    """The module that fetches and builds `name`: sdv_reference.parks.{league} for `{league}_parks`, else the
    league's module."""
    for suffix, pkg in (("_parks", "parks"), ("_crosswalk", "crosswalks"), ("_venues", "venues")):
        if name.endswith(suffix):
            return importlib.import_module(f"sdv_reference.{pkg}.{name.removesuffix(suffix)}")
    return importlib.import_module(f"sdv_reference.leagues.{name}")


def fetch(name: str) -> None:
    """Stage 10 for one name: the module's own snapshots, then (for a league) its team_aliases snapshots."""
    module(name).fetch()
    if name in team_aliases.LEAGUES:
        team_aliases.fetch(name)
    if name in player_aliases.LEAGUES:
        player_aliases.fetch(name)


def main(names: list[str]) -> int:
    chosen = names or available()
    failed = []
    for league in chosen:
        try:
            mod = module(league)
            if league.endswith(("_parks", "_crosswalk", "_venues")):
                mod.write(OUT / league)
                continue
            tables = mod.build()
            files = write_league(league, tables, OUT / league)
            ta = ""
            if league in team_aliases.LEAGUES:
                more, aliases, unmatched = team_aliases.write(league, tables["team_group_seasons"], OUT / league)
                files += more
                ta = f", {aliases.height} team aliases ({unmatched.height} unmatched)"
                if league in player_aliases.LEAGUES:
                    more, players, _ = player_aliases.write(league, tables["team_group_seasons"], aliases, OUT / league)
                    files += more
                    ta += f", {players.height} player aliases"
        except Exception as e:  # noqa: BLE001 - report every league, then fail
            failed.append(league)
            print(f"{league}: FAILED: {e}", flush=True)
            continue
        tgs = tables["team_group_seasons"]
        print(f"{league}: {tables['groups'].height} groups, {tables['group_seasons'].height} group-seasons, "
              f"{tables['group_aliases'].height} aliases, {tgs.height} team-seasons "
              f"({tgs['season'].min()}-{tgs['season'].max()}){ta}, {len(files)} files", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
