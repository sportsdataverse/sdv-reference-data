"""NCAA <-> ESPN basketball crosswalk: offline, from raw/{mbb,wbb}_crosswalk + curated/ + the groups build."""

import gzip
from functools import cache
from pathlib import Path

import polars as pl
import pytest

from sdv_reference.crosswalks import _ncaa_espn as xw

RAW = Path(__file__).resolve().parents[1] / "raw"
ALIASES = Path(__file__).resolve().parents[1] / "curated" / "ncaa_espn_aliases.csv"


@cache
def built():
    return xw.build()


@pytest.mark.parametrize("league", xw.LEAGUES)
def test_contract(league):
    assert xw.validate(built()[0][league], league) == []


@pytest.mark.parametrize("league", xw.LEAGUES)
def test_matches_the_sdv_py_build_it_replaced(league):
    """Row for row, the sdv-py build's output (raw/{league}/ncaa_espn_team_crosswalk.csv.gz) is reproduced."""
    old = pl.read_csv(
        RAW / league / "ncaa_espn_team_crosswalk.csv.gz", infer_schema=False
    )
    new = built()[0][league].select(old.columns).with_columns(pl.all().cast(pl.Utf8))
    new = new.filter(pl.col("season").is_in(old["season"].unique().to_list()))
    assert new.sort("season", "ncaa_team_id").equals(old.sort("season", "ncaa_team_id"))


def test_one_espn_id_per_school():
    schools = built()[1]
    assert schools["ncaa_org_id"].is_unique().all()
    assert schools.drop_nulls("espn_team_id")["espn_team_id"].is_unique().all()
    # ESPN ids are school-level, so the men's and women's programs of a school share one
    presence = built()[2].drop_nulls("espn_team_id")
    assert (
        presence.group_by("ncaa_org_id")
        .agg(pl.col("espn_team_id").n_unique())
        .filter(pl.col("espn_team_id") > 1)
        .height
        == 0
    )


def test_org_id_falls_back_to_the_season_stats_page(tmp_path):
    """A team listed after its season's schedule crawl has no schedule page; an empty saved file counts as none."""
    html = (Path(__file__).parent / "fixtures/ncaa_org_pages/611189_season_to_date_stats.html").read_bytes()
    assert xw._org_id(tmp_path, "wbb", "2025-26", "611189") is None
    page = tmp_path / "wbb/pages/stats.ncaa.org/teams/611189/season_to_date_stats.html.gz"
    page.parent.mkdir(parents=True)
    page.write_bytes(b"")
    assert xw._org_id(tmp_path, "wbb", "2025-26", "611189") is None
    page.write_bytes(gzip.compress(html))
    assert xw._org_id(tmp_path, "wbb", "2025-26", "611189") == "470"
    schedule = tmp_path / "wbb/schedules/html/2026/611189.html"
    schedule.parent.mkdir(parents=True)
    schedule.write_bytes(html.replace(b"/WBB/470", b"/WBB/471"))
    assert xw._org_id(tmp_path, "wbb", "2025-26", "611189") == "471"


def test_org_fix_applied():
    """Mount St. Mary's 2019-20 MBB team id sits under a stray org on stats.ncaa.org (curated fix)."""
    row = built()[0]["mbb"].filter(pl.col("ncaa_team_id") == 487652).row(0, named=True)
    assert (row["ncaa_org_id"], row["espn_team_id"]) == (450, "116")


def test_realignment_follows_the_season():
    mbb = built()[0]["mbb"].filter(pl.col("espn_team_id") == "120")  # Maryland
    conf = dict(mbb.select("season", "conference_id").iter_rows())
    assert (conf["2013-14"], conf["2014-15"]) == ("mbb:acc", "mbb:big-ten")


@pytest.mark.parametrize(
    "name,key",
    [
        ("St. John's (NY)", "saint john s ny"),
        ("Ohio St.", "ohio state"),
        ("Texas A&M", "texas a and m"),
    ],
)
def test_normalize(name, key):
    assert xw.normalize(name) == key


def test_unresolved_name_takes_its_schools_espn_id(monkeypatch):
    """A rename the name matchers miss (here FDU, forced unmatched) inherits the id its org resolves to elsewhere."""
    real = xw._resolver

    def resolver(espn):
        resolve = real(espn)
        return lambda team: (None, "unmatched") if team == "FDU" else resolve(team)

    monkeypatch.setattr(xw, "_resolver", resolver)
    fdu = xw.build()[0]["mbb"].filter(pl.col("ncaa_org_id") == 222)
    assert set(fdu.filter(pl.col("ncaa_team") == "FDU")["match_method"]) == {"org"}
    assert fdu["espn_team_id"].n_unique() == 1 and fdu["espn_team_id"].null_count() == 0


def test_every_alias_is_used():
    """Every hand-curated alias still resolves some NCAA team-season, in either league."""
    alias = pl.read_csv(ALIASES, infer_schema=False)
    used = set()
    for df in built()[0].values():
        used |= set(df.filter(pl.col("match_method") == "alias")["ncaa_team"].to_list())
    unused = sorted(set(alias["ncaa_team"].to_list()) - used)
    assert not unused, f"alias rows matched nothing: {unused}"


def test_alias_table_is_unambiguous_and_justified():
    alias = pl.read_csv(ALIASES, infer_schema=False)
    assert alias["ncaa_team"].is_unique().all(), (
        "an NCAA name may alias only one ESPN id"
    )
    assert alias["espn_team_id"].null_count() == 0
    assert alias["note"].null_count() == 0, "every alias needs a written justification"


def test_a_team_season_with_no_saved_page_takes_its_schools_org_id():
    """The 17 team-seasons sdv-py's list gained in December 2026 have no saved schedule page: the weekly refresh of
    2026-12-28 stopped on them. A name that two orgs hold, or no org, stays null for `build` to refuse."""
    cols = {"sport": pl.Utf8, "season": pl.Utf8, "ncaa_team_id": pl.Int64, "ncaa_team": pl.Utf8, "ncaa_org_id": pl.Int64}
    rows = [
        ("mbb", "2009-10", 51135, "Centenary (LA)", None),
        ("wbb", "2009-10", 52194, "Centenary (LA)", 125),
        ("wbb", "2010-11", 55579, "Centenary (LA)", 125),
        ("mbb", "2019-20", 487652, "Mount St. Mary's", 1468),
        ("mbb", "2018-19", 450633, "Mount St. Mary's", 450),
        ("wbb", "2026-27", 1, "Mount St. Mary's", None),
        ("mbb", "2026-27", 2, "Nowhere St.", None),
    ]
    got = xw._fill_org_ids(pl.DataFrame(rows, schema=cols, orient="row"))
    assert got.columns == list(cols) and got["ncaa_team_id"].to_list() == [r[2] for r in rows]
    assert got["ncaa_org_id"].to_list() == [125, 125, 125, 1468, 450, None, None]
