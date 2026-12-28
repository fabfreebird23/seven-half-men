"""What every player on every roster would cost his owner to keep next year.

This is the one screen that is worth opening mid-season. Every other surface in
the app answers an offseason question; this one answers "should I bid on him"
in week 6, because in a keeper league a waiver claim is not a rental - it is the
first year of a three-year contract at a price the round decides.

Composes the pieces rather than re-deriving them: history says how a player
arrived and how long he has been held, adp_board says what the market thinks,
and engine prices the two together.
"""
from __future__ import annotations

import itertools
from collections import Counter
from typing import Dict, List, Optional

from . import adp_board, config, draftboard, engine, history, nextyear, picks, sleeper, taxi
from .names import normalize_name


def _roster_players(league_id: str) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for r in sleeper.get_rosters(league_id) or []:
        owner = str(r.get("owner_id") or "")
        if owner:
            out[owner] = [str(p) for p in (r.get("players") or [])]
    if any(out.values()):
        return out
    # Sleeper has nobody rostered. If the draft was held offline and keyed in
    # here, use that - otherwise every board in the app stays permanently empty.
    # Sleeper always wins when it has anything, because it is what the league
    # actually plays on.
    return picks.rosters() or out


def on_taxi(league_id: str) -> Dict[str, List[str]]:
    """owner -> the players on his taxi squad, as Sleeper has them now."""
    return {o: [p.player_id for p in b.pods] for o, b in taxi.build(league_id).items()}


def price_for(pid: str, *, hist, pmap: dict, owner: str = None,
              last_round: int = None, slot: Optional[int] = None,
              stays_on_taxi: bool = False) -> Optional[engine.Price]:
    """One player, priced for whoever holds him, in the coming offseason.

    `slot` is which ROOKIE KEEPER slot he is being held in - 0 for the first,
    1 for the second, and None for "not in one". It has to be decided by the
    caller, because there are only %s of them and which two a manager spends
    them on is a fact about the whole roster, not about the player.

    Passing None for a rookie-eligible player is not a mistake: his third-best
    rookie can still be kept, just in a REGULAR slot at the normal price. That
    is the difference between "cannot be kept" and "cannot be kept cheaply".
    """
    meta = pmap.get(str(pid)) or {}
    name = meta.get("full_name") or str(pid)
    pos = meta.get("position") or ""
    adp = _next_round(str(pid), meta)
    last_round = int(last_round or config.keeper_rounds())

    rank = _market_rank(str(pid), pmap)
    if stays_on_taxi:
        p = engine.price_taxi(str(pid), name, pos, adp_round=adp)
    elif slot is not None and hist.is_rookie_keeper_eligible(str(pid)):
        p = engine.price_rookie(str(pid), name, pos, slot=int(slot),
                                last_round=last_round, adp_round=adp)
    else:
        year = hist.keeper_year(str(pid)) + 1
        anchor = hist.keeper_anchor(str(pid))
        p = engine.price_regular(
            str(pid), name, pos,
            draft_round=anchor if anchor else hist.draft_round(str(pid)),
            year=year, adp_round=adp,
            from_rookie_draft=hist.has_rookie_draft_provenance(str(pid)))
    if p is not None and rank < 1e9:
        p.adp_rank = rank
    return p


def after_trade(pid: str, *, on_taxi: bool, room: bool, hist, pmap: dict,
                owned: Counter = None) -> Optional[engine.Price]:
    """What a rookie costs the team that trades for him. What decides it is where
    he was when he was traded.

    On taxi he keeps his rookie status: free if the new team has a spot for him,
    and a rookie keeper if not, because that counts as a promotion. Off the
    active roster the status ends, and he is a regular keeper at the price he
    already carried. Landed on the picks his new team holds.
    """
    if on_taxi and room:
        return price_for(pid, hist=hist, pmap=pmap, stays_on_taxi=True)
    p = price_for(pid, hist=hist, pmap=pmap, slot=0 if on_taxi else None)
    if p and owned is not None:
        engine.allocate([p], owned)
    return p


