"""Keeper slips: what a manager may file, what it costs, and what has changed since.

A slip belongs to the draft whose picks it spends (storage.py). It is a choice
for each player on one roster:

    regular | rookie | franchise    a keeper, in that slot
    taxi                            stays on taxi, free
    (not named)                     goes back into the pool

`file` is the only way one gets saved. It takes the choices and nothing else:
who is on the roster, which picks he holds and every price are read again from
Sleeper there and then, so a page that is out of date cannot save something the
rules do not allow.

What each keeper cost is written down when the slip is filed and stays that way.
If a player leaves, a pick is traded or a price moves, `review` says so and the
manager decides. Nothing here edits a filed slip.
"""
from __future__ import annotations

import datetime as dt
import time
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from . import config, draftboard, engine, history, phase, sleeper, storage, taxi, valueboard
from .storage import Refused

SLOTS = ("regular", "rookie", "franchise")


# --------------------------------------------------------------------------
# the deadline
# --------------------------------------------------------------------------

def deadline(year: int) -> Optional[dt.datetime]:
    """When slips for the `year` draft are due, or None if nobody has set it. The
    one in config belongs to the draft of its own year, so last summer's does not
    lock next summer's slips."""
    when = phase.keeper_deadline()
    return when if when and when.year == int(year) else None


def locked(year: int, data: Dict[str, Any] = None, now: float = None) -> bool:
    """Slips are final: the deadline has passed, or the file says so. Until then
    a manager's keepers are his own business."""
    when = deadline(year)
    if when and (time.time() if now is None else now) >= when.timestamp():
        return True
    return bool((data or {}).get("locked"))


# --------------------------------------------------------------------------
# one roster, and what may be done with it
# --------------------------------------------------------------------------

@dataclass
class Facts:
    owner: str
    year: int
    roster: List[str]         # everyone he has, taxi included
    staying: List[str]        # who may stay on taxi through the draft
    owned: Counter            # round -> picks he holds
    where: Dict[str, str]     # player -> who has him now
    hist: Any
    pmap: Dict[str, dict]

    def name(self, pid: str) -> str:
        return (self.pmap.get(str(pid)) or {}).get("full_name") or str(pid)


def facts(owner: str, year: int, league_id: str = None, *, fresh: bool = False,
          hist=None, pmap: dict = None) -> Facts:
    """`fresh` reads Sleeper now and raises if it does not answer, rather than
    settling for the copy on disk."""
    league_id = league_id or config.league_id()
    kw = {"fresh": True} if fresh else {}
    rosters = {str(r.get("owner_id")): r for r in sleeper.get_rosters(league_id, **kw) or []}
    mine = rosters.get(str(owner)) or {}
    hist = hist or history.build(league_id)
    return Facts(
        owner=str(owner), year=int(year), roster=[str(p) for p in mine.get("players") or []],
        staying=taxi.staying(mine.get("taxi"), hist, int(year) - 1),
        owned=draftboard.owned_rounds(league_id, year, **kw).get(str(owner), Counter()),
        where={str(p): o for o, r in rosters.items() for p in r.get("players") or []},
        hist=hist, pmap=pmap if pmap is not None else sleeper.get_players())


def options(f: Facts, pid: str) -> List[str]:
    """What this player may be filed as, best first."""
    pid = str(pid)
    year = f.hist.keeper_year(pid) + 1
    out = []
    if f.hist.is_rookie_keeper_eligible(pid):
        out.append("rookie")
    if year <= int(config.keeper_rules()["max_years"]):
        out.append("regular")
    elif year < int(config.franchise_rules()["final_year"]):
        out.append("franchise")
    if pid in f.staying:
        out.append("taxi")
    return out


def price(f: Facts, choices: Dict[str, str]) -> List[engine.Price]:
    """The keepers among `choices`, landed on the picks he holds."""
    by = {k: [p for p, slot in choices.items() if slot == k] for k in SLOTS}
    return valueboard.price_slip(by["regular"], by["rookie"], f.owned, franchise=by["franchise"],
                                 hist=f.hist, pmap=f.pmap)


