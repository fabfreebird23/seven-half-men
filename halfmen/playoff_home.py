"""Home during the playoffs: both brackets, played out.

Reads Sleeper's real winners and losers brackets (falling back to seeds from
the standings while the last regular-season week is still being played) and
simulates the rest of both, leg by leg. Every playoff round here is two
weeks, and a matchup is decided by the two weeks' total, so each team's
score in each playoff week is:

  * a week that's over: its actual points;
  * the week being played: points so far plus the projection of whoever is
    still to play (gameday.side_outlook);
  * a week still to come: the team's projected lineup that week
    (playoffs.team_strength, which projects every week on its own).

The result is everything the playoff Home shows: each team's chance of
every finish 1-8 (the Chase - Sleeper's losers bracket - maps to 5th-8th),
the current round's matchups with their legs, and who's in which bracket.
Ported from the Kreeper League; this league's Chase runs the same two-week
rounds as the title bracket.

The 7th-place game does not count: last_two() says who finishes 7th and 8th.

Self-contained except for this package's sleeper / gameday / playoffs.
"""
from __future__ import annotations

import random
from typing import Dict, List, Optional, Tuple

from . import gameday, playoffs, sleeper


def nfl_week() -> int:
    """Sleeper's NFL week - the real calendar, read fresh every half hour, so
    the playoff Home rolls into each new round on its own. 0 in the pre- and
    off-season, or if Sleeper can't be read. The NFL's own postseason restarts
    Sleeper's count at 1, so it reads as week 19 on: after every fantasy week,
    never back at week 1."""
    try:
        state = sleeper.nfl_state(ttl=1800) or {}
    except Exception:          # noqa: BLE001
        return 0
    kind = str(state.get("season_type") or "")
    if kind in ("pre", "off"):
        return 0
    try:
        wk = int(state.get("week") or 0)
    except (TypeError, ValueError):
        return 0
    return wk + 18 if kind == "post" and 0 < wk <= 18 else wk


def playoff_window(league_id: str) -> Tuple[int, int]:
    """(last regular-season week, last playoff week): 13 and 17 here."""
    s = playoffs._settings(league_id)
    return s["last_regular"], _round_weeks(s)[-1][-1]


def week_line(nfl: int, lo: int, hi: int) -> str:
    """Where the season is, for the masthead: "Week 4 of 13", "Playoffs · Week
    16 of 17", "Playoffs · final" once the last week is over, "" before
    kickoff."""
    if not nfl:
        return ""
    if nfl <= lo:
        return f"Week {nfl} of {lo}"
    return f"Playoffs · Week {nfl} of {hi}" if nfl <= hi else "Playoffs · final"


def home_week(nfl: int, lo: int, hi: int, po_week: Optional[str] = None,
              playoffs_flag: Optional[str] = None) -> Optional[int]:
    """The week the playoff Home shows, or None for the regular Home.

    From the last regular-season week (projected seeds) until the season closes
    (the results stay up), following the real NFL week. `?po_week=N`
    pretends it's week N; `?playoffs=1` shows it out of season (as the first
    playoff week), `?playoffs=0` turns it off."""
    if playoffs_flag == "0":
        return None
    if po_week:
        try:
            return max(lo, min(hi + 1, int(po_week)))
        except (TypeError, ValueError):
            pass
    if nfl and nfl >= lo:
        return min(nfl, hi + 1)
    if playoffs_flag == "1":
        return lo + 1
    return None


def last_two(a: str, b: str, seed_of: Dict[str, int]) -> Tuple[str, str]:
    """(7th, 8th) of the two teams that lost in Chase round 1: the better
    regular season is 7th, whatever they do to each other in weeks 16-17.

    They have nothing left to win and the loser would get more lottery balls, so
    a game that counted would reward losing it. Decided 2026-12-27. `seed_of` is
    the final regular-season table (wins, then points for); Sleeper stops adding
    to those records when the playoffs start, so it cannot move afterwards."""
    return (a, b) if seed_of.get(a, 99) <= seed_of.get(b, 99) else (b, a)


