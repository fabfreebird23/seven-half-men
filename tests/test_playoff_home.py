"""Unit tests for the playoff Home's bracket helpers (halfmen/playoff_home.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from halfmen import playoff_home as ph  # noqa: E402


def test_round_weeks_for_two_week_rounds():
    assert ph._round_weeks({"start": 14, "round_weeks": [2, 2]}) == [[14, 15], [16, 17]]


def test_seeded_bracket_is_1v4_2v3_and_5v8_6v7():
    wb, lb = ph._seeded_bracket(["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"], 4)
    r1 = [(m["t1"], m["t2"]) for m in wb if m["r"] == 1]
    assert r1 == [("s1", "s4"), ("s2", "s3")]
    assert [(m["t1"], m["t2"]) for m in lb if m["r"] == 1] == [("s5", "s8"), ("s6", "s7")]
    final = next(m for m in wb if m.get("p") == 1)
    assert final["t1_from"] == {"w": 1} and final["t2_from"] == {"w": 2}


def test_the_playoff_grid_template_has_its_slots():
    t = (Path(__file__).resolve().parent.parent / "halfmen" / "static" / "grid_playoffs.html").read_text()
    assert t.count("__DATA__") == 1
    assert 'name="halfmen-playoff-grid"' in t
    # this site's brand, not B&B's: no Tron fonts, no purple/gold/cyan, no hologram or cut-out
    for gone in ("Orbitron", "Roboto Mono", "#7a5bd8", "#ffce1f", "#5ad1ff", "HOLO", "holo", "CHAMP_IMG"):
        assert gone not in t, gone


# ------------------------------------------------------------ every game
def _dist(o, wk):
    return ({"s1": 120.0, "s4": 100.0, "s2": 110.0, "s3": 105.0}.get(o, 90.0), 20.0)


def _brackets():
    return ph._seeded_bracket(["s1", "s2", "s3", "s4", "s5", "s6", "s7", "s8"], 4)


def _seed_of():
    return {f"s{i}": i for i in range(1, 9)}


def test_game_state_final_live_future():
    leg = lambda a, b: {"week": 14, "a": (a, 1.0), "b": (b, 1.0)}  # noqa: E731
    assert ph.game_state([leg("final", "final"), leg("final", "final")]) == "final"
    assert ph.game_state([leg("final", "final"), leg("proj", "proj")]) == "live"
    assert ph.game_state([leg("live", "live"), leg("proj", "proj")]) == "live"
    assert ph.game_state([leg("proj", "proj"), leg("proj", "proj")]) == "future"


def test_decide_is_points_then_higher_seed():
    so = _seed_of()
    assert ph.decide("s1", "s4", 200, 210, so) == "s4"
    assert ph.decide("s4", "s1", 200, 200, so) == "s1"


def test_games_before_kickoff_have_every_slot_and_candidates():
    wb, lb = _brackets()
    pct = {o: {p: 12.5 for p in range(1, 9)} for o in _seed_of()}
    g = ph._games(wb, lb, [[14, 15], [16, 17]], {}, _dist, pct, _seed_of(), {(0, 1, "s1"): 70.0})
    assert set(g) == set(ph.GAME_ORDER)
    assert (g["sf1"]["a"], g["sf1"]["b"]) == ("s1", "s4") and g["sf1"]["state"] == "future"
    assert g["sf1"]["p_a"] == 70.0 and g["sf1"]["weeks"] == [14, 15]
    assert g["sf1"]["proj_a"] == 240.0 and [l["a"][0] for l in g["sf1"]["legs"]] == ["proj", "proj"]
    t = g["title"]
    assert t["a"] is None and t["cands_a"] == ["s1", "s4"] and t["cands_b"] == ["s2", "s3"]
    assert t["weeks"] == [16, 17] and t["reach"]["s1"] == 25.0
    assert g["seventh"]["cands_a"] == ["s5", "s8"] and g["cfinal"]["cands_b"] == ["s6", "s7"]


def test_games_fill_round_two_once_round_one_is_final():
    wb, lb = _brackets()
    known = {14: {"s1": ("final", 100.0, 0, 100.0), "s4": ("final", 130.0, 0, 130.0)},
             15: {"s1": ("final", 100.0, 0, 100.0), "s4": ("final", 90.0, 0, 90.0)}}
    pct = {o: {p: 12.5 for p in range(1, 9)} for o in _seed_of()}
    g = ph._games(wb, lb, [[14, 15], [16, 17]], known, _dist, pct, _seed_of(), {})
    assert g["sf1"]["state"] == "final" and g["sf1"]["winner"] == "s4" and g["sf1"]["tot_b"] == 220.0
    assert g["title"]["a"] == "s4" and g["third"]["a"] == "s1"
    assert ph.status("s1", g) == "third" and ph.status("s4", g) == "title"
    assert ph.status("s2", g) == "title" and ph.status("s5", g) == "chase"


def test_status_out_once_a_teams_games_are_done():
    g = {"title": {"winner": "a", "a": "a", "b": "b"}, "third": {"winner": "c", "a": "c", "b": "d"},
         "cfinal": {}, "seventh": {}, "sf1": {}, "sf2": {}, "c1": {}, "c2": {}}
    assert ph.status("b", g) == "out" and ph.status("d", g) == "out"


def test_honors_wait_for_the_finals():
    g = {"title": {"winner": None}, "cfinal": {"winner": "s6"}}
    h = ph.honors(g, ["s1", "s2"], True)
    assert h == {"reg_champ": "s1", "champion": None, "chase_winner": "s6"}
    assert ph.honors(g, ["s1"], False)["reg_champ"] is None


def test_outcome_and_ball_odds_use_this_leagues_drum():
    w = [24, 21, 18, 15, 10, 7, 3, 2]
    balls = {p: w[len(w) - p] for p in range(1, 9)}
    cash = {1: 600, 2: 240, 3: 132, 5: 132}
    assert ph.outcome(ph.PLACES["sf1"][0], cash, balls) == {"cash": [600, 240], "balls": [2, 3]}
    assert ph.outcome(ph.PLACES["c1"][1], cash, balls) == {"cash": [0], "balls": [21, 24]}
    assert ph.outcome(ph.PLACES["cfinal"][0], cash, balls) == {"cash": [132], "balls": [15]}
    assert ph.ball_odds({1: 0, 2: 0, 3: 40.0, 4: 60.0, 5: 0, 6: 0, 7: 0, 8: 0}, balls) == [(7, 40.0), (10, 60.0)]


def test_my_game_is_the_latest_open_one():
    g = {"sf1": {"a": "x", "b": "y", "state": "final", "round": 1},
         "title": {"a": "x", "b": "z", "state": "future", "round": 2},
         "third": {"a": "y", "b": "w", "state": "future", "round": 2}}
    assert ph.my_game(g, "x") == "title"
    g["title"]["state"] = "final"
    assert ph.my_game(g, "x") == "title"
    assert ph.my_game(g, "q") is None and ph.my_game(g, "") is None
