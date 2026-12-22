"""{league}_player_aliases: offline (raw/ + curated/), the contract, the match-rate floors and the no-guessing rules."""

import importlib
import io
import json
from functools import cache

import polars as pl
import pytest
import requests

from sdv_reference import player_aliases, team_aliases
from sdv_reference.schema import validate_player_aliases


@cache
def tgs(league: str) -> pl.DataFrame:
    return importlib.import_module(f"sdv_reference.leagues.{league}").build()[
        "team_group_seasons"
    ]


@cache
def built(league: str):
    return player_aliases.build(
        league, tgs(league), team_aliases.build(league, tgs(league))[0]
    )


@pytest.mark.parametrize("league", player_aliases.LEAGUES)
def test_contract_and_floors(league):
    aliases, _, rates = built(league)
    assert validate_player_aliases(league, aliases, tgs(league)) == []
    assert player_aliases.gate(league, rates) == []


@pytest.mark.parametrize("league", ["mbb", "wbb", "cfb"])
def test_ncaa_leg_is_published(league):
    a = built(league)[0].filter(pl.col("source") == "ncaa")
    assert a.height > 50_000
    # stats.ncaa.org roster ids are per season: every NCAA row is one season on one NCAA team
    assert (a["valid_from"] == a["valid_to"]).all() and a[
        "source_team_id"
    ].null_count() == 0
    # transfers link through the athlete: some athletes carry NCAA ids on two ESPN teams
    assert (
        a.group_by("athlete_id")
        .agg(pl.col("team_id").n_unique().alias("n"))
        .filter(pl.col("n") > 1)
        .height
        > 1000
    )


def test_nba_yahoo_player_ids_are_dotted():
    y = built("nba")[0].filter(pl.col("source") == "yahoo")
    assert y["source_player_id"].str.starts_with("nba.p.").all()


def test_every_dropped_row_has_a_reason():
    for league in ("nfl", "mbb"):
        assert built(league)[1]["reason"].null_count() == 0


def _row(season, team, athlete, pid, method="exact_name"):
    return dict(season=season, team_id=team, athlete_id=athlete, source="fox", source_player_id=pid, source_team_id=None,
                match_method=method, match_confidence=1.0, unmatched_reason=None if athlete else "no ESPN athlete in the leg",
                evidence="test")  # fmt: skip


def test_rules_on_a_synthetic_league(monkeypatch, tmp_path):
    rows = [
        _row(2024, "1", "a1", "f1"), _row(2025, "2", None, "f1"),  # f1 carried to 2025 (a transfer to team 2)
        _row(2024, "1", "a2", "f2"), _row(2025, "1", "a3", "f2"),  # f2 on two athletes: dropped every season
        _row(2025, "1", "a4", "f4"), _row(2025, "1", None, "f5"),  # f5: a miss with no pair anywhere
    ]  # fmt: skip
    monkeypatch.setattr(
        player_aliases,
        "legs",
        lambda league: pl.DataFrame(rows, schema=player_aliases.LONG),
    )
    hub = pl.DataFrame({"season": [2024, 2025, 2024, 2025], "team_id": ["1", "1", "2", "2"],
                        "team_id_source": ["espn"] * 4}, schema_overrides={"season": pl.Int32})  # fmt: skip
    (tmp_path / "player_overrides.csv").write_text(
        "league,source,source_player_id,athlete_id,verified_by,note\n"
    )
    (tmp_path / "player_match_floors.csv").write_text(
        "league,source,season_from,season_to,floor_pct,note\nmbb,fox,2024,2025,90.0,test\n"
    )
    monkeypatch.setattr(player_aliases, "CURATED", tmp_path)
    aliases, unmatched, rates = player_aliases.build("mbb", hub, pl.DataFrame())
    got = {
        (
            r["source_player_id"],
            r["athlete_id"],
            r["team_id"],
            r["valid_from"],
            r["match_method"],
        )
        for r in aliases.to_dicts()
    }
    assert got == {
        ("f1", "a1", "1", 2024, "exact_name"),
        ("f1", "a1", "2", 2025, "propagated"),
        ("f4", "a4", "1", 2025, "exact_name"),
    }
    assert set(
        unmatched.filter(pl.col("source_player_id") == "f2")["reason"].str.slice(0, 8)
    ) == {"conflict"}
    assert player_aliases.gate("mbb", rates)  # 2024: 1 of 2 rows kept -> 50% < 90%

    # an override that changes nothing fails the build; one that does is applied
    (tmp_path / "player_overrides.csv").write_text(
        "league,source,source_player_id,athlete_id,verified_by,note\nmbb,fox,f4,a4,x,y\n"
    )
    with pytest.raises(AssertionError, match="change nothing"):
        player_aliases.build("mbb", hub, pl.DataFrame())
    (tmp_path / "player_overrides.csv").write_text(
        "league,source,source_player_id,athlete_id,verified_by,note\nmbb,fox,f4,a9,x,y\n"
    )
    a = player_aliases.build("mbb", hub, pl.DataFrame())[0].filter(
        pl.col("source_player_id") == "f4"
    )
    assert a.select("athlete_id", "match_method").rows() == [("a9", "override")]

    # a blank athlete forces the id unmatched; on an id that is already unmatched it changes nothing
    (tmp_path / "player_overrides.csv").write_text("league,source,source_player_id,athlete_id,verified_by,note\nmbb,fox,f4,,x,y\n")
    a, u, _ = player_aliases.build("mbb", hub, pl.DataFrame())
    assert a.filter(pl.col("source_player_id") == "f4").height == 0
    assert u.filter(pl.col("source_player_id") == "f4")["reason"].to_list() == ["curated override: no ESPN athlete"]
    (tmp_path / "player_overrides.csv").write_text("league,source,source_player_id,athlete_id,verified_by,note\nmbb,fox,f5,,x,y\n")
    with pytest.raises(AssertionError, match="change nothing"):
        player_aliases.build("mbb", hub, pl.DataFrame())
    # an override can set the athlete of a leg's miss (team-block checks still apply)
    (tmp_path / "player_overrides.csv").write_text("league,source,source_player_id,athlete_id,verified_by,note\nmbb,fox,f5,a5,x,y\n")
    a = player_aliases.build("mbb", hub, pl.DataFrame())[0].filter(pl.col("source_player_id") == "f5")
    assert a.select("athlete_id", "team_id", "match_method").rows() == [("a5", "1", "override")]


