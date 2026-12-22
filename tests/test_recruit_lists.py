"""The hand-run On3 recruit list capture (sdv_reference/recruit_lists.py), offline."""

import pytest

from sdv_reference import player_aliases, recruit_lists


def _recruit(key):
    return {"person": {"key": key, "fullName": f"Recruit {key}", "position": {"abbr": "PG"}},
            "status": {"type": "Signed", "committedAsset": {"key": 9, "orgType": "College", "fullName": "Duke"}},
            "ratings": [{"type": "247", "link": f"https://247sports.com/player/recruit-{key}0/"}]}  # fmt: skip


class _Resp:
    def __init__(self, body, status):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Session:
    """`pages` answers the first read; `again`, when given, the second one with the other page size."""

    def __init__(self, pages, count, status=200, again=None):
        self.pages, self.count, self.status, self.again, self.asked = pages, count, status, again, []

    def get(self, url, params, headers, timeout):
        assert url == player_aliases.ON3_LIST and params["sportKey"] == 2
        assert headers["User-Agent"] == player_aliases.UA["User-Agent"]  # says who is asking
        self.asked.append(params["page"])
        second = self.again is not None and params["limit"] == recruit_lists.RECHECK_PAGE
        pages = self.again if second else self.pages
        return _Resp({"pagination": {"pageCount": len(pages), "count": self.count},
                      "list": pages[params["page"] - 1]}, self.status)  # fmt: skip


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(recruit_lists.time, "sleep", lambda s: None)


def test_every_page_is_read():
    s = _Session([[_recruit(1), _recruit(2)], [_recruit(3)]], 3)
    df = recruit_lists.class_list(s, 2026).sort("on3_person_key")
    assert s.asked == [1, 2]
    assert df["on3_person_key"].to_list() == ["1", "2", "3"]
    assert df["sports247_player_id"].to_list() == ["10", "20", "30"]
    assert df["on3_org_key"].unique().to_list() == ["9"]


def test_a_short_list_and_a_refusal_stop_the_capture():
    with pytest.raises(AssertionError, match="1 rows for 2"):  # half the class is missing, however often it is read
        recruit_lists.class_list(_Session([[_recruit(1)]], 2), 2026)
    with pytest.raises(AssertionError, match="a recruit twice"):
        recruit_lists.class_list(_Session([[_recruit(1), _recruit(1)]], 2), 2026)
    with pytest.raises(RuntimeError, match="HTTP 403; stopped"):
        recruit_lists.class_list(_Session([[_recruit(1)]], 1, status=403), 2026)


def test_a_miscount_needs_a_second_read_that_agrees():
    """On3 counted 341 men's basketball recruits for 2025 and listed 340 (2026-12-22)."""
    everyone = [_recruit(i) for i in range(1, 341)]
    s = _Session([everyone[:250], everyone[250:]], 341, again=[everyone[:100], everyone[100:]])
    assert recruit_lists.class_list(s, 2025).height == 340
    assert s.asked == [1, 2, 1, 2]
    with pytest.raises(AssertionError, match="shifted between reads"):  # the second read finds the missing recruit
        recruit_lists.class_list(_Session([everyone], 341, again=[everyone + [_recruit(341)]]), 2025)
    with pytest.raises(AssertionError, match="shifted between reads"):  # same size, another recruit missing
        recruit_lists.class_list(_Session([everyone], 341, again=[everyone[1:] + [_recruit(341)]]), 2025)


def test_the_columns_are_stage_10s():
    """A class captured here and one stage 10 snapshots must read the same."""
    have = player_aliases._read(player_aliases.RAW / "cfb" / "on3_recruits_2024.csv.gz").columns
    assert list(player_aliases._on3_rows({})) == have