def final_places(wb: List[dict], lb: List[dict], r2o: Dict[int, str],
                 standings: List[str], cut: int) -> Dict[str, int]:
    """{owner: finish} for every place Sleeper's brackets have settled: 1-4 from
    the title bracket, 5-8 from the Chase. 7th and 8th are settled as soon as
    Chase round 1 is, because the game between them does not count."""
    own = lambda rid: r2o.get(int(rid)) if rid else None  # noqa: E731
    out: Dict[str, int] = {}
    for br, base in ((wb, 0), (lb, cut)):
        lost = {m.get("m"): m.get("l") for m in br or []}
        for m in br or []:
            p = m.get("p")
            if not p:
                continue
            if base and p == 3:
                a, b = (own(m.get(t) or lost.get((m.get(t + "_from") or {}).get("l"))) for t in ("t1", "t2"))
                win, lose = last_two(a, b, {o: i for i, o in enumerate(standings)}) if a and b else (None, None)
            else:
                win, lose = (own(m["w"]), own(m["l"])) if m.get("w") and m.get("l") else (None, None)
            if win and lose:
                out[win], out[lose] = base + int(p), base + int(p) + 1
    return out


def drum_places(standings: List[str], settled: Dict[str, int], cut: int) -> Dict[str, int]:
    """{owner: finish} for all eight as of now. Settled places stand; in each
    bracket the teams still playing take the places left over, in table order."""
    out = dict(settled)
    for lo, hi in ((0, cut), (cut, len(standings))):
        open_ = [p for p in range(lo + 1, hi + 1) if p not in settled.values()]
        out.update(zip([o for o in standings[lo:hi] if o not in settled], open_))
    return out


def _round_weeks(s: dict) -> List[List[int]]:
    """[[weeks of round 1], [weeks of round 2], ...]."""
    out, wk = [], s["start"]
    for n in s["round_weeks"] or [1]:
        out.append(list(range(wk, wk + n)))
        wk += n
    return out


def _seeded_bracket(standings: List[str], n_po: int) -> Tuple[List[dict], List[dict]]:
    """Sleeper-shaped brackets from the standings (owner ids, best first),
    used until Sleeper fills its own: 1v4 / 2v3 up top, 5v8 / 6v7 below."""
    def two_round(a, b, c, d):
        return [{"m": 1, "r": 1, "t1": a, "t2": b}, {"m": 2, "r": 1, "t1": c, "t2": d},
                {"m": 3, "r": 2, "p": 1, "t1_from": {"w": 1}, "t2_from": {"w": 2}},
                {"m": 4, "r": 2, "p": 3, "t1_from": {"l": 1}, "t2_from": {"l": 2}}]
    w = standings[:n_po]
    l = standings[n_po:]
    wb = two_round(w[0], w[3], w[1], w[2]) if len(w) >= 4 else []
    lb = two_round(l[0], l[3], l[1], l[2]) if len(l) >= 4 else []
    return wb, lb


def _week_scores(league_id: str, season: int, weeks: List[int], cur: int,
                 r2o: Dict[int, str]) -> Dict[int, Dict[str, tuple]]:
    """{week: {owner: (kind, value, sd, shown)}} for weeks that are over or
    being played. kind "final": value is the score. kind "live": value is the
    projected final, `shown` the points so far. kind "set": this week, before
    its first kickoff - the lineup's projection, and no score to show yet."""
    out: Dict[int, Dict[str, tuple]] = {}
    players = sleeper.get_players() or {}
    pos_of = {str(k): (v.get("position") or "") for k, v in players.items()}
    team_of = {str(k): (v.get("team") or "") for k, v in players.items()}
    for wk in weeks:
        if wk > cur:
            continue
        rows = sleeper.get_matchups(league_id, wk, ttl=120) or []
        games = gameday.load_week(season, wk) if wk == cur else {}
        done = wk < cur or gameday.week_complete(games)
        kind = "live" if not games or any(g.get("state") != "pre" for g in games.values()) else "set"
        proj = {} if done else (gameday.week_projections(season, wk) or {})
        wk_out = {}
        for r in rows:
            o = r2o.get(r.get("roster_id"))
            if not o:
                continue
            pts = float(r.get("points") or 0)
            if done:
                wk_out[o] = ("final", pts, 0.0, pts)
            else:
                so = gameday.side_outlook(r.get("starters") or [], r.get("players_points") or {},
                                          proj, pos_of, team_of, games)
                wk_out[o] = (kind, so["final"], max(so["sd"], .1), so["points"])
        out[wk] = wk_out
    return out