def _ncaa(season, team, athlete, pid, method="name_jersey"):
    return {**_row(season, team, athlete, pid, method if athlete else None), "source": "ncaa", "source_team_id": f"n{team}"}


def test_person_key_rules_on_a_synthetic_league(monkeypatch, tmp_path):
    """An NCAA miss takes the athlete of the same name + hometown + high school in another season, and nothing less."""
    ann, bob, cal, dee, eve, fay, gus, hal, ida, jan, kay, lee, mia, nia, ona, pam, ray, sky, tao, una, vic = (
        (n, f"{n} City, OH", f"{n} HS") for n in ("Ann Ito", "Bob Orr", "Cal Poe", "Dee Roy", "Eve Sun", "Fay Tam", "Gus Uhl", "Hal Vox", "Ida Wu", "Jan Yee",
        "Kay Zed", "Lee Abt", "Mia Bly", "Nia Cox", "Ona Day", "Pam Eck", "Ray Fox", "Sky Gil", "Tao Hu", "Una Io", "Vic Jax"))  # fmt: skip
    rows, people = [], []

    def add(season, team, athlete, pid, person, method="name_jersey"):
        rows.append(_ncaa(season, team, athlete, pid, method))
        people.append((season, pid, *person))

    add(2024, "1", "a1", "p1", ann)
    add(2025, "2", None, "p2", ("Ann Íto Jr.", "ann ito city OH", "Ann  Ito HS"))  # spelling only: matched, across a transfer
    add(2025, "1", None, "p3", ("Ann Ito", "Elsewhere, TX", "Ann Ito HS"))  # another hometown: another person
    add(2024, "1", "b1", "p4", (bob[0], bob[1], None))
    add(2025, "1", None, "p5", (bob[0], bob[1], None))  # no high school listed: no key
    add(2023, "1", "c1", "p6", cal)
    add(2024, "1", "c2", "p7", cal)
    add(2025, "1", None, "p8", cal)  # the key is on two athletes
    add(2024, "1", "d1", "p9", dee)
    add(2025, "1", None, "p10", dee)
    add(2025, "2", None, "p11", dee)  # two roster ids with one key in a season
    add(2024, "1", "e1", "p12", eve)
    add(2025, "1", "e1", "p13", ("Eve S.", "X", "Y"))
    add(2025, "2", None, "p14", eve)  # the athlete already has an NCAA id in 2025
    add(2024, "9", "f1", "p15", fay)  # team 9 is outside the hub: the only match of this key was dropped
    add(2025, "1", None, "p16", fay)
    add(2024, "1", "g1", "p17", gus)
    add(2025, "9", None, "p18", gus)  # the miss is on a team outside the hub
    add(2024, "1", "h1", "p19", hal)
    add(2025, "1", None, "p20", hal)  # an override says: no ESPN athlete
    add(2023, "1", "h9", "p20", ("Hal V.", "X", "Y"))
    add(2023, "1", "j1", "p21", jan)
    add(2023, "2", None, "p22", jan)  # one key on two roster ids in 2023: no evidence in any season
    add(2025, "1", None, "p23", jan)
    add(2024, "1", "i1", "p24", ida)
    kay2 = (kay[0], "Elsewhere, TX", kay[2])
    add(2023, "1", "k1", "p26", kay)
    add(2024, "1", "k1", "p27", kay2)  # one athlete under two keys...
    add(2025, "1", None, "p28", kay)  # ...and a miss of one season on each: neither
    add(2025, "2", None, "p29", kay2)
    add(2023, "1", "l1", "p30", lee)
    add(2024, "9", "l9", "p31", ("Lee X", "X", "Y"))  # p31 was dropped as another athlete: it stays a miss
    add(2025, "1", None, "p31", lee)
    add(2024, "1", "m1", "p32", mia)
    add(2025, "1", None, "p33", mia)
    people.append((2025, "p33", mia[0], "Elsewhere, TX", mia[2]))  # one roster id under two keys
    add(2024, "1", "n1", "p34", nia)
    add(2025, "1", None, "p35", nia)  # ESPN lists her on team 1 in 2025, but only as n2
    add(2024, "1", "o1", "p36", ona)
    add(2025, "1", None, "p37", ona)  # ESPN lists two of that name, and the key says which one
    add(2024, "1", "q1", "p38", pam)
    add(2025, "1", None, "p39", pam)
    rows[-1]["source_team_id"] = "n2"  # the NCAA crosswalk gives this NCAA team to ESPN team 2
    for n, school in enumerate(("N/A", "Unknown School", "Homeschooled")):  # no school at all
        add(2024, "1", f"r{n}", f"p4{n}", (f"{ray[0]} {'xyz'[n]}", ray[1], school))
        add(2025, "1", None, f"p5{n}", (f"{ray[0]} {'xyz'[n]}", ray[1], school))
    add(2023, "1", "s1", "p60", sky)
    people.append((2023, "p60", sky[0], "Elsewhere, TX", sky[2]))  # p60 is under two keys, but s1 still counts...
    add(2024, "1", "s2", "p61", sky)
    add(2025, "1", None, "p62", sky)  # ...so this key is on two athletes
    add(2024, "1", "t1", "p63", tao)
    people.append((2024, "p63", tao[0], "Elsewhere, TX", tao[2]))  # the only match of this key is an id under two keys
    add(2025, "1", None, "p64", tao)
    add(2023, "1", "u1", "p65", una)
    add(2024, "1", None, "p66", una)
    add(2024, "2", None, "p67", una)  # two ids share the key in a season with neither the match nor the miss
    add(2025, "1", None, "p68", una)
    vic2 = ("Vick Jax", *vic[1:])
    add(2023, "1", "v1", "p70", vic)
    add(2024, "1", "v1", "p71", vic2)
    add(2025, "1", None, "p72", vic)
    add(2025, "2", None, "p73", vic2)  # two misses on one athlete, until an override rules one of them out
    espn = pl.DataFrame([("1", "n2", nia[0]), ("1", "o1", ona[0]), ("1", "o2", ona[0])],
                        schema=["espn_team_id", "espn_athlete_id", "espn_full_name"], orient="row")  # fmt: skip
    rows.append({**_ncaa(2025, "1", None, "p25"), "source": "fox"})  # another source's miss is left alone
    people.append((2025, "p25", *ida))

    monkeypatch.setattr(player_aliases, "legs", lambda league: pl.DataFrame(rows, schema=player_aliases.LONG))
    teams = pl.DataFrame([(s, f"n{t}", t) for s in (2023, 2024, 2025) for t in ("1", "2", "9")],
                         schema={"season": pl.Int32, "source_team_id": pl.Utf8, "xw_team": pl.Utf8}, orient="row")  # fmt: skip
    monkeypatch.setattr(player_aliases, "_ncaa_teams", lambda league: teams)
    monkeypatch.setattr(player_aliases, "RAW", tmp_path / "raw")
    df = pl.DataFrame(people, schema=["season", "ncaa_player_id", "player_name", "hometown", "high_school"], orient="row")
    for (season,), part in df.partition_by("season", as_dict=True).items():
        player_aliases._snapshot("mbb", f"people_ncaa_{season}.csv.gz", part.drop("season"), "test")
    player_aliases._snapshot("mbb", "mbb_player_crosswalk_2025.csv.gz", espn, "test")
    (tmp_path / "player_overrides.csv").write_text(
        "league,source,source_player_id,athlete_id,verified_by,note\nmbb,ncaa,p20,,x,y\n")
    monkeypatch.setattr(player_aliases, "CURATED", tmp_path)
    hub = pl.DataFrame([(s, t, "espn") for s in (2023, 2024, 2025) for t in ("1", "2")],
                       schema={"season": pl.Int32, "team_id": pl.Utf8, "team_id_source": pl.Utf8}, orient="row")  # fmt: skip
    aliases, unmatched, _ = player_aliases.build("mbb", hub, pl.DataFrame())
    got = aliases.filter(pl.col("match_method") == "person_key").sort("source_player_id")
    assert got.select("source", "source_player_id", "athlete_id", "team_id", "source_team_id", "valid_from", "match_confidence").rows() == [
        ("ncaa", "p2", "a1", "2", "n2", 2025, None), ("ncaa", "p37", "o1", "1", "n1", 2025, None)]  # fmt: skip
    assert set(unmatched["source_player_id"]) == {"p3", "p5", "p8", "p10", "p11", "p14", "p15", "p16", "p18", "p20", "p22", "p23", "p25",
                                                  "p28", "p29", "p31", "p33", "p35", "p39",
                                                  "p50", "p51", "p52", "p62", "p64",
                                                  "p66", "p67", "p68", "p72", "p73"}

    def with_blanks(*pids):
        (tmp_path / "player_overrides.csv").write_text(
            "league,source,source_player_id,athlete_id,verified_by,note\n" + "".join(f"mbb,ncaa,{p},,x,y\n" for p in pids))
        a = player_aliases.build("mbb", hub, pl.DataFrame())[0]
        return set(a.filter(pl.col("match_method") == "person_key").select("source_player_id", "athlete_id").rows())

    base = {("p2", "a1"), ("p37", "o1")}
    assert with_blanks("p2") == base - {("p2", "a1")}  # a blank override withdraws a match of this step
    assert with_blanks("p72") == base | {("p73", "v1")}  # or frees the athlete for the other id
    for nothing in (["p3"], ["p2", "p3"]):  # one the key can't match changes nothing, and says so
        with pytest.raises(AssertionError, match=r"change nothing: \[\('ncaa', 'p3'\)\]"):
            with_blanks(*nothing)


