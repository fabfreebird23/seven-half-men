"""The one draft from 2027: who is on the clock, once picks have been traded and
keepers have spent theirs.

The names and trades are the league's own. SLEEPER_2027 is what Sleeper said on
2026-12-27, and the simulation runs on that and on whatever it says today.
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from halfmen import config, draftboard, history, phase, picklist, picks, remote, sleeper, slips, storage

APP = str(Path(__file__).resolve().parent.parent / "app.py")
YEAR = config.consolidated_from()
ROUNDS = config.veteran_rounds(YEAR)
ORDER = list(config.managers())
JOSH, THAD, ISIAH, DEVIN, BRANDON, COREY, LUCAS, CLAYTON = ORDER

# (round, whose pick it was, who has it)
SLEEPER_2027 = [
    (2, BRANDON, ISIAH), (3, BRANDON, THAD), (5, BRANDON, THAD), (6, DEVIN, THAD),
    (7, THAD, BRANDON), (8, THAD, CLAYTON), (10, THAD, CLAYTON), (10, LUCAS, THAD),
    (2, CLAYTON, THAD), (5, CLAYTON, THAD), (6, CLAYTON, THAD)]


def owners(trades=SLEEPER_2027):
    out = {(r, o): o for o in ORDER for r in range(1, ROUNDS + 1)}
    out.update({(r, was): now for r, was, now in trades})
    return out


def kept(pid, rnd, kind="regular"):
    return {"player_id": pid, "name": pid.title(), "round": rnd, "kind": kind}


def board(keepers=None, made=(), trades=(), **kw):
    return picklist.build(ORDER, ROUNDS, owners=owners(trades), keepers=keepers or {}, made=made, **kw)


def on_slots(b, owner, rnd):
    """The picks `owner` holds in a round, as (whose it was, what became of it)."""
    return [(p.origin, p.keeper and p.keeper["player_id"]) for p in b.of(owner) if p.round == rnd]


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Never the real season file. Sleeper's cache stays where it is."""
    monkeypatch.setattr(storage, "_path", lambda season: tmp_path / ("keepers_%d.json" % int(season)))
    monkeypatch.setattr(remote, "enabled", lambda: False)
    st.cache_data.clear(); st.cache_resource.clear()
    yield
    st.cache_data.clear(); st.cache_resource.clear()


# ----------------------------------------------------------------- the list

def test_a_traded_pick_puts_the_team_that_has_it_now_on_the_clock():
    b = board(trades=[(1, JOSH, LUCAS)])
    assert (b.on_clock.owner_id, b.on_clock.origin, b.on_clock.label) == (LUCAS, JOSH, "1.01")


def test_brandon_has_no_2nd_3rd_or_5th_and_two_7ths():
    held = Counter(p.round for p in board(trades=SLEEPER_2027).of(BRANDON))
    assert [r for r in range(1, ROUNDS + 1) if not held[r]] == [2, 3, 5]
    assert [r for r in held if held[r] > 1] == [7] and held[7] == 2
    assert sum(held.values()) == 14


def test_two_picks_in_a_round_and_none():
    b = board(trades=SLEEPER_2027)
    assert {o for o, _ in on_slots(b, THAD, 5)} == {CLAYTON, BRANDON, THAD}
    assert on_slots(b, BRANDON, 5) == []


def test_a_keepers_pick_is_never_on_the_clock():
    b = board({JOSH: [kept("nacua", 1)]})
    assert b.on_clock.owner_id == THAD and b.on_clock.label == "1.02"
    assert b.to_make == ROUNDS * 8 - 1


def test_two_keepers_share_a_round_when_he_has_two_picks_in_it():
    b = board({BRANDON: [kept("a", 7), kept("b", 7)]}, trades=SLEEPER_2027)
    assert {o: bool(k) for o, k in on_slots(b, BRANDON, 7)} == {BRANDON: True, THAD: True}
    assert b.problems == []


# In ORDER Josh is slot 1 and Clayton slot 8, so Clayton's pick comes last in an
# odd round and first in an even one.
@pytest.mark.parametrize("rnd, was, spent", [
    (7, [CLAYTON], {JOSH: None, CLAYTON: "a"}),
    (8, [CLAYTON], {JOSH: "a", CLAYTON: None})], ids=["the-other", "his-own"])
def test_with_two_picks_the_later_one_goes(rnd, was, spent):
    b = board({JOSH: [kept("a", rnd)]}, trades=[(rnd, o, JOSH) for o in was])
    assert dict(on_slots(b, JOSH, rnd)) == spent