def assume_projected(known: Dict[int, Dict[str, tuple]], weeks: List[int], cur: int,
                     owners, strength: Dict[str, dict]) -> Dict[int, Dict[str, tuple]]:
    """For a preview: every week before `cur` that isn't final yet becomes
    final at its projection - a live week at its projected final, a week
    still to come at the team's projected lineup. Final weeks are kept."""
    out = {w: dict(v) for w, v in known.items()}
    for w in weeks:
        if w >= cur:
            continue
        wk = out.setdefault(w, {})
        for o in owners:
            k = wk.get(o)
            if k and k[0] == "final":
                continue
            if k:              # live or set: its projected final
                v = float(k[1])
            else:
                t = strength.get(o) or {}
                v = float((t.get("weekly", {}).get(w) or (t.get("mean", 100.0), 0))[0])
            wk[o] = ("final", v, 0.0, v)
    return out


def bracket_state(league_id: str, season: int, cur: int, standings: List[str],
                  n_sims: int = 20000, seed: int = 7, played: Optional[int] = None) -> Optional[dict]:
    """None before the last regular-season week. Otherwise
    {"rounds": [[weeks], ...], "round": index of the round being played (or
     next), "matches": [current-round matchups], "place": {owner: {1..8: %}},
     "winners": [owners], "losers": [owners], "projected_seeds": bool}."""
    s = playoffs._settings(league_id)
    if cur < s["last_regular"]:
        return None
    rounds = _round_weeks(s)
    all_weeks = [w for r in rounds for w in r]
    r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in sleeper.get_rosters(league_id) or []}

    def real(br):
        br = br or []
        r1 = [m for m in br if m.get("r") == 1]
        if not r1 or not all(m.get("t1") and m.get("t2") for m in r1):
            return None
        out = []
        for m in br:
            m = dict(m)
            for k in ("t1", "t2", "w", "l"):
                if m.get(k):
                    m[k] = r2o.get(int(m[k]))
            out.append(m)
        return out

    wb, lb = real(sleeper.get_winners_bracket(league_id)), real(sleeper.get_losers_bracket(league_id))
    regular_done = cur > s["last_regular"]
    if not (wb and lb) or not regular_done:
        # seeds can still move until the last regular-season week is final
        wb, lb = _seeded_bracket(standings, s["playoff_teams"])
    if not wb:
        return None

    # A preview of a week still to come (?po_week past the real week): the
    # weeks Sleeper has actually played are real, and every week between then
    # and the previewed one is "played" at its projection.
    preview = bool(played) and cur > played
    real = played if preview else cur
    known = _week_scores(league_id, season, all_weeks, real, r2o)
    future = [w for w in all_weeks if w > real]
    if real < all_weeks[0]:
        future = all_weeks
    strength = (playoffs.team_strength(league_id, season, future[0], s["slots"], last=future[-1])
                if future else {})
    if preview:
        known = assume_projected(known, all_weeks, cur, set(r2o.values()), strength)

    def dist(o, wk):
        k = known.get(wk, {}).get(o)
        if k:
            return (k[1], 0.0) if k[0] == "final" else (k[1], k[2])
        t = strength.get(o) or {}
        return t.get("weekly", {}).get(wk) or (t.get("mean", 100.0), t.get("sd", 22.0))

    teams = {o for br in (wb, lb) for m in br for o in (m.get("t1"), m.get("t2")) if o}
    seed_of = {o: i + 1 for i, o in enumerate(standings)}
    rng = random.Random(seed)
    place = {o: [0] * 9 for o in teams}
    won: Dict[tuple, int] = {}          # who wins each game on the field
    for _ in range(n_sims):
        pts = {o: {wk: (lambda d: rng.gauss(d[0], d[1]) if d[1] else d[0])(dist(o, wk)) for wk in all_weeks}
               for o in teams}
        for offset, br in ((0, wb), (4, lb)):
            res: Dict[int, Tuple[str, str]] = {}
            for m in sorted(br, key=lambda m: (m.get("r", 0), m.get("m", 0))):
                def side(k):
                    if m.get(k):
                        return m[k]
                    f = m.get(k + "_from") or {}
                    if "w" in f and f["w"] in res:
                        return res[f["w"]][0]
                    if "l" in f and f["l"] in res:
                        return res[f["l"]][1]
                    return None
                a, b = side("t1"), side("t2")
                if not (a and b):
                    continue
                wks = rounds[min(m.get("r", 1), len(rounds)) - 1]
                sa, sb = sum(pts[a][w] for w in wks), sum(pts[b][w] for w in wks)
                win, lose = (a, b) if sa >= sb else (b, a)
                res[m["m"]] = (win, lose)
                won[(offset, m["m"], win)] = won.get((offset, m["m"], win), 0) + 1
                if offset and m.get("p") == 3:
                    win, lose = last_two(win, lose, seed_of)
                if m.get("p"):
                    place[win][offset + m["p"]] += 1
                    place[lose][offset + m["p"] + 1] += 1

    # the round being played (or next up): the first whose last week isn't over
    rnd = next((i for i, wks in enumerate(rounds) if wks[-1] >= cur), len(rounds) - 1)
    matches = []
    for offset, br, kind in ((0, wb, "W"), (4, lb, "L")):
        for m in sorted(br, key=lambda m: m.get("m", 0)):
            if m.get("r") != rnd + 1:
                continue
            a, b = m.get("t1"), m.get("t2")
            if not (a and b):          # round 2 before round 1 is decided
                continue
            wks = rounds[rnd]
            legs = []
            for w in wks:
                ka, kb = known.get(w, {}).get(a), known.get(w, {}).get(b)
                legs.append({"week": w,
                             "a": _leg(ka, dist(a, w)[0]),
                             "b": _leg(kb, dist(b, w)[0])})
            tot_a = sum(dist(a, w)[0] for w in wks)
            tot_b = sum(dist(b, w)[0] for w in wks)
            pa = 100 * won.get((offset, m["m"], a), 0) / n_sims
            matches.append({"kind": kind, "p": m.get("p"), "a": a, "b": b, "legs": legs,
                            "proj_a": tot_a, "proj_b": tot_b, "p_a": pa})
    pct = {o: {p: 100 * place[o][p] / n_sims for p in range(1, 9)} for o in teams}
    games = _games(wb, lb, rounds, known, dist, pct, seed_of,
                   {k: 100 * v / n_sims for k, v in won.items()})
    return {"rounds": rounds, "round": rnd, "matches": matches, "cur": cur,
            "place": pct, "games": games, "seed_of": seed_of,
            "seeds": [o for o in standings if o in teams],
            "winners": sorted({o for m in wb for o in (m.get("t1"), m.get("t2")) if o}),
            "losers": sorted({o for m in lb for o in (m.get("t1"), m.get("t2")) if o}),
            "honors": honors(games, standings, regular_done),
            "projected_seeds": not regular_done, "preview": preview}