def _plausible_slip(priced: List["engine.Price"], slot_of: Dict[str, int],
                    kr: dict, by_value: bool = False) -> List["engine.Price"]:
    """The players a manager would actually put on next year's slip.

    Best `rookie` rookies into the rookie slots and best `regular` of everyone
    else, ranked by surplus - the number that decides whether a slot is worth
    spending at all. This is a projection, not the manager's decision, and it
    exists only so the bump has a realistic set of players to compete over.
    """
    # ROUNDS, not keeper value: these projected slips are what the value curve
    # is built from, so ranking them by value would be circular.
    def by_surplus(p):
        s = p.surplus if by_value else p.rounds_surplus
        return -(s if s is not None else -99)

    rookies = [p for p in priced if str(p.player_id) in slot_of]
    others = sorted([p for p in priced if str(p.player_id) not in slot_of], key=by_surplus)
    return sorted(rookies, key=by_surplus)[:int(kr["rookie"])] + others[:int(kr["regular"])]


def _next_round(pid: str, meta: dict):
    """The round he projects to go in NEXT summer's draft, from the next-year
    rank; the consensus board's round when FantasyCalc doesn't price him."""
    rounds = config.keeper_rounds()
    nr = nextyear.league_rank(pid)
    if nr:
        return adp_board.rank_to_round(nr, rounds=rounds)
    return adp_board.adp_round_for_player(meta, rounds=rounds) if meta else None


def _market_rank(pid: str, pmap: dict) -> float:
    """Where the market has him. Unranked players sort last, so a slot is never
    spent on somebody nobody has heard of while a ranked rookie misses out."""
    # next season's price: the projected next-year ADP (halfmen/nextyear.py),
    # the consensus board only for anyone FantasyCalc doesn't price
    nr = nextyear.league_rank(pid)
    if nr:
        return float(nr)
    meta = pmap.get(str(pid)) or {}
    row = adp_board.table().get(normalize_name(meta.get("full_name") or ""))
    return float(row["rank"]) if row and row.get("rank") else 1e9


def _rookie_slots(pids, hist, pmap: dict, slots: int) -> Dict[str, int]:
    """player_id -> which rookie keeper slot he takes, best rookies first.

    There are only `slots` of them. Every rookie on the roster used to be priced
    as though he were in the first one, which started four players on the same
    round and let the bump scatter them down the board to R12, R10, R7 - rounds
    that correspond to no rule at all. The rest are priced on the regular path,
    which is what keeping them actually costs.
    """
    eligible = [str(x) for x in pids if hist.is_rookie_keeper_eligible(str(x))]
    eligible.sort(key=lambda x: _market_rank(x, pmap))
    return {pid: i for i, pid in enumerate(eligible[:slots])}


def slip(pids, owned: Optional[Counter], *, hist, pmap: dict) -> List["engine.Price"]:
    """The best legal slip off one roster, landed on the picks he owns.

    Chosen first and bumped second. Bumping the whole roster made players nobody
    is keeping claim rounds too, which pushed a rookie keeper from R16 to R9.

    `pids` is the active roster. Anybody staying on taxi (taxi.staying) is not a
    keeper and must be left out, or he takes a rookie slot and a pick for nothing.
    """
    slot_of = _rookie_slots(pids, hist, pmap, int(config.keeper_rules()["rookie"]))
    priced = [p for p in (price_for(pid, hist=hist, pmap=pmap, slot=slot_of.get(str(pid)))
                          for pid in pids) if p]
    # Rookies first, so on a tie the rookie slot keeps the last round and the
    # regular keeper moves up - the same way round as rows().
    rookies = [p for p in priced if p.kind == "rookie"]
    regulars = [p for p in priced if p.kind != "rookie" and p.eligible]
    # Two undrafted pickups tie as well: the bigger bargain moves last, as there.
    regulars.sort(key=lambda p: -(p.rounds_surplus if p.rounds_surplus is not None else -99))
    n = min(int(config.keeper_rules()["regular"]), len(regulars))

    def land(regs):
        out = rookies + list(regs)
        for p in out:
            p.final_round, p.bumped, p.eligible, p.reason = p.base_round, False, True, ""
        engine.allocate(out, owned)
        # Somebody with no pick left to land on is worse than any value.
        return (sum(p.eligible for p in out), engine.total_surplus(out))

    # Every set of regulars, on the picks they would actually land on: taken one
    # at a time, two 3rd-rounders both look good to a manager with no 2nd, and
    # the second of them costs him a 1st.
    best = max(itertools.combinations(regulars, n), key=land)
    land(best)
    return sorted(best, key=lambda p: -(p.surplus or 0)) + rookies


