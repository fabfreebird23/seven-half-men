"""Taxi players sit in their own spots on next year's slip.

Reported 2026-12-26: Set my keepers ignored the taxi squad. Sleeper lists taxi
players in `players` too, so every stashed rookie was read as active and handed
a rookie keeper slot and a R16 or R15 pick. The rules say they carry over free.
"""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import config, engine, taxi, valueboard

RANKS = {"t1": 20, "t2": 90, "rook": 40, "vet": 10, "wire": 70, "claimed": 30}
PMAP = {x: {"full_name": x.title(), "position": "RB"} for x in RANKS}


class Hist:
    """t1, t2 and rook were drafted as rookies here; claimed came off waivers."""
    drafted_as_rookie = {"t1": 2026, "t2": 2026, "rook": 2026, "claimed": 2026}
    dropped = {"claimed"}
    traded = set()
    unknown = set()

    def is_taxi_eligible(self, pid): return pid in self.drafted_as_rookie and pid not in self.dropped
    def is_rookie_keeper_eligible(self, pid): return self.is_taxi_eligible(pid) and pid not in self.traded
    def rookie_status_is_known(self, pid): return pid not in self.unknown
    def has_rookie_draft_provenance(self, pid): return pid in self.drafted_as_rookie
    def keeper_year(self, pid): return 0
    def keeper_anchor(self, pid): return 3 if pid == "vet" else None
    def draft_round(self, pid): return self.keeper_anchor(pid)


@pytest.fixture
def board(monkeypatch):
    """rows for one manager: his whole roster, and who of it is on taxi."""
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: RANKS.get(str(pid)))
    monkeypatch.setattr(valueboard.sleeper, "get_players", lambda: PMAP)
    monkeypatch.setattr(taxi.sleeper, "get_players", lambda: PMAP)
    monkeypatch.setattr(valueboard.draftboard, "owned_rounds",
                        lambda lid, season: {"o": Counter({r: 1 for r in range(1, 17)})})

    def price(players, squad=None, hist=None):
        rosters = [{"roster_id": 1, "owner_id": "o", "players": list(players), "taxi": squad}]
        monkeypatch.setattr(valueboard.sleeper, "get_rosters", lambda lid: rosters)
        return {r["player_id"]: r for r in valueboard.rows("x", 2026, hist=hist or Hist())}
    yield price
    engine.set_value_curve(None)


def test_a_full_squad_costs_no_pick_and_no_slot(board):
    got = board(["t1", "t2", "rook", "vet"], ["t1", "t2"])
    for pid in ("t1", "t2"):
        assert (got[pid]["kind"], got[pid]["cost"], got[pid]["eligible"]) == ("taxi", None, True)
    assert (got["rook"]["kind"], got["rook"]["cost"]) == ("rookie", 16), "both slots are his to use"


def test_a_partial_squad(board):
    got = board(["t1", "t2", "rook"], ["t1"])
    assert got["t1"]["kind"] == "taxi"
    assert sorted((got[x]["kind"], got[x]["cost"]) for x in ("t2", "rook")) == [("rookie", 15), ("rookie", 16)]


@pytest.mark.parametrize("squad", [None, []])
def test_an_empty_squad_leaves_a_rookie_in_a_rookie_slot(board, squad):
    """The same rookie, off taxi, is an ordinary rookie keeper."""
    assert (board(["t1"], squad)["t1"]["kind"], board(["t1"], squad)["t1"]["cost"]) == ("rookie", 16)


def test_a_waiver_pickup_on_taxi_is_kept_like_anybody_else(board):
    got = board(["claimed", "t1"], ["claimed", "t1"])
    assert (got["claimed"]["kind"], got["claimed"]["cost"]) == ("regular", engine.rookie_draft_premium())
    assert got["t1"]["kind"] == "taxi"


def test_a_taxi_player_leaves_his_round_to_somebody_else(board):
    assert board(["t1", "wire"])["wire"]["cost"] == 15
    assert board(["t1", "wire"], ["t1"])["wire"]["cost"] == 16


def test_he_is_worth_his_talent_because_he_costs_nothing(board):
    assert board(["t1"], ["t1"])["t1"]["surplus"] == engine.talent_value(RANKS["t1"])


def test_he_is_off_next_years_board_without_using_a_pick():
    assert engine.replacement_by_round([(1, None)], 8, 2) != engine.replacement_by_round([], 8, 2)


def test_bringing_him_up_costs_a_rookie_slot(board):
    owned = Counter({r: 1 for r in range(1, 17)})
    parked = valueboard.slip(["vet"], owned, hist=Hist(), pmap=PMAP)
    assert [p.player_id for p in parked] == ["vet"]
    up = {p.player_id: p for p in valueboard.slip(["vet", "t1"], owned, hist=Hist(), pmap=PMAP)}
    assert (up["t1"].kind, up["t1"].final_round) == ("rookie", 16)


def test_the_clock_is_two_seasons():
    assert taxi.staying(["t1"], Hist(), 2026) == ["t1"]
    assert taxi.staying(["t1"], Hist(), 2027) == [], "drafted in 2026, so 2027 is his last"


def test_a_traded_stash_stays_but_is_no_rookie_keeper():
    h = Hist()
    h.traded = {"t1"}
    assert taxi.staying(["t1"], h, 2026) == ["t1"]
    assert not h.is_rookie_keeper_eligible("t1")


def test_only_as_many_as_there_are_spots():
    assert len(taxi.staying(["t1", "t2", "rook"], Hist(), 2026)) == int(config.taxi_rules()["slots"])


def test_a_player_we_cannot_judge_stays_where_sleeper_has_him():
    h = Hist()
    h.drafted_as_rookie, h.unknown = {}, {"t1"}
    assert taxi.staying(["t1"], h, 2026) == ["t1"]