# ------------------------------------------------------------ every game
# The eight games of the two brackets, keyed the way the Home talks about
# them: the title bracket's semis (sf1 = 1 v 4, sf2 = 2 v 3), the final and
# the 3rd-place game; the Chase's round 1 (c1 = 5 v 8, c2 = 6 v 7), the Chase
# final (5th place) and the 7th-place game, which is played but decides nothing.
GAME_ORDER = ("sf1", "sf2", "c1", "c2", "title", "third", "cfinal", "seventh")
_KEY = {("W", 1): "sf1", ("W", 2): "sf2", ("L", 1): "c1", ("L", 2): "c2"}
_KEY_P = {("W", 1): "title", ("W", 3): "third", ("L", 1): "cfinal", ("L", 3): "seventh"}
# the finishes the winner / the loser of each game can still end up in
PLACES = {"sf1": ((1, 2), (3, 4)), "sf2": ((1, 2), (3, 4)), "title": ((1,), (2,)), "third": ((3,), (4,)),
          "c1": ((5, 6), (7, 8)), "c2": ((5, 6), (7, 8)), "cfinal": ((5,), (6,)), "seventh": ((7,), (8,))}
# a round-2 game's teams can only come from these finishes
UNCOUNTED = ("seventh",)
REACH = {"title": (1, 2), "third": (3, 4), "cfinal": (5, 6), "seventh": (7, 8)}


