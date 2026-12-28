"""Where every market number comes from: which season, how old, and what it does.

Two different things on this site get called ADP. The consensus board is this
season's PRESEASON draft position, and it stops moving once drafts are over. A
keeper is priced against NEXT summer's draft, which nobody has published, so
that uses a projection (halfmen/nextyear.py). This lists both, with dates, so
neither passes for the other.
"""
from __future__ import annotations

import datetime as dt
from typing import Dict, List, Optional

from . import adp_board, config, nextyear

# feed -> what to call it when it has nothing on the board to be listed under
_FEEDS = {"espn": "ESPN", "sleeper": "Sleeper", "footballguys": "FootballGuys",
          "fantasypros": "FantasyPros"}
_AGGREGATES = {"FootballGuys", "FantasyPros"}
_OUT = "out of season: "


def _day(iso: Optional[str]) -> str:
    try:
        d = dt.date.fromisoformat(str(iso)[:10])
    except ValueError:
        return ""
    return "%d %s %d" % (d.day, d.strftime("%b"), d.year)


def rows(meta: dict = None) -> List[Dict[str, str]]:
    """One line per source: name, season, when its numbers last changed (the
    site's own date, or the day we saw them move), and whether the board uses it."""
    season = config.season()
    meta = adp_board.meta(season) if meta is None else meta
    status = meta.get("status") or {}
    plats = meta.get("platforms") or {n: {} for n in meta.get("sources") or []}
    out = []
    for name, p in sorted(plats.items()):
        if name in _AGGREGATES:
            continue
        feed = status.get(name.lower(), "ok") if name.lower() in _FEEDS else status.get("footballguys", "ok")
        out.append({"name": name, "season": "%d preseason" % season, "when": _day(p.get("as_of") or p.get("moved")) or "not dated",
                    "status": "in use" if feed.startswith("ok") else "in use, but not refreshed today",
                    "why": "", "counts": True})
    listed = {r["name"] for r in out}
    for key, label in _FEEDS.items():
        s = status.get(key) or ""
        if label in listed or not s or s.startswith("ok") or s == "disabled":
            continue
        off = s.startswith(_OUT)
        checked = "Checked %s." % _day(meta.get("checked_utc") or meta.get("updated_utc"))
        out.append({"name": label, "season": "", "when": "",
                    "status": "out of season, left out" if off else "failed, left out",
                    "why": "%s. %s" % (s[len(_OUT):], checked) if off else checked, "counts": False})
    return out


def projection() -> dict:
    """The next-season projection keepers are priced on: {players, when}."""
    n = len(nextyear.projected(int(config.league()["teams"]), nextyear.league_ppr()))
    at = nextyear.as_of()
    return {"players": n, "when": _day(dt.datetime.fromtimestamp(at).date().isoformat()) if at else ""}


def note(proj: dict) -> str:
    """One paragraph on which number prices a keeper."""
    this, nxt = config.season(), config.season() + 1
    if proj["players"]:
        return ("This board is the <b>%d preseason</b>, from before the season started. Keeper prices "
                "use a <b>%d projection</b> instead, built from FantasyCalc trade values and "
                "fetched %s. This board only steps in for a player FantasyCalc does not list."
                % (this, nxt, proj["when"] or "today"))
    return ("<b>The %d projection is not loading.</b> Until it does, every ADP price here rests on "
            "the %d preseason board below, so do not settle a keeper on it." % (nxt, this))
