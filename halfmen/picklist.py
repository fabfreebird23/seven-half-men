"""One draft's picks: where each came from, who holds it, and what became of it.

This is the only place that works out a draft board. Who is on the clock, who is
next, how many picks a team has left, the grid, the team lists and the players
nobody can draft are all read off the same `Board`, so they cannot disagree.

A pick has two teams. `origin` is whose slot it is in: that sets its place in the
round and never changes. `owner_id` is who makes it, which a trade does change.
A keeper uses up a pick his manager holds in the round he costs, so that pick is
already spent when the draft starts and is never on the clock.

Everything here takes its inputs as arguments. draftboard.room() collects them.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence

from . import config, engine, storage
from .storage import Refused


@dataclass
class Pick:
    round: int
    slot: int                 # 1-based column on the board
    origin: str               # whose slot it is
    owner_id: str             # who makes the pick
    pick: int                 # its place in the round
    overall: int
    keeper: Optional[dict] = None     # {player_id, name, kind, provisional} who spent it
    made: Optional[dict] = None       # the recorded pick

    @property
    def label(self) -> str:
        return "%d.%02d" % (self.round, self.pick)

    @property
    def open(self) -> bool:
        return self.keeper is None and self.made is None

    @property
    def traded(self) -> bool:
        return self.owner_id != self.origin


@dataclass
class Board:
    """`ready` is False until every team has a slot. The picks are all there and
    so are their owners, but not what order they come in: until then `pick`,
    `overall` and `label` are placeholders and must not be shown. Nor is it known
    which of a manager's picks in one round a keeper takes, since that is the
    later one: the keeper is on a `provisional` pick there."""
    order: List[str]
    rounds: int
    ready: bool
    picks: List[Pick]
    taken: Dict[str, str] = field(default_factory=dict)    # player_id -> drafted | kept | taxi
    taxi: Dict[str, List[str]] = field(default_factory=dict)
    problems: List[str] = field(default_factory=list)

    @property
    def on_clock(self) -> Optional[Pick]:
        return next((p for p in self.picks if p.open), None) if self.ready else None

    def after(self, pick: Optional[Pick]) -> List[Pick]:
        """Everything behind `pick` on the board, keeper picks included."""
        return [p for p in self.picks if pick and p.overall > pick.overall]

    @property
    def to_make(self) -> int:
        """How many picks somebody actually makes: all of them but the keepers'."""
        return sum(1 for p in self.picks if p.keeper is None)

    @property
    def made(self) -> int:
        return sum(1 for p in self.picks if p.made)

    @property
    def done(self) -> bool:
        return self.ready and self.on_clock is None

    def of(self, owner: str) -> List[Pick]:
        return [p for p in self.picks if p.owner_id == str(owner)]

    def cell(self, rnd: int, origin: str) -> Pick:
        return next(p for p in self.picks if p.round == rnd and p.origin == origin)


def seats(order: Sequence[str], rounds: int, snake: bool = True) -> List[Pick]:
    """Every pick, in the order they are made, before any trade or keeper."""
    n = len(order)
    out = []
    for rnd in range(1, rounds + 1):
        for i in range(n):
            col = n - 1 - i if snake and rnd % 2 == 0 else i
            out.append(Pick(round=rnd, slot=col + 1, origin=order[col], owner_id=order[col],
                            pick=i + 1, overall=len(out) + 1))
    return out


def build(order: Sequence[str], rounds: int, *, snake: bool = True, ready: bool = True,
          owners: Dict[tuple, str] = None, keepers: Dict[str, List[dict]] = None,
          taxi: Dict[str, List[str]] = None, made: Sequence[dict] = (),
          name: Callable[[str], str] = str) -> Board:
    """`owners` is draftboard.pick_owners: (round, origin) -> who holds it now.
    `keepers` is owner -> slip entries, `taxi` owner -> players staying on taxi,
    `made` the recorded picks. `name` turns a player id into a name."""
    picks = seats([str(o) for o in order], rounds, snake)
    b = Board(order=[str(o) for o in order], rounds=rounds, ready=ready, picks=picks)
    for p in picks:
        p.owner_id = (owners or {}).get((p.round, p.origin), p.origin)

    _spend(b, keepers or {}, name)

    seat = {(p.round, p.pick): p for p in picks}
    for m in made:
        b.taken[str(m["player_id"])] = "drafted"
        p = seat.get((int(m["round"]), int(m["pick"])))
        if p is None:
            b.problems.append("%s is recorded at %d.%02d, which is not on this board." % (
                m.get("name"), int(m["round"]), int(m["pick"])))
            continue
        if p.keeper:
            b.problems.append("%s was drafted at %s, but %s's keeper %s now costs that pick." % (
                m.get("name"), p.label, config.manager_name(p.owner_id), p.keeper["name"]))
        p.made = dict(m)
        p.owner_id = str(m["owner_id"])      # whoever held it when it was made

    for owner, pids in (taxi or {}).items():
        # Kept or drafted beats taxi: promoted onto a slip, or stashed since.
        b.taxi[str(owner)] = [str(x) for x in pids if str(x) not in b.taken]
        b.taken.update({x: "taxi" for x in b.taxi[str(owner)]})
    return b


