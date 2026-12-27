"""Who was on a taxi squad, and when: data/taxi_squads.jsonl.

Sleeper logs no taxi moves, so scripts/snapshot_taxi.py looks once a day and
writes down what it saw. One JSON line per look, oldest first:

    {"at": "2026-12-27T21:08:44Z", "league": "...", "taxi": {"<owner id>": ["<player id>", ...]}}
    {"at": "2026-12-28T17:12:31Z"}

The second kind means nothing had changed since the line above. That is about 30
bytes a day, and still proves somebody looked. A wrong day can be put right by
hand with an extra line, in any position: lines are read in order of `at`.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

from . import config, sleeper

# A look older than this says nothing about a trade. The job runs daily, so a
# longer gap means it was down, and he may well have been promoted meanwhile.
COVERS_MS = 3 * 86400 * 1000


class Look(NamedTuple):
    at: int                      # epoch ms, like Sleeper's own timestamps
    league: str
    taxi: Dict[str, List[str]]   # owner id -> player ids


def path() -> Path:
    return config.DATA_DIR / "taxi_squads.jsonl"


def _ms(stamp: str) -> int:
    when = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return int(when.timestamp()) * 1000


def load() -> List[Look]:
    """Every look, oldest first. A line that cannot be read is skipped."""
    try:
        lines = path().read_text().splitlines()
    except OSError:
        return []
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
            rows.append((_ms(row["at"]), row))
        except (ValueError, KeyError, TypeError):
            continue
    out: List[Look] = []
    for at, row in sorted(rows, key=lambda r: r[0]):
        if isinstance(row.get("taxi"), dict):
            out.append(Look(at, str(row.get("league") or ""), row["taxi"]))
        elif out:
            out.append(out[-1]._replace(at=at))
    return out


def was_on_taxi(looks: List[Look], pid: str, *, league: str, owner: Optional[str],
                since: int, traded: int) -> Optional[bool]:
    """Was he on `owner`'s taxi squad when he was traded away? None if no look
    can say: the last one before the trade has to be recent, in the same league,
    and from after that owner got him (`since`). All times are epoch ms."""
    before = [k for k in looks if k.at < traded]
    if not before:
        return None
    last = before[-1]
    if last.league != str(league) or last.at <= since or traded - last.at > COVERS_MS:
        return None
    on = next((o for o, pids in last.taxi.items() if str(pid) in map(str, pids)), None)
    if on is None:
        return False
    return True if owner in (None, on) else None


def read_squads(league_id: str) -> Dict[str, List[str]]:
    """The taxi squads right now, or ValueError if the answer does not look whole.

    Straight from Sleeper, never through the disk cache: that falls back to an
    old copy when Sleeper is down, which would be written up as today's.
    """
    rosters = sleeper._get("league/%s/rosters" % league_id)
    if not isinstance(rosters, list) or len(rosters) != len(config.managers()):
        raise ValueError("expected %d rosters" % len(config.managers()))
    out: Dict[str, List[str]] = {}
    for r in rosters:
        # A team with nobody on taxi has `taxi: null`; a missing key is a bad answer.
        if not isinstance(r, dict) or not r.get("owner_id") or "taxi" not in r or not r.get("players"):
            raise ValueError("a roster came back incomplete")
        out[str(r["owner_id"])] = sorted(str(p) for p in r["taxi"] or [])
    if len(out) != len(rosters):
        raise ValueError("two rosters share an owner")
    if not any(out.values()):
        raise ValueError("every taxi squad came back empty")
    return dict(sorted(out.items()))


def record(league_id: str = None, now: datetime = None) -> str:
    """Look, and add one line. Raises, writing nothing, if the look failed."""
    league_id = str(league_id or config.league_id())
    squads = read_squads(league_id)
    # Stamped after the answer: a trade during the call must not come out later
    # than a look that already shows it.
    now = now or datetime.now(timezone.utc)
    row = {"at": now.strftime("%Y-%m-%dT%H:%M:%SZ")}
    looks = load()
    if not looks or (looks[-1].league, looks[-1].taxi) != (league_id, squads):
        row.update(league=league_id, taxi=squads)
    old = path().read_text() if path().exists() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    path().write_text(old + json.dumps(row, separators=(",", ":")) + "\n")
    return json.dumps(row)