@pytest.mark.parametrize("rnd, live", [(7, JOSH), (8, CLAYTON)])
def test_with_three_picks_and_two_keepers_the_two_latest_go(rnd, live):
    b = board({JOSH: [kept("a", rnd), kept("b", rnd)]}, trades=[(rnd, DEVIN, JOSH), (rnd, CLAYTON, JOSH)])
    assert [o for o, k in on_slots(b, JOSH, rnd) if k is None] == [live]


def test_which_pick_goes_follows_the_slots():
    slips, own = {JOSH: [kept("a", 7)]}, owners([(7, CLAYTON, JOSH)])
    for order, spent in ((ORDER, CLAYTON), (ORDER[::-1], JOSH)):
        b = picklist.build(order, ROUNDS, owners=own, keepers=slips)
        assert [p.origin for p in b.picks if p.keeper] == [spent]
        assert not any(p.keeper["provisional"] for p in b.picks if p.keeper)


def test_until_the_slots_are_set_it_is_only_provisional():
    """The count is right and the player is taken. Which pick is not settled."""
    slips = {JOSH: [kept("a", 7), kept("c", 3)], THAD: [kept("b", 9)]}
    b = board(slips, trades=[(7, CLAYTON, JOSH)], ready=False)
    assert {p.keeper["player_id"]: p.keeper["provisional"] for p in b.picks if p.keeper} == {
        "a": True, "b": False, "c": False}
    assert b.on_clock is None and len(b.of(JOSH)) == 17
    both = board({JOSH: [kept("a", 7), kept("b", 7)]}, trades=[(7, CLAYTON, JOSH)], ready=False)
    assert not any(p.keeper["provisional"] for p in both.picks if p.keeper), "both go either way"


def test_two_keepers_and_one_pick_moves_the_second_up_and_says_so():
    b = board({JOSH: [kept("a", 9), kept("b", 9)]})
    assert on_slots(b, JOSH, 9) == [(JOSH, "a")] and on_slots(b, JOSH, 8) == [(JOSH, "b")]
    assert "costs the R8" in b.problems[0]


def test_a_keeper_on_a_pick_he_traded_for():
    b = board({BRANDON: [kept("a", 7)]}, trades=[(7, BRANDON, DEVIN), (7, THAD, BRANDON)])
    assert on_slots(b, BRANDON, 7) == [(THAD, "a")]
    assert dict(on_slots(b, DEVIN, 7)) == {DEVIN: None, BRANDON: None}


def test_rookie_keepers_take_the_last_two_rounds():
    b = board({JOSH: [kept("r1", ROUNDS, "rookie"), kept("r2", ROUNDS - 1, "rookie")]})
    assert [p.round for p in b.of(JOSH) if p.keeper] == [ROUNDS - 1, ROUNDS]


def test_a_keeper_with_no_pick_left_is_still_not_draftable():
    b = board({BRANDON: [kept("a", 1)]}, trades=[(1, BRANDON, DEVIN)])
    assert b.taken["a"] == "kept" and "no pick to pay" in b.problems[0]
    assert not [p for p in b.picks if p.keeper]


def test_one_player_on_two_slips_is_named():
    b = board({JOSH: [kept("a", 3)], THAD: [kept("a", 4)]})
    assert "more than one slip" in b.problems[0] and sum(1 for p in b.picks if p.keeper) == 1


def test_a_slip_filed_after_the_draft_started_is_named():
    made = [{"round": 1, "pick": 1, "owner_id": JOSH, "player_id": "x", "name": "Xavier"}]
    b = board({JOSH: [kept("a", 1)]}, made=made)
    assert "Xavier was drafted at 1.01" in b.problems[0]


def test_taxi_players_are_taken_and_cost_nothing():
    b = board(taxi={JOSH: ["t1", "t2"]})
    assert b.taken == {"t1": "taxi", "t2": "taxi"} and b.to_make == ROUNDS * 8


def test_a_taxi_player_on_a_slip_is_a_keeper():
    b = board({JOSH: [kept("t1", ROUNDS, "rookie")]}, taxi={JOSH: ["t1", "t2"]})
    assert b.taken["t1"] == "kept" and b.taxi[JOSH] == ["t2"]