_SLOT = {"regular": "a regular keeper", "rookie": "a rookie keeper", "franchise": "your franchise player",
         "taxi": "left on taxi"}


def problems(f: Facts, choices: Dict[str, str]) -> List[str]:
    """Why these choices cannot be filed. Empty when they can."""
    out, ok = [], {}
    for pid, slot in choices.items():
        if pid not in f.roster:
            out.append("%s is not on your roster any more." % f.name(pid))
        elif slot not in options(f, pid):
            out.append("%s cannot be %s." % (f.name(pid), _SLOT.get(slot, slot)))
        else:
            ok[pid] = slot
    return out + engine.validate(price(f, ok), f.owned)


# --------------------------------------------------------------------------
# filing, and looking at what was filed
# --------------------------------------------------------------------------

def file(owner: str, choices: Dict[str, str], year: int, league_id: str = None) -> Dict[str, Any]:
    """Save one manager's slip and return it. Raises storage.Refused with the
    reason when the rules say no, and RuntimeError when it did not save."""
    owner, year = str(owner), int(year)
    if owner not in config.managers():
        raise Refused("That is not a team in this league.")
    choices = {str(p): s for p, s in choices.items()}
    try:
        f = facts(owner, year, league_id, fresh=True)
    except Exception:
        raise Refused("Sleeper is not answering, so your roster and picks could not be checked. "
                      "Nothing was saved. Try again in a minute.")
    wrong = problems(f, choices)
    if wrong:
        raise Refused(" ".join(wrong))
    entries = [{"player_id": p.player_id, "name": p.name, "kind": p.kind, "round": p.final_round,
                "base": p.base_round, "adp_round": p.adp_round} for p in price(f, choices)]
    stay = [p for p in f.staying if choices.get(p) == "taxi"]
    released = [p for p in f.staying if p not in choices]
    return storage.submit(owner, entries, year, taxi=stay, released=released,
                          closed=lambda data: locked(year, data))["teams"][owner]


def choices_of(slip: Dict[str, Any]) -> Dict[str, str]:
    """A filed slip, back as the choices that made it."""
    return {**{str(e["player_id"]): e["kind"] for e in slip.get("entries") or []},
            **{str(p): "taxi" for p in slip.get("taxi") or []}}


def left(slip: Dict[str, Any], owner: str, where: Dict[str, str], name) -> List[str]:
    """Everyone on a filed slip who is no longer on that manager's roster."""
    out = []
    for pid in choices_of(slip):
        now = where.get(pid)
        if now != str(owner):
            out.append("%s was %s after this slip was filed." % (
                name(pid), "traded to %s" % config.manager_name(now) if now else "dropped"))
    return out


def review(slip: Dict[str, Any], f: Facts) -> List[str]:
    """What has changed since a slip was filed. The slip is as it was."""
    out = left(slip, f.owner, f.where, f.name)
    choices = {p: s for p, s in choices_of(slip).items() if f.where.get(p) == f.owner}
    for pid in [p for p, s in choices.items() if s not in options(f, p)]:
        out.append("%s can no longer be %s." % (f.name(pid), _SLOT.get(choices.pop(pid))))
    now = {str(p.player_id): p for p in price(f, choices)}
    for e in slip.get("entries") or []:
        p = now.get(str(e["player_id"]))
        if p is None or p.final_round == e["round"]:
            continue
        if p.final_round is None:
            out.append("%s has no pick left to pay for him." % p.name)
        else:
            out.append("%s cost R%d when you filed and costs R%d now%s." % (
                p.name, e["round"], p.final_round,
                ", because his own price moved" if p.base_round != e.get("base") else
                ", because the picks you hold or the rest of the slip changed"))
    return out
