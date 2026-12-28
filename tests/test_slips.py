"""Filing keepers: what is allowed, what is refused, and what a filed slip does.

A made-up league on real managers. Nothing here reads Sleeper or the data branch.
"""
from __future__ import annotations

import datetime as dt
import json

import pytest

from halfmen import config, draftboard, engine, history, phase, picklist, picks, remote, sleeper, slips, storage, valueboard

YEAR = config.consolidated_from()
LAST = config.veteran_rounds(YEAR)
OWNERS = list(config.managers())
ME, YOU = OWNERS[0], OWNERS[1]
PREM = int(config.keeper_rules()["rookie_draft_premium_round"])
# My players: v3 a 3rd-rounder and so on, r1-r3 rookies I drafted, t1 and t2 on taxi.
VETS = {"v3": 3, "v7": 7, "v9": 9, "w9": 9, "v12": 12}
ROOKS = ["r1", "r2", "r3"]
TAXI = ["t1", "t2"]
RANK = {x: i + 1 for i, x in enumerate(list(VETS) + ROOKS + TAXI)}


class Hist:
    """`kept` is how many years each has been kept already."""
    def __init__(self, **kept): self.kept = kept
    drafted_as_rookie = {x: YEAR - 1 for x in ROOKS + TAXI}
    def is_rookie_keeper_eligible(self, pid): return pid in self.drafted_as_rookie
    def is_taxi_eligible(self, pid): return pid in self.drafted_as_rookie
    def rookie_status_is_known(self, pid): return True
    def has_rookie_draft_provenance(self, pid): return pid in self.drafted_as_rookie
    def keeper_year(self, pid): return self.kept.get(pid, 0)
    def keeper_anchor(self, pid): return VETS.get(pid)
    def draft_round(self, pid): return VETS.get(pid)
    def peak_round(self, pid): return VETS.get(pid)


class League:
    """Sleeper, as far as a slip can see."""
    def __init__(self):
        self.rosters = {o: {"players": ["p-" + o], "taxi": None} for o in OWNERS}
        self.rosters[ME] = {"players": list(VETS) + ROOKS + TAXI, "taxi": list(TAXI)}
        self.traded, self.up, self.hist = [], True, Hist()

    def get_rosters(self, lid, fresh=False):
        if fresh and not self.up:
            raise OSError("down")
        return [{"roster_id": i + 1, "owner_id": o, **r} for i, (o, r) in enumerate(self.rosters.items())]

    def trade_pick(self, rnd, was, now):
        self.traded.append({"season": str(YEAR), "round": rnd, "roster_id": OWNERS.index(was) + 1,
                            "owner_id": OWNERS.index(now) + 1})

    def move(self, pid, to=None):
        for r in self.rosters.values():
            r["players"] = [p for p in r["players"] if p != pid]
        if to:
            self.rosters[to]["players"].append(pid)


@pytest.fixture
def league(monkeypatch, tmp_path):
    lg = League()
    monkeypatch.setattr(storage, "_path", lambda season: tmp_path / ("keepers_%d.json" % int(season)))
    monkeypatch.setattr(remote, "enabled", lambda: False)
    monkeypatch.setattr(sleeper, "get_rosters", lg.get_rosters)
    monkeypatch.setattr(sleeper, "get_traded_picks", lambda lid, **k: lg.traded)
    monkeypatch.setattr(sleeper, "get_players", lambda: {
        p: {"full_name": p.upper(), "position": "RB"} for p in RANK})
    monkeypatch.setattr(history, "build", lambda *a: lg.hist)
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: RANK.get(str(pid)))
    monkeypatch.setattr(phase, "keeper_deadline", lambda: lg.due)
    lg.due = None
    yield lg
    engine.set_value_curve(None)


FULL = {"v3": "regular", "v7": "regular", "v9": "regular", "r1": "rookie", "r2": "rookie", "t1": "taxi", "t2": "taxi"}


def rounds(slip):
    return {e["player_id"]: e["round"] for e in slip["entries"]}


# ------------------------------------------------------------------- filing