def test_with_no_order_nobody_is_on_the_clock_but_the_owners_are_right():
    b = board({BRANDON: [kept("a", 7)]}, trades=SLEEPER_2027, ready=False)
    assert b.on_clock is None and not b.done
    assert len(b.of(BRANDON)) == 14 and b.taken == {"a": "kept"}


def test_who_carries_over_on_taxi(monkeypatch):
    class Hist:
        drafted_as_rookie = {"new": YEAR - 1, "old": YEAR - 2}
        def is_taxi_eligible(self, pid): return pid in self.drafted_as_rookie
    monkeypatch.setattr(sleeper, "get_rosters", lambda lid: [{"owner_id": JOSH, "taxi": ["new", "old", "waiver"]}])
    assert draftboard.taxi_squads("x", YEAR, Hist()) == {JOSH: ["new"]}


# ----------------------------------------------------------- running the room

def room(keepers=None, trades=SLEEPER_2027, taxi=None, **kw):
    for o, entries in (keepers or {}).items():
        storage.submit(o, entries, YEAR)
    return picklist.Room(season=YEAR, order=ORDER, rounds=ROUNDS, owners=owners(trades), taxi=taxi or {}, **kw)


def player(pid):
    return {"id": pid, "name": pid, "position": "RB", "team": "FA"}


def test_undo_steps_back_over_a_keepers_pick():
    r = room({THAD: [kept("k", 1)]})
    picklist.enter(r, player("a"))
    assert r.board().on_clock.label == "1.03", "1.02 is spent"
    picklist.enter(r, player("b"))
    picklist.undo(r)
    assert r.board().on_clock.label == "1.03"
    picklist.undo(r)
    assert r.board().on_clock.label == "1.01" and r.board().taken == {"k": "kept"}


@pytest.mark.parametrize("pid, why", [("k", "already kept"), ("t", "on a taxi squad"), ("a", "already drafted")])
def test_nobody_can_draft_a_taken_player(pid, why):
    r = room({THAD: [kept("k", 1)]}, taxi={JOSH: ["t"]})
    picklist.enter(r, player("a"))
    with pytest.raises(picklist.Refused, match=why):
        picklist.enter(r, player(pid))
    assert len(picks.load("veteran", YEAR)) == 1


def test_a_page_that_is_behind_cannot_pick_for_the_next_team():
    r = room()
    at = r.board().on_clock.overall
    picklist.enter(r, player("a"), at)
    with pytest.raises(picklist.Refused, match="moved to 1.02"):
        picklist.enter(r, player("b"), at)
    assert [p["player_id"] for p in picks.load("veteran", YEAR)] == ["a"]


def test_two_undos_at_once_take_back_one_pick():
    r = room()
    picklist.enter(r, player("a")); picklist.enter(r, player("b"))
    last = picks.load("veteran", YEAR)[-1]
    picklist.undo(r, last)
    with pytest.raises(picklist.Refused):
        picklist.undo(r, last)
    assert len(picks.load("veteran", YEAR)) == 1


def test_no_pick_goes_in_before_the_order_is_set():
    with pytest.raises(picklist.Refused, match="not set"):
        picklist.enter(room(ready=False), player("a"))
    assert picks.load("veteran", YEAR) == []


def test_a_pick_the_data_branch_refused_is_not_reported_as_saved(monkeypatch):
    """It used to land in this container only, where the next read of the branch
    did not have it, so the pick vanished a moment after it appeared."""
    r = room()
    monkeypatch.setattr(remote, "enabled", lambda: True)
    monkeypatch.setattr(remote, "read", lambda path: None)
    monkeypatch.setattr(remote, "mutate", lambda *a: None)
    with pytest.raises(RuntimeError):
        picklist.enter(r, player("a"))
    assert picks.load("veteran", YEAR) == []


def test_a_pick_goes_on_top_of_what_is_saved_now(monkeypatch):
    """Two phones: the branch already has a pick this one has not seen."""
    r = room()
    there = {"picks": {"veteran": [{"round": 1, "pick": 1, "owner_id": JOSH, "player_id": "z", "name": "z"}]}}
    monkeypatch.setattr(remote, "enabled", lambda: True)
    monkeypatch.setattr(remote, "mutate", lambda path, fn, msg: fn(there))
    assert picklist.enter(r, player("a"))["pick"] == 2
    with pytest.raises(picklist.Refused, match="moved to 1.02"):
        picklist.enter(r, player("a"), 1)


def todays_owners():
    return draftboard.pick_owners(config.league_id(), YEAR)


