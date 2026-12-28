"""Who owns which pick, and what is already spoken for.

Two things go on the board: picks traded away, and picks eaten by keepers. A
keeper always lands on a round its owner actually holds (engine.allocate does
the bumping), so the board and the keeper slip can never disagree.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from . import config, picklist, sleeper, taxi


@dataclass
class Cell:
    round: int
    slot: int                 # 1-based column
    owner_id: str             # whose column it is: the team the pick came from
    pick_label: str
    kind: str = "open"        # open | traded | keeper | rookie | franchise
    player: str = ""
    held_by: str = ""         # who has the pick now


def pick_owners(league_id: str = None, season: int = None, **how) -> Dict[tuple, str]:
    """(round, original owner) -> who holds that pick in `season`'s draft.

    Starts from everybody holding their own, then applies Sleeper's traded-pick
    list. Sleeper keeps ONE entry per pick however often it moves, so the team
    it came from is `roster_id`. `previous_owner_id` is only the last seller,
    who on a pick that has moved twice never had one of his own to lose.

    `ttl` (a draft in progress) and `fresh` (about to save) go to Sleeper's traded picks.
    """
    league_id = league_id or config.league_id()
    season = int(season or config.season())
    rounds = config.veteran_rounds(season)

    roster_owner = {int(r["roster_id"]): str(r.get("owner_id") or "")
                    for r in sleeper.get_rosters(league_id)}
    out = {(rnd, o): o for o in roster_owner.values() if o for rnd in range(1, rounds + 1)}
    for tp in sleeper.get_traded_picks(league_id, **how) or []:
        if int(tp.get("season") or 0) != season:
            continue
        key = (int(tp.get("round") or 0), roster_owner.get(int(tp.get("roster_id") or 0)))
        if key in out:
            out[key] = roster_owner.get(int(tp.get("owner_id") or 0)) or ""
    return out


def owned_rounds(league_id: str = None, season: int = None, **how) -> Dict[str, Counter]:
    """owner_id -> Counter of rounds they hold in `season`'s draft."""
    held = pick_owners(league_id, season, **how)
    owned: Dict[str, Counter] = {original: Counter() for _, original in held}
    for (rnd, _), now in held.items():
        if now in owned:
            owned[now][rnd] += 1
    return owned


def order_from_selection(selection_order: Sequence[str],
                         chosen_slots: Dict[str, int] = None) -> List[str]:
    """The lottery produces a SELECTION order; managers then choose slots. Until
    they do, show the provisional board as selection order == slot order."""
    chosen_slots = chosen_slots or {}
    if not chosen_slots:
        return list(selection_order)
    n = len(selection_order)
    board: List[Optional[str]] = [None] * n
    for owner, slot in chosen_slots.items():
        if 1 <= int(slot) <= n:
            board[int(slot) - 1] = owner
    for owner in selection_order:
        if owner in chosen_slots:
            continue
        for i in range(n):
            if board[i] is None:
                board[i] = owner
                break
    return [o for o in board if o]


def grid(order: Sequence[str], *, season: int = None,
         keepers: Dict[str, List[dict]] = None,
         league_id: str = None) -> List[List[Cell]]:
    """rounds x teams. Columns stay with the same team all the way down; the
    snake only changes the pick NUMBER, not who owns the column.

    A column is where a pick CAME FROM, so a traded pick is spent in somebody
    else's. Each keeper uses up one pick, the latest his manager holds in the
    round (picklist._spend).
    """
    season = int(season or config.season())
    b = picklist.build(order, config.veteran_rounds(season), owners=pick_owners(league_id, season),
                       keepers=keepers)
    out: List[List[Cell]] = []
    for rnd in range(1, b.rounds + 1):
        row = []
        for owner in b.order:
            p = b.cell(rnd, owner)
            row.append(Cell(round=rnd, slot=p.slot, owner_id=owner, held_by=p.owner_id,
                            pick_label=p.label, player=p.keeper["name"] if p.keeper else "",
                            kind=p.keeper["kind"] if p.keeper else "traded" if p.traded else "open"))
        out.append(row)
    return out


def capital(order: Sequence[str], keepers: Dict[str, List[dict]] = None,
            season: int = None, league_id: str = None) -> List[dict]:
    """Per-team summary: how many live picks are actually left, and which rounds
    the keepers took."""
    season = int(season or config.season())
    b = picklist.build(order, config.veteran_rounds(season), owners=pick_owners(league_id, season),
                       keepers=keepers)
    out = []
    for owner in b.order:
        mine = b.of(owner)
        eaten = Counter(p.round for p in mine if p.keeper)
        out.append({"owner_id": owner, "rounds": b.rounds, "held": len(mine),
                    "eaten": sum(eaten.values()), "eaten_rounds": eaten,
                    "live": len(mine) - sum(eaten.values()),
                    "rookie_picks": 0 if config.one_draft(season) else config.rookie_rounds()})
    return out


def taxi_squads(league_id: str, season: int, hist) -> Dict[str, List[str]]:
    """owner -> the players on taxi through `season`'s draft. They carry over, so
    they cost no pick and nobody can draft them."""
    return {str(r["owner_id"]): taxi.staying(r.get("taxi"), hist, int(season) - 1)
            for r in sleeper.get_rosters(league_id) or [] if r.get("owner_id")}


def room(season: int, *, owners: Dict[tuple, str], taxi: Dict[str, List[str]],
         open: bool = True, name=str) -> picklist.Room:
    """The one consolidated draft of `season`: ready once every slot is chosen,
    open once keepers lock."""
    order = config.draft_slots(season)
    ready = sorted(o or "" for o in order) == sorted(config.managers())
    return picklist.Room(season=int(season), order=order if ready else list(config.managers()),
                         ready=ready, open=open, rounds=config.veteran_rounds(season),
                         snake=bool(config.drafts().get("snake", True)),
                         owners=owners, taxi=taxi, name=name)


def rookie_grid(order: Sequence[str], season: int = None) -> List[List[Cell]]:
    """The rookie draft board: rounds x teams, in the order the drum settled.

    Its own function rather than a flag on grid(): the rookie draft has its own
    round count, its own snake setting, and no keepers to burn in - a keeper
    costs a VETERAN pick, so nothing is ever struck off this board.
    """
    season = int(season or config.season())
    rounds = config.rookie_rounds()
    snake = bool(config.drafts().get("rookie_snake", True))
    n = len(order)

    board: List[List[Cell]] = []
    for rnd in range(1, rounds + 1):
        row: List[Cell] = []
        for i, owner in enumerate(order):
            pick = (n - i) if (snake and rnd % 2 == 0) else (i + 1)
            row.append(Cell(round=rnd, slot=i + 1, owner_id=owner, kind="open",
                            pick_label="%d.%02d" % (rnd, pick)))
        board.append(row)
    return board


def rookie_pick_count(season: int = None) -> int:
    return config.rookie_rounds() * len(config.managers())
