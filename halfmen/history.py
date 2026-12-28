"""Draft history and the keeper ledger, rebuilt from Sleeper season by season.

In year one this is nearly empty - that is the point. Everything downstream
(what a player would cost you next year, whether he is rookie-keeper eligible,
which year of his clock he is on) reads from here rather than guessing, so the
same code works in 2026 and in 2033.

Sleeper's own `is_keeper` flag is unreliable across seasons in the user's other
leagues, so keeper years are counted from our own submitted ledger
(storage.load) and only fall back to Sleeper's flag when we have nothing.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from . import config, picks as local_picks, sleeper, storage, taxilog
from .engine import rookie_draft_premium


@dataclass
class PlayerSeason:
    season: int
    owner_id: str
    round: Optional[int]
    pick_no: Optional[int]
    draft_type: str          # rookie | veteran | first_season
    was_rookie: Optional[bool]   # an actual NFL rookie that season; None = unknown
    kept: bool = False
    rookie_kept: bool = False


@dataclass
class History:
    seasons: List[int] = field(default_factory=list)
    by_player: Dict[str, List[PlayerSeason]] = field(default_factory=lambda: defaultdict(list))
    drafted_as_rookie: Dict[str, int] = field(default_factory=dict)   # pid -> season
    rookie_draft_round: Dict[str, int] = field(default_factory=dict)  # pid -> round
    ever_regular_keeper: Set[str] = field(default_factory=set)
    # Drafted, but we could not read his metadata to say whether he was an NFL
    # rookie that season. "Cannot say" is not "no": anything that ACCUSES a
    # manager has to check this before it speaks.
    rookie_status_unknown: Set[str] = field(default_factory=set)
    # Rookies who have left the roster that drafted them: pid -> "trade", or
    # "drop" once they have been back through the pool. See _mark_departures.
    rookie_left: Dict[str, str] = field(default_factory=dict)
    # Traded while on a taxi squad, which is the one trade that does not end the
    # designation. See _mark_taxi_trades for what counts as proof.
    traded_on_taxi: Set[str] = field(default_factory=set)
    # A daily look says he was on an active roster when he was traded.
    traded_off_active: Set[str] = field(default_factory=set)
    # pid -> each trade he was in: (when it went through in epoch ms, league
    # id, the roster he left).
    trades: Dict[str, List[tuple]] = field(default_factory=lambda: defaultdict(list))

    # ---------------------------------------------------------------- queries
    def latest(self, pid: str) -> Optional[PlayerSeason]:
        rows = self.by_player.get(pid) or []
        return max(rows, key=lambda r: r.season) if rows else None

    def keeper_year(self, pid: str) -> int:
        """How many seasons in a row this player has been kept as a REGULAR
        keeper. 0 means the coming season would be his first."""
        rows = sorted(self.by_player.get(pid) or [], key=lambda r: r.season)
        streak = 0
        for r in rows:
            if r.kept and not r.rookie_kept:
                streak += 1
            elif r.rookie_kept:
                continue          # rookie years don't advance the clock
            else:
                streak = 0
        return streak

    def peak_round(self, pid: str) -> Optional[int]:
        """The most EXPENSIVE round ever paid for him - the franchise price."""
        rounds = [r.round for r in self.by_player.get(pid) or [] if r.round]
        return min(rounds) if rounds else None

    def draft_round(self, pid: str) -> Optional[int]:
        """The round he was last DRAFTED in, which every later price counts from.
        A year he was kept is not a draft: that round is what he cost, and it can
        be a bumped one."""
        r = self._last_draft(pid)
        return r.round if r else None

    def _last_draft(self, pid: str) -> Optional[PlayerSeason]:
        rows = [r for r in (self.by_player.get(pid) or []) if r.draft_type and not r.kept]
        return max(rows, key=lambda r: r.season) if rows else None

    def has_rookie_draft_provenance(self, pid: str) -> bool:
        """Did he enter through the ROOKIE draft and not pass back through the
        veteran pool since?

        This is the predicate the R%d premium hangs off, and it is deliberately
        about provenance rather than age. Do not reach for `years_exp == 0` here:
        a player stashed two years on taxi and then promoted is no longer a
        rookie by that field, but he still has no veteran draft round and still
        prices at the premium. Pool passage is what resets it - once he has been
        redrafted in the veteran draft he has a real round and the premium no
        longer applies.
        """ % rookie_draft_premium()
        last = self._last_draft(pid)
        return bool(last and last.draft_type == "rookie")

    def keeper_anchor(self, pid: str) -> Optional[int]:
        """The round the regular-keeper ladder computes from. None means the
        caller should use the rookie-draft premium (see the flag above) or, for
        an undrafted pickup, the last available round."""
        if self.has_rookie_draft_provenance(pid):
            return None
        return self.draft_round(pid)

    def rookie_status_is_known(self, pid: str) -> bool:
        return str(pid) not in self.rookie_status_unknown

    def is_rookie_keeper_eligible(self, pid: str) -> bool:
        """Any NFL rookie you DRAFTED, in either draft. Not a waiver pickup, and
        not once he has been traded or converted to a regular keeper.

        Time on the taxi squad is deliberately not a factor. The rule turns on
        having drafted him as a rookie and never stopped holding him, and a taxi
        stint is still holding him - so promoting a stashed player off taxi, in
        year one or year two, leaves the designation intact. He simply stops
        being free and starts costing a rookie keeper slot.

        Leaving the roster is the factor, with one exception: a player who was on
        taxi when he was traded keeps it, and coming off taxi for the new team is
        an ordinary promotion. Otherwise a drop or a trade ends it for everybody, the manager who drafted him included: the rulebook asks for
        him to have been held the ENTIRE time, so re-claiming your own cut does
        not bring it back. He is a regular keeper from there, at the price he
        already carried.
        """
        if pid in self.ever_regular_keeper:
            return False
        left = self.rookie_left.get(pid)
        if left and not (left == "trade" and pid in self.traded_on_taxi):
            return False
        return pid in self.drafted_as_rookie

    def is_taxi_eligible(self, pid: str) -> bool:
        """May he sit on a taxi squad? Any rookie who was drafted and never went
        back through the pool. A TRADE does not disqualify him - taxi players
        are tradeable and stay on taxi for the new team - which is the one way
        this differs from the rookie-keeper designation. The trade has to have
        been off a taxi squad: if we know he was active, promotion was permanent."""
        if (pid in self.ever_regular_keeper or pid in self.traded_off_active
                or self.rookie_left.get(pid) == "drop"):
            return False
        return pid in self.drafted_as_rookie


def _draft_kind(draft: dict, first_season: bool) -> str:
    """Rookie draft or veteran draft.

    `player_type` is asked first because it is what Sleeper actually enforces -
    1 means a rookie-only board. Round count was the original test and it is not
    safe: the 2026 rookie draft went up configured for 16 rounds instead of 16
    picks, which made it look like a veteran draft to this function and would
    have priced every rookie against a veteran round with no R5 premium and no
    rookie-keeper status.
    """
    st = draft.get("settings") or {}
    if int(st.get("player_type", 0)) == 1:
        return "rookie"
    rounds = int(st.get("rounds") or 0)
    if rounds and rounds <= config.rookie_rounds():
        return "rookie"
    return "first_season" if first_season else "veteran"


def _picks_for(draft: dict, kind: str = None) -> List[dict]:
    """Picks that count, which is not always the picks that happened.

    Sleeper would not let the rookie draft be set to two rounds, so it runs long
    and gets stopped by hand. Anything past the rulebook's round count is not a
    pick in this league, and letting it through would put players on rosters and
    keeper clocks that nobody agreed to.
    """
    picks = sleeper.get_draft_picks(str(draft["draft_id"])) or []
    cap = config.rookie_rounds() if kind == "rookie" else None
    if cap:
        picks = [p for p in picks if int(p.get("round") or 0) <= cap]
    return picks


def _real_drafts(league_id: str) -> List[tuple]:
    """(draft, round_offset) for every draft that counts, in board order.

    Two things this has to get right, both silent when wrong.

    Which drafts count: five exist on Sleeper for 2026 and two are junk - the
    never-started veteran board, and the rookie draft that went live at 16
    ROUNDS and was abandoned. The junk rookie draft holds the same sixteen
    picks as the real one, so reading everything recorded each of those
    players twice.

    And where each board's rounds SIT. A draft can be more than one Sleeper
    draft: Sleeper fixes the round count when a board is created, so a
    14-round veteran draft that began life as a 10-round board has to finish
    on a second one. That second board numbers its own rounds from 1, but its
    round 1 is the league's round 11 - and a keeper price is the draft round.
    Without the offset every player taken in rounds 11-14 was recorded as a
    1st- to 4th-rounder, which prices him as a keeper up to ten rounds more
    expensive than he should be.

    Falls back to everything Sleeper returns when nothing is configured, which
    is right for a past season keyed in before the setting existed and for any
    league that never had a split draft.
    """
    drafts = sleeper.get_drafts(league_id) or []
    groups = config.drafts().get("sleeper_drafts") or {}
    if not groups:
        return [(d, 0) for d in drafts]
    by_id = {str(d.get("draft_id")): d for d in drafts}
    out = []
    for ids in groups.values():
        offset = 0
        for did in (ids or []):
            d = by_id.get(str(did))
            if not d:
                continue
            out.append((d, offset))
            offset += int((d.get("settings") or {}).get("rounds") or 0)
    return out or [(d, 0) for d in drafts]


_WEEKS = range(1, 19)


def _mark_departures(hist: History, league_id: str, drafted_at: Dict[str, int]) -> None:
    """Record every rookie who left a roster this season, off Sleeper's log.

    Without this a rookie kept the designation wherever he turned up: Josh
    drafted Jeremiyah Love and cut him in week 15, Lucas claimed him, and the
    board offered Lucas a rookie keeper slot for a waiver pickup.

    A trade lists the player under `drops` too, so one field covers both ways
    off a roster. `drafted_at` is when each player's draft started, and anything
    before it is ignored: the abandoned 2026 rookie draft put Love and Jadarian
    Price on rosters, and the commissioner took them off again a minute before
    the real draft opened.
    """
    for wk in _WEEKS:
        try:
            txns = sleeper.get_transactions(league_id, wk) or []
        except Exception:
            continue
        for t in txns:
            if t.get("status") != "complete":
                continue
            for pid in (t.get("drops") or {}):
                pid = str(pid)
                if pid not in hist.drafted_as_rookie:
                    continue
                if int(t.get("created") or 0) < drafted_at.get(pid, 0):
                    continue
                # Every trade has to earn it again: he may have been promoted since.
                hist.traded_on_taxi.discard(pid)
                if t.get("type") != "trade":
                    hist.rookie_left[pid] = "drop"
                else:
                    hist.rookie_left.setdefault(pid, "trade")
                    # `created` is when it was offered, days before he moves.
                    hist.trades[pid].append((int(t.get("status_updated") or t.get("created") or 0),
                                             str(league_id), str(t["drops"][pid])))


def _mark_taxi_trades(hist: History, league_id: str, drafted_at: Dict[str, int]) -> None:
    """Which traded rookies were on a taxi squad when they were traded.

    Sleeper does not say: its transaction log has no taxi moves, and its weekly
    rosters list taxi players without marking them. So, first answer wins:

    1. `rules.taxi.traded_on_taxi` in config names him.
    2. The daily looks (taxilog): the last one before each trade. One trade off
       an active roster ends it, whatever came after.
    3. No look covers his last trade: being on taxi NOW is taken as proof,
       because nobody is added mid-season and promotion is permanent. So is a
       rookie slot in a season since the trade, which build() has already marked.

    With none of the three he reads as a regular keeper, which errs against the
    exception rather than handing it out unproven.
    """
    traded = {p for p, how in hist.rookie_left.items() if how == "trade"}
    if not traded:
        return
    named = traded & {str(p) for p in config.taxi_rules().get("traded_on_taxi") or []}
    hist.traded_on_taxi |= named

    looks = taxilog.load()
    owners: Dict[tuple, str] = {}
    if looks:
        for lid in {t[1] for p in traded for t in hist.trades[p]}:
            try:
                owners.update({(lid, str(r.get("roster_id"))): str(r.get("owner_id"))
                               for r in sleeper.get_rosters(lid) or []})
            except Exception:
                pass
    unseen = set()
    for pid in traded - named:
        since, seen = drafted_at.get(pid, 0), []
        for at, lid, roster in sorted(hist.trades[pid]):
            seen.append(taxilog.was_on_taxi(looks, pid, league=lid, owner=owners.get((lid, roster)),
                                            since=since, traded=at))
            since = at
        if False in seen:
            hist.traded_off_active.add(pid)
            hist.traded_on_taxi.discard(pid)
        elif seen and seen[-1]:
            hist.traded_on_taxi.add(pid)
        else:
            unseen.add(pid)

    try:
        rosters = sleeper.get_rosters(league_id) or []
    except Exception:
        return
    hist.traded_on_taxi |= unseen & {str(p) for r in rosters for p in (r.get("taxi") or [])}


def build(league_id: str = None) -> History:
    league_id = league_id or config.league_id()
    hist = History()
    chain = sleeper.league_chain(league_id)
    players = {}
    try:
        players = sleeper.get_players()
    except Exception:
        players = {}

    drafted_at: Dict[str, int] = {}     # pid -> when his first draft here began
    for link in sorted(chain, key=lambda c: c["season"]):
        season = int(link["season"])
        hist.seasons.append(season)
        first = config.is_first_season(season)
        ledger = storage.load(season)          # our own submitted keepers
        kept = set(ledger.get("kept", []))
        rookie_kept = set(ledger.get("rookie_kept", []))
        # What our own files say, for a draft that ran in the draft room or that
        # Sleeper has no record of. A Sleeper pick for the same player replaces it.
        ours: Dict[str, PlayerSeason] = {}
        for row in local_picks.draft_rows(season):
            pid = str(row["player_id"])
            was_rookie = _was_rookie(players.get(pid) or {}, season)
            ours[pid] = PlayerSeason(season=season, owner_id=str(row["owner_id"]), round=int(row["round"]),
                                     pick_no=int(row["pick"]), draft_type=row["draft"], was_rookie=was_rookie)
            if row["draft"] == "rookie" and pid not in hist.drafted_as_rookie:
                hist.drafted_as_rookie[pid] = season
                hist.rookie_draft_round[pid] = int(row["round"])
            elif was_rookie and pid not in hist.drafted_as_rookie:
                hist.drafted_as_rookie[pid] = season
            elif was_rookie is None:
                hist.rookie_status_unknown.add(pid)
        # Keepers are never picked, so the slip is the only record of the year
        # and of what he cost. It stands even if Sleeper shows him as a pick.
        slip = {str(e["player_id"]): PlayerSeason(
                    season=season, owner_id=o, round=int(e["round"]) if e.get("round") else None,
                    pick_no=None, draft_type="keeper", was_rookie=None, kept=True,
                    rookie_kept=e.get("kind") == "rookie")
                for o, entries in storage.slips(ledger).items() for e in entries}
        on_sleeper: Set[str] = set()
        # Traded in an earlier season and in a rookie slot in this one.
        hist.traded_on_taxi |= {str(p) for p in rookie_kept} & {
            p for p, how in hist.rookie_left.items() if how == "trade"}

        # Only the drafts the rulebook says are real. Five exist on Sleeper
        # for 2026 and two are junk - the never-started veteran board and the
        # rookie draft that went live at 16 ROUNDS and was abandoned. The junk
        # rookie draft holds the same first sixteen picks as the real one, so
        # reading every draft recorded each of those players TWICE, which
        # inflates anything that counts seasons held.
        for d, offset in _real_drafts(link["league_id"]):
            kind = _draft_kind(d, first)
            for pick in _picks_for(d, kind):
                pid = str(pick.get("player_id") or "")
                if not pid:
                    continue
                owner = str(pick.get("picked_by") or "")
                # Onto the combined board. See _real_drafts.
                rnd = (int(pick["round"]) + offset) if pick.get("round") else None
                meta = players.get(pid) or {}
                was_rookie = _was_rookie(meta, season)
                ps = PlayerSeason(season=season, owner_id=owner,
                                  round=int(rnd) if rnd else None,
                                  pick_no=pick.get("pick_no"), draft_type=kind,
                                  was_rookie=was_rookie,
                                  kept=pid in kept, rookie_kept=pid in rookie_kept)
                on_sleeper.add(pid)
                if pid not in slip:
                    hist.by_player[pid].append(ps)
                drafted_at.setdefault(pid, int(d.get("start_time") or 0))

                if was_rookie is None:
                    hist.rookie_status_unknown.add(pid)
                if was_rookie and pid not in hist.drafted_as_rookie:
                    hist.drafted_as_rookie[pid] = season
                    if ps.round:
                        hist.rookie_draft_round[pid] = ps.round
                if ps.kept and not ps.rookie_kept:
                    hist.ever_regular_keeper.add(pid)

        for row in local_picks.draft_rows(season):
            if row.get("at"):                  # 2026's were not stamped
                drafted_at.setdefault(str(row["player_id"]), int(row["at"]))
        for pid, ps in {**{k: v for k, v in ours.items() if k not in on_sleeper}, **slip}.items():
            hist.by_player[pid].append(ps)
        hist.ever_regular_keeper |= {p for p, ps in slip.items() if not ps.rookie_kept}

        _mark_departures(hist, link["league_id"], drafted_at)

    _mark_taxi_trades(hist, league_id, drafted_at)
    return hist


def _was_rookie(player_meta: dict, season: int) -> Optional[bool]:
    """An NFL rookie in `season`, or None when we cannot tell.

    Sleeper carries `years_exp` as of *now*, so we back-date it against the
    current season rather than trusting it directly.

    None is not the same as False and the difference matters. This returned
    False for a player we had no metadata for, which is indistinguishable from
    "definitely a veteran" - so when the 5MB player map failed to load, every
    rookie taken in the VETERAN draft silently stopped being taxi-eligible and
    the compliance page accused three managers of stashing illegal players.
    Absent data is not evidence.
    """
    if not player_meta:
        return None
    yrs = player_meta.get("years_exp")
    if yrs is None:
        return None
    try:
        yrs = int(yrs)
    except (TypeError, ValueError):
        return None
    return (config.season() - season) == yrs