def test_a_roster_that_stops_listing_schools_loses_its_snapshot(monkeypatch, tmp_path):
    """The next fetch drops the season's file and provenance line, so an old link isn't rebuilt off it."""
    rosters = {f"mbb/rosters/parquet/{y}.parquet": ["X HS"] for y in (2024, 2025)}

    def git(repo, *args):
        if args[0] == "ls-tree":
            return "\n".join(rosters).encode()
        if args[0] == "log":
            return b"abc"
        buf = io.BytesIO()
        school = pl.Series(rosters[args[1].removeprefix("origin/main:")], dtype=pl.Utf8)
        pl.DataFrame({"player_id": ["1"], "clean_name": ["A B"], "hometown": ["C, OH"], "high_school": school}).write_parquet(buf)
        return buf.getvalue()

    monkeypatch.setattr(player_aliases, "_git", git)
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)

    def state():
        prov = json.loads((tmp_path / "mbb" / "provenance.json").read_text())
        files = {p.name for p in (tmp_path / "mbb").glob("*.csv.gz")}
        assert files == set(prov)
        return files

    player_aliases._fetch_ncaa_people("mbb")
    assert state() == {"people_ncaa_2024.csv.gz", "people_ncaa_2025.csv.gz"}
    rosters["mbb/rosters/parquet/2024.parquet"] = [None]
    player_aliases._fetch_ncaa_people("mbb")
    assert state() == {"people_ncaa_2025.csv.gz"}
    rosters.clear()
    with pytest.raises(ValueError, match="no mbb/rosters/parquet"):
        player_aliases._fetch_ncaa_people("mbb")
    assert state() == {"people_ncaa_2025.csv.gz"}


@pytest.mark.parametrize(("league", "rows"), [("cfb", 3_400), ("wbb", 60), ("mbb", 40)])
def test_built_person_keys_agree_with_the_other_seasons(league, rows):
    """On the real rosters: hide each matched NCAA id and predict it from the same person's other seasons. Measured
    2026-12-22: 99.72% of 65,689 football ids right, 99.69% of 23,580 women's, 99.56% of 26,446 men's."""
    a = built(league)[0].filter(pl.col("source") == "ncaa")
    assert a.filter(pl.col("match_method") == "person_key").height > rows
    known = (
        a.filter(pl.col("match_method") != "person_key").rename({"valid_from": "season"})
        .select("season", "source_player_id", "athlete_id")
        .join(player_aliases._person_keys(league).filter("_sure"), on=["season", "source_player_id"])
    )  # fmt: skip
    guess = (
        known.join(known, on=player_aliases.PERSON_KEY, suffix="_other").filter(pl.col("season") != pl.col("season_other"))
        .group_by("season", "source_player_id", "athlete_id").agg(pl.col("athlete_id_other").unique())
        .filter(pl.col("athlete_id_other").list.len() == 1)
    )  # fmt: skip
    assert guess.height > 20_000
    assert (guess["athlete_id_other"].list.first() == guess["athlete_id"]).mean() > 0.995


