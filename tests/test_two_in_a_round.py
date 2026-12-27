"""Two keepers may cost the same round if the manager owns two picks in it.

Ruled 2026-12-26. The engine always worked this
way; the rulebook said two keepers could never share a round. Each case runs
through everything that prices or checks a keeper.
"""
from __future__ import annotations

from collections import Counter

import pytest

from halfmen import config, engine, rulebook, storage, valueboard

PMAP = {x: {"full_name": x.upper(), "position": "WR"} for x in ("a", "b", "c")}


class Hist:
    """Three players, all drafted in the 9th."""
    def is_rookie_keeper_eligible(self, pid): return False
    def has_rookie_draft_provenance(self, pid): return False
    def keeper_year(self, pid): return 0
    def keeper_anchor(self, pid): return 9
    def draft_round(self, pid): return 9


def picks(ninths):
    return Counter({**{r: 1 for r in range(1, 17)}, 9: ninths})


# (players kept, 9ths owned) -> the rounds they land on
CASES = [
    pytest.param("ab", 2, [9, 9], id="two-picks-both-stay"),
    pytest.param("ab", 1, [8, 9], id="one-pick-second-bumps"),
    pytest.param("abc", 2, [8, 9, 9], id="two-picks-third-bumps"),
]


@pytest.fixture(autouse=True)
def market(monkeypatch):
    monkeypatch.setattr(valueboard.nextyear, "league_rank",
                        lambda pid: {"a": 1, "b": 2, "c": 3}[str(pid)])
    yield
    engine.set_value_curve(None)


@pytest.mark.parametrize("who, ninths, want", CASES)
def test_the_suggested_slip_and_its_validation(who, ninths, want):
    slip = valueboard.slip(list(who), picks(ninths), hist=Hist(), pmap=PMAP)
    assert sorted(p.final_round for p in slip) == want
    assert sum(p.bumped for p in slip) == want.count(8)
    assert engine.validate(slip, picks(ninths)) == []


@pytest.mark.parametrize("who, ninths, want", CASES)
def test_the_board_every_other_page_reads(monkeypatch, who, ninths, want):
    """Home, the wire, the trade block and the trade analyzer all quote these."""
    monkeypatch.setattr(valueboard, "on_taxi", lambda lid: {})
    monkeypatch.setattr(valueboard, "_roster_players", lambda lid: {"o": list(who)})
    monkeypatch.setattr(valueboard.sleeper, "get_players", lambda: PMAP)
    monkeypatch.setattr(valueboard.draftboard, "owned_rounds", lambda lid, season: {"o": picks(ninths)})
    rows = valueboard.rows("x", 2026, hist=Hist())
    assert sorted(r["cost"] for r in rows) == want
    assert all(r["eligible"] for r in rows)


@pytest.mark.parametrize("who, ninths, want", CASES)
def test_saving_keeps_every_keeper_and_his_round(monkeypatch, tmp_path, who, ninths, want):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(storage.remote, "enabled", lambda: False)
    slip = valueboard.slip(list(who), picks(ninths), hist=Hist(), pmap=PMAP)
    storage.submit("o", [{"player_id": p.player_id, "kind": p.kind, "round": p.final_round}
                         for p in slip], 2026)
    assert sorted(e["round"] for e in storage.entries_for("o", 2026)) == want
    assert storage.load(2026)["kept"] == sorted(who)


def test_validation_still_refuses_more_keepers_than_picks():
    three = [engine.price_regular(x, x, "WR", draft_round=9, year=1, adp_round=None) for x in "abc"]
    assert "you only own 2" in engine.validate(three, picks(2))[0]


def test_the_rulebook_says_it():
    text = str(rulebook.sections())
    assert "only if you own two picks in it" in text
    assert "never share a round" not in text
