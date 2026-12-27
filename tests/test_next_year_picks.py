"""A keeper is paid for in NEXT season's draft, with next season's picks.

Until 2026-12-26 the board bumped keepers against the 2026 picks: fourteen
rounds, every one of them already spent, and blind to every 2027 pick that had
been traded. Rookie slots read R14 and R12 on a sixteen-round board, and a
manager who had sold his 5th was still quoted a 5th.
"""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import config, draftboard, engine, rulebook, valueboard

PMAP = {
    "r1": {"full_name": "Rook One", "position": "RB"},
    "r2": {"full_name": "Rook Two", "position": "WR"},
    "r3": {"full_name": "Rook Three", "position": "TE"},
    "five": {"full_name": "Fifth Rounder", "position": "WR"},
    "five2": {"full_name": "Other Fifth", "position": "RB"},
    "wire": {"full_name": "Wire Find", "position": "RB"},
}
RANKS = {"r1": 10, "r2": 20, "r3": 30, "five": 12, "five2": 14, "wire": 60}


class Hist:
    def is_rookie_keeper_eligible(self, pid): return pid.startswith("r")
    def has_rookie_draft_provenance(self, pid): return pid.startswith("r")
    def keeper_year(self, pid): return 0
    def keeper_anchor(self, pid): return {"five": 5, "five2": 5}.get(pid)
    def draft_round(self, pid): return self.keeper_anchor(pid)


def traded(season, rnd, original, now, previous=None):
    return {"season": str(season), "round": rnd, "roster_id": original,
            "previous_owner_id": previous or original, "owner_id": now}


@pytest.fixture
def league(monkeypatch):
    """rows(players, *trades) for manager `a`, on real pick ownership."""
    monkeypatch.setattr(draftboard.sleeper, "get_rosters", lambda lid: [
        {"roster_id": i, "owner_id": o} for i, o in ((1, "a"), (2, "b"), (3, "c"))])
    monkeypatch.setattr(valueboard.sleeper, "get_players", lambda: PMAP)
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: RANKS.get(str(pid)))

    def price(players, *trades):
        monkeypatch.setattr(draftboard.sleeper, "get_traded_picks", lambda lid: list(trades))
        monkeypatch.setattr(valueboard, "on_taxi", lambda lid: {})
        monkeypatch.setattr(valueboard, "_roster_players", lambda lid: {"a": list(players)})
        return {r["player_id"]: r for r in valueboard.rows("x", 2026, hist=Hist())}
    yield price
    engine.set_value_curve(None)


def test_rookie_slots_take_the_last_two_rounds_of_the_sixteen(league):
    got = league(["r1", "r2", "r3"])
    assert (got["r1"]["cost"], got["r2"]["cost"]) == (16, 15)
    assert (got["r3"]["kind"], got["r3"]["cost"]) == ("regular", 5), "only two slots"
    assert not got["r1"]["bumped"]


def test_an_undrafted_pickup_costs_the_sixteenth(league):
    assert league(["wire"])["wire"]["cost"] == 16


def test_a_fifth_traded_away_bumps_him_to_the_fourth(league):
    got = league(["five"], traded(2027, 5, original=1, now=2))
    assert (got["five"]["base"], got["five"]["cost"], got["five"]["bumped"]) == (5, 4, True)


def test_the_bump_skips_every_round_he_has_sold(league):
    got = league(["five"], traded(2027, 5, 1, 2), traded(2027, 4, 1, 2), traded(2027, 3, 1, 3))
    assert got["five"]["cost"] == 2


def test_a_player_off_the_projected_slip_still_needs_a_pick(league, monkeypatch):
    """Rows outside the projected slip were quoted their base round whether or
    not the manager had it: Justin Jefferson read R2 to a team with no 2nd."""
    monkeypatch.setattr(valueboard, "_plausible_slip", lambda *a, **k: [])
    got = league(["five"], traded(2027, 5, original=1, now=2))
    assert (got["five"]["cost"], got["five"]["bumped"]) == (4, True)


def test_picks_traded_for_another_season_change_nothing(league):
    got = league(["five"], traded(2026, 5, 1, 2), traded(2028, 5, 1, 2))
    assert (got["five"]["cost"], got["five"]["bumped"]) == (5, False)