@pytest.mark.parametrize("league", ["nba", "cfb"])
def test_windows_span_seasons(league):
    a = built(league)[0].filter(pl.col("source") != "ncaa")
    assert a.filter(pl.col("valid_to") > pl.col("valid_from")).height > 1000


def _cbs_league(monkeypatch, tmp_path, rows, statline, teams=("1",), overrides=""):
    """A cfb of `teams` (one by default) whose cbs leg is `rows` and whose ESPN stat-line athletes are `statline`."""
    monkeypatch.setattr(player_aliases, "legs", lambda league: pl.DataFrame(rows, schema=player_aliases.LONG))
    monkeypatch.setattr(player_aliases, "statlines", lambda league: pl.DataFrame(
        {"season": [2026] * len(statline), "athlete_id": statline}, schema={"season": pl.Int32, "athlete_id": pl.Utf8}))  # fmt: skip
    (tmp_path / "player_overrides.csv").write_text("league,source,source_player_id,athlete_id,verified_by,note\n" + overrides)
    (tmp_path / "player_match_floors.csv").write_text(
        "league,source,season_from,season_to,floor_pct,note\ncfb,cbs,2026,2026,98.0,test\n"
    )
    monkeypatch.setattr(player_aliases, "CURATED", tmp_path)
    hub = pl.DataFrame({"season": [2026] * len(teams), "team_id": list(teams), "team_id_source": ["espn"] * len(teams)},
                       schema_overrides={"season": pl.Int32})  # fmt: skip
    return player_aliases.build("cfb", hub, pl.DataFrame())[2]


def _cbs(athlete, pid, team="1"):
    return {**_row(2026, team, athlete, pid), "source": "cbs", "unmatched_reason": None}


def test_cfb_cbs_gate_counts_only_athletes_with_an_espn_stat_line(monkeypatch, tmp_path):
    # 10 ESPN athletes with a stat line, all with a CBS id; 10 linemen with none and no CBS id (CBS never lists them)
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(10)] + [_cbs(f"ol{i}", None) for i in range(10)]
    rates = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)])
    r = rates.row(0, named=True)
    assert (r["match_rate"], r["match_rate_statline"], r["n_rows_statline"]) == (50.0, 100.0, 10)
    assert player_aliases.gate("cfb", rates) == []


def test_an_athlete_in_two_legs_counts_once(monkeypatch, tmp_path):
    # CFB 2026: the players leg gives the athlete a CBS id, the rosters leg lists the same athlete without one
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(10)]
    rows += [{**_cbs(f"s{i}", None), "evidence": "rosters"} for i in range(10)]
    r = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)]).row(0, named=True)
    assert (r["n_rows"], r["n_matched"], r["match_rate"]) == (10, 10, 100.0)
    assert (r["n_rows_statline"], r["match_rate_statline"]) == (10, 100.0)


def test_an_id_only_row_counts_as_the_athlete_its_id_matched(monkeypatch, tmp_path):
    # the rosters leg lists the provider id without an ESPN athlete; the players leg matched that id: one person each
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(10)]
    rows += [{**_cbs(None, f"c{i}"), "evidence": "rosters"} for i in range(10)]
    r = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)]).row(0, named=True)
    assert (r["n_rows"], r["n_matched"]) == (10, 10)


def test_an_athlete_is_not_matched_through_another_athletes_id(monkeypatch, tmp_path):
    # z0 holds c0 on team 2, outside the hub, so its row drops; c0 stays matched to s0, which must not match z0
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(10)] + [_cbs("z0", "c0", team="2")]
    r = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)]).row(0, named=True)
    assert (r["n_rows"], r["n_matched"]) == (11, 10)


def test_an_id_only_row_on_a_team_outside_the_hub_is_a_miss(monkeypatch, tmp_path):
    # c0 is s0's on team 1; a rosters row lists c0, with no athlete, on team 2: s0 on team 2 is a person not matched
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(10)] + [{**_cbs(None, "c0", team="2"), "evidence": "rosters"}]
    r = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)]).row(0, named=True)
    assert (r["n_rows"], r["n_matched"]) == (11, 10)


def test_an_override_counts_its_row_as_the_athlete_it_names(monkeypatch, tmp_path):
    # the leg gave c0 to w0; a curated override names s0: one person, s0, matched
    rows = [_cbs("w0", "c0")] + [_cbs(f"s{i}", f"c{i}") for i in range(1, 10)]
    r = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)], overrides="cfb,cbs,c0,s0,test,test\n").row(
        0, named=True
    )
    assert (r["n_rows"], r["n_matched"]) == (10, 10)


def test_cfb_cbs_gate_fails_when_stat_line_athletes_lack_cbs_ids(monkeypatch, tmp_path):
    # 98% of all rows match, but 2 of the 50 stat-line athletes have no CBS id (96%): only the stat-line gate catches it
    rows = [_cbs(f"s{i}", f"c{i}" if i < 8 else None) for i in range(10)] + [_cbs(f"x{i}", f"d{i}") for i in range(90)]
    rates = _cbs_league(monkeypatch, tmp_path, rows, [f"s{i}" for i in range(10)] + [f"x{i}" for i in range(40)])
    r = rates.row(0, named=True)
    assert (r["match_rate"], r["match_rate_statline"]) == (98.0, 96.0)
    assert player_aliases.gate("cfb", rates) == ["cfb cbs 2026: match rate 96.0 < floor 98.0"]


def test_cfb_cbs_gate_leaves_out_a_team_season_cbs_never_covered(monkeypatch, tmp_path, capsys):
    # 2018: 15 FCS team-seasons carry no CBS id on any row (CBS has no box scores for them); the 2026-11-25 Fox/Yahoo
    # re-run added 84 of their stat-line athletes and took the gated rate from 96.25 to 94.1 with no CBS match lost
    rows = ([_cbs(f"s{i}", f"c{i}") for i in range(98)] + [_cbs(f"m{i}", None) for i in range(2)]
            + [_cbs(f"u{i}", None, team="2") for i in range(4)])  # fmt: skip
    rates = _cbs_league(monkeypatch, tmp_path, rows, [r["athlete_id"] for r in rows], teams=("1", "2"))
    r = rates.row(0, named=True)
    assert (r["n_rows_statline"], r["n_matched_statline"], r["match_rate_statline"]) == (100, 98, 98.0)  # not 98 / 104
    assert r["n_rows"] == 104  # the all-rows rate still counts them
    assert "cfb cbs 2026: 1 team-seasons with no cbs id on any row (4 stat-line rows) left out" in capsys.readouterr().out
    assert player_aliases.gate("cfb", rates) == []