def price_slip(regular, rookie, owned: Optional[Counter], *, franchise=(), hist,
               pmap: dict) -> List["engine.Price"]:
    """These keepers in these slots, landed on the picks he owns. Best rookie in
    the last round and rookies ahead of regulars on a tie, as slip() has it."""
    rooks = [price_for(p, hist=hist, pmap=pmap, slot=i) for i, p in enumerate(
        sorted(rookie, key=lambda x: _market_rank(x, pmap)))]
    regs = [price_for(p, hist=hist, pmap=pmap) for p in regular]
    regs.sort(key=lambda p: -(p.rounds_surplus if p.rounds_surplus is not None else -99))
    for pid in franchise:
        meta = pmap.get(str(pid)) or {}
        p = engine.price_franchise(str(pid), meta.get("full_name") or str(pid), meta.get("position") or "",
                                   peak_round=hist.peak_round(str(pid)), year=hist.keeper_year(str(pid)) + 1,
                                   adp_round=_next_round(str(pid), meta))
        rank = _market_rank(str(pid), pmap)
        p.adp_rank = rank if rank < 1e9 else None
        regs.append(p)
    out = engine.allocate([p for p in rooks + regs if p.eligible], owned)
    return sorted(out + [p for p in rooks + regs if p not in out],
                  key=lambda p: (p.kind == "rookie", -(p.surplus or 0)))


