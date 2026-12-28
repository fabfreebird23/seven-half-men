"""Two keepers in one round are two picks, on the board and on the strip."""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import draftboard, theme

ORDER = ["a", "b", "c"]


def traded(rnd, original, now, season=2027):
    return {"season": str(season), "round": rnd, "roster_id": original,
            "previous_owner_id": original, "owner_id": now}


@pytest.fixture
def league(monkeypatch):
    monkeypatch.setattr(draftboard.sleeper, "get_rosters", lambda lid: [
        {"roster_id": i, "owner_id": o} for i, o in ((1, "a"), (2, "b"), (3, "c"))])

    def trades(*rows):
        monkeypatch.setattr(draftboard.sleeper, "get_traded_picks", lambda lid: list(rows))
    trades()
    return trades


def keep(*names, rnd=9):
    return [{"round": rnd, "name": n, "kind": "keeper"} for n in names]


def row(rnd, keepers, season=2027):
    return draftboard.grid(ORDER, season=season, keepers=keepers, league_id="x")[rnd - 1]


def test_two_keepers_take_his_pick_and_the_one_he_traded_for(league):
    league(traded(9, original=3, now=1))
    got = row(9, {"a": keep("One", "Two"), "b": keep("Bee")})
    assert [(c.player, c.held_by) for c in got] == [("Two", "a"), ("Bee", "b"), ("One", "a")]
    assert got[2].owner_id == "c", "the column is still where the pick came from"


def test_a_keeper_on_an_acquired_pick_when_his_own_is_gone(league):
    league(traded(9, original=1, now=2), traded(9, original=3, now=1))
    got = row(9, {"a": keep("One")})
    assert [(c.kind, c.player) for c in got] == [("traded", ""), ("open", ""), ("keeper", "One")]


def test_the_later_pick_goes_and_the_other_is_live(league):
    """The rule until 2026-12-28 was his own pick first."""
    league(traded(9, original=3, now=1))
    assert [c.kind for c in row(9, {"a": keep("One")})] == ["open", "open", "keeper"]
    league(traded(10, original=3, now=1))
    assert [c.kind for c in row(10, {"a": keep("One", rnd=10)})] == ["keeper", "open", "traded"]


def test_every_keeper_is_on_the_board_once(league):
    league(traded(9, 3, 1), traded(9, 2, 1))
    board = draftboard.grid(ORDER, season=2027, league_id="x",
                            keepers={"a": keep("One", "Two", "Three") + keep("Four", rnd=4)})
    names = [c.player for r in board for c in r if c.player]
    assert sorted(names) == ["Four", "One", "Three", "Two"]
    caps = {c["owner_id"]: c for c in draftboard.capital(
        ORDER, {"a": keep("One", "Two", "Three") + keep("Four", rnd=4)}, 2027, "x")}
    assert (caps["a"]["held"], caps["a"]["eaten"], caps["a"]["live"]) == (18, 4, 14)
    assert sum(c["held"] for c in caps.values()) == 48, "a trade moves picks, it does not make them"


def test_a_2027_trade_is_not_on_the_2026_board(league):
    league(traded(9, 3, 1))
    assert all(c.kind == "open" for c in row(9, {}, season=2026))


def test_the_strip_shows_every_pick_in_a_round():
    got = theme.capital_states(Counter({1: 1, 2: 2, 3: 2, 4: 2, 5: 1}), Counter({3: 1, 4: 2, 5: 1}), 6)
    assert got == ["live", "extra", ["eaten", "extra"], ["eaten", "eaten"], "eaten", "traded"]
    html = theme.capital_strip(got)
    assert html.count("<i ") == 6 and html.count('<b class="eaten">') == 3 and html.count('<b class="extra">') == 1