def test_cfb_cbs_gate_fails_when_uncovered_team_seasons_are_too_wide(monkeypatch, tmp_path):
    # a fill that lost a whole team's CBS ids looks like no coverage: past 5% of the stat-line rows it fails, not hides
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(90)] + [_cbs(f"u{i}", None, team="2") for i in range(10)]
    with pytest.raises(ValueError, match=r"over 5% of the stat-line rows for \[\('cbs', 2026\)\]"):
        _cbs_league(monkeypatch, tmp_path, rows, [r["athlete_id"] for r in rows], teams=("1", "2"))


@pytest.mark.parametrize("statline", [[], ["zzz"], ["s1"]])
def test_cfb_cbs_gate_never_falls_back_to_all_rows(monkeypatch, tmp_path, statline):
    """No snapshot, one sharing no athlete with the leg (id drift), or one covering under a quarter of it: the build fails."""
    rows = [_cbs(f"s{i}", f"c{i}") for i in range(5)]
    with pytest.raises(ValueError, match="no espn_statline snapshot"):
        _cbs_league(monkeypatch, tmp_path, rows, statline)


def test_other_legs_keep_the_all_rows_gate():
    rates = built("cfb")[2]
    assert rates.filter(pl.col("source") != "cbs")["match_rate_statline"].null_count() == rates.filter(
        pl.col("source") != "cbs"
    ).height
    assert rates.filter(pl.col("source") == "cbs")["match_rate_statline"].null_count() == 0


def test_torvik_fetch_decodes_utf8_and_refuses_a_changed_layout(monkeypatch, tmp_path):
    def row(name, pid, n=67):
        f = ["x"] * n
        for i, v in ((0, name), (1, "Duke"), (27, "1"), (31, "2026"), (32, pid)):
            if i < n:
                f[i] = v
        return ",".join(f'"{v}"' for v in f)

    class R:
        def __init__(self, body):
            self.content = body.encode("utf-8")

        def raise_for_status(self):
            pass

    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    monkeypatch.setattr(player_aliases, "TORVIK", {"mbb": 2026})
    monkeypatch.setattr(player_aliases, "current_season", lambda ending_year: 2026)
    monkeypatch.setattr(player_aliases.requests, "get", lambda *a, **k: R(row("Mathis Mönninghoff", "7") + "\n"))
    player_aliases._fetch_torvik("mbb", pause=0)
    assert player_aliases._read(tmp_path / "mbb" / "torvik_2026.csv.gz")["player_name"].to_list() == ["Mathis Mönninghoff"]
    monkeypatch.setattr(player_aliases.requests, "get", lambda *a, **k: R(row("A", "7") + "\n" + row("B", "8", n=30)))
    with pytest.raises(ValueError, match="1 of 2 rows have under 33 fields"):
        player_aliases._fetch_torvik("mbb", pause=0)


def _refused(url, params=None, headers=None, timeout=None, **k):
    r = requests.Response()
    r.status_code, r.reason, r.url = 403, "Forbidden", f"{url}?year={params['year']}&csv=1"
    return r


def _unreachable(*a, **k):
    raise requests.ConnectionError("connection reset")


@pytest.mark.parametrize(("get", "why"), [(_refused, "HTTP 403"), (_unreachable, "ConnectionError")])
def test_torvik_refused_keeps_the_committed_snapshot(monkeypatch, tmp_path, capsys, get, why):
    # 2026-11-25: barttorvik.com answered the droplet 403 and failed mbb's whole stage 10 (its raw/ reverted)
    lg = tmp_path / "mbb"
    lg.mkdir()
    snap = team_aliases._gz_csv(pl.DataFrame({"player_id": ["7"], "player_name": ["A"], "team": ["Duke"], "number": ["1"]}))
    (lg / "torvik_2025.csv.gz").write_bytes(snap)
    monkeypatch.delenv("SDV_API_PROXY", raising=False)
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    monkeypatch.setattr(player_aliases, "TORVIK", {"mbb": 2025})
    monkeypatch.setattr(player_aliases, "current_season", lambda ending_year: 2026)
    monkeypatch.setattr(player_aliases.requests, "get", get)
    player_aliases._fetch_torvik("mbb", pause=0)
    assert (lg / "torvik_2025.csv.gz").read_bytes() == snap
    assert sorted(p.name for p in lg.iterdir()) == ["torvik_2025.csv.gz"]
    out = capsys.readouterr().out
    assert f"WARNING: torvik mbb 2025: barttorvik.com answered {why}" in out and "(2025-2025)" in out
    assert "no Torvik snapshot at all for [2026]" in out  # the new season stays absent, and the log says so


def test_torvik_refused_with_no_snapshot_raises(monkeypatch, tmp_path):
    monkeypatch.delenv("SDV_API_PROXY", raising=False)
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    monkeypatch.setattr(player_aliases, "TORVIK", {"mbb": 2026})
    monkeypatch.setattr(player_aliases, "current_season", lambda ending_year: 2026)
    monkeypatch.setattr(player_aliases.requests, "get", _refused)
    with pytest.raises(requests.HTTPError, match="403"):
        player_aliases._fetch_torvik("mbb", pause=0)


def _torvik_row(season, pid):
    f = ["x"] * 33
    for i, v in ((0, f"P{pid}"), (1, "Duke"), (27, "1"), (31, str(season)), (32, pid)):
        f[i] = v
    return ",".join(f'"{v}"' for v in f) + "\n"


def test_torvik_refused_directly_goes_through_the_proxy(monkeypatch, tmp_path, capsys):
    # 2026-11-25: the droplet gets 403 directly and 200 through the decodo proxy
    calls = []

    class R:
        def __init__(self, body):
            self.content = body.encode("utf-8")

        def raise_for_status(self):
            pass

    def get(url, params=None, headers=None, timeout=None, proxies=None):
        calls.append((params["year"], proxies))
        if proxies is None:
            return _refused(url, params)
        assert proxies == {"http": "http://u:p@proxy:7000", "https": "http://u:p@proxy:7000"}
        return R(_torvik_row(params["year"], str(params["year"])))

    monkeypatch.setenv("SDV_API_PROXY", "http://u:p@proxy:7000")
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    monkeypatch.setattr(player_aliases, "TORVIK", {"mbb": 2025})
    monkeypatch.setattr(player_aliases, "current_season", lambda ending_year: 2026)
    monkeypatch.setattr(player_aliases.requests, "get", get)
    player_aliases._fetch_torvik("mbb", pause=0)
    # one direct try, then that season and the next straight through the proxy
    assert [(s, p is not None) for s, p in calls] == [(2025, False), (2025, True), (2026, True)]
    for s in (2025, 2026):
        assert player_aliases._read(tmp_path / "mbb" / f"torvik_{s}.csv.gz")["player_id"].to_list() == [str(s)]
    out = capsys.readouterr().out
    assert "retrying through $SDV_API_PROXY" in out and "WARNING" not in out
    assert "u:p@" not in out  # the proxy URL carries credentials


