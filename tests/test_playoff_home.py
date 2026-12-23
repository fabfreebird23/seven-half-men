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
    # phone takes fit their content to the frame (title, Chase, your game, a tapped game, the whole bracket)
    for fit in ("fitPose", "sideFit('W')", "sideFit('L')", "gameFit(D.mineKey)", "fit:gameFit(key)", "fit:wholeFit"):
        assert fit in t, fit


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


# ------------------------------------------------------------ which week Home shows
def test_home_week_follows_the_real_nfl_week_and_holds_on_the_results():
    assert ph.home_week(12, 13, 17) is None            # regular season
    assert ph.home_week(13, 13, 17) == 13              # last regular week: projected seeds
    assert ph.home_week(16, 13, 17) == 16              # not capped at the regular season
    assert ph.home_week(18, 13, 17) == 18              # the results, the week after the final
    assert ph.home_week(20, 13, 17) == 18              # the results stay up until the season closes
    assert ph.home_week(0, 13, 17) is None             # off-season


def test_home_week_previews_and_switch():
    assert ph.home_week(15, 13, 17, playoffs_flag="0") is None
    assert ph.home_week(14, 13, 17, po_week="16") == 16
    assert ph.home_week(14, 13, 17, po_week="40") == 18     # clamped into the window
    assert ph.home_week(14, 13, 17, po_week="x") == 14      # junk falls back to the real week
    assert ph.home_week(0, 13, 17, playoffs_flag="1") == 14
    assert ph.home_week(5, 13, 17) is None


def test_nfl_week_reads_sleeper_and_is_zero_off_season(monkeypatch):
    monkeypatch.setattr(ph.sleeper, "nfl_state", lambda ttl=0: {"week": 15, "season_type": "regular"})
    assert ph.nfl_week() == 15
    monkeypatch.setattr(ph.sleeper, "nfl_state", lambda ttl=0: {"week": 1, "season_type": "post"})
    assert ph.nfl_week() == 19                         # the NFL's postseason restarts at 1; the league's doesn't
    monkeypatch.setattr(ph.sleeper, "nfl_state", lambda ttl=0: {"week": 3, "season_type": "off"})
    assert ph.nfl_week() == 0

    def boom(ttl=0):
        raise RuntimeError("down")
    monkeypatch.setattr(ph.sleeper, "nfl_state", boom)
    assert ph.nfl_week() == 0


def test_week_line_says_where_the_season_is():
    assert ph.week_line(0, 13, 17) == ""
    assert ph.week_line(13, 13, 17) == "Week 13 of 13"
    assert ph.week_line(16, 13, 17) == "Playoffs · Week 16 of 17"
    assert ph.week_line(19, 13, 17) == "Playoffs · final"


def _state_after_round_one():
    wb, lb = _brackets()
    won = {"s1", "s2", "s5", "s6"}
    known = {w: {o: ("final", 120.0 if o in won else 90.0, 0, 120.0 if o in won else 90.0) for o in _seed_of()}
             for w in (14, 15)}
    pct = {o: {p: 12.5 for p in range(1, 9)} for o in _seed_of()}
    return {"games": ph._games(wb, lb, [[14, 15], [16, 17]], known, _dist, pct, _seed_of(), {}), "place": pct}


def test_week_games_come_from_the_brackets():
    st = _state_after_round_one()
    assert [(g["key"], g["a"], g["b"]) for g in ph.week_games(st, 16)] == [
        ("title", "s1", "s2"), ("third", "s3", "s4"), ("cfinal", "s5", "s6"), ("seventh", "s7", "s8")]
    assert [g["key"] for g in ph.week_games(st, 14)] == ["sf1", "sf2", "c1", "c2"]
    assert ph.week_games(st, 13) == [] and ph.week_games(None, 16) == []


def test_title_odds_are_nothing_for_a_team_that_cannot_win_it():
    odds = ph.title_odds(_state_after_round_one())
    assert {o for o, v in odds.items() if v["alive"]} == {"s1", "s2"}
    assert odds["s3"] == {"pct": 0.0, "alive": False} and odds["s5"]["pct"] == 0.0
    assert ph.title_odds(None) == {}


def test_a_week_before_its_first_kickoff_is_a_projection_not_a_score():
    assert ph._leg(("set", 130.0, 20.0, 0.0), 128.0) == ("proj", 128.0)
    assert ph._leg(("live", 130.0, 20.0, 44.0), 128.0) == ("live", 44.0)
    assert ph._leg(None, 128.0) == ("proj", 128.0)


def test_the_bracket_shows_both_managers_whole_and_honours_reduce_motion():
    t = (Path(__file__).resolve().parent.parent / "halfmen" / "static" / "grid_playoffs.html").read_text()
    for part in ("plateFit(D.semis.flat())", "plateFit(D.pairs.flat())", "vsFit(key, 'phone')", "vs:D.mineKey", "deskR2(D.mineKey)"):
        assert part in t, part
    assert "const DRIFT" in t and "STILL ? [0]" in t


