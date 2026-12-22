"""The one-off recruit list capture (sdv_reference/recruit_lists.py), offline."""

import pytest

from sdv_reference import player_aliases, recruit_lists


def _recruit(key, school=None, signed=None):
    inst = lambda i: {"institutionKey": i, "name": f"School {i}"} if i else None
    return {"key": key, "firstName": " Al ", "lastName": f"Recruit{key}", "primaryPosition": "QB",
            "committedInstitution": inst(school), "signedInstitution": inst(signed)}  # fmt: skip


class _Resp:
    def __init__(self, body, status=200):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class _Session:
    """Serves `pages`; the home page sets the guest cookie."""

    def __init__(self, pages, count, status=200):
        self.pages, self.count, self.status, self.cookies, self.asked = pages, count, status, {}, []

    def get(self, url, params=None, headers=None):
        if params is None:
            self.cookies["JWT"] = "guest"
            return _Resp(None)
        assert headers["Authorization"] == "Bearer guest"
        self.asked.append(params["page"])
        body = {"pagination": {"pageCount": len(self.pages), "count": self.count}, "players": self.pages[params["page"] - 1]}
        return _Resp(body, self.status)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(recruit_lists.time, "sleep", lambda s: None)


def test_every_page_is_read_and_the_signed_school_wins():
    s = _Session([[_recruit(1, school=10), _recruit(2, school=10, signed=20)], [_recruit(3)]], 3)
    df = recruit_lists.class_list(s, "sports247", 1, 2026).sort("sports247_player_id")
    assert s.asked == [1, 2]
    assert df["sports247_player_id"].to_list() == ["1", "2", "3"]
    assert df["institution_key"].to_list() == ["10", "20", None]
    assert df["name"][0] == "Al Recruit1"


def test_a_short_list_a_refusal_and_a_missing_token_stop_the_capture():
    with pytest.raises(AssertionError, match="shifted between pages"):
        recruit_lists.class_list(_Session([[_recruit(1)]], 2), "sports247", 1, 2026)
    with pytest.raises(RuntimeError, match="HTTP 403; stopped"):
        recruit_lists.class_list(_Session([[_recruit(1)]], 1, status=403), "sports247", 1, 2026)
    s = _Session([[_recruit(1)]], 1)
    s.get = lambda url, **kw: _Resp(None)
    with pytest.raises(RuntimeError, match="no guest token"):
        recruit_lists.class_list(s, "sports247", 1, 2026)


def test_the_on3_columns_are_stage_10s(monkeypatch):
    """A class captured here and one stage 10 snapshots must read the same."""
    have = player_aliases._read(player_aliases.RAW / "cfb" / "on3_recruits_2024.csv.gz").columns
    assert list(player_aliases._on3_rows({})) == have
