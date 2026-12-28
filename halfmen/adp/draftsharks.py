"""DraftSharks ADP — the canonical Sleeper ADP feed.

DraftSharks publishes platform-specific ADP boards (Sleeper, ESPN, Underdog, …).
The table is drawn in the browser from an object in the page's own HTML,
``var vueAppData = {...}``:

  * ``availability`` says which board each key is, in words: source, scoring,
    size, superflex, and type ("" for redraft, or dynasty / rookie / best-ball).
  * ``seed.adpSets[key]`` is the board, as [{id, pick, …}].
  * ``seed.players[id]`` is who they are.

The key is looked up from those words and never written down here. This file
used to hard-code source 111 as Sleeper, and 111 is ESPN.

The board is 12-team because that is what real Sleeper drafts default to, so it
is the most-populated one.
"""
from __future__ import annotations

import json
import re
from datetime import date
from typing import List

from .base import AdpRow, OutOfSeason, http_get

SOURCE = "Sleeper"
_LEAGUE_SIZE = 12
_URL = "https://www.draftsharks.com/adp/ppr/sleeper/12"
_BOARD = {"source": "sleeper", "scoring": "ppr", "size": _LEAGUE_SIZE, "superflex": 0, "type": ""}
_POS = {"DEF": "DST"}
_SKIP = {"TQB", "TK"}       # "team quarterback" and "team kicker" are not players


def _page_date(html: str) -> date:
    """The day the page says its numbers were last changed."""
    got = re.search(r'"dateModified":"(\d{4})-(\d\d)-(\d\d)', html)
    if not got:
        raise ValueError("DraftSharks: the page does not say when it was updated")
    return date(*map(int, got.groups()))


def _season_of(day: date) -> int:
    """The NFL season a set of ADP belongs to. January and February are still
    the season before."""
    return day.year if day.month >= 3 else day.year - 1


def fetch(season: int, scoring: str = "ppr") -> List[AdpRow]:
    html = http_get(_URL).text
    start = re.search(r"var vueAppData\s*=\s*", html)
    if not start:
        raise ValueError("DraftSharks: no ADP data in the page (layout changed)")
    data, _ = json.JSONDecoder().raw_decode(html, start.end())

    key = next((a["key"] for a in data["availability"]
                if all(a.get(k) == v for k, v in _BOARD.items())), None)
    if key is None:
        raise ValueError("DraftSharks: no Sleeper PPR 12-team redraft board listed")
    day = _page_date(html)
    if _season_of(day) != int(season):
        raise OutOfSeason(f"DraftSharks' Sleeper board is dated {day}, not {season}")

    players = data["seed"]["players"]
    rows: List[AdpRow] = []
    seen: set = set()
    for r in sorted(data["seed"]["adpSets"].get(key) or [], key=lambda r: r["pick"]):
        p = players.get(str(r["id"])) or {}
        name = re.sub(r"\s+", " ", f"{p.get('fn') or ''} {p.get('ln') or ''}").strip()
        pos = (p.get("pos") or "").upper()
        if not name or name in seen or pos in _SKIP:
            continue
        seen.add(name)
        rows.append(AdpRow(SOURCE, name, _POS.get(pos, pos), "", float(r["pick"]), day.isoformat()))
    if not rows:
        raise ValueError("DraftSharks: the Sleeper board is empty")
    return rows