def rows(league_id: str = None, season: int = None, hist=None) -> List[dict]:
    """Every rostered player in the league, priced and sorted by surplus.

    `season` is the one being PLAYED. A keeper is paid for in the draft after
    it, so the picks that matter are season + 1's: its round count, and who
    holds what once its trades are applied.

    Empty before the draft, which is the honest answer rather than a placeholder
    - nobody is on a roster yet, so nobody has a price yet.
    """
    league_id = league_id or config.league_id()
    season = int(season or config.season())

    # Bail before any of the expensive work if nobody is rostered - which is the
    # whole of year one until the draft. Fetching pick ownership and the 5MB
    # player map to price an empty league is pure waste.
    rosters = _roster_players(league_id)
    if not any(rosters.values()):
        return []

    hist = hist or history.build(league_id)
    try:
        pmap = sleeper.get_players()
    except Exception:
        pmap = {}

    owned = draftboard.owned_rounds(league_id, season + 1)
    kr = config.keeper_rules()
    slots = int(kr["rookie"])
    squads = on_taxi(league_id)
    out: List[dict] = []
    collected = []          # (owner, price) - emitted once the value curve exists
    kept = []               # (adp_rank, final_round) for every projected keeper
    for owner, pids in rosters.items():
        # Taxi carries over free, so those players leave the slip before the
        # slots and the picks are handed out.
        parked = set(taxi.staying(squads.get(owner), hist, season))
        stay = [price_for(pid, hist=hist, pmap=pmap, owner=owner, stays_on_taxi=True)
                for pid in pids if str(pid) in parked]
        pids = [pid for pid in pids if str(pid) not in parked]
        slot_of = _rookie_slots(pids, hist, pmap, slots)
        priced = [p for p in (price_for(pid, hist=hist, pmap=pmap, owner=owner,
                                        slot=slot_of.get(str(pid)))
                              for pid in pids) if p]

        # Bumping is competitive - each keeper uses up one pick - but it is
        # competition among the players a manager would actually KEEP, not among
        # all sixteen on his roster. Allocating the whole roster meant sixteen
        # players claiming rounds off a fourteen-round board: the first rookie
        # took the last round, the next the one before it, and by the fourth
        # there was nothing left, so the board printed R12, R10 and "no pick
        # left" for players whose real price is a last round or R5.
        #
        # The slip is `regular` + `rookie` deep. Everyone outside it is priced
        # in isolation, which is the honest answer to "what would he cost me" -
        # he is not competing with anyone because he is not being kept. He still
        # has to land on a pick his manager actually holds.
        slip = _plausible_slip(priced, slot_of, kr)
        engine.allocate(slip, owned.get(owner, Counter()))
        for p in priced:
            if p not in slip:
                engine.allocate([p], owned.get(owner, Counter()))
        kept += [(p.adp_rank, p.final_round) for p in slip if p.adp_rank and p.final_round]
        # Off next year's board like a keeper, but holding no pick on it.
        kept += [(p.adp_rank, None) for p in stay if p.adp_rank]
        collected += [(owner, p) for p in priced + stay]

    # Keeper value needs to know how depleted the draft gets. There are no real
    # keepers yet in year one, so every team's PROJECTED slip stands in (picked
    # by rounds, so this isn't circular); real submitted keepers would be the
    # better source once a season of them exists.
    engine.set_value_curve(engine.replacement_by_round(
        kept, len(rosters), int(config.keeper_rounds(season))))

    # A second pass, by VALUE. Slips projected by rounds never keep an elite
    # player at his 1st-round price (0 rounds of surplus), so pass one leaves
    # the stars in the pool and makes an early pick look better than it is.
    # Re-projecting every team's slip by value - with pass one's curve - puts
    # them back, and the curve is rebuilt from that.
    # Only the CURVE comes out of this pass: the prices shown stay pass one's
    # (the bump among the rounds-projected slip), so snapshot and restore them.
    snapshot = [(p, p.final_round, p.bumped) for _, p in collected]
    kept = [(p.adp_rank, None) for _, p in collected if p.kind == "taxi" and p.adp_rank]
    by_owner = {}
    for owner, p in collected:
        if p.kind != "taxi":
            by_owner.setdefault(owner, []).append(p)
    for owner, priced in by_owner.items():
        for p in priced:
            p.final_round, p.bumped = p.base_round, False
        eligible = [p for p in priced if p.kind == "rookie"]
        slot_of = {str(p.player_id): i for i, p in enumerate(eligible)}
        slip = [p for p in _plausible_slip(priced, slot_of, kr, by_value=True)
                if (p.surplus or 0) > 0]
        engine.allocate(slip, owned.get(owner, Counter()))
        kept += [(p.adp_rank, p.final_round) for p in slip if p.adp_rank and p.final_round]
    engine.set_value_curve(engine.replacement_by_round(
        kept, len(rosters), int(config.keeper_rounds(season))))
    for p, fr, bumped in snapshot:
        p.final_round, p.bumped = fr, bumped
    for owner, p in collected:
        out.append({
            "owner_id": owner, "player_id": p.player_id, "name": p.name,
            "position": p.position, "kind": p.kind, "year": p.year,
            "cost": p.final_round, "base": p.base_round, "bumped": p.bumped,
            "adp": p.adp_round, "surplus": p.surplus, "rounds": p.rounds_surplus,
            "adp_rank": p.adp_rank,
            "eligible": p.eligible, "reason": p.reason,
            "from_rookie_draft": p.from_rookie_draft,
            # Where he came from, whatever slot he is in now.
            "rookie_draft": hist.has_rookie_draft_provenance(str(p.player_id)),
            # What this league actually paid for him, and the only
            # valuation worth comparing a keeper price against in-season:
            # the ADP board is the preseason consensus everyone drafted
            # off, so measuring against that just replays August.
            #
            # None for a rookie-draft pick, deliberately. His round came
            # off a different board - "round 1" there is the first rookie
            # taken, not the first player in the league - and setting it
            # against a veteran keeper round compares two scales. That he
            # has no veteran round at all is the entire reason the
            # rookie-draft premium exists.
            # Ask HISTORY, not the Price. `from_rookie_draft` is only
            # set on the regular-keeper path, so a rookie-draft pick
            # sitting in a rookie SLOT comes back False and slipped
            # through with a round off the wrong board.
            "drafted_round": (
                None if hist.has_rookie_draft_provenance(str(p.player_id))
                else hist.draft_round(str(p.player_id))),
        })
    out.sort(key=lambda r: (-(r["surplus"] if r["surplus"] is not None else -99),
                            r["cost"] or 99))
    return out


