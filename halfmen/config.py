"""Load config.yaml and expose it in small, typed-ish accessors.

Everything the engine branches on lives in the YAML so the rules can be
changed without touching code.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("HALFMEN_CONFIG", ROOT / "config.yaml"))
DATA_DIR = Path(os.environ.get("HALFMEN_DATA", ROOT / "data"))


@lru_cache(maxsize=1)
def load() -> Dict[str, Any]:
    with open(CONFIG_PATH, "r") as fh:
        cfg = yaml.safe_load(fh)
    # YAML will happily parse a 19-digit Sleeper id as an int; keep them strings.
    cfg["managers"] = {str(k): v for k, v in cfg.get("managers", {}).items()}
    cfg["me"] = str(cfg.get("me", ""))
    cfg["league"]["id"] = str(cfg["league"]["id"])
    return cfg


def raw() -> Dict[str, Any]:
    """The whole config, for the few callers that read a top-level block that
    has no accessor of its own (`settled`, mostly). Everything with a real
    shape should get a named function instead."""
    return load()


def settled() -> Dict[str, Any]:
    return dict(load().get("settled") or {})


def median_match() -> bool:
    """Every team also plays the league median each week."""
    return bool(league().get("median_match", False))


def regular_season_weeks() -> int:
    return int(league().get("regular_season_weeks") or 13)


def consolidated_from() -> int:
    """First season the two drafts become one. 0 if never."""
    return int(drafts().get("consolidated_from") or 0)


def one_draft(yr: int = None) -> bool:
    """True when `yr` has the single consolidated draft, so no rookie draft."""
    cf = consolidated_from()
    return bool(cf) and int(yr or season()) >= cf


def keeper_rounds(yr: int = None) -> int:
    """Rounds in the draft that keepers are priced INTO — next season's.

    From consolidated_from (2027) that is one 16-round board for rookies and
    veterans together, so a last-round keeper costs R16 and the rookie slots
    take R16 and R15, not R14 and R13."""
    nxt = int(yr or season()) + 1
    cf = consolidated_from()
    if cf and nxt >= cf:
        return int(drafts().get("consolidated_rounds") or 16)
    return veteran_rounds(nxt)


def league() -> Dict[str, Any]:
    return load()["league"]


def league_id() -> str:
    return league()["id"]


def season() -> int:
    return int(league()["season"])


def current_season() -> int:
    """Alias the ADP stack uses. It came over from the kreeper tool, which named
    it this - keeping the alias is cheaper than editing four scrapers, and the
    daily refresh silently failed on the missing name until it was caught."""
    return season()


def is_first_season(yr: int = None) -> bool:
    yr = season() if yr is None else yr
    return yr <= int(league()["first_season"])


def drafts() -> Dict[str, Any]:
    return load()["drafts"]


def veteran_rounds(yr: int = None) -> int:
    """Rounds in `yr`'s main draft. From the consolidated year on there is only
    one draft, and it is the 16-round board."""
    d = drafts()
    yr = int(yr or season())
    cf = consolidated_from()
    if cf and yr >= cf:
        return int(d.get("consolidated_rounds") or 16)
    if is_first_season(yr):
        return int(d.get("veteran_rounds_first_season", d["veteran_rounds"]))
    return int(d["veteran_rounds"])


def veteran_slots() -> List[str]:
    """The veteran board seat by seat, as managers chose it off the drum.

    Empty when it has not been settled. Sleeper wins if it ever carries a real
    order for that draft; this is the answer for as long as it does not.
    """
    return [str(x) for x in (drafts().get("veteran_slots") or [])]


def draft_slots(yr: int) -> List[Optional[str]]:
    """Who has each slot in `yr`'s one draft, None for a slot nobody has chosen.
    The lottery only sets who chooses first, so this is empty until they do."""
    got = (drafts().get("draft_slots") or {}).get(int(yr)) or []
    return [str(x) if x else None for x in got]


def rookie_rounds() -> int:
    return int(drafts()["rookie_rounds"])


def rules() -> Dict[str, Any]:
    return load()["rules"]


def keeper_rules() -> Dict[str, Any]:
    return rules()["keepers"]

def franchise_rules() -> Dict[str, Any]:
    return rules()["franchise"]


def taxi_rules() -> Dict[str, Any]:
    return rules()["taxi"]


def auto_stash_rookies() -> bool:
    """Whether the rookie-draft picks go to taxi before the veteran draft."""
    return bool(taxi_rules().get("auto_stash_before_veteran_draft", False))


def faab_rules() -> Dict[str, Any]:
    return rules()["faab"]


def lottery_rules() -> Dict[str, Any]:
    return rules()["lottery"]


def payouts() -> Dict[str, Any]:
    return load().get("payouts", {}) or {}


def buy_in():
    """Dollars per team, or None while the league has not settled it."""
    v = payouts().get("buy_in")
    return None if v in (None, "") else float(v)


def payout_split() -> Dict[str, float]:
    sp = payouts().get("split") or {}
    return {k: float(sp.get(k, 0)) for k in ("first", "second", "third")}


def overflow_split() -> Dict[str, float]:
    """How money above the pot cap is divided. Distinct from `payout_split` on
    purpose - the Chase winner takes a slice of overflow but no slice of the
    buy-in pool."""
    sp = faab_rules().get("overflow_split") or {}
    return {k: float(sp.get(k, 0)) for k in ("first", "second", "third", "chase")}


def faab_to_dollars() -> float:
    return float(payouts().get("faab_to_dollars", 1.0))


def roster() -> Dict[str, Any]:
    return load()["roster"]


def active_roster_size() -> int:
    r = roster()
    return len(r["starters"]) + int(r["bench"])


def managers() -> Dict[str, Dict[str, str]]:
    return load()["managers"]


def manager(user_id: str) -> Dict[str, str]:
    return managers().get(str(user_id), {})


def manager_name(user_id: str) -> str:
    return manager(user_id).get("name") or f"Unknown ({user_id})"


def team_name(user_id: str) -> str:
    return manager(user_id).get("team") or manager_name(user_id)


def me() -> str:
    return load()["me"]


def palette() -> str:
    return load().get("theme", {}).get("default_palette", "bloodysunday")


def single_drum(yr: int = None) -> bool:
    """True from the consolidated draft on: one board, one order, one drum."""
    yr = int(yr or season())
    return yr >= int(lottery_rules().get("single_drum_from") or consolidated_from())


def lottery_weights(alt: bool = False) -> List[int]:
    lr = lottery_rules()
    return list(lr["weights_alt"] if alt else lr["weights"])


def adp_sources() -> Dict[str, Any]:
    return load().get("adp_sources", {})


def draw_password() -> str:
    """The soft lock on the live draw controls.

    A secret wins over the YAML, because this repo is public and the YAML value
    is therefore a speed bump rather than a password. Empty means no lock.
    """
    try:
        import streamlit as st
        secret = st.secrets.get("draw_password")
        if secret:
            return str(secret)
    except Exception:
        pass
    return str(load().get("draw", {}).get("password", "") or "")