def test_assume_projected_keeps_finals_and_fills_the_rest():
    known = {14: {"a": ("final", 101.0, 0.0, 101.0), "b": ("live", 120.0, 9.0, 40.0)}}
    strength = {"a": {"weekly": {15: (90.0, 20.0)}, "mean": 95.0},
                "b": {"weekly": {}, "mean": 88.0}}
    out = ph.assume_projected(known, [14, 15, 16, 17], 16, {"a", "b"}, strength)
    assert out[14]["a"] == ("final", 101.0, 0.0, 101.0)      # a real final is kept
    assert out[14]["b"] == ("final", 120.0, 0.0, 120.0)      # live -> its projected final
    assert out[15]["a"][:2] == ("final", 90.0)                # that week's projection
    assert out[15]["b"][:2] == ("final", 88.0)                # else the average
    assert 16 not in out and 17 not in out                   # the previewed week on is still to play
    assert known[14]["b"][0] == "live"                       # input untouched


def _fake_league(monkeypatch, week_points):
    """Sleeper stubbed for a 1-8 league: rosters 1..8 owned by s1..s8, the
    brackets filled in, `week_points` {week: {owner: pts}} for weeks played."""
    from halfmen import playoffs, gameday
    monkeypatch.setattr(playoffs, "_settings", lambda lid: {
        "playoff_teams": 4, "start": 14, "last_regular": 13, "round_weeks": [2, 2], "slots": []})
    monkeypatch.setattr(ph.sleeper, "get_rosters", lambda lid: [{"roster_id": i, "owner_id": f"s{i}"} for i in range(1, 9)])
    two = lambda a, b, c, d: [{"m": 1, "r": 1, "t1": a, "t2": b}, {"m": 2, "r": 1, "t1": c, "t2": d},  # noqa: E731
                              {"m": 3, "r": 2, "p": 1, "t1_from": {"w": 1}, "t2_from": {"w": 2}},
                              {"m": 4, "r": 2, "p": 3, "t1_from": {"l": 1}, "t2_from": {"l": 2}}]
    monkeypatch.setattr(ph.sleeper, "get_winners_bracket", lambda lid: two(1, 4, 2, 3))
    monkeypatch.setattr(ph.sleeper, "get_losers_bracket", lambda lid: two(5, 8, 6, 7))
    monkeypatch.setattr(ph.sleeper, "get_players", lambda: {})
    monkeypatch.setattr(ph.sleeper, "get_matchups", lambda lid, wk, ttl=0: [
        {"roster_id": i, "points": week_points.get(wk, {}).get(f"s{i}", 0)} for i in range(1, 9)])
    monkeypatch.setattr(gameday, "load_week", lambda season, wk: {})
    monkeypatch.setattr(gameday, "week_complete", lambda games: False)
    monkeypatch.setattr(gameday, "week_projections", lambda season, wk: {})
    monkeypatch.setattr(gameday, "side_outlook", lambda *a, **k: {"final": 100.0, "sd": 10.0, "points": 0.0})
    # seed 1 is far the best, 8 the worst
    monkeypatch.setattr(playoffs, "team_strength", lambda lid, season, wk, slots, last=None: {
        f"s{i}": {"mean": 150.0 - 10 * i, "sd": 5.0, "weekly": {}} for i in range(1, 9)})


def test_bracket_state_in_week_14_is_round_one_live(monkeypatch):
    _fake_league(monkeypatch, {})
    st = ph.bracket_state("L", 2026, 14, [f"s{i}" for i in range(1, 9)], n_sims=400)
    assert st["round"] == 0 and not st["projected_seeds"] and not st["preview"]
    assert st["games"]["sf1"]["state"] == "live"
    assert st["games"]["title"]["a"] is None and st["games"]["title"]["cands_a"] == ["s1", "s4"]


def test_bracket_state_preview_of_the_finals_plays_round_one_at_projection(monkeypatch):
    _fake_league(monkeypatch, {})
    st = ph.bracket_state("L", 2026, 16, [f"s{i}" for i in range(1, 9)], n_sims=400, played=14)
    assert st["preview"] and st["round"] == 1
    g = st["games"]
    assert g["sf1"]["state"] == "final" and g["sf1"]["winner"] == "s1"
    assert (g["title"]["a"], g["title"]["b"]) == ("s1", "s2")
    assert (g["third"]["a"], g["third"]["b"]) == ("s3", "s4")      # better seed first
    assert (g["cfinal"]["a"], g["cfinal"]["b"]) == ("s5", "s6")
    assert g["title"]["state"] == "future"
    # without `played` the same week is not a preview
    assert not ph.bracket_state("L", 2026, 14, [f"s{i}" for i in range(1, 9)], n_sims=50, played=14)["preview"]