def free_agents(league_id: str = None, limit: int = 30, hist=None) -> List[dict]:
    """Unrostered consensus-board players, priced as if you claimed them today.

    Dropping a player does not launder his keeper price. So a name on the wire
    is only cheap if he has never been drafted in this league - anyone who has
    carries the round he was drafted in, and his clock, straight onto the roster
    of whoever claims him. Pricing every free agent at a last-round pick would
    have told eight managers that a cut 2nd-rounder was an R13, which is the
    single most expensive thing this board could get wrong.

    Matching is by normalized name because the ADP board is name-keyed and
    Sleeper is id-keyed.
    """
    league_id = league_id or config.league_id()
    hist = hist or history.build(league_id)
    try:
        pmap = sleeper.get_players()
    except Exception:
        pmap = {}

    by_name: Dict[str, str] = {}
    for pid, meta in pmap.items():
        full = (meta or {}).get("full_name")
        if full:
            by_name.setdefault(normalize_name(full), str(pid))

    rostered_keys = set()
    for pids in _roster_players(league_id).values():
        for pid in pids:
            meta = pmap.get(str(pid)) or {}
            if meta.get("full_name"):
                rostered_keys.add(normalize_name(meta["full_name"]))

    last = int(config.keeper_rounds())
    out = []
    for key, row in sorted(table_items(), key=lambda kv: kv[1]["rank"]):
        if key in rostered_keys:
            continue
        adp = adp_board.rank_to_round(row["rank"], rounds=last)
        pid = by_name.get(key)
        priced = price_for(pid, hist=hist, pmap=pmap, last_round=last) if pid else None
        if priced and priced.final_round:
            cost, kind = priced.final_round, priced.kind
            # He has a history here, so he is not a fresh last-round pickup.
            carried = bool(hist.draft_round(pid) or hist.keeper_year(pid))
        else:
            cost, kind, carried = engine.waiver_anchor(last), "waiver", False
        curve = engine.value_curve()
        value = (engine.talent_value(row["rank"]) - curve.get(int(cost), 1)) if curve else cost - adp
        out.append({"name": row["name"], "position": row["position"], "player_id": pid,
                    "cost": cost, "adp": adp, "surplus": value, "rounds": cost - adp,
                    "kind": kind, "carried": carried})
        if len(out) >= limit:
            break
    out.sort(key=lambda r: (-r["surplus"], r["cost"]))
    return out


def table_items():
    return adp_board.table().items()


# --------------------------------------------------------------------------
# the franchise tag
# --------------------------------------------------------------------------

def franchise_candidates(owner_id: str, league_id: str = None, hist=None) -> List[dict]:
    """Which of a manager's players the tag would be worth spending on.

    The tag freezes the price at the most EXPENSIVE round ever paid, so it is
    worth the most on a player whose market ran away from a cheap peak and
    literally nothing on a career first-rounder. Ranked by what it actually
    banks over the two extra years, which is the only number that decides it.
    """
    league_id = league_id or config.league_id()
    hist = hist or history.build(league_id)
    try:
        pmap = sleeper.get_players()
    except Exception:
        pmap = {}
    fr = config.franchise_rules()
    wall = int(config.keeper_rules()["max_years"])
    extra = int(fr["extra_years"])

    out = []
    for pid in _roster_players(league_id).get(str(owner_id), []):
        meta = pmap.get(str(pid)) or {}
        year = hist.keeper_year(str(pid)) + 1
        peak = hist.peak_round(str(pid))
        adp = _next_round(str(pid), meta)
        if not peak or not adp:
            continue
        p = engine.price_franchise(str(pid), meta.get("full_name") or str(pid),
                                   meta.get("position") or "", peak_round=peak,
                                   year=max(year, wall + 1), adp_round=adp)
        per_year = (p.surplus or 0)
        out.append({"player_id": str(pid), "name": p.name, "position": p.position,
                    "year": year, "frozen": p.base_round, "adp": adp,
                    "per_year": per_year, "banked": per_year * extra,
                    "at_the_wall": year > wall, "eligible": p.eligible})
    out.sort(key=lambda r: (-r["at_the_wall"], -r["banked"]))
    return out
