"""A rookie who leaves the roster that drafted him stops being a rookie keeper.

Reported 2026-12-26: Josh drafted Jeremiyah Love, cut him in week 15, Lucas
claimed him, and the board offered Lucas a rookie keeper slot. The designation
was read off the draft alone and never asked whether he had been held since.
"""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import config, engine, history, rulebook, taxi, valueboard

ROOKIE_START, VET_START = 1000, 5000
DRAFTS = [
    {"draft_id": "rk", "settings": {"player_type": 1, "rounds": 2, "teams": 8},
     "start_time": ROOKIE_START},
    {"draft_id": "vet", "settings": {"player_type": 0, "rounds": 14, "teams": 8},
     "start_time": VET_START},
]
PICKS = {
    "rk": [{"player_id": "love", "picked_by": "josh", "round": 1, "pick_no": 1},
           {"player_id": "price", "picked_by": "devin", "round": 1, "pick_no": 2}],
    "vet": [{"player_id": "johnson", "picked_by": "thad", "round": 13, "pick_no": 99},
            {"player_id": "vet", "picked_by": "josh", "round": 2, "pick_no": 12}],
}
PLAYERS = {
    "love": {"full_name": "Love", "position": "RB", "years_exp": 0},
    "price": {"full_name": "Price", "position": "RB", "years_exp": 0},
    "johnson": {"full_name": "Johnson", "position": "RB", "years_exp": 0},
    "vet": {"full_name": "Vet", "position": "WR", "years_exp": 5},
}


def move(kind, created, *, adds=None, drops=None, status="complete"):
    return {"type": kind, "created": created, "status": status, "adds": adds, "drops": drops}


@pytest.fixture
def league(monkeypatch):
    """build(txns) -> History, with every Sleeper read stubbed."""
    monkeypatch.setattr(config, "drafts", lambda: {
        "sleeper_drafts": {"rookie": ["rk"], "veteran": ["vet"]},
        "veteran_rounds": 14, "rookie_rounds": 2,
        "consolidated_from": 2027, "consolidated_rounds": 16})
    s = history.sleeper
    monkeypatch.setattr(s, "league_chain", lambda lid: [{"season": 2026, "league_id": "x"}])
    monkeypatch.setattr(s, "get_drafts", lambda lid: list(DRAFTS))
    monkeypatch.setattr(s, "get_draft_picks", lambda did, ttl=900: PICKS[did])
    monkeypatch.setattr(s, "get_players", lambda: PLAYERS)
    monkeypatch.setattr(s, "get_rosters", lambda lid: [])
    monkeypatch.setattr(history.storage, "load", lambda season: {})
    monkeypatch.setattr(history.local_picks, "draft_rows", lambda season=None: [])

    def build(*txns):
        monkeypatch.setattr(s, "get_transactions",
                            lambda lid, wk: list(txns) if wk == 1 else [])
        return history.build("x")
    return build


DROP = move("waiver", 9000, adds={"vet": 6}, drops={"love": 6})
CLAIM = move("waiver", 9100, adds={"love": 1})


def test_a_dropped_and_claimed_rookie_is_not_a_rookie_keeper(league):
    h = league(DROP, CLAIM)
    assert not h.is_rookie_keeper_eligible("love")
    assert h.is_rookie_keeper_eligible("price"), "still with the manager who drafted him"


def test_he_costs_the_premium_not_his_rookie_draft_round(league):
    """He went 1.01 of the ROOKIE draft. That is not a 1st on the 2027 board."""
    h = league(DROP, CLAIM)
    assert h.draft_round("love") == 1
    p = valueboard.price_for("love", hist=h, pmap=PLAYERS, slot=0)
    assert (p.kind, p.year, p.final_round) == ("regular", 1, engine.rookie_draft_premium())
    assert p.final_round == 5


def test_still_with_his_drafter_he_costs_the_last_round(league):
    p = valueboard.price_for("price", hist=league(DROP, CLAIM), pmap=PLAYERS, slot=0)
    assert (p.kind, p.final_round) == ("rookie", config.keeper_rounds())


def test_a_dropped_veteran_draft_rookie_carries_his_real_round(league):
    h = league(move("free_agent", 9000, drops={"johnson": 5}))
    assert not h.is_rookie_keeper_eligible("johnson")
    p = valueboard.price_for("johnson", hist=h, pmap=PLAYERS, slot=0)
    assert (p.kind, p.base_round) == ("regular", 13)


def test_reclaiming_your_own_cut_does_not_restore_it(league):
    """'Held him the entire time.'"""
    h = league(DROP, move("waiver", 9100, adds={"love": 6}))
    assert not h.is_rookie_keeper_eligible("love")


def test_a_trade_off_the_active_roster_ends_the_designation_but_not_a_taxi_stay(league):
    h = league(move("trade", 9000, adds={"love": 1}, drops={"love": 6}))
    assert not h.is_rookie_keeper_eligible("love")
    assert h.is_taxi_eligible("love"), "taxi players are tradeable and stay on taxi"


def test_a_waiver_pickup_is_not_a_legal_stash(league):
    h = league(DROP, CLAIM)
    bay = taxi.Bay("lucas", [taxi.Pod("love", "Love", "RB", 2026, 1),
                             taxi.Pod("price", "Price", "RB", 2026, 1)])
    assert [p.player_id for p in taxi.compliance({"lucas": bay}, h)["lucas"]] == ["love"]


def test_a_drop_after_a_trade_still_counts_as_a_drop(league):
    h = league(move("trade", 9000, adds={"love": 1}, drops={"love": 6}),
               move("free_agent", 9500, drops={"love": 1}))
    assert not h.is_taxi_eligible("love")


def test_moves_from_before_his_draft_and_failed_claims_do_not_count(league):
    """The abandoned rookie draft put Love and Price on rosters and the
    commissioner cleared them a minute before the real one opened. Counting
    that would have stripped Price, whom Devin has held ever since."""
    h = league(move("commissioner", ROOKIE_START - 1, drops={"price": 2}),
               move("waiver", 9000, drops={"love": 6}, status="failed"))
    assert h.is_rookie_keeper_eligible("price") and h.is_rookie_keeper_eligible("love")


def test_no_transaction_log_leaves_the_draft_as_the_answer(league, monkeypatch):
    def down(lid, wk):
        raise RuntimeError("sleeper is down")
    league()
    monkeypatch.setattr(history.sleeper, "get_transactions", down)
    assert history.build("x").is_rookie_keeper_eligible("price")


def test_he_does_not_use_up_a_rookie_slot_on_the_board(league, monkeypatch):
    h = league(DROP, CLAIM)
    monkeypatch.setattr(valueboard, "on_taxi", lambda lid: {})
    monkeypatch.setattr(valueboard, "_roster_players", lambda lid: {"lucas": ["love", "price"]})
    monkeypatch.setattr(valueboard.draftboard, "owned_rounds", lambda lid, season: {
        "lucas": Counter({r: 1 for r in range(1, 17)})})
    got = {r["player_id"]: r for r in valueboard.rows("x", 2026, hist=h)}
    assert (got["love"]["kind"], got["love"]["cost"]) == ("regular", 5)
    assert (got["price"]["kind"], got["price"]["cost"]) == ("rookie", 16)


def test_the_rulebook_says_so():
    text = str(rulebook.sections())
    assert "Rookie-draft pick, dropped, then claimed off waivers" in text
    assert "Taken in the 2026 rookie draft, then dropped" in text
    assert "a drop ends it for everyone" in text