def game_state(legs: List[dict]) -> str:
    """"final" once every leg is final, "live" once any leg has started,
    otherwise "future"."""
    kinds = [k for l in legs for k in (l["a"][0], l["b"][0])]
    if kinds and all(k == "final" for k in kinds):
        return "final"
    if any(k in ("final", "live") for k in kinds):
        return "live"
    return "future"


def decide(a: str, b: str, tot_a: float, tot_b: float, seed_of: Dict[str, int]) -> str:
    """The winner of a finished game: more points over its weeks, a tie to
    the higher seed."""
    if tot_a != tot_b:
        return a if tot_a > tot_b else b
    return a if seed_of.get(a, 99) <= seed_of.get(b, 99) else b


def _leg(k: Optional[tuple], proj: float) -> tuple:
    """(kind, number to show) for one team's week: its score once there is
    one, else its projection."""
    return (k[0], k[3]) if k and k[0] != "set" else ("proj", proj)


def _games(wb, lb, rounds, known, dist, pct, seed_of, won_pct) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for offset, br, kind in ((0, wb, "W"), (4, lb, "L")):
        res: Dict[int, Tuple[str, str]] = {}
        teams_of: Dict[int, List[str]] = {}
        for m in sorted(br, key=lambda m: (m.get("r", 0), m.get("m", 0))):
            r = int(m.get("r") or 1)
            key = _KEY.get((kind, m.get("m"))) if r == 1 else _KEY_P.get((kind, m.get("p")))
            if not key:
                continue
            wks = rounds[min(r, len(rounds)) - 1]

            def side(k):
                if m.get(k):
                    return m[k], [m[k]]
                f = m.get(k + "_from") or {}
                src = f.get("w") or f.get("l")
                if src in res:
                    return (res[src][0] if "w" in f else res[src][1]), None
                return None, list(teams_of.get(src) or [])
            a, cand_a = side("t1")
            b, cand_b = side("t2")
            # the better seed first ("1 v 3", never "3 v 1"), whichever way Sleeper filled it
            if a and b and seed_of.get(b, 99) < seed_of.get(a, 99):
                a, b, cand_a, cand_b = b, a, cand_b, cand_a
            g = {"key": key, "counts": key not in UNCOUNTED, "kind": kind, "round": r, "weeks": wks, "a": a, "b": b,
                 "cands_a": cand_a if not a else [a], "cands_b": cand_b if not b else [b],
                 "legs": [], "state": "future", "winner": None, "p_a": None,
                 "tot_a": 0.0, "tot_b": 0.0, "proj_a": 0.0, "proj_b": 0.0}
            teams_of[m["m"]] = [o for o in (cand_a or []) + (cand_b or []) if o] if not (a and b) else [a, b]
            if a and b:
                for w in wks:
                    ka, kb = known.get(w, {}).get(a), known.get(w, {}).get(b)
                    g["legs"].append({"week": w,
                                      "a": _leg(ka, dist(a, w)[0]),
                                      "b": _leg(kb, dist(b, w)[0])})
                g["tot_a"] = sum(l["a"][1] for l in g["legs"] if l["a"][0] != "proj")
                g["tot_b"] = sum(l["b"][1] for l in g["legs"] if l["b"][0] != "proj")
                g["proj_a"] = sum(dist(a, w)[0] for w in wks)
                g["proj_b"] = sum(dist(b, w)[0] for w in wks)
                g["state"] = game_state(g["legs"])
                if g["state"] == "final":
                    g["winner"] = m.get("w") if m.get("w") in (a, b) else decide(a, b, g["tot_a"], g["tot_b"], seed_of)
                    g["p_a"] = 100.0 if g["winner"] == a else 0.0
                    res[m["m"]] = (g["winner"], b if g["winner"] == a else a)
                elif r == 1 or not g["counts"]:
                    g["p_a"] = won_pct.get((offset, m["m"], a), 0.0)
                else:
                    g["p_a"] = pct.get(a, {}).get(PLACES[key][0][0], 50.0)
            # who can still land in a round-2 game, and how likely
            if key in REACH:
                lo, hi = REACH[key]
                g["reach"] = {o: pct.get(o, {}).get(lo, 0) + pct.get(o, {}).get(hi, 0)
                              for o in (g["cands_a"] or []) + (g["cands_b"] or []) if o}
            out[key] = g
    return out


