#!/usr/bin/env bash
# Stage 25: gate on the tests, then land refreshed raw/ snapshots on main (data-repo convention: raw refreshes go
# straight to main; code changes go through PRs). Exits 3 when raw/ is unchanged, which run_pipeline.sh treats as
# "nothing to publish". Writes build/.changed_leagues so stage 30 re-uploads only the leagues whose sources moved.
set -euo pipefail
cd "$(dirname "$0")/../.."
export UV_CACHE_DIR="${UV_CACHE_DIR:-/mnt/sdv_repos/.uv-cache}"
rm -f build/.changed_leagues
# raw/mlb_park_outlines/ belongs to no league: it is measured by hand and lands with a PR (RUNBOOK.md, Ballpark outlines).
# Left here uncommitted it would be read as a league with nothing in build/, and stage 30 would stop halfway.
if [ -n "$(git status --porcelain --untracked-files=all -- raw/mlb_park_outlines)" ]; then
  echo "raw/mlb_park_outlines/ has uncommitted changes: land them with a PR, then run this again" >&2
  exit 1
fi
# raw/{league}/... -> league; raw/{team,player}_aliases/{league}/... -> league too (both tables are in {league}_groups);
# raw/team_aliases/{source}/ (a hand-captured team directory, sdv_reference/team_directories.py) -> the leagues it feeds
changed=$(git status --porcelain --untracked-files=all -- raw/ | awk '{print $2}' | awk -F/ '{print ($2 ~ /^(team|player)_aliases$/ ? $3 : $2)}' \
  | sed -e 's/^sports247$/cfb mbb wbb/' -e 's/^on3$/cfb mbb wbb/' -e 's/^fox$/mlb nhl/' -e 's/^yahoo$/mlb nhl/' -e 's/^cbs$/mlb nhl nba/' \
  | tr ' ' '\n' | sort -u)
if [ -z "$changed" ]; then
  echo "raw/ unchanged"
  exit 3
fi
echo "raw/ changed for: $(echo $changed)"
# a failed test gate puts raw/ back to HEAD (keeping the fetched copy under build/) so the checkout stays clean:
# a dirty checkout makes the box's git_pull_cron skip this repo until someone cleans it by hand
if ! uv run pytest -q; then
  # keeping the fetch is best effort: nothing in it (a deleted file, a failed cp, a failed ls-files) may skip the restore.
  # mktemp gives each failed attempt its own directory, so a second failure in the same minute can't overwrite the first
  keep=$(mkdir -p build/failed-raw && mktemp -d "build/failed-raw/$(date -u +%Y-%m-%dT%H%MZ)-XXXXXX") || keep=/dev/null
  [ "$keep" = /dev/null ] || { git ls-files -z -m -o --exclude-standard -- raw/ | while IFS= read -r -d '' f; do
    if [ -e "$f" ]; then mkdir -p "$keep/$(dirname "$f")" && cp -p "$f" "$keep/$f" || echo "could not keep $f" >&2; fi
  done; } || echo "could not keep the fetched raw/ (continuing with the restore)" >&2
  git checkout -q HEAD -- raw/
  git clean -fdq -- raw/
  echo "tests failed: raw/ restored to HEAD; the fetched snapshot is kept in $keep" >&2
  exit 1
fi
git add -- raw/
git commit -q -m "chore(raw): refresh source snapshots $(date -u +%F) ($(echo $changed | tr ' ' ','))"
git fetch -q origin main
git rebase -q --merge origin/main
git push -q origin HEAD:main
echo "$changed" > build/.changed_leagues
echo "committed $(git rev-parse --short HEAD) for: $(echo $changed)"