@pytest.mark.parametrize("read", [owners, todays_owners], ids=["2026-12-27", "today"])
def test_a_whole_draft_on_the_real_trades(read):
    own = read()
    holds = {o: Counter(r for (r, _), now in own.items() if now == o) for o in ORDER}
    slips = {}
    for i, o in enumerate(ORDER[:-1]):                    # the last team keeps nobody
        two = [r for r in holds[o] if holds[o][r] > 1][:1]
        rounds = (two * 2 or [4, 9]) + [12]
        slips[o] = [kept("%d-k%d" % (i, n), r) for n, r in enumerate(rounds)] + [
            kept("%d-r%d" % (i, n), ROUNDS - n, "rookie") for n in range(2)]
    slips[ORDER[-1]] = []
    squads = {o: ["%d-t0" % i, "%d-t1" % i][:i % 3] for i, o in enumerate(ORDER)}
    r = room(slips, taxi=squads)
    r.owners = own

    n = ROUNDS * len(ORDER)
    n_kept = sum(len(s) for s in slips.values())
    b = r.board()
    assert b.to_make == n - n_kept
    want = [p for p in b.picks if not p.keeper]           # what should happen, in order
    assert [p.overall for p in b.picks] == list(range(1, n + 1))

    for i, seat in enumerate(want):
        now = r.board().on_clock
        assert (now.overall, now.owner_id) == (seat.overall, own[seat.round, seat.origin])
        got = picklist.enter(r, player("d%d" % i), now.overall)
        assert (got["round"], got["pick"], got["owner_id"]) == (seat.round, seat.pick, seat.owner_id)
        if i % 9 == 0:                                    # say the wrong name, take it back
            picklist.undo(r, got)
            assert r.board().on_clock.overall == seat.overall
            picklist.enter(r, player("d%d" % i), now.overall)

    b = r.board()
    assert b.done and b.made + n_kept == n
    assert all(bool(p.made) != bool(p.keeper) for p in b.picks), "every pick is one or the other"
    team = picks.rosters(YEAR)
    for o in ORDER:
        assert len(team.get(o, [])) == sum(holds[o].values()), "a player for every pick he held"
    everyone = [x for t in team.values() for x in t] + [x for t in squads.values() for x in t]
    assert len(everyone) == len(set(everyone)) == n + sum(len(t) for t in squads.values())
    assert set(everyone) == set(b.taken)
    with pytest.raises(picklist.Refused, match="Every pick is in"):
        picklist.enter(r, player("late"))


# ------------------------------------------------- which year a slip belongs to

def test_a_slip_is_read_against_the_draft_it_was_filed_for(monkeypatch):
    storage.submit(JOSH, [kept("9", 4)], YEAR)
    monkeypatch.setattr(sleeper, "league_chain", lambda lid: [{"season": YEAR, "league_id": "x"}])
    monkeypatch.setattr(sleeper, "get_players", lambda: {"9": {"full_name": "Nine", "years_exp": 4}})
    monkeypatch.setattr(sleeper, "get_drafts", lambda lid: [{"draft_id": "d", "settings": {"rounds": ROUNDS}}])
    monkeypatch.setattr(sleeper, "get_draft_picks", lambda did, **k: [
        {"player_id": "9", "round": 4, "pick_no": 25, "picked_by": JOSH}])
    monkeypatch.setattr(sleeper, "get_transactions", lambda lid, wk: [])
    monkeypatch.setattr(sleeper, "get_rosters", lambda lid: [])
    assert history.build("x").keeper_year("9") == 1
    assert storage.load(YEAR - 1)["kept"] == []


def page(leaf, **qp):
    at = AppTest.from_file(APP, default_timeout=300)
    at.query_params.update(dict({"p": "offseason", "g": "draft", "t": leaf, "team": BRANDON}, **qp))
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def text(at):
    return " ".join(m.value for m in at.markdown if "<style" not in m.value)


@pytest.fixture
def wired(monkeypatch):
    """The app on the 2026-12-27 trades, with 2026's draft behind it."""
    monkeypatch.setattr(phase, "current_phase", lambda *a, **k: "offseason")
    monkeypatch.setattr(draftboard, "pick_owners", lambda *a, **k: owners())
    monkeypatch.setattr(draftboard, "taxi_squads", lambda *a, **k: {})
    return monkeypatch


