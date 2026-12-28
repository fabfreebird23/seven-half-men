"""One player must not occupy two rows on the consensus board.

Seven ADP sources cannot agree how to spell a name. When six of them say "Ken
Walker" and one says "Kenneth Walker III", the board grew two rows for one
player: the six-source consensus under a key nothing matched, and the
single-source row under the key Sleeper's roster resolved to. Two things broke
at once, both silently - he appeared on the wire as a never-drafted free agent
while sitting on a roster, and every keeper price for him came off the rank
one source believed instead of the rank six did.

The failure mode is that nothing errors. A split entry just quietly prices a
player wrong, so it has to be asserted rather than noticed.
"""
from __future__ import annotations

import re
from collections import defaultdict

from halfmen import adp_board, config, nextyear, sleeper
from halfmen.names import normalize_name


def _surname_groups():
    groups = defaultdict(list)
    for key, row in adp_board.table().items():
        parts = [p for p in re.sub(r"[^A-Za-z ]", "", row["name"]).split() if p]
        if len(parts) < 2:
            continue
        last = parts[-1].lower()
        if last in ("jr", "sr", "ii", "iii", "iv") and len(parts) > 2:
            last = parts[-2].lower()
        groups[last].append((key, row, parts[0].lower()))
    return groups


def test_no_nickname_splits_the_consensus_board():
    """"Ken" and "Kenneth" behind one surname are one player, not two rows."""
    offenders = []
    for _last, rows in _surname_groups().items():
        for akey, arow, afirst in rows:
            for bkey, brow, bfirst in rows:
                if akey == bkey or afirst == bfirst:
                    continue
                # One first name a prefix of the other: Ken/Kenneth, Mike/
                # Michael, Cam/Cameron. Two genuinely different players almost
                # never collide this way behind a shared surname.
                if len(afirst) >= 2 and bfirst.startswith(afirst):
                    offenders.append("%s (%s src) / %s (%s src)" % (
                        arow["name"], arow["sources"], brow["name"], brow["sources"]))
    assert not offenders, (
        "one player on two rows - add an alias in names.py: " + "; ".join(sorted(set(offenders))))


def test_a_collision_keeps_the_better_sourced_row():
    """Aliasing two spellings onto one key is only half a fix. The rows still
    collide, and resolving that on CSV order hands the board to whichever
    source happened to be written last."""
    thin = {"name": "x", "rank": 5.0, "sources": 1}
    thick = {"name": "x", "rank": 40.0, "sources": 6}
    assert adp_board._rank_beats(thick, thin), "more sources must win"
    assert not adp_board._rank_beats(thin, thick)
    # Same backing, better rank wins.
    assert adp_board._rank_beats({"rank": 5.0, "sources": 3}, {"rank": 9.0, "sources": 3})


def _unpriced(pids, pmap, table, projected):
    """Rostered players nothing has a price for, or whom the preseason board
    lists under a spelling we do not match.

    Keepers are priced on the next-season projection first and the board second
    (valueboard._next_round), so a player who was undrafted in August and earned
    a spot since is fine as long as the projection has him. The projection is
    keyed by Sleeper id, though, so it would hide a split name: a board row with
    his surname, position and first letter still counts against him."""
    def sig(name, pos):
        parts = re.sub(r"[^a-z ]", "", name.lower()).split()
        while len(parts) > 2 and parts[-1] in ("jr", "sr", "ii", "iii", "iv", "v"):
            parts.pop()
        return parts[0][:1], parts[-1], pos

    board = {sig(r["name"], r["position"]): r["name"] for r in table.values() if r["name"].strip()}
    out = []
    for pid in pids:
        p = pmap.get(str(pid)) or {}
        full = p.get("full_name")
        if not full or normalize_name(full) in table:
            continue
        twin = board.get(sig(full, p.get("position")))
        if twin:
            out.append("%s (on the board as %s?)" % (full, twin))
        elif str(pid) not in projected:
            out.append(full)
    return out


def test_what_counts_as_unpriced():
    table = {"kenwalker": {"name": "Ken Walker", "position": "RB"}}
    pmap = {"1": {"full_name": "Kenneth Walker III", "position": "RB"},
            "2": {"full_name": "Harrison Wallace III", "position": "WR"}}
    assert _unpriced(["1"], pmap, table, {"1": {}}) == ["Kenneth Walker III (on the board as Ken Walker?)"]
    assert _unpriced(["2"], pmap, table, {"2": {}}) == []
    assert _unpriced(["2"], pmap, table, {}) == ["Harrison Wallace III"]


def test_every_rostered_player_has_a_market_price():
    """A rostered player nothing can price is priced as if he were free, which
    is the exact bug this file exists for. Skips when Sleeper is
    unreachable rather than failing the suite on a network blip."""
    try:
        pmap = sleeper.get_players()
        rosters = sleeper.get_rosters(config.league_id())
    except Exception:                                   # pragma: no cover
        return
    if not rosters or not any(r.get("players") for r in rosters):
        return
    table = adp_board.table()
    if not table:
        return
    projected = nextyear.projected(int(config.league()["teams"]), nextyear.league_ppr())
    if not projected:                                   # FantasyCalc is down too
        return
    pids = [pid for r in rosters for pid in (r.get("players") or [])]
    missing = _unpriced(pids, pmap, table, projected)
    assert not missing, "no market price for: %s" % ", ".join(sorted(set(missing))[:10])


def test_draftsharks_full_first_names_land_on_the_rostered_player():
    for full, ours in (("Cameron Skattebo", "Cam Skattebo"), ("Cameron Ward", "Cam Ward"),
                       ("Kenneth Gainwell", "Kenny Gainwell"), ("Chigoziem Okonkwo", "Chig Okonkwo"),
                       ("Nathaniel Dell", "Tank Dell"), ("Andres Borregales", "Andy Borregales")):
        assert normalize_name(full) == normalize_name(ours)
