"""Run every enabled ADP provider, reconcile players, and build a consensus.

Output: data/adp_<season>.csv with one row per player — each source's ADP, a
consensus (mean of the individual platform sources), and a consensus overall
rank used by the keeper engine to derive a draft round.
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Callable, Dict, List

import pandas as pd

from .. import config, sleeper
from ..names import normalize_name
from .base import AdpRow, OutOfSeason
from . import espn, fantasypros, footballguys, draftsharks

# Providers keyed by their config toggle name.
PROVIDERS: Dict[str, Callable[[int, str], List[AdpRow]]] = {
    "espn": espn.fetch,
    "fantasypros": fantasypros.fetch,
    "footballguys": footballguys.fetch,
    "sleeper": draftsharks.fetch,   # Sleeper ADP via DraftSharks (PPR/Sleeper/12)
}

# Aggregator columns: displayed, but excluded from the consensus mean so we don't
# double-count platforms that already feed their per-source sub-columns.
AGGREGATE_SOURCES = {"FantasyPros", "FootballGuys"}


def collect_rows(season: int, scoring: str) -> (List[AdpRow], Dict[str, str]):
    rows: List[AdpRow] = []
    status: Dict[str, str] = {}
    enabled = config.adp_sources()
    active = {k: fn for k, fn in PROVIDERS.items() if enabled.get(k, False)}
    for key in PROVIDERS:
        if key not in active:
            status[key] = "disabled"

    # Sources are independent network calls — fetch them concurrently. A flaky
    # site only fails its own future; the others still land.
    from concurrent.futures import ThreadPoolExecutor

    def _one(key: str):
        try:
            got = active[key](season, scoring)
            return key, got, f"ok ({len(got)} rows)"
        except OutOfSeason as e:
            return key, [], f"out of season: {e}"
        except Exception as e:  # noqa: BLE001
            return key, [], f"FAILED: {type(e).__name__}: {e}"

    if active:
        with ThreadPoolExecutor(max_workers=len(active)) as ex:
            for key, got, st in ex.map(_one, active):
                rows.extend(got)
                status[key] = st
    return rows, status


_SKILL = ("QB", "RB", "WR", "TE")


def _sleeper_positions() -> Dict[str, str]:
    """{normalized name: position} from Sleeper's player map, for players whose
    ADP source doesn't give one (FootballGuys never does). Same-name players:
    a skill position on a current team wins. {} if Sleeper is unreachable."""
    try:
        players = sleeper.get_players() or {}
    except Exception:  # noqa: BLE001 - a blank position beats no ADP
        return {}
    best: Dict[str, tuple] = {}
    for p in players.values():
        pos = p.get("position")
        nm = normalize_name(p.get("full_name") or f"{p.get('first_name') or ''} {p.get('last_name') or ''}")
        if not pos or not nm:
            continue
        score = (pos in _SKILL, bool(p.get("active")), bool(p.get("team")))
        if nm not in best or score > best[nm][0]:
            best[nm] = (score, "DST" if pos == "DEF" else pos)
    return {nm: pos for nm, (_score, pos) in best.items()}


def _fill_positions(df: pd.DataFrame) -> pd.DataFrame:
    """Give every row a position: its own, else Sleeper's, else ""; never NaN,
    which prints as "nan"."""
    if df.empty or "position" not in df.columns:
        return df
    df["position"] = df["position"].fillna("").astype(str)
    blank = df["position"] == ""
    if blank.any():
        known = _sleeper_positions()
        df.loc[blank, "position"] = [known.get(normalize_name(str(n)), "") for n in df.loc[blank, "name"]]
    return df


# When each platform's 2026 numbers last moved, read off the git history of
# data/adp_2026.csv: the job only started writing this down in December.
_LAST_MOVED = {2026: {"CBS": "2026-09-11", "NFFC": "2026-09-11", "DraftKings": "2026-09-10",
                      "Drafters": "2026-09-10", "Underdog": "2026-09-10",
                      "FootballGuys": "2026-09-24"}}


def _platforms(season: int, rows: List[AdpRow], before: pd.DataFrame, old: dict, today: str) -> dict:
    """{source: {rows, as_of, moved}}. `as_of` is the site's own date; `moved`
    is the last day its numbers changed, for the sites that give none."""
    out: Dict[str, dict] = {}
    for src in sorted({r.source for r in rows}):
        mine = [r for r in rows if r.source == src]
        was = {}
        if src in before.columns:
            was = {normalize_name(str(n)): v for n, v in zip(before["name"], before[src]) if pd.notna(v)}
        shared = [(r.adp, was[k]) for r in mine for k in [normalize_name(r.name)] if k in was]
        # a respelled name or two is not a new set of numbers
        changed = sum(abs(a - b) > 0.01 for a, b in shared) > 5 or not shared
        moved = today
        if not changed:
            moved = ((old.get("platforms") or {}).get(src) or {}).get("moved") \
                or _LAST_MOVED.get(int(season), {}).get(src)
        out[src] = {"rows": len(mine), "as_of": max((r.as_of for r in mine if r.as_of), default=None),
                    "moved": moved}
    return out


def build(season: int | None = None, scoring: str | None = None) -> pd.DataFrame:
    season = season or config.current_season()
    scoring = scoring or config.league().get("scoring", "ppr")
    rows, status = collect_rows(season, scoring)

    # A board that has lost most of its sources is a different board, and every
    # rank on it moves. Keep the last good one and say so.
    now = dt.datetime.utcnow().isoformat(timespec="seconds") + "Z"
    old = load_meta(season)
    was = set(old.get("sources") or []) - AGGREGATE_SOURCES
    got = {r.source for r in rows} - AGGREGATE_SOURCES
    if not rows or len(got) * 2 < len(was):
        old.update(season=season, scoring=scoring, status=status, checked_utc=now, held=True)
        config.DATA_DIR.mkdir(exist_ok=True)
        (config.DATA_DIR / f"adp_{season}_meta.json").write_text(json.dumps(old, indent=2))
        return load(season)

    # Group rows by player name only (positions are reported inconsistently
    # across sources, which would otherwise split one player into two rows).
    players: Dict[str, Dict] = {}
    for r in rows:
        nkey = normalize_name(r.name)
        rec = players.setdefault(
            nkey,
            {
                "key": nkey,
                "name_key": nkey,
                "name": r.name,
                "position": r.position,
                "sources": {},
            },
        )
        # keep the longest/cleanest display name and first known position
        if len(r.name) > len(rec["name"]):
            rec["name"] = r.name
        if not rec["position"] and r.position:
            rec["position"] = r.position
        rec["sources"].setdefault(r.source, []).append(r.adp)

    records = []
    all_sources = set()
    for rec in players.values():
        src_avg = {s: round(sum(v) / len(v), 2) for s, v in rec["sources"].items()}
        all_sources.update(src_avg)
        primary = [v for s, v in src_avg.items() if s not in AGGREGATE_SOURCES]
        pool = primary if primary else list(src_avg.values())
        consensus = round(sum(pool) / len(pool), 2) if pool else None
        row = {
            "key": rec["key"],
            "name_key": rec["name_key"],
            "name": rec["name"],
            "position": rec["position"],
            "consensus_adp": consensus,
            "n_sources": len([s for s in src_avg if s not in AGGREGATE_SOURCES]) or len(src_avg),
        }
        row.update(src_avg)
        records.append(row)

    df = _fill_positions(pd.DataFrame(records))
    if not df.empty:
        df = df.sort_values("consensus_adp", na_position="last").reset_index(drop=True)
        df["consensus_rank"] = range(1, len(df) + 1)
        df.loc[df["consensus_adp"].isna(), "consensus_rank"] = pd.NA

    config.DATA_DIR.mkdir(exist_ok=True)
    out = config.DATA_DIR / f"adp_{season}.csv"
    platforms = _platforms(season, rows, load(season), old, now[:10])
    df.to_csv(out, index=False)
    meta = {
        "season": season,
        "scoring": scoring,
        "updated_utc": now,
        "checked_utc": now,
        "sources": sorted(all_sources),
        "platforms": platforms,
        "status": status,
        "players": len(df),
    }
    (config.DATA_DIR / f"adp_{season}_meta.json").write_text(json.dumps(meta, indent=2))
    return df


def load(season: int | None = None) -> pd.DataFrame:
    season = season or config.current_season()
    path = config.DATA_DIR / f"adp_{season}.csv"
    if not path.exists():
        return pd.DataFrame()
    return _fill_positions(pd.read_csv(path))


def load_meta(season: int | None = None) -> dict:
    season = season or config.current_season()
    path = config.DATA_DIR / f"adp_{season}_meta.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text())


def _history_path(season: int):
    return config.DATA_DIR / f"adp_history_{season}.json"


def snapshot(season: int | None = None, day: str | None = None, keep_days: int = 45) -> int:
    """Append today's consensus ranks to the ADP history (one entry per day,
    about 25 KB each; the newest `keep_days` are kept).
    Returns the number of days now stored."""
    season = season or config.current_season()
    df = load(season)
    if df.empty:
        return 0
    if day is None:
        day = dt.date.today().isoformat()
    rows = {}
    for _, r in df.iterrows():
        rank = r.get("consensus_rank")
        if pd.isna(rank):
            continue
        rows[normalize_name(str(r["name"]))] = [int(rank), str(r["name"]), str(r.get("position", ""))]
    path = _history_path(season)
    hist = {}
    if path.exists():
        try:
            hist = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            hist = {}
    hist[day] = rows
    for old in sorted(hist)[:-keep_days]:
        hist.pop(old, None)
    path.write_text(json.dumps(hist))
    return len(hist)


def adp_movement(season: int | None = None, window_days: int = 7) -> dict:
    """Risers/fallers between the newest snapshot and the oldest one at most
    `window_days` before it. delta>0 = moved up. No moves when no other
    snapshot falls inside the window, so "last N days" is never a lie."""
    season = season or config.current_season()
    path = _history_path(season)
    if not path.exists():
        return {"days": [], "moves": []}
    hist = json.loads(path.read_text())
    days = sorted(hist)
    if len(days) < 2:
        return {"days": days, "moves": []}
    latest = days[-1]
    cutoff = (dt.date.fromisoformat(latest) - dt.timedelta(days=window_days)).isoformat()
    prior = next((d for d in days if cutoff <= d < latest), None)
    if prior is None:
        return {"days": days, "moves": []}
    cur, old = hist[latest], hist[prior]
    moves = []
    for nm, val in cur.items():
        if nm in old:
            now_r, was_r = val[0], old[nm][0]
            moves.append({"name": val[1], "pos": val[2], "now": now_r, "was": was_r,
                          "delta": was_r - now_r})
    return {"latest": latest, "prior": prior, "moves": moves}


def adp_lookup(season: int | None = None) -> Dict[str, float]:
    """normalized-name(+pos and name-only) -> consensus_adp rank for quick joins."""
    df = load(season)
    lk: Dict[str, float] = {}
    if df.empty:
        return lk
    for _, r in df.iterrows():
        rank = r.get("consensus_rank")
        if pd.isna(rank):
            continue
        lk[str(r["key"])] = float(rank)
        lk.setdefault(str(r["name_key"]), float(rank))
    return lk