def test_the_capital_page_takes_next_years_slip_and_not_this_years(wired):
    storage.submit(BRANDON, [kept("9", 4)], YEAR - 1)
    assert "R4 &#183; eaten" not in text(page("capital"))
    storage.submit(BRANDON, [kept("9", 4)], YEAR)
    assert "R4 &#183; eaten" in text(page("capital"))


def test_the_room_before_the_order_is_set(wired):
    storage.submit(BRANDON, [kept("9", 7)], YEAR)
    at = page("room", y=str(YEAR))
    body = text(at)
    assert "The %d draft order is not set yet" % YEAR in body and "On the clock" not in body
    assert "No pick in R2, R3, R5" in body and "Extra pick in R7" in body
    assert "13 picks left &middot; 1 kept" in body
    assert "1 of 8 teams have filed keepers" in body
    assert "kept, slot to be set" in body, "two 7ths, and nobody knows yet which is later"
    assert not [s for s in at.selectbox if str(s.key or "").startswith("room_search")]


def test_the_rulebook_has_the_december_28_answers():
    from halfmen import rulebook
    said = str(rulebook.sections())
    assert "It is a snake" in said and "you lose the <b>later</b> of the two" in said
    assert "Sleeper then blocks your other roster moves" in said


def test_a_half_chosen_order_is_not_an_order(wired):
    wired.setattr(config, "draft_slots", lambda yr: [LUCAS, None, BRANDON] + [None] * 5)
    body = text(page("room", y=str(YEAR)))
    assert "2 of 8 chosen: Lucas has slot 1, Brandon has slot 3" in body and "On the clock" not in body


def test_the_room_skips_a_keeper_drafts_and_undoes(wired):
    wired.setattr(config, "draft_slots", lambda yr: ORDER)
    wired.setattr(slips, "locked", lambda *a, **k: True)
    storage.submit(THAD, [kept("9509", 1)], YEAR)
    at = page("room")                    # the order is set, so this is the page now
    assert "Josh Lavanchy" in text(at) and "1.02 9509, kept" in text(at)
    next(i for i in at.text_input if i.key == "room_pw").set_value(config.draw_password()).run()
    pick = next(s for s in at.selectbox if str(s.key or "").startswith("room_search"))
    assert not any(o.startswith("Bijan Robinson") for o in pick.options), "kept, so nobody can draft him"
    pick.set_value(pick.options[0]).run()
    next(b for b in at.button if "Lock it in" in b.label).click().run()
    assert '<div class="v">1.03</div>' in text(at)
    next(b for b in at.button if "Undo" in b.label).click().run()
    assert '<div class="v">1.01</div>' in text(at) and picks.load("veteran", YEAR) == []


def test_until_keepers_lock_the_board_shows_only_your_own(wired):
    wired.setattr(config, "draft_slots", lambda yr: ORDER)
    storage.submit(THAD, [kept("9509", 1)], YEAR)
    storage.submit(BRANDON, [kept("9221", 1)], YEAR)
    storage.submit(JOSH, [], YEAR)
    for leaf in ("room", "capital"):
        body = text(page(leaf, y=str(YEAR)))
        assert "9509" not in body and "3 of 8 teams have filed keepers" in body
        assert "Not yet: " in body and "Thad" not in body.split("Not yet: ")[1].split(".")[0]
    body = text(page("room", y=str(YEAR)))
    assert "Keepers are not locked yet" in body and "On the clock" not in body
    assert body.count("keepers not shown yet") == 7 and "13 picks left &middot; 1 kept" in body
    assert body.count("9221") >= 1
    wired.setattr(slips, "locked", lambda *a, **k: True)
    body = text(page("room", y=str(YEAR)))
    assert "9509" in body and "On the clock" in body
    assert "No slip was filed by Isiah, Devin, Corey, Lucas, Clayton, so they keep nobody" in body


def test_a_keeper_who_has_left_is_flagged_in_the_room(wired):
    wired.setattr(slips, "locked", lambda *a, **k: True)
    storage.submit(BRANDON, [kept("nobody-has-him", 1)], YEAR)
    assert "Brandon Clifton: nobody-has-him was dropped after this slip was filed" in text(page("room", y=str(YEAR)))


def test_2026s_board_is_still_the_page_until_then(wired):
    assert "The %d draft order" % YEAR not in text(page("room"))


def test_no_guessing_when_sleeper_will_not_say_who_owns_what(wired):
    def down(*a, **k):
        raise OSError("down")
    wired.setattr(draftboard, "pick_owners", down)
    assert "Sleeper is not answering" in text(page("room", y=str(YEAR)))