def week_games(state: Optional[dict], week: int) -> List[dict]:
    """The bracket games with a leg in `week` whose two teams are known, title
    bracket first. Sleeper only fills in a playoff week's matchup_ids once the
    round starts, so the brackets are what says who plays whom."""
    order = ("title", "third", "sf1", "sf2", "cfinal", "seventh", "c1", "c2")
    games = (state or {}).get("games") or {}
    return [games[k] for k in order
            if k in games and week in games[k]["weeks"] and games[k]["a"] and games[k]["b"]]


def title_odds(state: Optional[dict]) -> Dict[str, dict]:
    """{owner: {"pct": chance of the title, "alive": can still win it}} for
    every team in either bracket, from bracket_state(): the playoff Home's own
    numbers. A Chase team, or one beaten in the title bracket, is 0 and not
    alive."""
    if not state or not state.get("place"):
        return {}
    final = (state.get("games") or {}).get("title") or {}
    alive = ({final["winner"]} if final.get("winner") else
             set((final.get("cands_a") or []) + (final.get("cands_b") or [])))
    return {o: {"pct": p.get(1, 0.0) if o in alive else 0.0, "alive": o in alive}
            for o, p in state["place"].items()}


def honors(games: Dict[str, dict], standings: List[str], regular_done: bool) -> dict:
    """The season's three honours so far: the regular-season champion (first
    in the standings once the regular season is final), the champion and the
    Chase winner (each decided by its final)."""
    t, c = games.get("title") or {}, games.get("cfinal") or {}
    return {"reg_champ": standings[0] if regular_done and standings else None,
            "champion": t.get("winner"), "chase_winner": c.get("winner")}


def outcome(places, cash: Dict[int, float], balls: Dict[int, int]) -> dict:
    """What a set of possible finishes is worth: {"cash": [distinct amounts,
    best first], "balls": [distinct ball counts, fewest first]}."""
    amounts = sorted({int(cash.get(p) or 0) for p in places}, reverse=True)
    return {"cash": amounts, "balls": sorted({int(balls[p]) for p in places})}


def ball_odds(dist: Dict[int, float], balls: Dict[int, int]) -> List[Tuple[int, float]]:
    """A team's place distribution {1..8: %} as [(balls, %), ...] for the
    next year's drum, fewest balls first, impossible counts left out."""
    out: Dict[int, float] = {}
    for p, v in dist.items():
        if v > 0:
            out[balls[p]] = out.get(balls[p], 0.0) + v
    return sorted(out.items())


def status(o: str, games: Dict[str, dict]) -> str:
    """"title" while a team can still win the title, "chase" while it can
    still win the Chase, "third" while it still has that game to play,
    otherwise "out" - which the 7th-place game's teams are: it decides nothing."""
    for key, lab in (("title", "title"), ("cfinal", "chase"), ("third", "third")):
        g = games.get(key) or {}
        if g.get("winner"):
            continue
        feeders = ("sf1", "sf2") if key in ("title", "third") else ("c1", "c2")
        can = set((g.get("cands_a") or []) + (g.get("cands_b") or []))
        if g.get("a") and g.get("b"):
            can = {g["a"], g["b"]}
        winners_only = key in ("title", "cfinal")
        for f in feeders:
            fg = games.get(f) or {}
            if fg.get("winner"):
                loser = fg["b"] if fg["winner"] == fg["a"] else fg["a"]
                can.discard(loser if winners_only else fg["winner"])
        if o in can:
            return lab
    return "out"


def my_game(games: Dict[str, dict], me: str) -> Optional[str]:
    """The key of the viewer's game: the latest one they're in that isn't
    over, else the last one they played, else None (not in either bracket,
    or round 2's teams aren't set yet)."""
    mine = [k for k in GAME_ORDER if me and me in ((games.get(k) or {}).get("a"), (games.get(k) or {}).get("b"))]
    mine.sort(key=lambda k: games[k]["round"])
    open_ = [k for k in mine if games[k]["state"] != "final"]
    return (open_ or mine or [None])[-1]