def _spend(b: Board, keepers: Dict[str, List[dict]], name: Callable[[str], str]) -> None:
    """Take each keeper's pick off the board.

    With two picks in the round his manager loses the later one, wherever each
    came from (decided 2026-12-28). If a trade since the slip was filed left him with nothing in that round, the
    keeper moves up to the next-earliest pick he holds, dearest keeper first,
    which is the bump the rulebook gives him.
    """
    for owner, entries in keepers.items():
        owner = str(owner)
        held = Counter(p.round for p in b.picks if p.owner_id == owner)
        spent: Counter = Counter()
        for e in sorted(entries, key=lambda e: int(e.get("round") or 99)):
            pid = str(e.get("player_id") or "")
            who = {"player_id": pid, "name": e.get("name") or name(pid), "kind": e.get("kind") or "keeper"}
            if pid and b.taken.get(pid):
                b.problems.append("%s is on more than one slip." % who["name"])
                continue
            if pid:
                b.taken[pid] = "kept"
            rnd = int(e.get("round") or 0)
            landed = engine.adjust_to_owned(min(rnd, b.rounds), held, spent) if rnd else None
            if landed is None:
                b.problems.append("%s keeps %s but has no pick to pay for him with." % (
                    config.manager_name(owner), who["name"]))
                continue
            if landed != rnd:
                b.problems.append("%s was filed at R%d. %s has no pick left there, so he costs the R%d." % (
                    who["name"], rnd, config.manager_name(owner), landed))
            spent[landed] += 1
            max((p for p in b.picks if p.round == landed and p.owner_id == owner and not p.keeper),
                key=lambda p: p.overall).keeper = who
        # With picks to spare in a round, which are spent waits for the slots.
        for p in b.picks:
            if p.keeper and p.owner_id == owner:
                p.keeper["provisional"] = not b.ready and held[p.round] > spent[p.round]


# --------------------------------------------------------------------------
# the draft as it is saved
# --------------------------------------------------------------------------

@dataclass
class Room:
    """Everything about a draft except what is in its season file, which is read
    fresh each time so several phones can watch one board.

    `open` is False until keepers lock. Slips are private until then, so a board
    drawn from all of them must not be shown and nobody can be on the clock."""
    season: int
    order: List[str]
    rounds: int
    snake: bool = True
    ready: bool = True
    open: bool = True
    owners: Dict[tuple, str] = field(default_factory=dict)
    taxi: Dict[str, List[str]] = field(default_factory=dict)
    kind: str = "veteran"
    name: Callable[[str], str] = str

    def board(self, data: Dict[str, Any] = None, only: str = None) -> Board:
        """`only` leaves every other team's slip out, for a page one manager is
        looking at before keepers lock."""
        data = storage.load(self.season) if data is None else data
        teams = {o: t for o, t in storage.teams(data).items() if only is None or o == str(only)}
        gone = {o: set(map(str, t.get("released") or [])) for o, t in teams.items()}
        return build(self.order, self.rounds, snake=self.snake, ready=self.ready, owners=self.owners,
                     keepers={o: t.get("entries") or [] for o, t in teams.items()},
                     taxi={o: [p for p in pids if p not in gone.get(o, ())] for o, pids in self.taxi.items()},
                     made=(data.get("picks") or {}).get(self.kind) or [], name=self.name)


def _change(room: Room, fn: Callable[[Board, List[dict]], List[dict]]) -> None:
    """Apply `fn` to the recorded picks as they are NOW, not as this phone last
    saw them. It raises Refused to leave them alone."""
    def apply(data):
        picks = dict(data.get("picks") or {})
        picks[room.kind] = fn(room.board(data), list(picks.get(room.kind) or []))
        data["picks"] = picks
        return data

    storage.change(apply, room.season)


def enter(room: Room, player: dict, at: int = None) -> dict:
    """Give `player` to whoever is on the clock. `at` is the overall pick the
    person entering it was looking at: if somebody else got there first, the
    player would otherwise go to the next team along."""
    out: dict = {}

    def add(b: Board, made: List[dict]) -> List[dict]:
        seat = b.on_clock
        if not room.open:
            raise Refused("Keepers are not locked yet, so the draft cannot start.")
        if seat is None:
            raise Refused("Every pick is in." if b.ready else "The draft order is not set yet.")
        if at is not None and seat.overall != int(at):
            raise Refused("The board has moved to %s since this page loaded, so %s was not entered." % (
                seat.label, player["name"]))
        why = b.taken.get(str(player["id"]))
        if why:
            raise Refused("%s is already %s." % (player["name"], {"taxi": "on a taxi squad"}.get(why, why)))
        out.clear()
        out.update({"round": seat.round, "pick": seat.pick, "owner_id": seat.owner_id,
                    "player_id": str(player["id"]), "name": player["name"],
                    "position": player.get("position", ""), "team": player.get("team", ""),
                    "at": int(time.time() * 1000)})
        return made + [out]

    _change(room, add)
    return out


def undo(room: Room, last: dict = None) -> dict:
    """Take the last pick back. `last` is the one the page was showing, so two
    people pressing Undo at once take back one pick and not two."""
    out: dict = {}

    def drop(b: Board, made: List[dict]) -> List[dict]:
        key = lambda p: (int(p["round"]), int(p["pick"]), str(p["player_id"]))
        if not made or (last and key(made[-1]) != key(last)):
            raise Refused("That pick had already been changed, so nothing was undone.")
        out.clear()
        out.update(made[-1])
        return made[:-1]

    _change(room, drop)
    return out
