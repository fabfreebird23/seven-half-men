"""Player-name normalization so we can match players across ADP sources and Sleeper.

Different feeds spell names differently (A.J. vs AJ, Jr. suffixes, Marvin
Harrison Jr. vs Marvin Harrison). We collapse everything to a stable key:
lowercase, no punctuation, generational suffixes stripped, plus the position
and team when we have them to disambiguate same-name players.
"""
from __future__ import annotations

import re
import unicodedata

_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}
# Hand-fixes for spellings that normalization alone won't reconcile.
_ALIASES = {
    "kennethwalker": "kennethwalkeriii",
    # Six of the seven ADP sources call him "Ken Walker" and one calls him
    # "Kenneth Walker III", so the consensus was landing on one key and the
    # rostered player on the other. He showed up on the wire as an undrafted
    # free agent while sitting on Clayton's roster, and was priced off the
    # single-source row rather than the six-source one.
    "kenwalker": "kennethwalkeriii",
    "marvinharrison": "marvinharrisonjr",
    "brianthomas": "brianthomasjr",
    "michaelpittman": "michaelpittmanjr",
    "calvinaustin": "calvinaustiniii",
    "hollywoodbrown": "marquisebrown",
    "nicksingleton": "nicholassingleton",
    "bamknight": "zonovanknight",
    "nathancarter": "natecarter",
    # DraftSharks' Sleeper board uses full first names; every other source, and
    # Sleeper's own rosters, use these.
    "cameronskattebo": "camskattebo",
    "cameronward": "camward",
    "kennethgainwell": "kennygainwell",
    "chigoziemokonkwo": "chigokonkwo",
    "nathanieldell": "tankdell",
    "andresborregales": "andyborregales",
}


def _strip_accents(s: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)
    )


def normalize_name(name: str) -> str:
    """Return a punctuation/suffix-free lowercase key for a player's name."""
    if not name:
        return ""
    s = _strip_accents(name).lower()
    s = re.sub(r"[^a-z0-9 ]", "", s)  # drop periods, apostrophes, hyphens
    parts = [p for p in s.split() if p]
    # Drop trailing generational suffix only if there's a real name before it.
    if len(parts) > 1 and parts[-1] in _SUFFIXES:
        parts = parts[:-1]
    key = "".join(parts)
    return _ALIASES.get(key, key)