def test_a_full_slip_is_filed_under_the_draft_it_spends(league):
    slip = slips.file(ME, FULL, YEAR)
    assert rounds(slip) == {"v3": 3, "v7": 7, "v9": 9, "r1": LAST, "r2": LAST - 1}
    assert slip["taxi"] == TAXI and slip["released"] == []
    assert storage.load(YEAR)["kept"] == sorted(["v3", "v7", "v9", "r1", "r2"])
    assert storage.load(YEAR)["rookie_kept"] == ["r1", "r2"]
    assert storage.load(YEAR - 1)["teams"] == {}
    assert slips.choices_of(slip) == FULL


def test_he_can_change_it_and_the_last_one_counts(league):
    slips.file(ME, FULL, YEAR)
    slips.file(ME, {"v12": "regular"}, YEAR)
    slip = storage.teams(storage.load(YEAR))[ME]
    assert rounds(slip) == {"v12": 12} and slip["released"] == TAXI
    assert storage.load(YEAR)["kept"] == ["v12"]


def test_keeping_nobody_is_a_slip_and_not_filing_is_not(league):
    slips.file(ME, {}, YEAR)
    teams = storage.teams(storage.load(YEAR))
    assert teams[ME]["entries"] == [] and YOU not in teams


def test_two_in_a_round_moves_one_up_and_saves_where_it_landed(league):
    assert sorted(rounds(slips.file(ME, {"v9": "regular", "w9": "regular"}, YEAR)).values()) == [8, 9]
    league.trade_pick(9, YOU, ME)
    assert sorted(rounds(slips.file(ME, {"v9": "regular", "w9": "regular"}, YEAR)).values()) == [9, 9]


@pytest.mark.parametrize("change, why", [
    ({"v12": "regular"}, "4 regular keepers"),
    ({"r3": "rookie"}, "3 rookie keepers"),
    ({"v3": "rookie"}, "V3 cannot be a rookie keeper"),
    ({"v3": "taxi"}, "V3 cannot be left on taxi"),
    ({"v3": "franchise"}, "V3 cannot be your franchise player"),
    ({"v3": "whatever"}, "V3 cannot be"),
    ({"p-" + YOU: "regular"}, "is not on your roster"),
])
def test_what_the_rules_do_not_allow_is_refused_whatever_the_page_sent(league, change, why):
    slips.file(ME, {"v3": "regular"}, YEAR)
    with pytest.raises(storage.Refused, match=why):
        slips.file(ME, {**FULL, **change}, YEAR)
    assert rounds(storage.teams(storage.load(YEAR))[ME]) == {"v3": 3}, "the old slip stands"


def test_the_roster_and_picks_are_read_again_when_he_saves(league):
    """The page may have been open since before the trade."""
    league.move("v3", YOU)
    with pytest.raises(storage.Refused, match="V3 is not on your roster"):
        slips.file(ME, FULL, YEAR)
    league.trade_pick(7, ME, YOU)
    assert rounds(slips.file(ME, {"v7": "regular"}, YEAR)) == {"v7": 6}


def test_no_pick_to_pay_with_is_refused(league):
    for r in (1, 2, 3):
        league.trade_pick(r, ME, YOU)
    with pytest.raises(storage.Refused, match="no owned pick left"):
        slips.file(ME, {"v3": "regular"}, YEAR)


def test_nothing_is_saved_while_sleeper_is_down(league):
    league.up = False
    with pytest.raises(storage.Refused, match="Sleeper is not answering"):
        slips.file(ME, FULL, YEAR)
    assert storage.load(YEAR)["teams"] == {}


def test_a_stranger_cannot_file(league):
    with pytest.raises(storage.Refused, match="not a team"):
        slips.file("12345", {}, YEAR)


def test_the_franchise_tag_is_only_for_somebody_past_the_wall(league):
    """`One player per team can survive the three-year wall.` Nobody has been
    kept once before 2027, so nobody can be tagged for it."""
    assert "franchise" not in slips.options(slips.facts(ME, YEAR), "v7")
    league.hist = Hist(v7=3, v9=3, v12=5)
    f = slips.facts(ME, YEAR)
    assert slips.options(f, "v7") == ["franchise"] and slips.options(f, "v12") == []
    slip = slips.file(ME, {"v7": "franchise"}, YEAR)
    assert [(e["kind"], e["round"]) for e in slip["entries"]] == [("franchise", 7)]
    with pytest.raises(storage.Refused, match="2 franchise tags"):
        slips.file(ME, {"v7": "franchise", "v9": "franchise"}, YEAR)