def test_torvik_refused_through_the_proxy_keeps_the_committed_snapshot(monkeypatch, tmp_path, capsys):
    lg = tmp_path / "mbb"
    lg.mkdir()
    snap = team_aliases._gz_csv(pl.DataFrame({"player_id": ["7"], "player_name": ["A"], "team": ["Duke"], "number": ["1"]}))
    (lg / "torvik_2025.csv.gz").write_bytes(snap)
    monkeypatch.setenv("SDV_API_PROXY", "http://u:p@proxy:7000")
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    monkeypatch.setattr(player_aliases, "TORVIK", {"mbb": 2025})
    monkeypatch.setattr(player_aliases, "current_season", lambda ending_year: 2026)
    monkeypatch.setattr(player_aliases.requests, "get", _refused)
    player_aliases._fetch_torvik("mbb", pause=0)
    assert (lg / "torvik_2025.csv.gz").read_bytes() == snap
    out = capsys.readouterr().out
    assert "WARNING: torvik mbb 2025: barttorvik.com answered HTTP 403 through $SDV_API_PROXY" in out
    assert "u:p@" not in out


def test_torvik_leg_is_published():
    a = built("mbb")[0].filter(pl.col("source") == "torvik")
    assert a.height > 50_000
    assert set(a["match_method"]) <= {"name_jersey", "name", "last_jersey", "propagated"}


def test_torvik_tiers_on_a_synthetic_season(monkeypatch, tmp_path):
    """Name + jersey, then name, then last name + jersey, each only on a key unique on both sides of the block."""
    lg = tmp_path / "mbb"
    lg.mkdir()
    torvik = pl.DataFrame({
        "player_id": ["1", "2", "3", "4", "5", "6", "7", "8"],
        "player_name": ["José Núñez", "Al Smith", "Al Smith", "Bo Jones Jr.", "Cy Young", "Di Lee", "Ed Ray", "Ed Ray"],
        "team": ["Duke", "Duke", "Duke", "Duke", "Duke", "Nowhere St.", "Duke", "Duke"],
        "number": ["01", "", "", "9", "4", "2", "12", "--"],
    })  # fmt: skip
    espn = pl.DataFrame({
        "season": ["2026"] * 7, "espn_team_id": ["150"] * 7,
        "espn_athlete_id": ["a1", "a2", "a3", "a4", "a5", "a7", "a8"],
        "espn_full_name": ["Jose Nunez", "Al Smith", "Al Smith", "Bo Jones", "Cyrus Young", "Ed Ray", "Ed Ray"],
        "espn_jersey": ["1", "3", "5", "9", "4", "12", "20"],
    })  # fmt: skip
    (lg / "torvik_2026.csv.gz").write_bytes(team_aliases._gz_csv(torvik))
    (lg / "mbb_player_crosswalk_2026.csv.gz").write_bytes(team_aliases._gz_csv(espn))
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    ta = pl.DataFrame({"source": ["torvik"], "name_kind": ["name"], "value": ["Duke"], "team_id": ["150"],
                       "valid_from": [2026], "valid_to": [2026]}, schema_overrides={"valid_from": pl.Int32, "valid_to": pl.Int32})  # fmt: skip
    got = {
        r["source_player_id"]: (r["athlete_id"], r["match_method"], r["unmatched_reason"])
        for r in pl.concat(player_aliases._torvik_legs("mbb", ta)).to_dicts()
    }
    assert got["1"] == ("a1", "name_jersey", None)  # accents folded, Torvik's "01" is ESPN's "1"
    # two Ed Rays: #12 matches on name + jersey, which leaves the other one unique by name alone
    assert got["7"] == ("a7", "name_jersey", None) and got["8"] == ("a8", "name", None)
    assert got["4"] == ("a4", "name_jersey", None)  # Jr. dropped
    assert got["5"] == ("a5", "last_jersey", None)  # Cy / Cyrus: last name + jersey
    # two Al Smiths with no Torvik jersey: a tie on every tier stays unmatched, never guessed
    assert got["2"][0] is None and got["3"][0] is None and got["2"][2].startswith("no unique name match")
    assert got["6"][0] is None and got["6"][2].startswith("no ESPN team")



def test_jersey_drops_only_a_leading_zero_before_1_to_9():
    df = pl.DataFrame({"j": ["01", "0", "00", "09", "10", "--", " 7 "]})
    assert df.select(player_aliases._jersey("j"))["j"].to_list() == ["1", "0", "00", "9", "10", None, "7"]