def test_a_second_fifth_holds_a_second_keeper(league):
    alone = league(["five", "five2"])
    assert sorted(r["cost"] for r in alone.values()) == [4, 5]
    both = league(["five", "five2"], traded(2027, 5, original=2, now=1))
    assert [r["cost"] for r in both.values()] == [5, 5]


def test_a_pick_that_moved_twice_is_debited_from_the_team_it_came_from(monkeypatch, league):
    """a -> b -> c. Sleeper keeps one entry, whose previous owner is b."""
    league([], traded(2027, 5, original=1, now=3, previous=2))
    owned = draftboard.owned_rounds("x", 2027)
    assert (owned["a"][5], owned["b"][5], owned["c"][5]) == (0, 1, 2)


def test_the_slip_only_makes_room_for_players_on_it():
    """The whole roster used to claim rounds, so cut players pushed the rookie
    keepers up the board."""
    owned = Counter({r: 1 for r in range(1, 17)})
    got = {p.player_id: p for p in valueboard.slip(list(PMAP), owned, hist=Hist(), pmap=PMAP)}
    assert len(got) == 5
    assert (got["r2"].kind, got["r2"].final_round) == ("rookie", 15)
    assert engine.validate(list(got.values()), owned) == []


def test_the_slip_weighs_the_round_a_second_keeper_really_costs(monkeypatch):
    """Two 5th-rounders and one 5th: with the 4th, 3rd and 2nd sold as well,
    the second one costs a 1st, so a cheaper player is the better third."""
    monkeypatch.setitem(PMAP, "six", {"full_name": "Sixth Rounder", "position": "WR"})
    monkeypatch.setitem(RANKS, "six", 16)
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: RANKS.get(str(pid)))
    monkeypatch.setattr(Hist, "keeper_anchor",
                        lambda self, pid: {"five": 5, "five2": 5, "six": 6}.get(pid))
    real = config.keeper_rules()
    monkeypatch.setattr(config, "keeper_rules", lambda: dict(real, regular=2))
    monkeypatch.setattr(engine, "_VALUE_CURVE", {r: 60 - 3 * r for r in range(1, 17)})
    owned = Counter({r: 1 for r in range(1, 17) if r not in (2, 3, 4)})
    got = {p.player_id: p.final_round for p in valueboard.slip(
        ["five", "five2", "six"], owned, hist=Hist(), pmap=PMAP)}
    assert got == {"five": 5, "six": 6}


def test_a_rookie_slot_keeps_the_last_round_on_a_tie():
    owned = Counter({r: 1 for r in range(1, 17)})
    got = {p.player_id: p for p in valueboard.slip(["wire", "r1"], owned, hist=Hist(), pmap=PMAP)}
    assert (got["r1"].final_round, got["wire"].final_round) == (16, 15)


def test_validation_knows_how_many_of_a_round_he_owns():
    def two():
        ps = [engine.price_regular(x, x, "RB", draft_round=9, year=1, adp_round=None) for x in "ab"]
        return ps
    assert engine.validate(two(), Counter({9: 2})) == []
    assert "only own one" in engine.validate(two(), Counter({9: 1}))[0]
    assert "only own one" in engine.validate(two())[0]


def test_this_seasons_board_is_still_fourteen_rounds(league):
    league([])
    assert max(draftboard.owned_rounds("x", 2026)["a"]) == 14
    assert max(draftboard.owned_rounds("x", 2027)["a"]) == 16


def test_the_market_round_reaches_the_sixteenth(monkeypatch):
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: 125)
    assert valueboard._next_round("wire", PMAP["wire"]) == 16


def test_a_rookie_in_a_slot_still_says_where_he_came_from(league):
    got = league(["r1", "wire"])
    assert got["r1"]["rookie_draft"] and not got["wire"]["rookie_draft"]


def test_the_rulebook_prices_rookie_slots_off_next_seasons_draft():
    last = config.keeper_rounds()
    assert "R%d, then R%d in 2027" % (last, last - 1) in str(rulebook.sections())