def test_it_costs_what_the_suggestion_said(league):
    """One pricer for the board's suggestion and for what he files."""
    f = slips.facts(ME, YEAR)
    want = valueboard.slip([p for p in f.roster if p not in f.staying], f.owned, hist=f.hist, pmap=f.pmap)
    got = slips.price(f, {p.player_id: p.kind for p in want})
    assert {p.player_id: p.final_round for p in got} == {p.player_id: p.final_round for p in want}


# ------------------------------------------------------------- the deadline

def test_no_deadline_leaves_it_open(league):
    assert slips.deadline(YEAR) is None and not slips.locked(YEAR, storage.load(YEAR))


def test_after_the_deadline_nothing_can_be_filed(league, monkeypatch):
    slips.file(ME, FULL, YEAR)
    league.due = dt.datetime(YEAR, 8, 15, 20, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(slips.time, "time", lambda: league.due.timestamp() - 1)
    slips.file(ME, FULL, YEAR)
    monkeypatch.setattr(slips.time, "time", lambda: league.due.timestamp())
    with pytest.raises(storage.Refused, match="locked"):
        slips.file(ME, {}, YEAR)
    assert len(storage.teams(storage.load(YEAR))[ME]["entries"]) == 5


def test_a_deadline_is_for_the_draft_of_its_own_year(league, monkeypatch):
    league.due = dt.datetime(YEAR, 8, 15, 20, tzinfo=dt.timezone.utc)
    monkeypatch.setattr(slips.time, "time", lambda: league.due.timestamp() + 90 * 86400)
    assert slips.locked(YEAR) and not slips.locked(YEAR + 1)


def test_a_save_that_started_in_time_cannot_land_late(league, monkeypatch):
    """The lock is asked again as it is written, on the file as it is then."""
    real = storage.mutate

    def slow(fn, season=None, strict=False):
        league.due = dt.datetime(YEAR, 1, 1, tzinfo=dt.timezone.utc)
        monkeypatch.setattr(slips.time, "time", lambda: league.due.timestamp() + 1)
        return real(fn, season, strict)
    monkeypatch.setattr(storage, "mutate", slow)
    with pytest.raises(storage.Refused, match="locked"):
        slips.file(ME, FULL, YEAR)
    assert storage.load(YEAR)["teams"] == {}


# --------------------------------------------------------- saving, together

class Branch:
    """GitHub's contents API: a write with an old sha is turned away with 409."""
    def __init__(self): self.sha, self.body, self.late, self.puts = 0, {}, [], []

    def fetch(self, path):
        got = json.loads(json.dumps(self.body)), self.sha
        if self.late:                         # somebody else saves right after we read
            self.late.pop()()
        return got

    def put(self, url, headers=None, json=None, timeout=None):
        import base64
        import json as js

        class R: status_code = 200
        if json.get("sha", 0) != self.sha:
            R.status_code = 409
            return R
        self.body, self.sha = js.loads(base64.b64decode(json["content"])), self.sha + 1
        self.puts.append(json["message"])
        return R


@pytest.fixture
def branch(league, monkeypatch):
    import requests
    b = Branch()
    remote.invalidate()
    monkeypatch.setattr(remote, "enabled", lambda: True)
    monkeypatch.setattr(remote, "config", lambda: ("not-a-token", "nobody/nothing", "stand-in"))
    monkeypatch.setattr(remote, "_ensure_branch", lambda *a: None)
    monkeypatch.setattr(remote, "_fetch", b.fetch)
    monkeypatch.setattr(requests, "put", b.put)
    yield b
    remote.invalidate()


def test_two_managers_saving_at_once_both_land(league, branch):
    league.rosters[YOU]["players"].append("x")
    branch.late.append(lambda: slips.file(YOU, {}, YEAR))     # his whole save fits inside mine
    slips.file(ME, FULL, YEAR)
    assert set(branch.body["teams"]) == {ME, YOU} and len(branch.puts) == 2
    assert branch.body["kept"] == sorted(["v3", "v7", "v9", "r1", "r2"])


def test_a_slip_and_a_pick_do_not_overwrite_each_other(league, branch):
    room = picklist.Room(season=YEAR, order=OWNERS, rounds=LAST)
    branch.late.append(lambda: slips.file(ME, FULL, YEAR))
    picklist.enter(room, {"id": "z", "name": "Z"})
    assert len(branch.body["picks"]["veteran"]) == 1 and len(branch.body["teams"][ME]["entries"]) == 5


def test_a_save_that_did_not_land_says_so_and_changes_nothing(league, branch, monkeypatch):
    import requests
    slips.file(ME, {"v3": "regular"}, YEAR)

    class No: status_code = 403
    monkeypatch.setattr(requests, "put", lambda *a, **k: No)
    with pytest.raises(RuntimeError):
        slips.file(ME, FULL, YEAR)
    assert rounds(storage.teams(storage.load(YEAR))[ME]) == {"v3": 3}


# ------------------------------------------------------- after it was filed

def test_an_untouched_slip_has_nothing_to_say(league):
    assert slips.review(slips.file(ME, FULL, YEAR), slips.facts(ME, YEAR)) == []


@pytest.mark.parametrize("change, said", [
    (lambda lg: lg.move("v3", YOU), "V3 was traded to %s" % config.manager_name(YOU)),
    (lambda lg: lg.move("v3"), "V3 was dropped"),
    (lambda lg: lg.trade_pick(7, ME, YOU), "V7 cost R7 when you filed and costs R6 now, because the picks"),
    (lambda lg: setattr(lg, "hist", Hist(v9=1)), "V9 cost R9 when you filed and costs R6 now, because his own price"),
    (lambda lg: setattr(lg, "hist", Hist(v9=3)), "V9 can no longer be a regular keeper"),
    (lambda lg: lg.move("t1"), "T1 was dropped"),
])
def test_what_changed_is_named_and_the_slip_is_left_alone(league, change, said):
    slip = slips.file(ME, FULL, YEAR)
    before = json.dumps(storage.load(YEAR), sort_keys=True)
    change(league)
    assert any(said in line for line in slips.review(slip, slips.facts(ME, YEAR)))
    assert json.dumps(storage.load(YEAR), sort_keys=True) == before


# --------------------------------------------------- what reads a filed slip

def room(**kw):
    own = draftboard.pick_owners("x", YEAR)
    return picklist.Room(season=YEAR, order=OWNERS, rounds=LAST, owners=own, taxi={ME: list(TAXI)}, **kw)


def test_the_room_shows_one_team_its_own_slip_until_they_lock(league):
    slips.file(ME, {"v3": "regular"}, YEAR)
    b = room(open=False).board(only=YOU)
    assert "v3" not in b.taken and b.taken["t1"] == "taxi", "not a word about who he kept or let go"
    assert set(room(open=False).board(only=ME).taken) == {"v3"}, "he let both taxi players go"


def test_no_pick_goes_in_until_keepers_lock(league):
    with pytest.raises(storage.Refused, match="not locked yet"):
        picklist.enter(room(open=False), {"id": "z", "name": "Z"})
    assert picks.load("veteran", YEAR) == []


def test_a_whole_draft_on_filed_slips(league):
    """Eight managers file, the draft runs, and next year reads all of it."""
    for i, o in enumerate(OWNERS[1:-1], 1):
        mine = ["%d-%d" % (i, n) for n in range(5)]
        league.rosters[o]["players"] = mine
        slips.file(o, {p: "regular" for p in mine[:i % 4]}, YEAR)       # undrafted: last pick, then up
    slips.file(ME, FULL, YEAR)
    slips.file(OWNERS[-1], {}, YEAR)
    for t in ((2, ME, YOU), (9, YOU, ME), (LAST, OWNERS[2], OWNERS[3])):
        league.trade_pick(*t)
    r = room()
    n_kept = len(storage.load(YEAR)["kept"])
    assert n_kept == 5 + sum(i % 4 for i in range(1, 7))
    n = 0
    while r.board().on_clock:
        seat = r.board().on_clock
        got = picklist.enter(r, {"id": "d%d" % n, "name": "d%d" % n}, seat.overall)
        assert got["owner_id"] == r.owners[seat.round, seat.origin]
        n += 1
    b = r.board()
    assert n + n_kept == LAST * 8 and b.done
    team = picks.rosters(YEAR)
    for o in OWNERS:
        assert len(team[o]) == sum(1 for now in r.owners.values() if now == o)
    assert len({p for t in team.values() for p in t}) == LAST * 8


# -------------------------------------------- the year after: 2028's prices

@pytest.fixture
def next_year(monkeypatch, tmp_path):
    """2026 drafted on Sleeper, 2027 kept from slips and drafted in the room. The
    season is 2027, so everything is priced for the 2028 draft."""
    monkeypatch.setattr(storage, "_path", lambda season: tmp_path / ("keepers_%d.json" % int(season)))
    monkeypatch.setattr(remote, "enabled", lambda: False)
    monkeypatch.setattr(config, "season", lambda: YEAR)
    who = {"vet": 7, "bumped": 7, "rookie": 12, "room": None, "wire": None, "cut": 4}
    monkeypatch.setattr(sleeper, "league_chain", lambda lid: [
        {"season": YEAR, "league_id": "b"}, {"season": YEAR - 1, "league_id": "a"}])
    monkeypatch.setattr(sleeper, "get_players", lambda: {
        p: {"full_name": p, "position": "RB", "years_exp": {"rookie": 1, "room": 0}.get(p, 6)} for p in who})
    monkeypatch.setattr(sleeper, "get_drafts", lambda lid: [
        {"draft_id": lid, "start_time": 1000, "settings": {"rounds": 14}}] if lid == "a" else [])
    monkeypatch.setattr(sleeper, "get_draft_picks", lambda did, **k: [
        {"player_id": p, "round": r, "pick_no": r, "picked_by": ME} for p, r in who.items() if r])
    monkeypatch.setattr(sleeper, "get_transactions", lambda lid, wk: [])
    monkeypatch.setattr(sleeper, "get_rosters", lambda lid, **k: [])
    monkeypatch.setattr(valueboard.nextyear, "league_rank", lambda pid: 1)      # the market never helps
    storage.submit(ME, [{"player_id": "vet", "kind": "regular", "round": 7},
                        {"player_id": "bumped", "kind": "regular", "round": 6},
                        {"player_id": "wire", "kind": "regular", "round": LAST},
                        {"player_id": "rookie", "kind": "rookie", "round": LAST - 1}], YEAR)
    picks.save("veteran", [{"round": 2, "pick": 1, "owner_id": ME, "player_id": "room", "name": "room", "at": 5000}], YEAR)
    hist = history.build("b")
    return hist, lambda pid, slot=None: valueboard.price_for(
        pid, hist=hist, pmap=sleeper.get_players(), slot=slot)


def test_a_year_kept_is_counted_without_a_sleeper_draft(next_year):
    hist, _ = next_year
    assert {p: hist.keeper_year(p) for p in ("vet", "bumped", "wire", "rookie", "room", "cut")} == {
        "vet": 1, "bumped": 1, "wire": 1, "rookie": 0, "room": 0, "cut": 0}


@pytest.mark.parametrize("pid, year, cost", [
    ("vet", 2, 4),             # drafted R7, minus 3
    ("bumped", 2, 4),          # from the round he was drafted in, not the R6 he was bumped to
    ("wire", 2, LAST - 3),     # never drafted here
    ("room", 1, 2),            # drafted in the room in 2027
    ("cut", 1, 4),             # not kept, so no clock
])
def test_what_they_cost_in_2028(next_year, pid, year, cost):
    p = next_year[1](pid)
    assert (p.year, p.final_round) == (year, cost)


def test_a_rookie_keeper_is_still_one_and_has_no_clock(next_year):
    hist, price = next_year
    assert hist.is_rookie_keeper_eligible("rookie") and not hist.is_rookie_keeper_eligible("vet")
    assert price("rookie", 0).final_round == LAST
    assert (price("rookie").year, price("rookie").final_round) == (1, 12), "or a regular one, at his draft round"
    assert hist.is_rookie_keeper_eligible("room"), "a rookie drafted in the room"


def test_the_franchise_price_is_the_dearest_he_ever_cost(next_year):
    assert next_year[0].peak_round("bumped") == 6


def test_a_keeper_sleeper_also_lists_is_counted_once(next_year, monkeypatch):
    monkeypatch.setattr(sleeper, "get_drafts", lambda lid: [
        {"draft_id": lid, "start_time": 1000, "settings": {"rounds": LAST}}])
    hist = history.build("b")
    assert hist.keeper_year("vet") == 1 and hist.draft_round("vet") == 7