def test_recruit_tiers_on_a_synthetic_class(monkeypatch, tmp_path):
    """On3 (with its 247 id) -> CFBD recruit -> ESPN athlete, in the (class, ESPN team) block; ties stay unmatched."""
    lg = tmp_path / "cfb"
    lg.mkdir()
    on3 = pl.DataFrame(
        {
            "on3_person_key": ["o1", "o2", "o3", "o4", "o5", "o6", "o7"],
            "sports247_player_id": ["s1", None, "s3", "s4", "s5", "s6", "s7"],
            "name": [
                "Arch Manning",
                "Bo Jones Jr.",
                "Al Smith",
                "Al Smith",
                "Cy Young",
                "Di Lee",
                "Ed Ray",
            ],
            "position": ["QB", "RB", "WR", "CB", "TE", "OT", "LB"],
            "status": ["Enrolled"] * 7,
            "on3_org_key": ["23628"] * 5 + ["999", "23628"],
            "on3_org_name": ["Texas Longhorns"] * 5 + ["Nowhere", "Texas Longhorns"],
        }
    )
    cfbd = pl.DataFrame(
        {
            "cfbd_recruit_id": ["c1", "c2", "c3", "c4", "c5", "c7", "c8"],
            "athlete_id": ["a1", "a2", "a3", "a4", None, "a7", "a8"],
            "name": [
                "Arch Manning",
                "Bo Jones",
                "Al Smith",
                "Al Smith",
                "Cy Young",
                "Ed Ray",
                "Ed Ray",
            ],
            "committed_to": ["Texas"] * 7,
            "position": ["PRO", "RB", "WR", "S", "TE", "OLB", "ILB"],
        }
    )
    (lg / "on3_recruits_2023.csv.gz").write_bytes(team_aliases._gz_csv(on3))
    (lg / "cfbd_recruits_2023.csv.gz").write_bytes(team_aliases._gz_csv(cfbd))
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    teams = pl.DataFrame({"committed_to": ["Texas"], "team_id": ["251"]})
    monkeypatch.setattr(player_aliases, "_cfbd_team_ids", lambda: teams)
    ta = pl.DataFrame(
        {
            "source": ["on3"],
            "id_kind": ["school"],
            "source_id": ["23628"],
            "team_id": ["251"],
        }
    )
    rows = pl.concat(player_aliases._recruit_legs("cfb", ta))
    assert rows.select("source", "source_player_id").is_unique().all() and rows.height == 11  # 6 On3 + 5 with a 247 id
    got = {
        (r["source"], r["source_player_id"]): (
            r["athlete_id"],
            r["match_method"],
            r["unmatched_reason"],
        )
        for r in rows.to_dicts()
    }
    assert got[("on3", "o1")] == ("a1", "name", None)  # QB vs CFBD's PRO: the name tier
    assert got[("sports247", "s1")] == ("a1", "name", None)
    assert got[("on3", "o2")] == (
        "a2",
        "name_position",
        None,
    )  # Jr. dropped; no 247 id, so no sports247 row
    assert ("sports247", None) not in got
    # two Al Smiths at Texas: the WR matches on name + position, which leaves the other unique by name alone
    assert got[("on3", "o3")] == ("a3", "name_position", None)
    assert got[("on3", "o4")] == ("a4", "name", None)
    # two CFBD Ed Rays and neither position agrees: a tie on every tier stays unmatched, never guessed
    assert got[("on3", "o7")][0] is None
    assert got[("on3", "o7")][2].startswith("no unique name match")
    assert (
        got[("on3", "o5")][0] is None and "no ESPN athlete" in got[("on3", "o5")][2]
    )  # no CFBD athleteId
    assert (
        "on3",
        "o6",
    ) not in got  # committed to a school the On3 directory doesn't map: not a candidate
    assert rows.schema["season"] == pl.Int32 and rows.schema["athlete_id"] == pl.Utf8


def _recruits_with_rosters(monkeypatch, tmp_path, on3, cfbd, rosters):
    """_recruit_legs' On3 rows for {class: [(key, name)]}, {class: [(id, athlete, name)]} and {season: [(athlete, name)]},
    all committed to / rostered at team 251."""
    lg = tmp_path / "cfb"
    lg.mkdir()

    def write(name, rows, cols, **const):
        df = pl.DataFrame(rows, schema=dict.fromkeys(cols, pl.Utf8), orient="row")
        df = df.with_columns(pl.lit(v, pl.Utf8).alias(c) for c, v in const.items())
        (lg / name).write_bytes(team_aliases._gz_csv(df))

    for y, rows in on3.items():
        write(
            f"on3_recruits_{y}.csv.gz", rows, ["on3_person_key", "name"],
            sports247_player_id=None, position="QB", status="Enrolled", on3_org_key="23628", on3_org_name="Texas",
        )  # fmt: skip
    for y, rows in cfbd.items():
        write(
            f"cfbd_recruits_{y}.csv.gz", rows, ["cfbd_recruit_id", "athlete_id", "name"],
            committed_to="Texas", position="QB",
        )  # fmt: skip
    for y, rows in rosters.items():
        write(f"espn_roster_{y}.csv.gz", rows, ["athlete_id", "full_name"], team_id="251")
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    teams = pl.DataFrame({"committed_to": ["Texas"], "team_id": ["251"]})
    monkeypatch.setattr(player_aliases, "_cfbd_team_ids", lambda: teams)
    ta = pl.DataFrame({"source": ["on3"], "id_kind": ["school"], "source_id": ["23628"], "team_id": ["251"]})
    rows = pl.concat(player_aliases._recruit_legs("cfb", ta)).filter(pl.col("source") == "on3")
    assert rows["source_player_id"].is_unique().all()
    return {r["source_player_id"]: (r["athlete_id"], r["match_method"], r["unmatched_reason"]) for r in rows.to_dicts()}


def test_recruit_roster_tier_rules(monkeypatch, tmp_path):
    """ESPN's rosters fill a recruit CFBD gives no athlete, and overrule CFBD only on a unique name match."""
    on3 = {
        2022: [
            ("placeholder", "Al Ames"), ("no_cfbd", "Bo Best"), ("wrong_link", "Cam Cole"), ("nickname", "Tedarrell Dent"),
            ("taken", "Dorian Ellis"), ("owner", "Ed Ellis"), ("older", "Fay Fox"), ("vet", "Gus Gray"),
            ("tie", "Hal Hunt"), ("late", "Ian Ives"), ("dup_name", "Jo Jones"), ("gone", "Kit King"), ("twice", "Lee Long"),
        ],
        2023: [("twice_again", "Lee Long"), ("reclass", "Al Ames")],
    }  # fmt: skip
    cfbd = {
        2022: [
            ("c1", "-9", "Al Ames"), ("c3", "33", "Cam Cole"), ("c4", "4", "Tedarrell Dent"), ("c5", "5", "Dorian Ellis"),
            ("c7", "7", "Fay Fox"), ("c11", "110", "Jo Jones"), ("c12", "-12", "Kit King"),
        ],
        2023: [("c15", "1", "Al Ames")],
    }  # fmt: skip
    rosters = {
        2021: [("7", "Finn Fox"), ("8", "Gus Gray")],
        2022: [
            ("1", "Al Ames"), ("2", "Bo Best Jr."), ("3", "Cam Cole"), ("33", "Cy Cole"), ("4", "T.J. Dent"), ("5", "Ed Ellis"),
            ("7", "Finn Fox"), ("8", "Gus Gray"), ("9", "Hal Hunt"), ("90", "Hal Hunt"), ("11", "Jo Jones"),
            ("110", "Jo Jones"),
        ],
        2023: [("10", "Ian Ives"), ("13", "Lee Long")],
        2024: [("12", "Kit King")],
    }  # fmt: skip
    got = _recruits_with_rosters(monkeypatch, tmp_path, on3, cfbd, rosters)
    roster = lambda a: (a, "roster_name", None)
    assert got["no_cfbd"] == roster("2")
    assert got["wrong_link"] == roster("3")  # CFBD's 33 is Cy Cole
    assert got["nickname"] == ("4", "name_position", None)  # no roster athlete of that name: CFBD's stays
    assert got["owner"] == roster("5")
    assert got["taken"] == (None, None, "CFBD's athlete is another player")  # 5 is Ed Ellis, a recruit himself
    assert got["older"] == (None, None, "CFBD's athlete is another player")  # Finn Fox was on the 2021 roster
    assert got["vet"][0] is None  # the only Gus Gray was there before the class
    assert got["tie"][0] is None
    assert got["late"] == roster("10")  # first on the roster the season after the class
    assert got["dup_name"] == ("110", "name_position", None)  # ESPN lists him twice: CFBD's id stays
    assert got["gone"][0] is None  # the placeholder is dropped, and 2024 is past the window
    # one athlete in two classes: the recruit CFBD already ties to him by name keeps him, else neither gets him
    assert got["reclass"] == ("1", "name_position", None)
    assert got["placeholder"][0] is None
    assert got["twice"][0] is None and got["twice_again"][0] is None


