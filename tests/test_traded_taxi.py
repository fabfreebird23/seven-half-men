"""A taxi player who is traded keeps his rookie status and his years.

Decided 2026-12-27. What matters is where he was when he was traded: on taxi he
is free on the new team's taxi or a rookie keeper off it; off an active roster
the status ends. A drop ends it either way.
"""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import config, engine, history, rulebook, taxi, valueboard
from tests.test_dropped_rookie import CLAIM, PLAYERS, league, move  # noqa: F401

TRADE = move("trade", 8000, adds={"love": 1}, drops={"love": 6})
TRADE_ON = move("trade", 8500, adds={"love": 2}, drops={"love": 1})
DROP = move("waiver", 9000, drops={"love": 1})
PICKS16 = Counter({r: 1 for r in range(1, 17)})


@pytest.fixture
def squad(monkeypatch):
    """Who is on the new team's taxi squad today."""
    return lambda *pids: monkeypatch.setattr(
        history.sleeper, "get_rosters", lambda lid: [{"roster_id": 1, "owner_id": "lucas", "taxi": list(pids)}])


def says_so(monkeypatch, *pids):
    rules = dict(config.taxi_rules(), traded_on_taxi=list(pids))
    monkeypatch.setattr(config, "taxi_rules", lambda: rules)


def test_on_the_new_teams_taxi_he_keeps_his_status(league, squad):
    build = league
    squad("love")
    h = build(TRADE)
    assert h.is_rookie_keeper_eligible("love")
    assert taxi.staying(["love"], h, 2026) == ["love"]
    p = valueboard.price_for("love", hist=h, pmap=PLAYERS, slot=0)
    assert (p.kind, p.final_round) == ("rookie", 16), "what bringing him up would cost"


def test_his_years_carry_over(league, squad):
    squad("love")
    h = league(TRADE)
    assert [taxi.year_of("love", h, y) for y in (2026, 2027, 2028)] == [1, 2, 3]
    assert taxi.staying(["love"], h, 2027) == [], "kept or released for 2028"


def test_not_put_on_taxi_counts_as_promoted(league, squad, monkeypatch):
    """Nothing in Sleeper proves it, so the config list has to."""
    squad()
    assert not league(TRADE).is_rookie_keeper_eligible("love")
    says_so(monkeypatch, "love")
    assert league(TRADE).is_rookie_keeper_eligible("love")


def test_off_an_active_roster_the_status_ends(league, squad):
    squad("price")
    h = league(TRADE)
    assert not h.is_rookie_keeper_eligible("love")
    p = valueboard.price_for("love", hist=h, pmap=PLAYERS, slot=0)
    assert (p.kind, p.final_round) == ("regular", engine.rookie_draft_premium())


def test_a_drop_ends_it_even_so(league, squad, monkeypatch):
    squad("love")
    says_so(monkeypatch, "love")
    h = league(TRADE, DROP, CLAIM)
    assert not h.is_rookie_keeper_eligible("love") and not h.is_taxi_eligible("love")


def test_a_season_in_a_rookie_slot_is_proof_until_the_next_trade(monkeypatch, league, squad):
    """Traded on taxi in 2026, a rookie keeper in 2027, nothing on taxi now."""
    squad()
    s = history.sleeper
    monkeypatch.setattr(s, "league_chain", lambda lid: [
        {"season": 2027, "league_id": "y"}, {"season": 2026, "league_id": "x"}])
    monkeypatch.setattr(s, "get_drafts", lambda lid: s_drafts if lid == "x" else [])
    from tests.test_dropped_rookie import DRAFTS as s_drafts
    monkeypatch.setattr(config, "season", lambda: 2027)
    monkeypatch.setattr(s, "get_players", lambda: {k: dict(v, years_exp=v["years_exp"] + 1) for k, v in PLAYERS.items()})
    monkeypatch.setattr(history.storage, "load",
                        lambda season: {"kept": ["love"], "rookie_kept": ["love"]} if season == 2027 else {})

    def log(later):
        monkeypatch.setattr(s, "get_transactions",
                            lambda lid, wk: ([TRADE] if lid == "x" else later) if wk == 1 else [])
        return history.build("y")
    assert log([]).is_rookie_keeper_eligible("love")
    assert not log([TRADE_ON]).is_rookie_keeper_eligible("love"), "traded again, off the active roster"


# ------------------------------------------------ what a trade would do, before it happens

def test_the_new_team_needs_a_spot():
    assert taxi.placed(["love"], ["a", "b"]) == []
    assert taxi.placed(["love"], ["a"]) == ["love"]
    assert taxi.placed(["love"], ["a", "b"], gives=["b"]) == ["love"], "his own goes the other way"
    assert taxi.placed(["love", "price"], ["a"]) == ["love"]


@pytest.mark.parametrize("on_taxi, room, want", [
    (True, True, ("taxi", None)), (True, False, ("rookie", 16)), (False, False, ("regular", 5)),
    (False, True, ("regular", 5))])
def test_what_he_costs_the_team_that_gets_him(league, on_taxi, room, want):
    p = valueboard.after_trade("love", on_taxi=on_taxi, room=room, hist=league(), pmap=PLAYERS, owned=PICKS16)
    assert (p.kind, p.final_round) == want


def test_he_lands_on_a_pick_the_new_team_holds(league):
    owned = PICKS16.copy()
    owned[5] = 0
    p = valueboard.after_trade("love", on_taxi=False, room=False, hist=league(), pmap=PLAYERS, owned=owned)
    assert p.final_round == 4


def test_the_rulebook_says_it():
    text = str(rulebook.sections())
    assert "on taxi when he is traded <b>keeps his rookie" in text
    assert "counts as promoted" in text