def test_mbb_recruits_match_the_season_after_their_class(monkeypatch, tmp_path):
    """No CFBD list: rosters alone, a class's first season being its year + 1 (seasons are ending years)."""
    lg = tmp_path / "mbb"
    lg.mkdir()

    def write(name, cols, rows):
        df = pl.DataFrame(rows, schema=dict.fromkeys(cols, pl.Utf8), orient="row")
        (lg / name).write_bytes(team_aliases._gz_csv(df))

    write(
        "on3_recruits_2024.csv.gz",
        ["on3_person_key", "sports247_player_id", "name", "position", "status", "on3_org_key", "on3_org_name"],
        [
            (key, s247, name, "SF", "Enrolled", "7494", "Duke Blue Devils")
            for key, s247, name in (("o1", "s1", "New Freshman"), ("o2", None, "Class Year"), ("o3", None, "Two Later"))
        ],
    )
    cols = ["espn_team_id", "espn_athlete_id", "espn_full_name"]
    write("mbb_player_crosswalk_2024.csv.gz", cols, [("150", "a2", "Class Year")])
    write("mbb_player_crosswalk_2025.csv.gz", cols, [("150", "a1", "New Freshman"), ("150", "a2", "Class Year")])
    write("mbb_player_crosswalk_2027.csv.gz", cols, [("150", "a3", "Two Later")])
    monkeypatch.setattr(player_aliases, "RAW", tmp_path)
    ta = pl.DataFrame({"source": ["on3"], "id_kind": ["school"], "source_id": ["7494"], "team_id": ["150"]})
    rows = pl.concat(player_aliases._recruit_legs("mbb", ta)).to_dicts()
    got = {(r["source"], r["source_player_id"]): (r["season"], r["athlete_id"], r["match_method"]) for r in rows}
    assert got == {
        ("on3", "o1"): (2025, "a1", "roster_name"),
        ("on3", "o2"): (2025, None, None),  # on the team the season before: not this class's recruit
        ("on3", "o3"): (2025, None, None),
        ("sports247", "s1"): (2025, "a1", "roster_name"),
    }
    assert all("year=2024" in r["evidence"] and "sportKey=2" in r["evidence"] for r in rows)


def test_built_rows_have_one_order():
    """No two rows tie on the sort key, so a rebuild of the same inputs writes the same bytes."""
    key = ["athlete_id", "source", "source_player_id", "valid_from", "team_id", "source_team_id", "match_method"]
    for league in ("cfb", "mbb"):
        aliases, _, _ = built(league)
        assert aliases.select(key).is_unique().all(), league
        assert aliases.equals(aliases.sort(key, nulls_last=True)), league


def test_built_mbb_recruits_are_espn_athletes():
    """Real captures: 13 classes, one ESPN athlete per recruit, and players whose ids are known."""
    aliases, _, _ = built("mbb")
    rec = aliases.filter(pl.col("source").is_in(["on3", "sports247"]))
    assert rec["match_method"].unique().to_list() == ["roster_name"]
    assert rec["athlete_id"].str.contains(r"^\d+$").all()
    assert rec.select("source", "athlete_id").is_unique().all()
    assert rec.filter(pl.col("source") == "on3").height > 3_200
    got = {(r["athlete_id"], r["team_id"], r["valid_from"]) for r in rec.filter(pl.col("source") == "sports247").to_dicts()}
    # Zion Williamson (class 2018) and Cooper Flagg (class 2024), both Duke
    assert {("4395628", "150", 2019), ("5041939", "150", 2025)} <= got


def test_built_cfb_recruits_are_espn_athletes():
    """No CFBD placeholder (negative) id, and no ESPN athlete on two recruits of one source."""
    aliases, _, _ = built("cfb")
    rec = aliases.filter(pl.col("source").is_in(["on3", "sports247"]))
    assert rec.filter(pl.col("match_method") == "roster_name").height > 13_000
    assert rec["athlete_id"].str.contains(r"^\d+$").all()
    assert rec.select("source", "athlete_id").is_unique().all()


def test_on3_rows_take_the_247_id_from_its_rating_link():
    item = {
        "person": {"key": 7353, "fullName": "Arch Manning", "position": {"abbr": "QB"}},
        "ratings": [
            {"type": "On3", "link": None},
            {"type": "247", "link": "https://247sports.com/player/46080533/"},
        ],
        "status": {
            "type": "Enrolled",
            "committedAsset": {
                "key": 23628,
                "fullName": "Texas Longhorns",
                "orgType": "College",
            },
        },
    }
    r = player_aliases._on3_rows(item)
    assert (r["on3_person_key"], r["sports247_player_id"], r["on3_org_key"]) == (
        7353,
        "46080533",
        23628,
    )
    item["status"]["committedAsset"]["orgType"] = "HighSchool"
    assert player_aliases._on3_rows(item)["on3_org_key"] is None
