"""7 1/2 Men - keeper dashboard.

Six sections: Home, Keepers, Taxi Bay, The Pot, Draft, Lottery.

The league starts in 2026 with empty rosters and no keepers, so most screens
have two modes: a "season one" state that shows the rule and what it will do,
and the live state once there is data behind it. The engine underneath is the
full ruleset either way - nothing here is stubbed for year one.
"""
from __future__ import annotations

import hashlib
import html
from pathlib import Path
import json
import time
from collections import Counter
from typing import Dict, List

import re
import sys
import threading

import streamlit as st
import streamlit.components.v1 as components

def _fresh_halfmen() -> None:
    """Drop stale halfmen.* modules after a deploy, so a push never needs a
    Reboot. Streamlit re-executes THIS file every run, but imported modules
    stay in sys.modules for the life of the process — and Streamlit Cloud
    keeps the process across a push, so new app code ran against last
    deploy's modules (theme.fingerprint exists to diagnose exactly that).
    Fingerprint the package (size + mtime per file); if the loaded copy was
    built from different files, or predates this guard, forget every halfmen
    module so the imports below load fresh. Plain reruns keep them. Same fix
    as the Kreeper, B&B and Draft Room apps."""
    # The test suite runs this file with halfmen modules it has patched;
    # dropping them would throw the patches away.
    if "pytest" in sys.modules:
        return
    root = Path(__file__).resolve().parent / "halfmen"
    h = hashlib.sha1()
    for f in sorted(root.rglob("*.py")):
        try:
            st_ = f.stat()
        except OSError:
            continue
        h.update(f"{f.relative_to(root)}:{st_.st_size}:{st_.st_mtime_ns}".encode())
    fp = h.hexdigest()
    loaded = sys.modules.get("halfmen")
    if loaded is not None and getattr(loaded, "_fingerprint", None) != fp:
        for name in [m for m in sys.modules if m == "halfmen" or m.startswith("halfmen.")]:
            del sys.modules[name]
    import halfmen
    halfmen._fingerprint = fp


# One visitor at a time: two first loads after a deploy could drop the modules
# out from under each other and crash. The lock lives on `sys` because this
# file runs again, from the top, for everyone.
with sys.__dict__.setdefault("_halfmen_lock", threading.RLock()):
    _fresh_halfmen()

    from halfmen import (adp_board, agenda, config, draftboard, engine, history, lottery,
                         live, minutes, nav, voice, phase, playoff_home, playoffs, playoffs_view, recap, cover,
                         gameday, picklist, picks, pot, remote, rulebook, season, sleeper, slips, stakes, storage,
                         taxi, theme, tradeblock, valueboard)

st.set_page_config(page_title="7½ Men", page_icon="🏈", layout="wide")

LG = config.league_id()
SEASON = config.season()
DEFAULT_VIEW = config.me()


def _viewer() -> str:
    """Whose team the 'your' views show.

    Lives in the query string rather than session state so a manager can
    bookmark their own team and land on it, and so a link shared in the group
    chat opens on whatever the sender was looking at.
    """
    want = st.query_params.get("team")
    want = str(want[0] if isinstance(want, list) else want or "")
    return want if want in config.managers() else DEFAULT_VIEW
FIRST = config.is_first_season()
# The full season a manager can spend FAAB across: regular season plus the
# Chase bracket, since the bracket teams are still making claims.
WEEKS = int(config.league()["regular_season_weeks"]) + len(config.league()["chase_weeks"])


def draw_unlocked() -> bool:
    """Whether this browser may operate the draw.

    Only the controls are gated. Everyone else still sees the board, the hat and
    each envelope as it opens - which is the point of running it live - they
    just cannot re-draw it or rewind the reveal from their phone.

    Session-only on purpose: re-drawing the lottery is destructive, so that one
    should not survive a link being pasted into the group chat. The draft room
    uses `room_unlocked` instead, which does.
    """
    if not config.draw_password():
        return True
    return bool(st.session_state.get("draw_unlocked"))


def room_token() -> str:
    """A short stand-in for the password, safe to carry in a URL."""
    pw = config.draw_password()
    return hashlib.sha1(("room:" + pw).encode()).hexdigest()[:10] if pw else ""


def room_unlocked() -> bool:
    """Whether this browser may enter picks.

    The draft room is the one place the unlock has to survive a full page load:
    voice navigates the page to hand its transcript back, and a new page is a
    new Streamlit session with an empty session_state - so a session-only flag
    asked for the password after every single spoken pick.

    So the room carries a token in the URL instead. It is a hash rather than the
    password, but be clear about what that buys: anyone with the link can run
    the board. That is the same speed bump as before, except it now travels, and
    it deliberately does NOT unlock the lottery draw.
    """
    if not config.draw_password():
        return True
    if st.session_state.get("room_unlocked"):
        return True
    return _qp("k") == room_token()


def room_lock_ui() -> bool:
    if room_unlocked():
        return True
    c1, c2 = st.columns([2, 3])
    with c1:
        pw = st.text_input("Commissioner", type="password",
                           placeholder="password to run the board",
                           label_visibility="collapsed", key="room_pw")
        if pw:
            if pw == config.draw_password():
                st.session_state["room_unlocked"] = True
                st.query_params["k"] = room_token()
                st.rerun()
            else:
                st.markdown('<div class="tiny" style="color:var(--bad)">Not that one.</div>',
                            unsafe_allow_html=True)
    with c2:
        st.markdown('<div class="tiny">Watching only. The board fills in here for everybody as '
                    'picks go in &mdash; you just cannot enter them.</div>',
                    unsafe_allow_html=True)
    return False


def draw_lock_ui(placeholder: str = "password to run the draw",
                 note: str = ("Watching only. The board and every envelope update here as the "
                              "commissioner opens them &mdash; you just cannot re-draw or "
                              "rewind it.")) -> bool:
    """Renders the unlock control and returns whether we are unlocked."""
    if draw_unlocked():
        return True
    c1, c2 = st.columns([2, 3])
    with c1:
        pw = st.text_input("Commissioner", type="password",
                           placeholder=placeholder,
                           label_visibility="collapsed", key="draw_pw")
        if pw:
            if pw == config.draw_password():
                st.session_state["draw_unlocked"] = True
                st.rerun()
            else:
                st.markdown('<div class="tiny" style="color:var(--bad)">Not that one.</div>',
                            unsafe_allow_html=True)
    with c2:
        st.markdown('<div class="tiny">%s</div>' % note, unsafe_allow_html=True)
    return False


def storage_note(check: bool = False) -> None:
    """Whether what you are about to type in will still be here tomorrow.

    Streamlit Cloud deletes the container's disk on every reboot, so this is not
    a detail worth hiding. `check` adds a button that actually tries it, because
    a token can be present and expired, present and scoped to the wrong
    repository, or the whole secrets file can have failed to parse - and none of
    those are visible from config alone.
    """
    if remote.enabled():
        st.markdown('<div class="tiny" style="margin-top:8px">Saved to the league data '
                    'branch &mdash; this survives a reboot or a redeploy.</div>',
                    unsafe_allow_html=True)
    else:
        st.markdown('<div class="tiny" style="margin-top:8px;color:var(--warn)">Saved to '
                    'this container only. Set <code>github_token</code> in the app secrets '
                    'to make it durable &mdash; otherwise a Streamlit reboot wipes it.</div>',
                    unsafe_allow_html=True)
    if not check:
        return
    if st.button("Test the connection", key="probe_%s" % st.session_state.get("_probe_n", 0)):
        # Streamlit Cloud can re-run app.py while keeping an already-imported
        # module in memory, so new code calls into an old module. This button is
        # the one people press when something is ALREADY wrong; it must not add
        # a red traceback to the pile. Name the condition instead.
        run = getattr(remote, "probe", None)
        if run is None:
            st.markdown(
                '<div class="banner" style="margin-top:8px;border-color:var(--warn);'
                'color:var(--warn)"><b>The app is running old code.</b> Streamlit Cloud '
                're-ran this page against a stale copy of the storage module. Reboot app '
                'from the Cloud menu &mdash; the storage itself is fine, this check just '
                'is not there yet.</div>', unsafe_allow_html=True)
            return
        with st.spinner("Writing to the data branch and reading it back\u2026"):
            got = run()
        st.markdown(
            '<div class="banner" style="margin-top:8px;border-color:%s;color:%s">'
            '<b>%s</b> %s</div>' % (
                "var(--acc)" if got["ok"] else "var(--bad)",
                "var(--ink)" if got["ok"] else "var(--bad)",
                "Durable." if got["ok"] else "Not durable.", esc(got["detail"])),
            unsafe_allow_html=True)


def first_draw() -> dict:
    """The season-one draw, from disk. Falls back to this session only if the
    file is unreadable, so every manager sees the same order rather than only
    whoever pressed the button."""
    try:
        saved = storage.load_draw(SEASON)
    except Exception:
        saved = {}
    return saved or st.session_state.get("first_draw") or {}


def filed_slips(year: int) -> dict:
    """owner_id -> the slip he filed for `year`'s draft. A team that filed and
    keeps nobody is in here; one that has not filed is not."""
    try:
        return storage.teams(storage.load(year))
    except Exception:
        return {}


def slips_open_to_all(year: int) -> bool:
    """Whether every team's keepers may be shown. Until they lock, a page shows
    the keepers of the team it is being viewed as, and who else has filed."""
    try:
        return slips.locked(year, storage.load(year))
    except Exception:
        return False


def filed_line(year: int) -> str:
    done = filed_slips(year)
    waiting = [esc(_first(o)) for o in owner_ids() if o not in done]
    return "%d of %d teams have filed keepers.%s" % (
        len(owner_ids()) - len(waiting), len(owner_ids()),
        " Not yet: %s." % ", ".join(waiting) if waiting else "")


def next_draft_year() -> int:
    """The draft still to come, which is the one a slip or a pick is for now.
    SEASON's own until it has been held, then the one after it."""
    now = _phase()
    if config.one_draft(SEASON) and now in ("pre_season", "keepers_open"):
        room = _room(SEASON)
        return SEASON + 1 if room and room.board().done else SEASON
    spent = now in ("pre_season", "in_season", "offseason") or (
        now == "keepers_open" and _draft_done("veteran"))
    return SEASON + 1 if spent else SEASON


# ---------------------------------------------------------------------------
# data loading (cached; every Sleeper read is disk-cached underneath too)
# ---------------------------------------------------------------------------

@st.cache_data(ttl=900, show_spinner=False)
def league_state() -> dict:
    lg = sleeper.get_league(LG)
    rosters = sleeper.get_rosters(LG)
    users = sleeper.get_users(LG)
    drafts = sleeper.get_drafts(LG)
    return {"league": lg, "rosters": rosters, "users": users, "drafts": drafts}


@st.cache_data(ttl=3600, show_spinner=False)
def players_map() -> dict:
    try:
        return sleeper.get_players()
    except Exception:
        return {}


def player_data_warning() -> None:
    """Say so when the player map is missing, rather than degrading quietly.

    It is a 15MB file, gitignored because it has no business in the repo, so a
    fresh container has to fetch the whole thing from Sleeper before anything
    that needs a position, a team or an age can work. Nearly every board here
    depends on it, and every one of them swallows the failure and carries on
    with an empty dict - which is how three managers came to be accused of
    stashing illegal players when the only thing wrong was a slow download.
    """
    if players_map():
        return
    st.markdown(
        '<div class="banner" style="border-color:var(--warn)"><b>Player data is still '
        'loading.</b> The full NFL player file is ~15MB and this container has not finished '
        'fetching it from Sleeper. Positions, ages and anything derived from them will be '
        'blank or missing until it lands &mdash; give it a moment and refresh. Nothing is '
        'broken and nothing you see is a rule.</div>', unsafe_allow_html=True)


@st.cache_data(ttl=900, show_spinner=False)
def _value_data():
    try:
        rows = valueboard.rows(LG, SEASON)
    except Exception:
        rows = []
    return rows, engine.value_curve()


def value_rows() -> List[dict]:
    """Every rostered player, priced. Cheap to call before the draft - the
    module bails on an empty league before touching the 5MB player map.

    Also (re)installs the keeper-value curve rows() built. The rows come out of
    Streamlit's cache, which skips rows() entirely - so without this, a fresh
    process (or reloaded engine) would price every other screen in rounds."""
    rows, curve = _value_data()
    engine.set_value_curve(curve)
    return rows


def esc(s) -> str:
    return html.escape(str(s if s is not None else ""))


def ordinal(n: int) -> str:
    n = int(n)
    if 11 <= (n % 100) <= 13:
        return "%dth" % n
    return "%d%s" % (n, {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th"))


def owner_ids() -> List[str]:
    return list(config.managers().keys())


def who(owner_id: str) -> str:
    return config.manager_name(owner_id)


def team_of(owner_id: str) -> str:
    return config.team_name(owner_id)


# ---------------------------------------------------------------------------
# chrome
# ---------------------------------------------------------------------------

state = league_state()
lg = state["league"] or {}

# No sidebar and one theme: the masthead sits alone at the top, the way the
# Floodlight mock has it.
theme.inject()

# The masthead is a full-bleed band now, so it cannot live inside a column -
# a column would clip it to three fifths of the page and leave the band
# stopping in mid-air.
VIEW = _viewer()


def _initials(owner_id: str) -> str:
    parts = who(owner_id).split()
    return (parts[0][0] + (parts[-1][0] if len(parts) > 1 else parts[0][1:2])).upper() if parts else "?"


def _stamp(f: Path) -> int:
    """A file's mtime: part of the image caches' key, so a new photo shows the
    moment it's deployed (Streamlit Cloud keeps the process, and its cache,
    across a push)."""
    try:
        return f.stat().st_mtime_ns
    except OSError:
        return 0


@st.cache_data(show_spinner=False, max_entries=400)
def _data_uri(path: str, mime: str, stamp: int):
    import base64
    f = Path(path)
    return f"data:{mime};base64," + base64.b64encode(f.read_bytes()).decode() if f.exists() else None


def _mgr_photo(owner, tone: str = ""):
    """A manager's photo as a data URI, or None when there isn't one.

    assets/managers/<sleeper id>.jpg is the natural-colour shot the circles
    use. `_g` and `_r` are background-free cutouts (transparent WebP) that
    sit straight on a coloured band: _g for the side being looked at, _r for
    the opponent. Ported from the Kreeper League - the photos are the one
    thing in this port that can't be written, only taken.
    """
    ext, mime = ("webp", "image/webp") if tone else ("jpg", "image/jpeg")
    f = Path(__file__).parent / "assets" / "managers" / f"{owner}{'_' + tone if tone else ''}.{ext}"
    return _data_uri(str(f), mime, _stamp(f))


def _mgr_face(owner, cls: str = "") -> str:
    """The manager's circle: their photo, or their initials until there is one."""
    src = _mgr_photo(str(owner)) if owner else None
    inner = f'<img src="{src}" alt="">' if src else _initials(owner) if owner else "?"
    return f'<i class="mf{" " + cls if cls else ""}{"" if src else " ini"}">{inner}</i>'


def _first(owner) -> str:
    return (who(owner).split() or ["?"])[0]


# Whose phone it is: a chip on the masthead opens a team dropdown (built into
# the bottom bar's sheets, see nav.me_sheet_html). The choice rides in ?team= on
# every link, and the browser remembers it so a bookmark or a fresh tab comes
# back to the same team (render_bottom_bar). Replaces the "Viewing as" select
# that sat under the masthead.
def _week_line() -> str:
    """Where the season is right now, "" outside it or if Sleeper is down."""
    try:
        return playoff_home.week_line(playoff_home.nfl_week(), *playoff_home.playoff_window(LG))
    except Exception:          # noqa: BLE001
        return ""


theme.masthead("%d \u00b7 %s" % (SEASON, _week_line() or ("season one" if FIRST else "offseason")),
               '<span class="mechip" role="button" tabindex="0" aria-expanded="false" data-toggle="hb-sheet-me">'
               '%s<b>%s</b><svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" '
               'stroke-linecap="round" stroke-linejoin="round"><path d="M4 6l4 4 4-4"/></svg></span>' % (
                   _mgr_face(VIEW), esc(team_of(VIEW))))

# ---------------------------------------------------------------------------
# navigation
#
# Routed entirely through ?p=&g=&t=, so any page can be linked to. Which pages
# there are, which tab of the bottom bar holds each, and where retired links go
# are all in halfmen/nav.py. The router never writes st.query_params: that would
# add a history entry, so nav.js corrects an old address in place instead.
# ---------------------------------------------------------------------------

def _qp(key: str, default: str = "") -> str:
    v = st.query_params.get(key)
    return str(v[0] if isinstance(v, list) else (v or default))


PAGE_KEY, OLD_KEY = nav.resolve(_qp("p"), _qp("g"), _qp("t"), FIRST)
PAGE, GROUP, LEAF = (PAGE_KEY.split("/") + [None, None])[:3]


# ---------------------------------------------------------------------------
# shared pieces
# ---------------------------------------------------------------------------

def glance(cards: List[dict]) -> None:
    """A row of liquid bowls. Label and value live inside the bowl, the sentence
    that explains them sits underneath."""
    cells = "".join(
        '<div class="gl">%s<div class="s">%s</div></div>' % (
            theme.liquid(c["pct"], c["color"], c["big"], c.get("label", "")),
            c.get("note", ""))
        for c in cards)
    st.markdown('<div class="glance">%s</div>' % cells, unsafe_allow_html=True)


def contract_card(p) -> str:
    """One player's clock and price.

    The left rail encodes state rather than decorating: red for a player at the
    wall, gold for a franchise tag, lime for a keeper carrying real surplus.
    """
    sur = p.surplus
    rail = ("wall" if not p.eligible else
            "fr" if p.kind == "franchise" else
            "pick" if (sur or 0) >= 3 else "")

    chips = []
    if p.kind == "taxi":
        chips.append('<span class="chip mag">Taxi</span>')
    elif p.kind == "rookie":
        chips.append('<span class="chip mag">Rookie keeper</span>')
    elif p.kind == "franchise":
        chips.append('<span class="chip solid">Franchise</span>')
    elif not p.eligible:
        chips.append('<span class="chip bad">Year %d &mdash; wall</span>' % p.year)
    else:
        chips.append('<span class="chip">Year %d of %d</span>' % (
            p.year, int(config.keeper_rules()["max_years"])))
    if p.from_rookie_draft:
        chips.append('<span class="chip acc">Rookie-draft R%d</span>' % engine.rookie_draft_premium())
    if p.adp_round:
        chips.append('<span class="chip">%d ADP R%d</span>' % (config.season() + 1, p.adp_round))
    if p.bumped:
        chips.append('<span class="chip warn">Bumped from R%d</span>' % p.base_round)
    if sur is not None:
        chips.append('<span class="chip %s">%s keeper value</span>' % (
            "good" if sur > 0 else "bad" if sur < 0 else "", theme.signed(sur)))

    price = ('<div class="rd">R%d</div><div class="sub">cost</div>' % p.final_round
             if p.final_round else
             '<div class="rd">Free</div><div class="sub">no pick</div>' if p.kind == "taxi"
             else '<div class="rd">&mdash;</div><div class="sub">no price</div>')

    face = ('<img class="cface" src="https://sleepercdn.com/content/nfl/players/thumb/%s.jpg" alt="" '
            'onerror="this.style.visibility=\'hidden\'">' % esc(p.player_id)) if getattr(p, "player_id", None) else ""
    return ('<div class="contract %s">' + face + '<div class="who">'
            '<div class="nm">%s</div><div class="meta">%s</div>'
            '<div style="margin-top:9px">%s</div>'
            '<div class="tags2">%s</div>%s</div>'
            '<div class="price">%s</div></div>') % (
        rail, esc(p.name), esc(p.position),
        "" if p.kind == "taxi" else
        theme.pips(p.year, franchise=(p.kind == "franchise"), rookie=(p.kind == "rookie")),
        "".join(chips),
        ('<div class="tiny" style="margin-top:8px">%s</div>' % esc(p.reason)) if p.reason else "",
        price)


def ledger_table(headers: List[str], rows: List[List[str]], me_row: int = None) -> None:
    head = "".join("<th>%s</th>" % h for h in headers)
    body = ""
    for i, r in enumerate(rows):
        cls = ' class="me"' if me_row is not None and i == me_row else ""
        body += "<tr%s>%s</tr>" % (cls, "".join("<td>%s</td>" % c for c in r))
    st.markdown('<div class="scroller"><table class="ledger"><thead><tr>%s</tr></thead>'
                '<tbody>%s</tbody></table></div>' % (head, body), unsafe_allow_html=True)


RULES_LEDGER = [
    ("Keepers", "Five: three regular, two rookie. No position caps."),
    ("The price climbs", "Year 1 the round you drafted him in. Year 2 that minus three, or ADP "
                         "if it is kinder \u2014 but never later than his draft round. Year 3 "
                         "ADP, no choice. Year 4 is the wall."),
    ("Franchise tag", "One player, years four and five, frozen at the most expensive round you "
                      "have ever paid for him. Gone after year five. It still uses a keeper slot."),
    ("Rookie keepers", "Any NFL rookie you <b>drafted</b> — rookie draft or veteran draft, not a "
                       "waiver pickup. Costs your last picks, no clock, yours for his career. "
                       "Trade him and he becomes a regular keeper at his original draft round "
                       "with the clock back at year one. Drop him and whoever claims him "
                       "gets a regular keeper too, at the price he already carried."),
    ("Owning the pick", "A keeper lands on a round you actually hold. If it is gone he bumps to "
                        "the next-earliest round you own. Each keeper uses one pick, so two can cost the "
                        "same round only if you own two picks in it. The price travels with the player on a "
                        "trade — an R7 keeper is an R7 again for an owner who has their R7."),
    ("Taxi", "Two slots, two-year clocks, any rookie you drafted. Declared before the first "
             "kickoff and locked after it. Never startable. Promotion is permanent. Traded while on "
             "taxi, he keeps his rookie status and his years with the new team."),
    ("The pot", "FAAB you SPEND comes due. The first $%d goes to the Chase-bracket winner and "
                "everything above it is split between the top three and him." % pot.cap_amount()[0]),
    ("The lottery", "One drum from %d, on final standing: playoff teams by finish, Chase teams "
                    "by Chase finish, so winning the Chase costs you balls. The two that lose in Chase "
                    "round 1 finish 7th and 8th by regular season, not by playing each other. Champion always at the "
                    "floor. It picks a selection order, not a slot. No first choice two years "
                    "running." % int(config.lottery_rules().get("single_drum_from", 2027))),
]


# ---------------------------------------------------------------------------
# HOME
# ---------------------------------------------------------------------------

_HISTORY = []          # this file runs top to bottom per page load, so this lasts one


def page_history():
    """history.build once per page load. my_situation is asked about every
    manager on some pages, and rebuilding the league's history each time shows."""
    if not _HISTORY:
        _HISTORY.append(history.build(LG))
    return _HISTORY[0]


def my_situation(view: str) -> dict:
    """Everything the Home card needs about one team, in whatever state the
    season is actually in.

    Written to degrade rather than lie. Before the draft there is no record, no
    spend and no keeper worth anything, so the card reports the things that ARE
    settled - your two selection slots, an untouched budget, an empty bay -
    instead of printing four zeros and pretending they mean something.
    """
    out = {"record": None, "place": None, "played": 0, "faab_left": None, "owed": None,
           "best": None, "worst": None, "taxi": None, "slots": {}, "kept": 0,
           "rostered": 0}

    rosters = state["rosters"] or []
    r = next((x for x in rosters if str(x.get("owner_id")) == str(view)), None)
    if r:
        out["rostered"] = len(r.get("players") or [])
        st_ = r.get("settings") or {}
        w, l, t = (int(st_.get("wins", 0)), int(st_.get("losses", 0)),
                   int(st_.get("ties", 0)))
        if w or l or t:
            out["record"] = "%d\u2013%d%s" % (w, l, ("\u2013%d" % t) if t else "")
            out["played"] = w + l + t
            # Wins first, points for as the tiebreak - the same order Sleeper
            # shows, so the card never disagrees with the app they play on.
            def rank_key(x):
                sx = x.get("settings") or {}
                return (-int(sx.get("wins", 0)),
                        -(float(sx.get("fpts", 0)) + float(sx.get("fpts_decimal", 0)) / 100))
            ranked = sorted(rosters, key=rank_key)
            for i, x in enumerate(ranked):
                if str(x.get("owner_id")) == str(view):
                    out["place"] = i + 1
        budget = int(config.faab_rules()["budget"])
        left = st_.get("waiver_budget_used")
        if left is not None:
            out["faab_left"] = max(0, budget - int(left))
            out["owed"] = out["faab_left"]

    d = first_draw()
    for kind in ("rookie", "veteran"):
        order = d.get(kind) or []
        if str(view) in [str(o) for o in order]:
            out["slots"][kind] = [str(o) for o in order].index(str(view)) + 1

    mine = [x for x in value_rows() if str(x["owner_id"]) == str(view)]
    # Measured on SURPLUS - price against market - which is the same basis the
    # league-wide block on this page uses. Two definitions of "best contract"
    # on one screen is worse than either of them.
    #
    # That comparison only became meaningful once a keeper price stopped being
    # derived FROM adp. It used to be the cheaper of draft round and market, so
    # the two numbers were the same by construction and the gap was
    # structurally zero. The price is the draft round now, so they are
    # independent and the gap is real.
    priced = [x for x in mine if x.get("eligible") and x.get("cost")
              and x.get("surplus") is not None]
    if priced:
        out["best"] = max(priced, key=lambda x: x["surplus"])
        out["worst"] = min(priced, key=lambda x: x["surplus"])
    slip = filed_slips(next_draft_year()).get(str(view))
    out["filed"] = slip is not None
    out["kept"] = len((slip or {}).get("entries") or [])

    try:
        bay = taxi.build(LG, SEASON, page_history()).get(str(view))
    except Exception:
        bay = None
    if bay:
        out["taxi"] = bay
    return out


def meter(label: str, value: str, note: str, *, pct: float = None, pips=None,
          color: str = "var(--acc)", off: bool = False) -> str:
    """One fraction, drawn. Everything on this card is n-of-something, so the
    denominator is shown rather than left to be worked out."""
    if pips is not None:
        gauge = '<div class="pips">%s</div>' % "".join(
            '<span class="pip"%s></span>' % (
                ' style="background:%s;border-color:%s"' % (c, c) if c else "")
            for c in pips)
    else:
        gauge = ('<div class="track"><div class="fill" style="width:%.0f%%;background:%s">'
                 '</div></div>' % (max(0.0, min(1.0, pct or 0)) * 100, color))
    return ('<div class="m"><div class="t"><div class="k">%s</div>'
            '<div class="val%s"%s>%s</div></div><div class="n">%s</div>%s</div>' % (
                esc(label), " off" if off else "",
                "" if off else ' style="color:%s"' % color, value, note, gauge))


def band_numbers(sit: dict) -> tuple:
    """The two numbers at the top, and the caption under them.

    Two rather than one on purpose: a single figure leaves dead air beside it,
    and before the season starts a lone em-dash in an empty band reads as broken
    rather than as "not yet". There is always an honest pair.
    """
    weeks = int(config.league()["regular_season_weeks"])
    n = len(owner_ids())

    if sit["record"]:
        # Not "9 of 14 played" - the caption under the band already says that.
        # Whether you are in the bracket is the thing the record is actually for.
        cut = int(config.league()["playoff_teams"])
        where = ("in the playoff bracket" if sit["place"] and sit["place"] <= cut
                 else "outside the top %d" % cut if sit["place"] else "")
        left = ("Record", sit["record"], where, False)
        right = ("Standing", ordinal(sit["place"]) if sit["place"] else "\u2014",
                 "of %d &mdash; <b>final standing sets your veteran balls</b>" % n, True)
        played = sit["played"]
        cap = ("Week %d" % played, "%d to play" % max(0, weeks - played))
        return left, right, cap, (played / float(weeks) if weeks else 0)

    # Nothing played yet. The draft is done, so the two numbers are the two
    # things that ARE settled going into week 1 - what you can spend, and what
    # you are holding. This used to show your rookie-draft and veteran-draft
    # selection slots, which stopped meaning anything the moment the boards
    # were full.
    budget = int(config.faab_rules()["budget"])
    left = ("FAAB", "$%d" % (budget if sit["faab_left"] is None else sit["faab_left"]),
            "to spend all season &mdash; <b>every dollar you bid, you owe</b>", False)
    held = sit.get("rostered") or 0
    tx = len(sit["taxi"].pods) if sit["taxi"] else 0
    right = ("Rostered", str(held) if held else "\u2014",
             "%d active + %d on taxi" % (max(0, held - tx), tx) if held
             else "nobody rostered yet", True)
    return left, right, ("Week 1", "%d to play" % weeks), 0


def my_card(view: str) -> None:
    """Your team, on the way in.

    The one screen a manager opens from a phone in week 6 should answer "where
    do I stand and what is it costing me" without a tap. One object rather than
    a strip of tiles plus a loose table: header, the two numbers that matter,
    three meters, contracts in the footer.
    """
    sit = my_situation(view)
    budget = int(config.faab_rules()["budget"])
    total_keepers = int(config.keeper_rules()["total"])
    slots = int(config.taxi_rules()["slots"])
    taxi_used = len(sit["taxi"].pods) if sit["taxi"] else 0
    expiring = len(sit["taxi"].expiring) if sit["taxi"] else 0
    left_faab = budget if sit["faab_left"] is None else sit["faab_left"]

    theme.bar("Your team", "")

    (lk, lv, ln, _), (rk, rv, rn, _), (cap_l, cap_r), progress = band_numbers(sit)
    # The accent is reserved for a place that is worth something. Eighth of
    # eight lit up in the brand colour reads as congratulation.
    in_bracket = bool(sit["place"] and sit["place"] <= int(config.league()["playoff_teams"]))
    status = (("%s of %d" % (ordinal(sit["place"]), len(owner_ids())), not in_bracket)
              if sit["place"] else
              ("nothing played yet", True))

    parts = ['<div class="tcard">']
    parts.append(
        '<div class="head%s"><div class="nm"><small>Your team</small>%s</div>'
        '<div class="st%s">%s</div></div>' % (
            "" if in_bracket else " quiet", esc(team_of(view)),
            " off" if status[1] else "", esc(status[0])))

    parts.append(
        '<div class="band"><div class="row">'
        '<div class="half"><div class="k">%s</div><div class="v">%s</div>'
        '<div class="n">%s</div></div>'
        '<div class="div"></div>'
        '<div class="half mut"><div class="k">%s</div><div class="v">%s</div>'
        '<div class="n">%s</div></div></div>'
        '<div class="season">%s</div>'
        '<div class="cap"><span>%s</span><span>%s</span></div></div>' % (
            esc(lk), lv, ln, esc(rk), rv, rn,
            '<i style="width:%.0f%%"></i>' % (progress * 100) if progress else "",
            esc(cap_l), esc(cap_r)))

    parts.append('<div class="meters">')
    parts.append(meter(
        "FAAB left", "$%d" % left_faab,
        ("nothing bid, nothing owed" if left_faab == budget else
         "$%d spent &mdash; that is what you owe" % (budget - left_faab) if left_faab else
         "spent out &mdash; you owe the full $%d" % budget),
        pct=left_faab / float(budget),
        color="var(--good)" if left_faab == budget else "var(--warn)",
        off=left_faab == budget))
    parts.append(meter(
        "Keepers in", "%d<small>/%d</small>" % (sit["kept"], total_keepers),
        "keeping nobody" if sit["filed"] and not sit["kept"] else "on your slip",
        pips=["var(--acc2)" if i < sit["kept"] else None for i in range(total_keepers)],
        color="var(--acc2)", off=not sit["kept"]))
    # An expiring pod is coloured apart: "2 of 2" and "2 of 2 with a decision to
    # make" must not look identical.
    # Before kickoff the only thing that matters about this meter is how long
    # is left to fill it: after the lock an empty slot stays empty all season.
    dl = season.taxi_deadline()
    if dl and not dl["locked"]:
        taxi_note = ("locks %s &mdash; <b>%d day%s</b>" % (
            dl["label"], dl["days_left"], "" if dl["days_left"] == 1 else "s")
            if taxi_used < slots else "locks %s" % dl["label"])
    elif expiring:
        taxi_note = "%d pod%s expiring" % (expiring, "" if expiring == 1 else "s")
    else:
        taxi_note = "locked for the season" if dl else (
            "bay is empty" if not taxi_used else "no decisions due")
    parts.append(meter(
        "On taxi", "%d<small>/%d</small>" % (taxi_used, slots), taxi_note,
        pips=[("var(--warn)" if i >= taxi_used - expiring else "var(--good)")
              if i < taxi_used else None for i in range(slots)],
        color="var(--warn)" if (dl and not dl["locked"] and taxi_used < slots)
        else "var(--good)", off=not taxi_used))
    parts.append('</div>')

    shown = 0
    for tag, p in (("good", sit["best"]), ("bad", sit["worst"])):
        if not p or (tag == "bad" and p is sit["best"]):
            continue
        shown += 1
        parts.append(
            '<div class="foot"><span class="chip %s">%s contract</span>'
            '<span><b>%s</b> keeps at <span class="mono">R%s</span> against an '
            '<span class="mono">R%s</span> market &mdash; <b>%s</b></span></div>' % (
                tag, "best" if tag == "good" else "worst", esc(p["name"]),
                p["cost"], p["adp"] if p["adp"] else "&mdash;",
                ("%s value" % theme.signed(p["surplus"])) if p["surplus"]
                else "line ball"))
    if not shown:
        parts.append('<div class="foot"><span class="tiny">Contracts appear here once the '
                     'draft has been held.</span></div>')

    if sit["taxi"] and sit["taxi"].squeeze:
        sq = sit["taxi"].squeeze
        parts.append(
            '<div class="foot warn"><span><b>%d incoming rookie%s with nowhere to go.</b> '
            'Your bay is full and %d pod%s expiring &mdash; something has to be promoted, '
            'cut or kept before the draft.</span></div>' % (
                sq, "" if sq == 1 else "s", expiring, "" if expiring == 1 else "s"))

    parts.append('</div>')
    st.markdown("".join(parts), unsafe_allow_html=True)


def _waiting_on(cast: dict, everyone: list) -> str:
    missing = [o for o in everyone if str(o) not in cast]
    if not missing:
        return "All %d in." % len(everyone)
    if len(missing) > 3:
        return "%d of %d voted." % (len(everyone) - len(missing), len(everyone))
    return "Waiting on %s." % esc(", ".join(who(o) for o in missing))


def render_matchups() -> None:
    """This week's fixtures.

    There is no projections feed anywhere in this app - Sleeper returns points
    already scored and the ADP file is season-long. So the edge shown is
    preseason consensus weight and is labelled as that, and anything inside a
    few points is called a coin flip rather than dressed up as 50.2%. Once
    games start the real score replaces it.
    """
    wk = season.current_week()
    games = season.matchups(wk)
    if not games:
        return
    live = any(g["started"] for g in games)
    theme.bar("Week %d" % wk, "live scores" if live
              else "preseason consensus &middot; no games played yet")
    rows = []
    for g in games:
        a, b = g["sides"]
        mine = VIEW in (a["owner_id"], b["owner_id"])
        if live:
            verdict = '<span class="mono">%.1f &ndash; %.1f</span>' % (a["points"], b["points"])
        elif g["too_close"]:
            verdict = '<span class="chip">too close to call</span>'
        else:
            verdict = '<span class="chip good">%s by %.0f%%</span>' % (
                esc(who(g["favourite"]).split()[0]), g["edge"])
        rows.append([
            '<div style="font-weight:%d">%s</div><div class="tiny">%s</div>' % (
                700 if mine else 550, esc(team_of(a["owner_id"])), esc(who(a["owner_id"]))),
            '<div style="font-weight:%d">%s</div><div class="tiny">%s</div>' % (
                700 if mine else 550, esc(team_of(b["owner_id"])), esc(who(b["owner_id"]))),
            verdict,
        ])
    ledger_table(["", "", ""], rows)
    if not live:
        st.markdown(
            '<div class="tiny" style="margin-top:8px">There is no weekly projection feed wired '
            'up, so this is the two rosters weighed against the <b>preseason consensus board</b> '
            '&mdash; not a score and not a win probability. Everyone drafted off the same board, '
            'so most weeks land inside the margin where it says nothing at all.</div>',
            unsafe_allow_html=True)


def render_pot_strip() -> None:
    """The money in one line: the four prizes and your bill, with the detail
    - every bill, the running total, the settlement - one tap away on The Pot.
    It used to carry a row per manager, which was The Pot's own table again."""
    rows = season.standings()
    if not rows:
        return
    cap = int(pot.cap_amount()[0])
    pool = int(config.buy_in() or 0) * len(rows)
    money = _po_money()
    spent, cash = money["pot"], money["cash"]          # the settlement's own numbers: prize + overflow
    prize = {k: int(round(pot.prize(k) or 0)) for k in ("first", "second", "third")}
    extra = lambda place, k: "$%d + $%d" % (prize[k], cash[place] - prize[k]) if cash[place] > prize[k] else ""
    me = next((r for r in rows if r["owner_id"] == VIEW), None)
    cells = [("Winner", "$%d" % cash[1], extra(1, "first")),
             ("Runner-up", "$%d" % cash[2], extra(2, "second")),
             ("Third", "$%d" % cash[3], extra(3, "third")),
             ("The Chase", "$%d" % cash[5],
              ("$%d + $%d" % (cap, cash[5] - cap)) if cash[5] > cap else "of $%d" % cap),
             ("Your bill", "$%d" % (me["spent"] if me else 0),
              ("of $%d" % me["entitlement"]) if me else "")]
    theme.bar("The money", "$%d pool &middot; $%d in the pot" % (pool, spent))
    st.markdown(
        '<div class="mstrip">' + "".join(
            f'<div{" class=me" if k == "Your bill" else ""}><span>{k}</span><b>{v}</b><i>{n}</i></div>'
            for k, v, n in cells)
        + f'<a href="?p=inseason&g=pot&t=pot{_keep()}" target="_self">The Pot &rarr;</a></div>',
        unsafe_allow_html=True)


def render_transactions() -> None:
    """What the league has actually done lately."""
    tx = season.transactions(limit=10)
    theme.bar("Recent moves", "adds, claims and trades")
    if not tx:
        st.markdown(
            '<div class="banner">No moves yet. Claims start landing once waivers run '
            'on Wednesday.</div>', unsafe_allow_html=True)
        return
    rows = []
    for t in tx:
        who_did = ", ".join(esc(who(o)) for o in t["owners"] if o) or "&mdash;"
        moved = []
        for p in t["adds"]:
            moved.append('<span class="chip good">+ %s</span>' % esc(p["name"]))
        for p in t["drops"]:
            moved.append('<span class="chip warn">&minus; %s</span>' % esc(p["name"]))
        rows.append([
            '<div style="font-weight:600">%s</div><div class="tiny">week %d</div>' % (
                esc(t["kind"]), t["week"]),
            who_did,
            " ".join(moved) or "&mdash;",
            ('<span class="mono">$%d</span>' % t["bid"]) if t["bid"] else "",
        ])
    ledger_table(["Move", "Who", "Players", "Bid"], rows)



def _taxi_last(pod) -> str:
    return ("past his last year &mdash; keep or release him" if pod.over
            else f"last year &mdash; keep or release him for {SEASON + 1}")


def render_taxi_league(leaf=None) -> None:
    """Every taxi squad in the league, then yours.

    Same shape as the wire because it answers the same kind of question: what
    is out there, and what am I holding. Sleeper will show you one roster at a
    time and there is no league-wide taxi view in it at all, so an empty slot
    is invisible unless somebody opens eight rosters and counts.

    Eligibility is any rookie you DRAFTED, off either board - the 12th-round
    veteran-draft rookie qualifies exactly as much as the 1.01. So an open slot
    is only worth flagging when the manager is holding a rookie who could fill
    it, which is what the block leads with. From 2027 there is one draft and
    the distinction stops existing.
    """
    rows = season.taxi()
    if not rows:
        st.markdown('<div class="banner">Could not read rosters from Sleeper just now.</div>',
                    unsafe_allow_html=True)
        return
    slots = int(config.taxi_rules()["slots"])
    wasting = [r for r in rows if r["wasting"]]
    filled = sum(r["used"] for r in rows)

    _w = wasting[0] if wasting else None
    st.markdown(_bh("ink", "Taxi · league-wide", f'{filled}<small style="font-size:.5em">/{slots * len(rows)}</small>',
                    "slots used" + (f' — <b>{esc(who(_w["owner_id"]))}</b> has a rookie on the bench who could park for free'
                                    if _w else " — every squad that can be full is full")), unsafe_allow_html=True)
    st.markdown(
        '<div class="banner"><b>Any rookie you drafted is eligible</b> &mdash; off the rookie '
        'draft or the veteran draft, it makes no difference. Taxi sits <em>outside</em> your %d '
        'active spots, so a rookie parked here costs you no bench place and no keeper slot for '
        'two years. Squads are <b>declared before the first game of week one</b> and shut at '
        'kickoff &mdash; no swapping one rookie for another after that, and no shuttling '
        'anybody in and out for a bye. The only way off taxi is to <b>promote</b> him, which '
        'is permanent and costs you a roster spot.</div>' % config.active_roster_size(),
        unsafe_allow_html=True)
    if wasting:
        n = sum(len(r["parkable"]) for r in wasting)
        st.markdown(
            '<div class="banner" style="border-color:var(--bad)">'
            '<b>Declare before the first game kicks off.</b> A slot still empty at kickoff '
            'stays empty for the season &mdash; it is not returned and it cannot be filled '
            'later. <b>%d %s</b> on a bench right now that could be on taxi for free, held by '
            '<b>%s</b>. Every one is an active roster spot being spent on a player the rules '
            'say costs nothing. It has to be done in Sleeper; this page only counts it.</div>'
            % (n, "rookie" if n == 1 else "rookies",
               esc(", ".join(who(r["owner_id"]) for r in wasting))),
            unsafe_allow_html=True)

    body = []
    for r in rows:
        men = "".join(f'<span class="txc">{esc(p["name"])}</span>' for p in r["players"])
        if r["wasting"]:
            men += "".join(f'<span class="txc dash">{esc(p["name"])} on the bench</span>' for p in r["parkable"])
            flag, cls = f'{len(r["parkable"])} could park', " warn"
        elif r["open"]:
            flag, cls = f'{r["open"]} open', ""
        else:
            flag, cls = "full", ""
        body.append(
            f'<div class="tx{" me" if r["owner_id"] == VIEW else ""}{cls}"><div class="tx-n"><b>{esc(who(r["owner_id"]))}</b>'
            f'<span>{esc(team_of(r["owner_id"]))}</span></div><div class="tx-s">{men or "<span class=txc>nobody stashed</span>"}</div>'
            f'<em>{r["used"]}/{r["slots"]}</em><span class="tx-f">{flag}</span></div>')
    st.markdown('<div class="kx">' + "".join(body) + "</div>", unsafe_allow_html=True)

    # Legality. Sleeper gates taxi on NFL experience and nothing else, so it
    # will let someone stash a player they picked up off waivers.
    theme.bar("Legal squads", "Sleeper cannot enforce this rule for us")
    try:
        hist = page_history()
        bays = taxi.build(LG, SEASON, hist)
        flagged = taxi.compliance(bays, hist)
    except Exception:
        bays, flagged = {}, {}
    if flagged:
        st.markdown("".join(
            '<div class="banner" style="border-color:var(--bad);margin-bottom:8px">'
            '<b>%s</b> is stashing %s, %s He has to come off.</div>' % (
                esc(who(o)), esc(p.name),
                "who has used his %d years. Taxi lasts two seasons, counted from the one he was drafted in."
                % int(config.taxi_rules()["years"]) if p.over else
                "who is not an eligible rookie. Taxi is for rookies <b>you drafted</b>, off either board "
                "&mdash; not waiver pickups, not veterans, and not players traded off an active roster.")
            for o, pods in flagged.items() for p in pods), unsafe_allow_html=True)
    else:
        st.markdown(
            '<div class="banner"><b>Every taxi squad is legal.</b> Sleeper polices taxi by a '
            'player&rsquo;s NFL experience &mdash; <code>taxi_allow_vets</code> blocks veterans '
            'and nothing else &mdash; so it would happily let someone stash a player they '
            'picked up off the wire. This is the check that catches it.</div>',
            unsafe_allow_html=True)

    # Your own squad, as slots with clocks on them rather than a table row.
    # The clock is the thing you act on: year two is promote-or-release.
    years = int(config.taxi_rules()["years"])
    mine = bays.get(VIEW) or taxi.Bay(owner_id=VIEW, pods=[])
    slots = int(config.taxi_rules()["slots"])
    theme.bar("Your taxi", "%d of %d filled &middot; %d-year clocks" % (
        len(mine.pods), slots, years))
    pods = []
    for i in range(slots):
        if i < len(mine.pods):
            pod = mine.pods[i]
            last = pod.year >= years
            pods.append(
                f'<div class="kt{" last" if last else ""}">{_ph_img(pod.player_id, "kh-img")}'
                f'<i>slot {i + 1} &middot; year {pod.year} of {years}</i><b>{esc(pod.name)}</b>'
                f'<span>{esc(pod.position)} &middot; '
                + (_taxi_last(pod) if last else "can't start · free of bench · no keeper slot")
                + '</span></div>')
        else:
            pods.append(f'<div class="kt empty"><i>slot {i + 1}</i><b>open</b>'
                        '<span>and it stays empty — squads lock at kickoff</span></div>')
    if slots == 2:
        # Two slots on a turntable - tap to turn it. The clock is what you act
        # on, so each face carries its pips; year two lights amber.
        faces = []
        for i in range(slots):
            if i < len(mine.pods):
                pod = mine.pods[i]
                last = pod.year >= years
                pips = "".join('<u class="%s"></u>' % ("now" if k + 1 == pod.year and last else
                                                      "on" if k + 1 <= pod.year else "")
                               for k in range(years))
                faces.append(
                    f'<div class="txc-p{" last" if last else ""}">{_ph_img(pod.player_id, "txc-h")}'
                    f'<i>slot {i + 1} &middot; year {pod.year} of {years}</i><b>{esc(pod.name)}</b>'
                    f'<div class="pips">{pips}</div>'
                    f'<span>{esc(pod.position)} &middot; '
                    + (_taxi_last(pod) if last else f"can stay through {SEASON + years - pod.year}")
                    + '</span></div>')
            else:
                faces.append(f'<div class="txc-p empty"><i>slot {i + 1}</i><b>Open</b>'
                             '<span>and it stays empty &mdash; squads lock at kickoff</span></div>')
        st.markdown('<div class="kx txc"><div class="txc-stage" tabindex="0" role="button" '
                    'aria-label="Turn to the other taxi slot"><div class="txc-in">'
                    + "".join(faces) + '</div></div><div class="txc-n">Tap the slot to turn the '
                    'table to the other one.</div></div>', unsafe_allow_html=True)
    else:
        st.markdown('<div class="ktray txtray">%s</div>' % "".join(pods), unsafe_allow_html=True)
    st.markdown(
        '<div class="tiny" style="margin-top:8px">Promoting does <b>not</b> cost the '
        'rookie-keeper designation &mdash; he moves from costing nothing to costing a rookie '
        'slot at your last round, with no three-year clock. Promote onto a full roster and '
        'you cut somebody.</div>', unsafe_allow_html=True)


def _drafted_round(r: dict):
    """Which round he actually cost his owner, from this league's own draft.

    The one valuation worth trusting in-season. The ADP board is the preseason
    consensus everyone drafted off, so measuring a player against it in week 6
    just replays August. What he went for in the room is a fact.
    """
    return r.get("drafted_round")


def _dtxt(r: dict) -> str:
    """'drafted R3' / 'undrafted' / 'rookie draft' as plain text for a list row."""
    t = re.sub("<[^>]+>", "", _drafted_cell(r)).strip()
    return t if t in ("undrafted", "rookie draft") else f"drafted {t}"


def _drafted_cell(r: dict) -> str:
    rd = _drafted_round(r)
    if not rd:
        return ('<span class="tiny">rookie draft</span>' if r.get("rookie_draft")
                else '<span class="tiny">undrafted</span>')
    cost = r.get("cost")
    gain = (cost - rd) if cost else 0
    return ('<span class="mono">R%d</span>%s' % (
        rd, (' <span class="surplus %s">%s</span>' % (
            theme.surplus_class(gain), theme.signed(gain))) if gain else ""))


def _contract_flips_html(best: list) -> str:
    """Keeper contracts as flip cards: the price and the gap to market on the
    front, the year-by-year ladder on the back."""
    cards = []
    for r in best:
        if r["kind"] == "rookie":
            tag = "rookie slot"
        elif r.get("from_rookie_draft"):
            tag = "R%d premium" % engine.rookie_draft_premium()
        else:
            tag = "drafted R%d" % r["drafted_round"] if r.get("drafted_round") else "undrafted"
        mkt = "market R%d" % r["adp"] if r["adp"] else "no market price"
        steps = "".join(
            f'<div class="kf-st{" wall" if "wall" in v or "gone" in v else ""}"><span>{k or "after"}</span><b>{v}</b></div>'
            for k, v in _ladder_steps(r))
        cards.append(
            f'<div class="kflip{" me" if r["owner_id"] == VIEW else ""}" tabindex="0" role="button" '
            f'aria-label="Flip {esc(r["name"])}"><div class="kf-in">'
            f'<div class="kf-f"><div class="kf-top">{_ph_img(r["player_id"], "kf-h")}<div><b>{esc(r["name"])}</b>'
            f'<span>{esc(r["position"])} &middot; {tag}</span></div></div>'
            f'<div class="kf-px"><b>R{r["cost"]}</b><em class="{theme.surplus_class(r["surplus"])}">'
            f'{theme.signed(r["surplus"])} &middot; {mkt}</em></div>'
            f'<div class="kf-own">{_mgr_face(r["owner_id"])}{esc(team_of(r["owner_id"]))}</div></div>'
            f'<div class="kf-b"><span>The ladder &middot; {esc(_surname(r["name"]))}</span>{steps}</div>'
            f'</div></div>')
    return '<div class="kx kflips">' + "".join(cards) + '</div>'


def render_power() -> None:
    """Power rankings: what you have done, blended with what you are holding.

    The blend is labelled on the page rather than left implicit. In week 1 it
    is roster strength and says so - a ranking that quietly weighed an unplayed
    record would be roster strength wearing a disguise. Past the crossover
    week it is results only, because by then the season has opinions of its
    own.

    Movement is measured against the PRESEASON strength order, not last week's
    table. That needs no stored history and answers the better question: who is
    doing more than their draft said they would.

    NB: do not %-format this docstring. Streamlit's magic turns a bare
    expression into st.write, and a triple-quoted string followed by a percent
    operator is a BinOp rather than a docstring - it printed this whole
    paragraph onto the Home page above the block.
    """
    rows = season.power()
    if not rows:
        return
    cut = int(config.league()["playoff_teams"])
    # This absorbed the separate standings table. They were two league tables
    # in a row answering nearly the same question, and the record, points and
    # bracket cut are all here - the only thing the old block added was a
    # second ordering of the same eight teams.
    theme.bar("Power rankings", "%s &middot; top %d make the bracket" % (
        season.power_basis(rows), cut))
    top = rows[0]["power"] or 1.0

    body = []
    for r in rows:
        mv = r["moved"]
        if not r["weight"]:
            chip = '<span class="chip">seeded by the draft</span>'
        elif mv > 0:
            chip = '<span class="chip good">&#9650; %d on the draft</span>' % mv
        elif mv < 0:
            chip = '<span class="chip bad">&#9660; %d on the draft</span>' % abs(mv)
        else:
            chip = ""      # "holding its seed" on six rows of eight said nothing
        body.append([
            '<span class="mono" style="font-family:var(--f-display);font-weight:800;'
            'font-size:19px;color:%s">%d</span>' % (
                "var(--acc)" if r["rank"] == 1 else "var(--dim)", r["rank"]),
            '<div style="font-weight:%d">%s</div><div class="tiny">%s</div>' % (
                700 if r["owner_id"] == VIEW else 550,
                esc(team_of(r["owner_id"])), esc(who(r["owner_id"]))),
            '<span class="mono">%s</span>' % r["record"],
            '<span class="mono">%s</span>' % (
                "%.1f" % r["points_for"] if r["results"] else "&mdash;"),
            '<div class="pwr"><span style="width:%d%%"></span></div>'
            '<div class="tiny">%.0f</div>' % (
                int(round(100.0 * r["power"] / top)), r["power"]),
            chip,
        ])
    ledger_table(["", "Team", "W&ndash;L", "PF", "Power", ""], body,
                 me_row=next((i for i, r in enumerate(rows)
                              if r["owner_id"] == VIEW), None))
    st.markdown(
        '<div class="tiny" style="margin-top:6px">The bracket is decided on <b>record</b>, not '
        'on this. Power ranks the eight by form and roster; the top %d by W&ndash;L at the end '
        'of week %d are the ones who actually play for it.</div>' % (
            cut, config.regular_season_weeks()), unsafe_allow_html=True)
    if not rows[0]["weight"]:
        st.markdown(
            '<div class="tiny" style="margin-top:8px">Nothing has been played, so this is '
            '<b>roster strength only</b> &mdash; each team\'s best nine actives against the '
            'consensus board, taxi excluded. Everyone drafted off that same board, so this is '
            'close to ranking the room by draft slot. Records start pulling it apart from week '
            '1 and take over completely by week %d.</div>' % int(season.RESULTS_TAKE_OVER_BY),
            unsafe_allow_html=True)
    else:
        st.markdown(
            '<div class="tiny" style="margin-top:8px">Results are <b>60% win rate, 40% points '
            'for</b> &mdash; win rate alone rewards a soft schedule, points alone ignore that '
            'the league plays games. The arrow is movement against where your draft seeded you, '
            'not against last week.</div>', unsafe_allow_html=True)


def render_taxi_deadline() -> None:
    """The one dated thing on this page.

    Taxi squads lock when the first game kicks off, and the lock runs both
    ways: after it you cannot swap a rookie out, cannot shuttle anybody in to
    cover a bye, and a slot left open stays open for the season. That makes it
    the only decision on the front page with a clock on it, and the clock is
    the part worth printing - a date alone does not tell you it is close.

    Goes quiet once the deadline passes. A countdown to a date in the past is
    noise on every page load for the next four months.
    """
    dl = season.taxi_deadline()
    if not dl or dl["locked"]:
        return
    try:
        rows = season.taxi()
    except Exception:
        rows = []
    mine = next((r for r in rows if r["owner_id"] == VIEW), None)
    waiting = [r for r in rows if r["wasting"]]
    days = dl["days_left"]

    theme.bar("Taxi locks %s" % dl["label"],
              "%d day%s left &middot; declared before the first game" % (
                  days, "" if days == 1 else "s"))

    if mine and mine["wasting"]:
        st.markdown(
            '<div class="banner" style="border-color:var(--bad)">'
            '<b>You have %d rookie%s on your bench that could be on taxi.</b> %s. Taxi sits '
            'outside your %d active spots, so this is a roster place you are spending for '
            'nothing &mdash; and after kickoff the slot cannot be filled at all. It has to be '
            'done in Sleeper.</div>' % (
                len(mine["parkable"]), "" if len(mine["parkable"]) == 1 else "s",
                esc(", ".join(p["name"] for p in mine["parkable"])),
                config.active_roster_size()), unsafe_allow_html=True)
    elif mine and not mine["open"]:
        st.markdown(
            '<div class="banner" style="border-color:var(--good)"><b>Your squad is set.</b> '
            '%s. After %s they are locked in &mdash; the only way off taxi is to promote, '
            'which is permanent.</div>' % (
                esc(", ".join(p["name"] for p in mine["players"])), dl["label"]),
            unsafe_allow_html=True)

    if waiting:
        st.markdown(
            '<div class="tiny" style="margin-top:8px">Still to declare: <b>%s</b>. '
            '%d of %d slots filled across the league.</div>' % (
                esc(", ".join(who(r["owner_id"]) for r in waiting)),
                sum(r["used"] for r in rows), sum(r["slots"] for r in rows)),
            unsafe_allow_html=True)


# ------------------------------------------------------------------ this week
# The Kreeper hub's weekly screens (live matchup card, what to do, Live slot by
# slot, Matchup with start/sit and injury risk), ported. Shims map its names
# onto this app's: whose team = VIEW (always set here), team names via
# team_of, the league via LG.
MANAGERS = config.managers()
LEAGUE = {"sleeper_league_id": LG}


def _team_of(owner_id: str) -> str:
    return team_of(owner_id)


def _two_cell(owner: str, win: bool = False) -> str:
    return (f'<td class="two{" w" if win else ""}"><b>{esc(team_of(owner))}</b>'
            f'<span>{esc(who(owner))}</span></td>')


class _ThemeShim:
    """theme.section_head as this app's section bar."""
    @staticmethod
    def section_head(title_html: str, caption: str = "", page: bool = False) -> str:
        return '<div class="bar">%s<span class="n">%s</span></div>' % (title_html, caption)


# The Draft Room's weekly screens, rebuilt for Kreeper: a live matchup card,
# lineup advice, every matchup slot by slot. These are the only pages that
# know whose phone they're on — see _me(). Everything league-wide stays
# league-wide.
_START_CHIP = '<span class="wchip good">start</span>'
_POSC = {"QB": "#c98fbb", "RB": "#7fd8b4", "WR": "#6aa6f0", "TE": "#f0b357"}


def _me():
    """Whose team this page is about: the viewer chosen in the masthead."""
    return VIEW


def _href_with(**kv) -> str:
    """This page's URL with some params replaced — for links that should
    switch something (the team) without leaving the page."""
    from urllib.parse import urlencode
    q = {k: st.query_params.get(k) for k in st.query_params.keys()}
    q.update({k: v for k, v in kv.items() if v is not None})
    return "?" + urlencode(q)


@st.cache_data(ttl=86400, show_spinner=False)
def get_player_meta() -> dict:
    """{pid: (name, pos, nfl_team)} for every skill-position player."""
    out = {}
    for pid, p in sleeper.get_players().items():
        pos = p.get("position")
        if pos in gameday.SKILL:
            nm = p.get("full_name") or f'{p.get("first_name", "")} {p.get("last_name", "")}'.strip()
            out[str(pid)] = (nm or str(pid), pos, p.get("team") or "")
    return out


@st.cache_data(ttl=86400, show_spinner=False)
def _pos_team_maps():
    meta = get_player_meta()
    return {p: m[1] for p, m in meta.items()}, {p: m[2] for p, m in meta.items()}


def _pname(pid: str) -> str:
    return get_player_meta().get(str(pid), (str(pid), "", ""))[0]


@st.cache_data(ttl=3600, show_spinner=False)
def get_injury_map() -> dict:
    """{pid: (injury_status, practice_participation, body_part)} for every
    flagged lineup-position player, from Sleeper's player blob (refreshed
    daily — Sleeper asks for no more than that)."""
    out = {}
    for pid, p in sleeper.get_players().items():
        if p.get("position") in gameday.LINEUP_POS and (p.get("injury_status") or p.get("practice_participation")):
            out[str(pid)] = (p.get("injury_status"), p.get("practice_participation"), p.get("injury_body_part"))
    return out


def _risk(ctx: dict, pid: str) -> dict:
    """gameday.injury_risk for one player in this week's context, plus the
    evidence behind it for the hover text."""
    pos_of, team_of = _pos_team_maps()
    status, practice, part = get_injury_map().get(str(pid), (None, None, None))
    r = gameday.injury_risk(status, practice, pos_of.get(str(pid), ""),
                            gameday.status(ctx["games"], team_of.get(str(pid), "")))
    r["why"] = " · ".join(x for x in (status, part, f"practice: {practice}" if practice else None) if x)
    return r


def _risk_td(ctx: dict, pid: str) -> str:
    r = _risk(ctx, pid)
    if r["pct"] is None:
        return '<td class="risk"><span class="rkp ok">&mdash;</span></td>'
    lab = f'<i class="w">{r["label"]} </i><i class="q">{r["label"][:1]} </i>' if r["label"] else ""
    tip = r["why"] or "no injury tag — the usual in-game risk for his position"
    return f'<td class="risk" title="{tip}"><span class="rkp {r["level"]}">{lab}{r["pct"]}%</span></td>'


_RISK_NOTE = ("Risk % = the chance a player misses the game or gets hurt in it: his injury tag "
              "(moved by this week's practice report) plus a typical in-game rate for his "
              "position. Projections are discounted by the chance he misses, so an Out player "
              "projects 0. An estimate, not a medical model; tags refresh daily.")


@st.cache_data(ttl=30, show_spinner=False)
def get_week_ctx(week: int) -> dict:
    """Everything the weekly pages need for one week, cached 30s so a page
    refreshing every 30s for eight phones is still one call per source.

    sides: {owner: {mid, starters, players, actual}}; starters are aligned
    to `slots` the way Sleeper stores them. bracket: {owner: his playoff game
    that week}, empty in the regular season."""
    lid = LEAGUE["sleeper_league_id"]
    games = gameday.load_week(SEASON, week)
    live = gameday.any_live(games)
    rows = sleeper.get_matchups(lid, week, ttl=30 if live else 600) or []
    rosters = sleeper.get_rosters(lid)
    rosters = [r for r in rosters if r.get("roster_id") is not None]
    r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in rosters}
    roster_players = {r2o[int(r["roster_id"])]: [str(p) for p in (r.get("players") or [])] for r in rosters}
    slots = [s for s in (sleeper.get_league(lid).get("roster_positions") or [])
             if s not in ("BN", "IR", "TAXI")]
    # The brackets say who plays whom in a playoff week: Sleeper leaves its
    # matchup_ids empty until the round starts.
    bracket = {}
    for g in playoff_home.week_games(_bracket_now(), week):
        bracket[g["a"]] = bracket[g["b"]] = g
    order = list({id(g): g["key"] for g in bracket.values()}.values())
    sides = {}
    for m in rows:
        o = r2o.get(int(m.get("roster_id") or 0))
        mid = order.index(bracket[o]["key"]) if o in bracket else m.get("matchup_id")
        if not o or mid is None:
            continue
        sides[o] = {"owner": o, "mid": mid,
                    "starters": [str(p) for p in (m.get("starters") or [])],
                    "players": [str(p) for p in (m.get("players") or [])] or roster_players.get(o, []),
                    "actual": {str(k): float(v or 0) for k, v in (m.get("players_points") or {}).items()}}
    # Projections are Sleeper's, discounted by each player's chance of missing
    # the game. Sleeper is slow to zero an Out player, and undiscounted the
    # lineup advice told people to START him (Breece Hall, Out, quad).
    proj = dict(gameday.week_projections(SEASON, week))
    for pid, (status, practice, _part) in get_injury_map().items():
        if pid in proj:
            miss = gameday.injury_risk(status, practice, "")["miss"]
            if miss:
                proj[pid] = round(proj[pid] * (1 - miss), 2)
    return {"week": week, "games": games, "live": live, "slots": slots, "sides": sides,
            "proj": proj, "bracket": bracket}


def _play_week() -> int:
    """The week being played, holding on the final's last week once the season
    is over."""
    return min(season.current_week() or 1, playoff_home.playoff_window(LG)[1])


def _bracket_now():
    """The playoff Home's bracket simulation, or None outside the playoffs."""
    try:
        nfl = playoff_home.nfl_week()
        lo, hi = playoff_home.playoff_window(LG)
        return get_playoff_home(min(nfl, hi + 1), nfl) if nfl > lo else None
    except Exception:          # noqa: BLE001 - callers fall back to their regular-season view
        return None


def _outlook(ctx: dict, side: dict, starters=None) -> dict:
    pos_of, team_of = _pos_team_maps()
    return gameday.side_outlook(starters if starters is not None else side["starters"],
                                side["actual"], ctx["proj"], pos_of, team_of, ctx["games"])


def _pairs(ctx: dict, me=None) -> list:
    """[(side_a, side_b)] for every matchup, `me` first and on the left."""
    by_mid = {}
    for s in ctx["sides"].values():
        by_mid.setdefault(s["mid"], []).append(s)
    out = []
    for mid in sorted(by_mid):
        pair = by_mid[mid]
        if len(pair) != 2:
            continue
        a, b = pair
        if b["owner"] == me:
            a, b = b, a
        out.append((a, b))
    out.sort(key=lambda ab: ab[0]["owner"] != me)
    return out


def _wp(a: dict, b: dict) -> float:
    return gameday.win_prob(a["final"], a["sd"], b["final"], b["sd"])


def _game_wp(ctx: dict, sa: dict, a: dict, b: dict) -> float:
    """_wp, or in the playoffs side `sa`'s chance in the whole two-week game
    (the playoff Home's number)."""
    g = ctx["bracket"].get(sa["owner"])
    if not g or g["p_a"] is None:
        return _wp(a, b)
    return (g["p_a"] if g["a"] == sa["owner"] else 100 - g["p_a"]) / 100


def _week_started(ctx: dict) -> bool:
    return any(g.get("state") != "pre" for g in ctx["games"].values())


def _slot_chip(pos: str, slot: str = "") -> str:
    c = _POSC.get(pos, "#8a8a95")
    return f'<span class="wslot" style="--c:{c}">{slot or pos or "&mdash;"}</span>'


def _two_div(owner: str, win: bool = False) -> str:
    return (f'<div class="two{" w" if win else ""}"><b>{_team_of(owner)}</b>'
            f'<span>{config.manager_name(owner)}</span></div>')


_THUMB = "https://sleepercdn.com/content/nfl/players/thumb/{}.jpg"


def _ph_img(pid, cls: str) -> str:
    return (f'<img class="{cls}" src="{_THUMB.format(pid)}" alt="" onerror="this.style.visibility=\'hidden\'">'
            if pid else "")


def _top_pid(ctx: dict, side: dict):
    """The side's best projected starter — the face its scoreboard half wears."""
    ps = [p for p in (side.get("starters") or []) if p and p != "0"]
    return max(ps, key=lambda p: ctx["proj"].get(p, 0.0)) if ps else None


def _rec_of(owner: str) -> str:
    try:
        return str(my_situation(owner).get("record") or "")
    except Exception:  # noqa: BLE001
        return ""


def _hero_html(a: str, b: str, *, pill: str, big_a: float, big_b: float, kicker: str,
               wp: float, sub_a: str, sub_b: str, cells: list, photo_a=None, photo_b=None) -> str:
    """The matchup as a fight poster, the Kreeper League's cover in Bloody
    Sunday: your side crimson, theirs black, the two managers facing off -
    you in the blue duotone, them in crimson, each a square the full height of
    its band at the outer edge, mirrored to face each other and fading out
    before the score, VS on the seam. The best player stands in for anyone
    with no photo. Then four tiles."""
    tiles = "".join(f'<div><span>{k}</span><b class="{c}">{v}</b><i>{s_}</i></div>' for k, v, s_, c in cells)
    ra, rb = _rec_of(a), _rec_of(b)
    ga, gb = _mgr_photo(str(a), "g"), _mgr_photo(str(b), "r")
    ph_a = f'<img class="xb-ph xb-mg" src="{ga}" alt="">' if ga else _ph_img(photo_a, "xb-ph")
    ph_b = f'<img class="xb-ph xb-mg" src="{gb}" alt="">' if gb else _ph_img(photo_b, "xb-ph")
    lab = f"{kicker} · {pill}".replace("&middot;", "·").upper()
    vs = '<span class="xb-vs">VS</span>' if ga and gb else ""
    return (
        f'<div class="kx xb{_intro("xb") if ga and gb else ""}"><div class="xb-s me{" fight" if ga else ""}">{ph_a}<div class="xb-t">'
        f'<span>{_team_of(a)}{" &middot; " + ra if ra else ""}</span><b>{big_a:.1f}</b><i>{sub_a}</i></div></div>'
        f'<div class="xb-m">{vs}<span class="xb-k">{lab}</span><b>{wp * 100:.0f}<sup>%</sup></b><em>win probability</em>'
        f'<div class="xb-bar"><i style="width:{wp * 100:.0f}%"></i></div></div>'
        f'<div class="xb-s op{" fight" if gb else ""}"><div class="xb-t"><span>{_team_of(b)}{" &middot; " + rb if rb else ""}</span>'
        f'<b>{big_b:.1f}</b><i>{sub_b}</i></div>{ph_b}</div></div>'
        f'<div class="kx xb-tiles">{tiles}</div>')


def _bh(tone: str, kick: str, num, line: str, *, photo=None, grid=None) -> str:
    """A page's cover: royal when it wants you to act, black with a gold edge
    when it's telling you where you stand."""
    g = ""
    if grid:
        g = '<div class="bh-grid">' + "".join(f'<div><span>{k}</span><b>{v}</b><i>{s_}</i></div>'
                                              for k, v, s_ in grid) + '</div>'
    ph = _ph_img(photo, "bh-duo") if (photo and not grid) else ""
    return (f'<div class="kx bh {tone}{" has-grid" if grid else ""}"><div class="bh-l"><span class="bh-k">{kick}</span>'
            f'<b class="bh-n">{num}</b><em>{line}</em></div>{g}{ph}</div>')


def _advice(me: str, week: int) -> dict | None:
    """Lineup advice for `me` in `week`, or None if they have no game."""
    ctx = get_week_ctx(week)
    side = ctx["sides"].get(me)
    if not side or not ctx["slots"]:
        return None
    pos_of, team_of = _pos_team_maps()
    locked = {p for p in side["players"]
              if gameday.status(ctx["games"], team_of.get(p, "")) in ("in", "post")}
    adv = gameday.lineup_advice(side["starters"], side["players"], ctx["slots"], ctx["proj"],
                                pos_of, locked=locked)
    adv["byes"] = [p for p in side["players"] if pos_of.get(p) in gameday.SKILL
                   and team_of.get(p) and team_of[p] not in ctx["games"] and ctx["games"]]
    adv["ctx"], adv["side"], adv["week"] = ctx, side, week
    return adv


def _todo_html(me: str, adv: dict) -> str:
    wk = adv["week"]
    cards = []
    for i, o, gain in adv["swaps"][:3]:
        cards.append(("&uarr;", f"Start {_pname(i)}, bench {_pname(o)}",
                      f"Week {wk} &middot; worth <b>+{gain:.1f}</b> to your total.",
                      f"+{gain:.1f}", "points", ""))
    for h in adv["holes"]:
        cards.append(("+", f"No {h} for Week {wk}",
                      "Nobody on your roster can fill it. Claim one before waivers run Wednesday.",
                      "0.0", "projected", "bad"))
    if adv["byes"]:
        cards.append(("&#9650;", f'Week {wk} takes {len(adv["byes"])} of yours',
                      ", ".join(_pname(p) for p in adv["byes"]) + ".",
                      str(len(adv["byes"])), "on bye", "bad"))
    ctx_ = adv["ctx"]
    hurt = [(p, _risk(ctx_, p)) for p in adv["side"]["starters"] if p and p != "0"]
    hurt = sorted(((p, r) for p, r in hurt if r["level"] in ("high", "out")), key=lambda x: -(x[1]["pct"] or 0))
    if hurt:
        cards.append(("+", f'{len(hurt)} starter{"s" if len(hurt) != 1 else ""} at real risk this week',
                      ", ".join(f'{_pname(p)} ({r["label"] or "—"}, {r["pct"]}%)' for p, r in hurt[:3])
                      + ". Line up a backup before he locks.",
                      f'{hurt[0][1]["pct"]}%', "risk", "bad"))
    if not cards:
        cards.append(("&#10003;", f"Your Week {wk} lineup is the best one you have",
                      "Nothing to change.", "", "", "good"))
    html = "".join(
        f'<div class="todo {c}{" hot" if (i == 0 and c != "good") else ""}"><span class="ic">{ic}</span><div><b>{t}</b><span>{s}</span></div>'
        f'<div class="tv"><b>{v}</b><i>{k}</i></div></div>' for i, (ic, t, s, v, k, c) in enumerate(cards))
    left = my_situation(me).get("faab_left")
    if left is not None:
        html += f'<div class="todo-foot">Waivers run Wednesday &middot; <b>${left}</b> FAAB left.</div>'
    return html


def _lineup_rows(ctx: dict, side: dict, *, flag=frozenset(), show_actual=True) -> str:
    """One lineup as one list: slot, face, name and game, a royal-to-gold bar,
    the risk chip and the points. A flagged row (one to bench) turns royal."""
    pos_of, team_of = _pos_team_maps()
    vals = []
    for pid in side["starters"]:
        played = gameday.status(ctx["games"], team_of.get(pid, "")) in ("in", "post")
        vals.append(side["actual"].get(pid, 0.0) if (show_actual and played) else ctx["proj"].get(pid, 0.0))
    mx = max(vals + [1.0])
    rows = []
    for slot, pid, v in zip(ctx["slots"], side["starters"], vals):
        if not pid or pid == "0":
            rows.append(f'<div class="xl swap"><span class="xl-s">{slot}</span><span></span>'
                        '<div class="xl-n"><b>Empty</b><i>nobody in this slot</i></div><div class="xl-b"></div>'
                        '<div class="xl-r"></div><b class="xl-p">0.0</b></div>')
            continue
        tm = team_of.get(pid, "")
        risk = _risk_td(ctx, pid).replace('<td class="risk"', '<div class="xl-r"').replace("</td>", "</div>")
        rows.append(
            f'<div class="xl{" swap" if pid in flag else ""}"><span class="xl-s">{slot}</span>{_ph_img(pid, "xl-f")}'
            f'<div class="xl-n"><b>{_pname(pid)}</b><i>{tm} &middot; {gameday.game_label(ctx["games"], tm)}</i></div>'
            f'<div class="xl-b"><i style="width:{100 * v / mx:.0f}%"></i></div>{risk}'
            f'<b class="xl-p">{v:.1f}</b></div>')
    return '<div class="kx xl-wrap">' + "".join(rows) + "</div>"


def _picker_html(compact: bool = False) -> str:
    me = _me()
    cards = "".join(
        f'<a class="tp{" on" if o == me else ""}" '
        f'href="{_href_with(team=o)}" target="_self">'
        f'<b>{m.get("team") or m["name"]}</b><em>{m["name"]}</em></a>'
        for o, m in MANAGERS.items())
    blurb = ("It decides whose matchup and lineup lead Home and the This Week pages. "
             "Asked once, remembered on this device; switch any time from the masthead. "
             "Everything league-wide stays league-wide.")
    return (f'<div class="card picker"><div class="weyebrow">{"Make it yours" if compact else "This device"}</div>'
            f'<h3>Which team is yours?</h3><p>{blurb}</p><div class="tpgrid">{cards}</div></div>')


def render_team_picker() -> None:
    st.markdown(_picker_html(), unsafe_allow_html=True)


def _need_me(what: str):
    """The current owner, or render the picker and return None."""
    me = _me()
    if me is None:
        st.caption(f"{what} is about your team — pick it once and this device remembers.")
        st.markdown(_picker_html(compact=True), unsafe_allow_html=True)
    return me


def _render_home_my_week(me: str, cur: int) -> None:
    """Home's top: your live matchup, what to do, and your lineup."""
    ctx = get_week_ctx(cur)
    _remember_week(ctx)
    pair = next((ab for ab in _pairs(ctx, me) if ab[0]["owner"] == me), None)
    if pair:
        a, b = (_outlook(ctx, s) for s in pair)
        started = _week_started(ctx)
        done = gameday.week_complete(ctx["games"])
        aw = gameday.advice_week(cur, ctx["games"])
        adv = _advice(me, aw)
        _sit = my_situation(me)
        rec = ({"wins": _sit["record"], "losses": None, "rank": _sit["place"]}
               if _sit.get("record") else None)
        lineup_cell = (("Week %d lineup" % aw,
                        (f'{len(adv["swaps"])} change{"s" if len(adv["swaps"]) != 1 else ""}'
                         + (f' + {len(adv["holes"])} hole' if adv["holes"] else "")),
                        f'worth +{adv["best_total"] - adv["set_total"]:.1f} pts',
                        "amber" if adv["swaps"] or adv["holes"] else "good") if adv else
                       ("Lineup", "&mdash;", "no game that week", ""))
        st.markdown(_hero_html(
            me, pair[1]["owner"], photo_a=_top_pid(ctx, pair[0]), photo_b=_top_pid(ctx, pair[1]),
            pill=f"Week {cur}",
            big_a=a["points"] if started else a["final"], big_b=b["points"] if started else b["final"],
            kicker="final" if done else "live" if started else "projected", wp=_wp(a, b),
            sub_a=f'you &middot; {a["left"]} still to play', sub_b=f'{b["left"]} still to play',
            cells=[("Projected final", f'{a["final"]:.0f}&ndash;{b["final"]:.0f}', "actual + what's left", "good"),
                   ("Still to play", str(a["left"]), f'theirs {b["left"]}', ""),
                   lineup_cell,
                   ("Record", rec["wins"] if rec else "&mdash;",
                    f'#{rec["rank"]} in the league' if rec else "", "")]),
            unsafe_allow_html=True)
        left = sorted((g for g in ctx["games"].values() if g.get("state") == "pre" and g.get("home")),
                      key=gameday.kickoff_ts)
        if left and not done:
            nxt = left[0]
            st.markdown(f'<div class="lockline">Week {cur} &middot; next kickoff <b>{nxt["opp"]} @ '
                        f'{[t for t, g in ctx["games"].items() if g is nxt][0]}</b> '
                        f'{gameday.kickoff_label(nxt)} &middot; {len(left)} game{"s" if len(left) != 1 else ""} to go</div>',
                        unsafe_allow_html=True)
        else:
            st.markdown('<div class="lockline"></div>', unsafe_allow_html=True)
        todo = _todo_html(me, adv) if adv else ""
        st.markdown(
            f'<div class="weyebrow">What to do</div>{todo}'
            f'<a class="to-matchup" href="?p=inseason&g=week&t=matchup{_keep()}" target="_self">'
            f'Your full lineup and bench &rarr;</a>', unsafe_allow_html=True)


# ---------------------------------------------------------------- Game of the Week
# Every game this week is scored by how much it moves the LEAGUE'S playoff
# odds, not just the two teams in it: the rest of the season is simulated
# twice, once with each side taking the game, and the gap summed over all
# eight teams is what it's worth (halfmen/stakes.py). The biggest one is the
# Game of the Week. Every Around-the-League row gets the same meter plus a
# rooting tip, because in an eight-team league with four playoff spots the
# games you aren't playing in move you nearly as much as the one you are.
#
# Ported from the Kreeper League.

_NFL_CITY = {
    "ARI": "Arizona", "ATL": "Atlanta", "BAL": "Baltimore", "BUF": "Buffalo", "CAR": "Carolina",
    "CHI": "Chicago", "CIN": "Cincinnati", "CLE": "Cleveland", "DAL": "Dallas", "DEN": "Denver",
    "DET": "Detroit", "GB": "Green Bay", "HOU": "Houston", "IND": "Indianapolis", "JAX": "Jacksonville",
    "KC": "Kansas City", "LAC": "the Chargers", "LAR": "the Rams", "LV": "Las Vegas", "MIA": "Miami",
    "MIN": "Minnesota", "NE": "New England", "NO": "New Orleans", "NYG": "the Giants", "NYJ": "the Jets",
    "PHI": "Philadelphia", "PIT": "Pittsburgh", "SEA": "Seattle", "SF": "San Francisco",
    "TB": "Tampa Bay", "TEN": "Tennessee", "WAS": "Washington",
}


@st.cache_data(ttl=3600, show_spinner="Simulating the rest of the season…")
def get_stakes(week: int) -> dict:
    try:
        return stakes.week_stakes(LG, SEASON, week, n_sims=12000)
    except Exception:          # noqa: BLE001 - a slate with no fixtures must not kill the page
        return {"games": []}


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def get_h2h(a: str, b: str, week: int) -> dict:
    try:
        return stakes.h2h(LG, a, b, SEASON, week)
    except Exception:          # noqa: BLE001
        return {"a": 0, "b": 0, "games": []}


@st.cache_data(ttl=600, show_spinner=False)
def _draft_done(kind: str) -> bool:
    """Every configured Sleeper draft of this kind is complete."""
    ids = (config.drafts().get("sleeper_drafts") or {}).get(kind) or []
    if not ids:
        return False
    try:
        return all((sleeper.get_draft(str(i)) or {}).get("status") == "complete" for i in ids)
    except Exception:          # noqa: BLE001
        return False


@st.cache_data(ttl=600, show_spinner=False)
def _phase() -> str:
    try:
        return phase.current_phase(LG)
    except Exception:          # noqa: BLE001
        return "in_season"


def _intro(key: str) -> str:
    """" in" the first time `key` renders this session, so an entrance plays
    once per page load (every nav link is a full load) and never again on a
    rerun or on Live's 30-second refresh."""
    seen = st.session_state.setdefault("_intros", set())
    if key in seen:
        return ""
    seen.add(key)
    return " in"


def _flap(new: float, old) -> str:
    """A score as split-flap digits: the ones that changed since `old` (the
    last value this session showed) flip over like a stadium board."""
    ns = f"{new:.1f}"
    os_ = f"{old:.1f}" if isinstance(old, (int, float)) else ns
    os_ = os_.rjust(len(ns))[-len(ns):]
    out = []
    for c, o in zip(ns, os_):
        cls = "fd pt" if c == "." else "fd"
        if c == o:
            out.append(f'<span class="{cls} s">{c}</span>')
        else:
            o = o.strip() or "&nbsp;"
            out.append(f'<span class="{cls}"><span class="h t"><span>{c}</span></span><span class="h b"><span>{o}</span></span>'
                       f'<span class="ft"><span>{o}</span></span><span class="fb"><span>{c}</span></span></span>')
    return '<span class="fl">' + "".join(out) + '</span>'


def _sphere(n: int):
    """n points through a unit sphere on a golden-angle spiral: every ball in
    a drum gets its own depth, and the cluster never collapses into a ring."""
    import math
    out = []
    for i in range(n):
        yy = 1 - (i + 0.5) * 2 / n
        rr = math.sqrt(max(0.0, 1 - yy * yy))
        th = i * 2.39996
        out.append((math.cos(th) * rr, yy, math.sin(th) * rr))
    return out


def _drum3d(seats, colour: str, tint: str, label: str) -> str:
    """One lottery drum as a glass globe: each seat a ball with the manager's
    face on it, sized by his weight, so the weighting is the picture."""
    balls = []
    for (x, y, z), s_ in zip(_sphere(len(seats)), seats):
        d = 24 + s_.weight * 1.3
        reach = 84 - d / 2 + 6
        ph = _mgr_photo(str(s_.owner_id))
        inner = f'<img src="{ph}" alt="">' if ph else f'<em>{_initials(s_.owner_id)}</em>'
        balls.append(
            f'<div class="ball" style="transform:translate3d({x * reach:.1f}px,{y * reach * .82:.1f}px,{z * reach:.1f}px)">'
            f'<div class="fc3" style="--d:{d:.0f}px"><div class="bob" style="--bt:{1.4 + (len(balls) % 3) * .35:.2f}s;'
            f'--bd:-{len(balls) * .37:.2f}s"><div class="orb{" out" if s_.locked_out else ""}" style="--bc:{colour}" '
            f'title="{esc(who(s_.owner_id))} - {s_.weight} balls">{inner}</div></div></div></div>')
    return (f'<div><div class="drum" style="--tint:{tint}"><div class="floor"></div><div class="stand"></div>'
            f'<div class="glb"><div class="back"></div><div class="spin">{"".join(balls)}</div>'
            f'<div class="cage"><i></i><i></i><i></i><i></i></div><div class="glass"></div><div class="axle"></div></div></div>'
            f'<span class="drum-l">{label}</span></div>')


def _gotw(cur: int):
    """(the game, every game) for this week, or (None, []) with nothing to rank."""
    games = get_stakes(cur).get("games") or []
    return (games[0], games) if games and games[0]["stakes"] > 0 else (None, games)


def _gotw_cover(ctx: dict, g: dict, games: list, me, cur: int) -> str:
    a, b = g["a"], g["b"]
    sa, sb = ctx["sides"].get(a), ctx["sides"].get(b)
    oa, ob = (_outlook(ctx, sa), _outlook(ctx, sb)) if sa and sb else (None, None)
    started = _week_started(ctx)

    def side(o, cls):
        ph = _mgr_photo(str(o), "g")
        img = f'<img class="gw-ph" src="{ph}" alt="">' if ph else ""
        win, lose = (g["if_a"], g["if_b"]) if o == a else (g["if_b"], g["if_a"])
        rec = _rec_of(o)
        txt = (f'<div class="gw-t"><span>{esc(_team_of(o))}{" &middot; " + rec if rec else ""}</span>'
               f'<b>{esc(_first(o))}</b>'
               f'<i>playoff odds <em class="up">{win.get(o, 0)}%</em> win &middot; '
               f'<em class="dn">{lose.get(o, 0)}%</em> lose</i></div>')
        return f'<div class="gw-s {cls}">' + (img + txt if cls == "l" else txt + img) + '</div>'
    nxt = games[1]["stakes"] if len(games) > 1 else 0
    sub = f"the most of any game this week &middot; next biggest {nxt}" if nxt else "the week's only game"
    mid = (f'<div class="gw-m"><span class="gw-k">Game of the Week &middot; week {cur}</span>'
           f'<span class="gw-vs">VS</span><b>{g["stakes"]}</b>'
           f'<em>points of playoff odds on the line</em><span class="gw-sub">{sub}</span></div>')
    cover = f'<div class="kx gw{_intro("gw%d" % cur)}">{side(a, "l")}{mid}{side(b, "r")}</div>'

    # tiles: all-time, the score, the ripple, your rooting interest
    h = get_h2h(a, b, cur)
    if h["games"]:
        lead = a if h["a"] > h["b"] else b if h["b"] > h["a"] else None
        big = (f'{_first(lead)} {max(h["a"], h["b"])}&ndash;{min(h["a"], h["b"])}' if lead
               else f'Tied {h["a"]}&ndash;{h["b"]}')
        yr, wk, pa, pb = h["games"][0]
        t1 = ("All-time", big, f'last met {yr} wk {wk}: {_first(a if pa >= pb else b)} '
                               f'{max(pa, pb):.1f}&ndash;{min(pa, pb):.1f}', "")
    else:
        # 2026 is season one, so this is every pair until next year
        t1 = ("All-time", "First meeting", "no regular-season games on record", "")
    if oa:
        wp = _wp(oa, ob)
        fav, pr = (a, wp) if wp >= 0.5 else (b, 1 - wp)
        if started:
            t2 = ("Live", f'{oa["points"]:.1f}&ndash;{ob["points"]:.1f}',
                  f'{_first(fav)} {pr * 100:.0f}% to win &middot; {oa["left"] + ob["left"]} still to play', "")
        else:
            t2 = ("Projected", f'{oa["final"]:.0f}&ndash;{ob["final"]:.0f}',
                  f'{_first(fav)} by {abs(oa["final"] - ob["final"]):.0f} &middot; {pr * 100:.0f}% to win', "")
    else:
        t2 = ("Projected", "&mdash;", "", "")
    others = [o for o in g["if_a"] if o not in (a, b)]
    rip = max(others, key=lambda o: abs(g["if_a"][o] - g["if_b"][o]), default=None)
    if rip and abs(g["if_a"][rip] - g["if_b"][rip]) >= 1:
        hi_with = a if g["if_a"][rip] > g["if_b"][rip] else b
        lo_v, hi_v = sorted((g["if_a"][rip], g["if_b"][rip]))
        t3 = ("The ripple", f'{_first(rip)} +{hi_v - lo_v}',
              f'a {_first(hi_with)} win lifts {_first(rip)} {lo_v}% &rarr; {hi_v}%', "")
    else:
        t3 = ("The ripple", "None", "nobody else's odds move", "")
    # The fourth tile is your stake in this game. The Game of the Week's row
    # is left out of the ladder under it, so this is the only place it shows.
    if me in (a, b):
        t4 = ("Your game", f'&plusmn;{abs(g["if_a"][me] - g["if_b"][me])}',
              f'{max(g["if_a"][me], g["if_b"][me])}% with a win, '
              f'{min(g["if_a"][me], g["if_b"][me])}% with a loss', "amber")
    elif me and me in g["if_a"]:
        root = stakes.rooting([g], me).get((a, b))
        if root and root[1] >= 1:
            t4 = ("Your rooting", f'{_first(root[0])} +{root[1]}',
                  f"you're {max(g['if_a'][me], g['if_b'][me])}% if {_first(root[0])} wins, "
                  f"{min(g['if_a'][me], g['if_b'][me])}% if not", "amber")
        else:
            t4 = ("Your rooting", "Either way", "this one doesn't move your odds", "")
    else:
        t4 = ("Your rooting", "&mdash;", "pick your team to see who to root for", "")
    tiles = "".join(f'<div><span>{k}</span><b class="{c}">{v}</b><i>{s_}</i></div>'
                    for k, v, s_, c in (t1, t2, t3, t4))
    return cover + f'<div class="kx xb-tiles gw-tiles">{tiles}</div>'


def _tape_html(ctx: dict, g: dict) -> str:
    """The marquee position battles: each side's best QB, RB and top two WRs by
    projection (TE when a side starts fewer than two WRs). Live points once a
    player's game is on, projections before, same rule on both sides."""
    a, b = g["a"], g["b"]
    sa, sb = ctx["sides"].get(a), ctx["sides"].get(b)
    if not sa or not sb:
        return ""
    pos_of, team_of_ = _pos_team_maps()
    proj = ctx["proj"]

    def by_pos(side):
        out = {}
        for pl in side["starters"] or []:
            if pl and pl != "0":
                out.setdefault(pos_of.get(pl, ""), []).append(pl)
        return {k: sorted(v, key=lambda x: -proj.get(x, 0.0)) for k, v in out.items()}

    def val(side, pid):
        a_, pj = side["actual"].get(pid, 0.0), proj.get(pid, 0.0)
        stt = gameday.status(ctx["games"], team_of_.get(pid, ""))
        if stt in ("post", "bye"):
            return a_, True
        return (a_ + 0.5 * pj, False) if stt == "in" else (pj, False)
    pa, pb = by_pos(sa), by_pos(sb)
    want = [("QB", 0, "QB"), ("RB", 0, "RB1"), ("WR", 0, "WR1"), ("WR", 1, "WR2"), ("TE", 0, "TE")]
    rows = []
    for pos, i, lab in want:
        if len(rows) == 4:
            break
        if len(pa.get(pos, [])) > i and len(pb.get(pos, [])) > i:
            x, y = pa[pos][i], pb[pos][i]
            vx, lx = val(sa, x)
            vy, ly = val(sb, y)
            d = vx - vy
            w = min(100.0, abs(d) / 12 * 100)
            fill = f'<i style="width:{w:.0f}%"></i>'
            rows.append(
                f'<div class="gw-tp"><b class="gw-n">{esc(_pname(x))}<span>{team_of_.get(x, "")}</span></b>'
                f'<b class="gw-p{" w" if d > 0 else ""}{"" if lx else " pj"}">{vx:.1f}</b>'
                f'<div class="gw-e"><div class="gw-h l">{fill if d > 0 else ""}</div><span>{lab}</span>'
                f'<div class="gw-h r">{fill if d < 0 else ""}</div></div>'
                f'<b class="gw-p{" w" if d < 0 else ""}{"" if ly else " pj"}">{vy:.1f}</b>'
                f'<b class="gw-n r">{esc(_pname(y))}<span>{team_of_.get(y, "")}</span></b></div>')
    # the notes: a manager facing a player who shares his name, and NFL teams
    # both sides are leaning on
    notes = []
    for mgr, opp in ((a, sb), (b, sa)):
        mine = {w.lower(): w for w in who(mgr).split() if len(w) > 2}
        for pl in opp["starters"] or []:
            nm = _pname(pl) if pl and pl != "0" else ""
            hit = next((mine[w.lower()] for w in nm.replace("'", " ").split() if w.lower() in mine), None)
            if hit:
                notes.append(f'<b>{esc(hit)} vs {esc(hit)}.</b> {esc(who(mgr))} is facing {esc(nm)}.')
                break

    def last(pid):
        parts = [w for w in _pname(pid).split() if w not in ("Jr.", "Sr.", "II", "III", "IV")]
        return parts[-1] if parts else _pname(pid)
    ta = {}
    for o, side in ((a, sa), (b, sb)):
        for pl in side["starters"] or []:
            if pl and pl != "0" and team_of_.get(pl):
                ta.setdefault(team_of_[pl], {}).setdefault(o, []).append(last(pl))
    shared = [t for t, m in ta.items() if len(m) == 2]
    if shared:
        t = shared[0]

        def names(xs):
            return " and ".join(xs) if len(xs) <= 2 else ", ".join(xs[:-1]) + " and " + xs[-1]
        notes.append(f'Both sides lean on {_NFL_CITY.get(t, t)}: {_first(a)} starts {names(ta[t][a])}, '
                     f'{_first(b)} starts {names(ta[t][b])}.')
    note = f'<div class="gw-note">{" ".join(notes)}</div>' if notes else ""
    head = (f'<div class="gw-th">{_mgr_face(a, "gw-f")}<div><b>{esc(_team_of(a))}</b>'
            f'<span>{esc(_first(a))} &middot; {_rec_of(a)}</span></div>'
            f'<div class="r"><b>{esc(_team_of(b))}</b><span>{esc(_first(b))} &middot; {_rec_of(b)}</span></div>'
            f'{_mgr_face(b, "gw-f")}</div>')
    key = '<div class="gw-key">projected finals &middot; <i>italic</i> = still playing or yet to play</div>'
    return f'<div class="kx gw-tape">{head}{"".join(rows)}{key}{note}</div>' if rows else ""


def _riding_html(g: dict) -> str:
    """Everyone this one game moves: where their playoff odds land either way."""
    a, b = g["a"], g["b"]
    moved = sorted((o for o in g["if_a"] if abs(g["if_a"][o] - g["if_b"].get(o, 0)) >= 2),
                   key=lambda o: -abs(g["if_a"][o] - g["if_b"].get(o, 0)))
    if not moved:
        return ""
    rows = []
    for o in moved:
        x, y = g["if_a"][o], g["if_b"].get(o, 0)
        lo, hi = min(x, y), max(x, y)
        rows.append(f'<div class="gw-rd">{_mgr_face(o)}<b>{esc(_first(o))}</b><div class="gw-tr">'
                    f'<i class="gw-band" style="left:{lo}%;width:{hi - lo}%"></i>'
                    f'<i class="gw-dot a" style="left:{x}%"></i><i class="gw-dot b" style="left:{y}%"></i></div>'
                    f'<span class="gw-nums"><em class="a">{x}%</em> / <em class="b">{y}%</em></span></div>')
    big = moved[0]
    lose = min(g["if_a"][big], g["if_b"][big])
    win = max(g["if_a"][big], g["if_b"][big])
    return (f'<div class="kx gw-ride"><div class="gw-leg"><span><i class="gw-dot a"></i>if {_first(a)} wins</span>'
            f'<span><i class="gw-dot b"></i>if {_first(b)} wins</span><span class="dim">playoff odds</span></div>'
            + "".join(rows) +
            f'<div class="gw-note">{_first(big)} has the most riding on it: {win}% with a win, '
            f'{lose}% with a loss.</div></div>')


@st.cache_data(ttl=3600, show_spinner=False)
def _recap_png(week: int, me: str) -> bytes:
    r = get_week_review(week)
    if not r:
        return b""
    pts = r["pts"]
    b, c, lk = r["blowout"], r["close"], r["lucky"]
    leg = r.get("leg")
    tiles = [("Biggest gap" if leg else "Blowout", "%s by %.1f" % (_first(b["w"]), b["margin"]),
              "%.1f %s %s" % (pts[b["w"]], "against" if leg else "over", _first(b["l"]))),
             ("Closest" if leg else "Nail-biter", "%s by %.1f" % (_first(c["w"]), c["margin"]),
              "%.1f-%.1f %s %s" % (pts[c["w"]], pts[c["l"]], "against" if leg else "over", _first(c["l"])))]
    if r["upset"]:
        u = r["upset"]
        tiles.append(("Upset", "%s over %s" % (_first(u["w"]), _first(u["l"])),
                      "projected %.1f worse before kickoff" % r["upset_gap"]))
    if r["star"]:
        pid, o, v = r["star"]
        tiles.append(("Player of the week", _pname(pid), "%.1f for %s" % (v, _first(o))))
    bo = r["benchiest"]
    tiles.append(("Most left on the bench", "%s %.1f" % (_first(bo), r["bench"][bo]),
                  "what his best lineup would have added"))
    if leg:
        tiles.append(("Top score", "%s %.1f" % (_first(r["top"]), pts[r["top"]]), team_of(r["top"])))
    else:
        tiles.append(("Luckiest win", "%s %.1f" % (_first(lk["w"]), pts[lk["w"]]),
                      "%d scored more and he still won" % r["lucky_beaten"] if r["lucky_beaten"]
                      else "the top score, no luck needed"))
    nxt_g, _games = _gotw(week + 1)
    footer = ("This week: %s v %s, %d points of playoff odds on the line" % (
        _first(nxt_g["a"]), _first(nxt_g["b"]), nxt_g["stakes"])) if nxt_g else ""
    return recap.render(week, config.league().get("name", "7 1/2 Men").replace("1/2", "½"),
                        [(o, _first(o), v) for o, v in pts.items()], tiles, me=me, footer=footer)


# ---------------------------------------------------------------- the weekly cover
# Every week's biggest story as a skate-mag cover (halfmen/cover.py), on Home.
# The story is chosen by "heat" - how far outside normal the week's number
# is, with a manager's other feats that week counted in (see _cover_issue);
# the look is dealt separately (cover.deal), so a run of top scores still
# looks different. It rolls on Tuesday, once last week is final (_issue_week).

_NUMBER_WORDS = ["Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten"]


def _mgr_body(owner: str, look: str):
    """(data URI, manifest) for a manager's cover cut-out, or (None, {})."""
    d = Path(__file__).parent / "assets" / "managers"
    f, m = d / f"{owner}_body-{look}.webp", d / f"{owner}_body.json"
    if look.startswith("face-"):          # the framed head-and-shoulders prints
        f = d / f"{owner}_{look}.webp"
    if not f.exists():
        return None, {}
    man = json.loads(m.read_text()) if m.exists() else {}
    return _data_uri(str(f), "image/webp", _stamp(f)), man


@st.cache_data(ttl=3600, show_spinner=False)
def _win_streaks(through: int) -> dict:
    """{owner: head-to-head wins in a row} after week `through` (the median
    game is a result too, but nobody calls beating the median a win)."""
    r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in sleeper.get_rosters(LG) or []}
    run = {}
    for wk in range(1, through + 1):
        by = {}
        for m in sleeper.get_matchups(LG, wk) or []:
            if m.get("matchup_id") is not None:
                by.setdefault(m["matchup_id"], []).append(m)
        for pair in by.values():
            if len(pair) != 2:
                continue
            (a, pa), (b, pb) = ((r2o.get(int(x["roster_id"])), float(x.get("points") or 0)) for x in pair)
            if not (pa or pb) or not (a and b):
                continue
            if pa == pb:
                run[a] = run[b] = 0
                continue
            w, l_ = (a, b) if pa > pb else (b, a)
            run[w], run[l_] = run.get(w, 0) + 1, 0
    return run


@st.cache_data(ttl=3600, show_spinner=False)
def get_odds_swing(week: int) -> dict:
    """{owner: {before, after}} playoff odds either side of `week`."""
    return playoffs.odds_swing(LG, SEASON, week)


def _trade_stories(week: int) -> list:
    """A story per trade made in `week`; the more that moved, the hotter."""
    out = []
    try:
        moves = [t for t in season.transactions(limit=40, week=week) if t["raw_kind"] == "trade" and t["week"] == week]
    except Exception:          # noqa: BLE001
        return []
    for t in moves:
        a, b = (t["owners"] + ["", ""])[:2]
        if not (a and b):
            continue
        gets = lambda o: [x["name"].split(" ")[-1].upper() for x in t["adds"] if x["owner_id"] == o]
        ga, gb = gets(a), gets(b)
        out.append({"kind": "trade", "owner": a, "first": _first(a), "other": _first(b),
                    "gets_a": ", ".join(ga) or "PICKS", "gets_b": ", ".join(gb) or "PICKS",
                    "heat": 40 + 8 * len(t["adds"]), "headline": "%s and %s trade" % (_first(a), _first(b)),
                    "sub": "%s gets %s; %s gets %s" % (_first(a), ", ".join(ga) or "picks", _first(b), ", ".join(gb) or "picks"),
                    "short": "%s–%s TRADE" % (_first(a).upper(), _first(b).upper()), "link": "?p=inseason&g=league&t=trades"})
    return out


def _issue_week() -> int:
    """The week whose set is up. It rolls the moment last week's games are
    all final - Tuesday morning, after Monday night - rather than whenever
    Sleeper's league clock ticks over, which can be a day later."""
    cur = season.current_week() or 1
    try:
        done = season.week_is_final(LG, cur)
    except Exception:          # noqa: BLE001
        done = False
    return cur + 1 if done and cur < 18 else cur


def _playoff_locks(rows: list) -> dict:
    s_ = playoffs._settings(LG)
    return playoffs.locks(rows, int(s_["playoff_teams"]),
                          int(s_["last_regular"]) * (2 if s_["median"] else 1))


def _cover_stories(cur: int, with_gotw: bool = True) -> list:
    """Every story the week could lead with, hottest first. Each carries what
    its cover needs plus a one-line headline for the "inside" list.

    `with_gotw` is also "this is the live week": the stories about where the
    table stands now (clinched, out, the hit list, the field, the champion)
    are only true of now, so a past week's cover never tells them."""
    out = []
    rows = season.standings()
    r = get_week_review(cur - 1) if cur > 1 else {}
    s_ = playoffs._settings(LG)
    last_reg = int(s_["last_regular"])
    po = "?p=inseason&g=playoffs&t=playoffs"
    if r:
        pts = r["pts"]
        avg = sum(pts.values()) / max(1, len(pts))
        top = r["top"]
        star = r.get("star")
        bo = r["benchiest"]
        out.append({"kind": "biggest", "owner": top, "first": _first(top), "pts": "%.1f" % pts[top],
                    "star": (_surname(_pname(star[0])).upper() + "." if star and star[1] == top else None),
                    "star_pts": ("%.1f. NOT BAD." % star[2]) if star and star[1] == top else None,
                    "buried": (_first(bo).upper() + "'S BENCH") if bo != top else None,
                    "heat": 200 * (pts[top] - avg) / max(1, avg), "feat": "TOP SCORE: %.1f" % pts[top],
                    "headline": "%s %.1f" % (_first(top), pts[top]), "sub": "the week's top score",
                    "short": "%s %.0f" % (_first(top).upper(), pts[top]), "link": "?p=inseason&g=week&t=live"})
        out.append({"kind": "bench", "side": True, "owner": bo, "first": _first(bo), "pts": r["bench"][bo],
                    "heat": 1.6 * r["bench"][bo], "headline": "%s's bench, %.1f" % (_first(bo), r["bench"][bo]),
                    "sub": "points his best lineup would have added", "short": "%s'S BENCH" % _first(bo).upper(),
                    "link": "?p=inseason&g=week&t=live"})
        lk = r["lucky"]
        if r["lucky_beaten"] >= 2:
            out.append({"kind": "lucky", "side": True, "owner": lk["w"], "first": _first(lk["w"]), "pts": "%.1f" % pts[lk["w"]],
                        "beaten": r["lucky_beaten"], "team": team_of(lk["w"]), "heat": 12 * r["lucky_beaten"],
                        "headline": "%s's lucky %.1f" % (_first(lk["w"]), pts[lk["w"]]),
                        "sub": "%d teams scored more and he still won" % r["lucky_beaten"],
                        "short": "LUCKY %s" % _first(lk["w"]).upper(), "link": "?p=inseason&g=week&t=live"})
    if with_gotw:
        g, _games = _gotw(cur)
        if g:
            third = next((x["owner_id"] for x in rows if x["owner_id"] not in (g["a"], g["b"])), None)
            out.append({"kind": "gotw", "a": g["a"], "b": g["b"], "team_a": team_of(g["a"]), "team_b": team_of(g["b"]),
                        "stakes": g["stakes"], "photos": [_mgr_photo(str(o)) for o in (g["a"], g["b"], third) if o],
                        "heat": 1.6 * g["stakes"], "side": g["stakes"] < 30,
                        "headline": "%s v %s" % (_first(g["a"]), _first(g["b"])),
                        "sub": "%d points of playoff odds on the line" % g["stakes"],
                        "short": "%s V %s" % (_first(g["a"]).upper(), _first(g["b"]).upper()),
                        "link": "?p=inseason&g=week&t=live"})
    if rows:
        last = rows[-1]
        chase_start = int(config.league()["chase_weeks"][0])
        out.append({"kind": "chase", "side": True, "owner": last["owner_id"], "first": _first(last["owner_id"]), "rec": last["record"],
                    "team": team_of(last["owner_id"]), "cap": int(pot.cap_amount()[0]),
                    "heat": 20 + 8 * max(0, cur - (chase_start - 5)),
                    "headline": "The Chase is real", "sub": "%s at %s, and a $%d pot to play for" % (
                        _first(last["owner_id"]), last["record"], int(pot.cap_amount()[0])),
                    "short": "THE CHASE", "link": "?p=inseason&g=playoffs&t=chase"})
    try:
        pw = season.power()
    except Exception:          # noqa: BLE001
        pw = []
    if pw:
        m = max(pw, key=lambda x: x["moved"])
        if m["moved"] >= 3:
            out.append({"kind": "mover", "side": True, "owner": m["owner_id"], "first": _first(m["owner_id"]), "rec": m["record"],
                        "moved_word": _NUMBER_WORDS[m["moved"]] if m["moved"] < len(_NUMBER_WORDS) else str(m["moved"]),
                        "heat": 5 * m["moved"] - 5,
                        "headline": "%s, up %d" % (_first(m["owner_id"]), m["moved"]),
                        "sub": "the biggest climb on his draft seed", "short": "%s UP %d" % (
                            _first(m["owner_id"]).upper(), m["moved"]), "link": "?p=home"})
    out += _cover_stories_more(cur, with_gotw, rows, r, last_reg, po)
    return sorted(out, key=lambda x: -x["heat"])


def _cover_stories_more(cur: int, live: bool, rows: list, r: dict, last_reg: int, po: str) -> list:
    """The rarer covers. The ones that only happen once - the champion, the
    field, the last regular-season week, a team clinching or going out - run
    the week they happen, whatever else did; the rest compete on heat."""
    out = []
    by = {x["owner_id"]: x for x in rows}
    if r and not r.get("leg"):       # a playoff leg isn't a win, let alone a blowout
        b = r["blowout"]
        pw, pl = r["pts"][b["w"]], r["pts"][b["l"]]
        if b["margin"] >= 50:
            out.append({"kind": "blowout", "owner": b["w"], "first": _first(b["w"]), "loser": _first(b["l"]),
                        "margin": "%.0f" % b["margin"], "pts_w": "%.1f" % pw, "pts_l": "%.1f" % pl,
                        "heat": 1.1 * b["margin"], "headline": "%s by %.0f" % (_first(b["w"]), b["margin"]),
                        "sub": "%.1f to %.1f over %s" % (pw, pl, _first(b["l"])),
                        "short": "%s BY %.0f" % (_first(b["w"]).upper(), b["margin"]), "link": "?p=inseason&g=week&t=live"})
        c = r["close"]
        if c["margin"] < 3:
            out.append({"kind": "close", "owner": c["w"], "first": _first(c["w"]), "loser": _first(c["l"]),
                        "margin": "%.1f" % c["margin"], "pts_w": "%.1f" % r["pts"][c["w"]], "pts_l": "%.1f" % r["pts"][c["l"]],
                        "heat": 48 - 12 * c["margin"], "feat": "BEAT %s BY %.1f" % (_first(c["l"]).upper(), c["margin"]), "headline": "%s by %.1f" % (_first(c["w"]), c["margin"]),
                        "sub": "%.1f to %.1f over %s, the week's closest game" % (r["pts"][c["w"]], r["pts"][c["l"]], _first(c["l"])),
                        "short": "%s BY %.1f" % (_first(c["w"]).upper(), c["margin"]), "link": "?p=inseason&g=week&t=live"})
        # the quiet week's cover: every story at once, as a table of contents
        lead = r["top"]
        out.append({"kind": "issue", "owner": lead, "first": _first(lead), "heat": 1,
                    "headline": "The week in one issue", "sub": "no one story ran away with it",
                    "short": "THE ISSUE", "link": "?p=inseason&g=week&t=live"})
    if cur > 1:
        try:
            run = _win_streaks(cur - 1)
        except Exception:      # noqa: BLE001
            run = {}
        if run:
            o, n = max(run.items(), key=lambda kv: kv[1])
            if n >= 4 and o in by:
                out.append({"kind": "streak", "owner": o, "first": _first(o), "n": n, "rec": by[o]["record"],
                            "pf": "%.0f" % by[o]["points_for"], "heat": 15 * n,
                            "headline": "%s, %d straight" % (_first(o), n), "sub": "%d head-to-head wins in a row" % n,
                            "short": "%s ON FIRE" % _first(o).upper(), "link": "?p=home"})
    out += _trade_stories(cur - 1)
    if cur == last_reg:
        pairs = (playoffs.fixtures(LG, cur, cur) or {}).get(cur) or []
        if pairs:
            out.append({"kind": "fights", "owners": [x["owner_id"] for x in rows],
                        "pairs": [[_first(a).upper(), _first(b).upper()] for a, b in pairs],
                        "count_word": (_NUMBER_WORDS[len(pairs)] if len(pairs) < len(_NUMBER_WORDS) else str(len(pairs))).upper(),
                        "heat": 4000, "headline": "The last week of the regular season",
                        "sub": "every game decides something", "short": "LAST WEEK", "link": po})
    if not live or not rows:
        return out
    fin = _final_places()
    champ = next((o for o, v in fin.items() if v == 1), None)
    if champ:
        out.append({"kind": "champion", "owner": champ, "first": _first(champ), "team": team_of(champ), "year": SEASON,
                    "heat": 10000, "headline": "%s, champion" % _first(champ), "sub": "%s won the %d final" % (
                        team_of(champ), SEASON), "short": "THE CHAMPION", "link": po})
        return out
    if cur == last_reg + 1:
        out.append({"kind": "field", "through": last_reg,
                    "rows": [[x["owner_id"], _first(x["owner_id"]), x["place"]] for x in rows],
                    "heat": 5000, "headline": "The field", "sub": "the regular season's final table",
                    "short": "THE FIELD", "link": po})
        return out
    if cur > last_reg:
        return out
    try:
        told = {(i.get("kind"), i.get("owner")) for i in storage.load_covers(SEASON).values()}
    except Exception:          # noqa: BLE001
        told = set()
    try:
        swing = get_odds_swing(cur - 1) if cur > 1 else {}
    except Exception:          # noqa: BLE001
        swing = {}
    if swing:
        o = max(swing, key=lambda k: abs(swing[k]["after"] - swing[k]["before"]))
        b4, af = swing[o]["before"], swing[o]["after"]
        if abs(af - b4) >= 12 and o in by:
            up = af > b4
            out.append({"kind": "surge", "owner": o, "first": _first(o), "rec": by[o]["record"], "before": b4, "after": af,
                        "delta": "%+d" % (af - b4), "up": up, "heat": 1.3 * abs(af - b4), "feat": "PLAYOFF ODDS %d%% → %d%%" % (b4, af),
                        "headline": "%s, %d%% to %d%%" % (_first(o), b4, af),
                        "sub": "the week's biggest swing in playoff odds" if up else "the week's biggest drop in playoff odds",
                        "short": "%s %+d%%" % (_first(o).upper(), af - b4), "link": po})
    locks = _playoff_locks(rows)
    gone = [x for x in reversed(rows) if locks.get(x["owner_id"]) == "out" and ("rip", x["owner_id"]) not in told]
    if gone:
        o = gone[0]["owner_id"]
        out.append({"kind": "rip", "owner": o, "first": _first(o), "through": cur - 1, "heat": 3000,
                    "headline": "%s is out" % _first(o), "sub": "mathematically out of the playoffs",
                    "short": "R.I.P. %s" % _first(o).upper(), "link": po})
    made = [x for x in rows if locks.get(x["owner_id"]) == "in" and ("clinch", x["owner_id"]) not in told]
    if made:
        o = made[0]["owner_id"]
        out.append({"kind": "clinch", "owner": o, "first": _first(o), "heat": 2500,
                    "headline": "%s clinched" % _first(o), "sub": "locked into the playoffs",
                    "short": "%s IS IN" % _first(o).upper(), "link": po})
    try:
        sim = (get_playoff_outlook(VIEW, cur) or {}).get("sim") or {}
        pct = {o: v["playoff_pct"] for o, v in (sim.get("teams") or {}).items()}
    except Exception:          # noqa: BLE001
        pct = {}
    dead = [x["owner_id"] for x in rows if x["owner_id"] in pct and pct[x["owner_id"]] < 2]
    if dead and len(dead) < len(rows):
        worst = sorted(dead, key=lambda o: (pct[o], by[o]["wins"]))[:2]
        out.append({"kind": "hitlist", "side": True, "owners": worst,
                    "rows": [[_first(x["owner_id"]), x["record"], x["owner_id"] in dead] for x in rows],
                    "heat": 22 + 14 * len(dead), "headline": "The hit list",
                    "sub": "%d team%s under 2%% to make the playoffs" % (len(dead), "s" if len(dead) != 1 else ""),
                    "short": "THE HIT LIST", "link": po})
    return out


def _cap(s: str) -> str:
    """First letter up, the rest as written (str.capitalize lowercases names)."""
    return s[:1].upper() + s[1:]


def _issue_month(week: int) -> str:
    """The month a week was played in, for the cover's barcode."""
    import datetime as _dt
    k = season.kickoff()
    d = (k + _dt.timedelta(days=7 * (week - 1))) if k else _dt.date.today()
    return d.strftime("%b %Y").upper()


def _cover_issue(week: int, live: bool = False, _depth: int = 0) -> dict:
    """The cover for `week`: the archived one if it has run, otherwise picked
    now and archived. A week's story is the hottest one that is not the same
    kind as the week before. Only the live week weighs its Game of the Week -
    deciding a past week's would mean a second playoff sim per week."""
    try:
        saved = storage.load_covers(SEASON).get(str(week))
    except Exception:          # noqa: BLE001
        saved = None
    if saved:
        return saved
    stories = _cover_stories(week, with_gotw=live)
    if not stories:
        return {}
    prev = _cover_issue(week - 1, False, _depth + 1) if week > 1 and _depth < 8 else {}
    # The lead is the hottest of the stories allowed to lead (side stories
    # only ever run in the ticker). A manager who did several things in one
    # week - the top score, the closest win, the biggest jump in the odds -
    # gets half the heat of his other feats on top, so his week leads; last
    # week's kind of story is marked down a little. Once-only stories (the
    # champion, the field, a clinch...) lead whatever else happened.
    leads = [x for x in stories if not x.get("side")] or stories

    def score(x):
        if x["heat"] >= 1000:
            return x["heat"]
        same = sum(y["heat"] for y in stories if y is not x and x.get("owner") and y.get("owner") == x.get("owner")
                   and y["heat"] < 1000 and y["kind"] != "issue")
        return (x["heat"] + .5 * same) * (.8 if x["kind"] == prev.get("kind") else 1)
    pick = max(leads, key=score)
    others = [x for x in stories if x is not pick]
    issue = {k: v for k, v in pick.items() if k != "photos"}
    if pick["kind"] == "gotw":
        third = next((r["owner_id"] for r in season.standings()
                      if r["owner_id"] not in (pick["a"], pick["b"])), None)
        issue["photo_owners"] = [o for o in (pick["a"], pick["b"], third) if o]
    issue["feats"] = [x.get("feat") or x["short"] for x in others
                      if pick.get("owner") and x.get("owner") == pick.get("owner") and x["kind"] != "issue"][:3]
    issue.update(week=week, month=_issue_month(week),
                 lines=[x["short"] for x in others[:5 if pick["kind"] == "issue" else 3]],
                 others=[{k: x[k] for k in ("headline", "sub", "link", "short")} for x in others[:4]])
    # A finished week's cover is final the moment it is picked; the live week
    # is printed on its first showing, Tuesday or whenever someone opens Home.
    try:
        issue = storage.save_cover(week, issue, SEASON)
    except Exception:          # noqa: BLE001 - an unwritable archive still shows this week's cover
        pass
    return issue


def _cover_skins(issues: dict) -> dict:
    """{week: skin} for every issue this season (see cover.deal)."""
    try:
        saved = {int(k): v for k, v in storage.load_covers(SEASON).items()}
    except Exception:          # noqa: BLE001
        saved = {}
    saved.update(issues)
    return cover.deal({w: i.get("kind", "") for w, i in saved.items()}, str(SEASON),
                      {w: i["skin"] for w, i in saved.items() if i.get("skin")})


def _cover_html(issue: dict, skin: str = None) -> str:
    story = dict(issue, label="Week %d cover: %s" % (issue["week"], issue["headline"]))
    if story.get("photo_owners"):
        story["photos"] = [_mgr_photo(str(o)) for o in story["photo_owners"]]
    if skin is None:
        skin = _cover_skins({int(issue["week"]): issue}).get(int(issue["week"]))
    return cover.render(story, _mgr_body, skin=skin)


def _grid_story(story: dict) -> tuple:
    """(stars, big, word, lines) for the Week Grid, for every kind of story:
    the one-person stories through the cover's own words (cover._slots), the
    rest - the Game of the Week, the hit list, the four fights, the field,
    the champion, a team going out, a quiet week - from their own numbers."""
    k, wk = story.get("kind"), int(story["week"])
    s = cover._slots(story)
    if s:
        return [story["owner"]], s["big"], s["word"], cover.grid_lines(story)
    feats = list(story.get("feats") or [])
    if k == "gotw":
        a, b = _first(story["a"]).upper(), _first(story["b"]).upper()
        return ([story["a"], story["b"]], "%s PTS" % story["stakes"], "GAME OF THE WEEK",
                ["%s V %s" % (a, b), "%s PTS OF PLAYOFF ODDS ON THE LINE" % story["stakes"],
                 "%s V %s" % (str(story.get("team_a", "")).upper(), str(story.get("team_b", "")).upper())])
    if k == "hitlist":
        dead = [r for r in story.get("rows") or [] if r[2]]
        return (list(story.get("owners") or [])[:2], str(len(dead)), "HIT LIST",
                ["DEAD IN DECEMBER"] + ["%s %s" % (str(r[0]).upper(), r[1]) for r in dead][:2])
    if k == "fights":
        return ([story["owners"][0]] if story.get("owners") else [], str(len(story.get("pairs") or [])), "LAST WEEK",
                ["%s V %s" % tuple(p) for p in (story.get("pairs") or [])][:3])
    if k == "field":
        rows_ = story.get("rows") or []
        return ([rows_[0][0]] if rows_ else [], "THE FIELD", "PLAYOFFS",
                ["%s · %s" % (r[2], str(r[1]).upper()) for r in rows_[:int(config.league()["playoff_teams"])]][:3])
    if k == "champion":
        return [story["owner"]], str(story.get("year", SEASON)), "CHAMPION", [str(story.get("team", "")).upper()] + feats[:2]
    if k == "rip":
        return [story["owner"]], "OUT", "R.I.P.", ["%s'S PLAYOFF HOPES" % _first(story["owner"]).upper(),
                                                   "WEEK 1 – WEEK %s" % story.get("through", wk - 1)]
    return ([story["owner"]] if story.get("owner") else []), "WEEK %d" % (wk - 1), "THE WEEK", feats[:3] or [story.get("headline", "").upper()]


def _week_grid_data(story: dict) -> dict:
    """What halfmen/static/week_grid.html needs for this week, or {} if a
    photo is missing (the flat cover runs instead). Every kind of story gets
    the set; the one-person stories wear the skin cover.deal gave the week,
    the rest a skin drawn for the week."""
    import random as _r
    wk = int(story["week"])
    stars, big, word, lines = _grid_story(story)
    if not stars:
        return {}
    skin = _cover_skins({wk: story}).get(wk)
    if skin not in cover.GRID_LOOK:
        skin = _r.Random("%s-%d-grid" % (SEASON, wk)).choice(list(cover.GRID_LOOK))
    imgs = [_mgr_body(str(o), cover.GRID_LOOK[skin])[0] for o in stars]
    if not all(imgs):
        return {}
    rows = season.standings()
    try:
        # from the week on show: Sleeper's league week lags a day, and simulating
        # a week that is already in the table would count it twice
        sim = ((get_playoff_outlook(VIEW, wk) or {}).get("sim") or {}).get("teams") or {}
    except Exception:          # noqa: BLE001 - no sim, no odds: the towers fall back to the table
        sim = {}
    n = int(config.league()["playoff_teams"])
    teams = [{"first": _first(r["owner_id"]), "img": _mgr_photo(str(r["owner_id"])) or "",
              "po": int(sim[r["owner_id"]]["playoff_pct"]) if r["owner_id"] in sim else (100 if i < n else 0)}
             for i, r in enumerate(rows)]
    return {"week": wk, "skin": skin, "star_first": _first(stars[0]), "star_img": imgs[0],
            "star_firsts": [_first(o) for o in stars], "star_imgs": imgs, "head": story["headline"],
            "big": str(big), "word": str(word), "lines": lines,
            "hi": [{"title": o["short"], "stat": ""} for o in story.get("others") or []][:4],
            "teams": teams, "po": n}


@st.cache_data(ttl=900, show_spinner=False)
def _week_grid_html(data_json: str, tpl_stamp: float) -> str:
    """`tpl_stamp` (the template's mtime) is only a cache key, so a deploy
    that changes the template never serves the old page."""
    tpl = (Path(__file__).parent / "halfmen" / "static" / "week_grid.html").read_text()
    data = json.loads(data_json)
    label = "Week %d: %s. Playoff odds as towers, with %s printed in front." % (data["week"], data["head"], data["star_first"])
    return (tpl.replace("__DATA__", data_json.replace("</", "<\\/"))
            .replace("__LABEL__", html.escape(label, quote=True)))


def _render_week_grid(story: dict) -> bool:
    """The week as a 3D set on Home. False when this week's story is one the
    flat cover tells instead, or anything is missing."""
    try:
        data = _week_grid_data(story)
        if not data:
            return False
        tpl = Path(__file__).parent / "halfmen" / "static" / "week_grid.html"
        page = _week_grid_html(json.dumps(data, sort_keys=True), tpl.stat().st_mtime)
    except Exception:          # noqa: BLE001 - the set is decoration; never take Home down
        return False
    theme.bar("This week", "week %d &middot; the biggest week anyone had" % story["week"])
    components.html(page, height=560)
    # the set says it all; the week's other stories are on its ticker
    st.markdown(cover.CSS, unsafe_allow_html=True)
    st.markdown(f'<a class="wc-all wg-all" href="?p=inseason&g=league&t=covers{_keep()}" target="_self">'
                f'Every week this season &rarr;</a>', unsafe_allow_html=True)
    return True


def render_cover(cur: int) -> str:
    """Home's weekly cover, beside the issue's other stories. Returns the
    story kind, so Home can leave out whatever the cover already says. The
    cover is for the week whose set is up (see _issue_week), not `cur`."""
    cur = _issue_week()
    try:
        story = _cover_issue(cur, live=True)
    except Exception:          # noqa: BLE001 - a missing photo or number must not cost Home
        story = {}
    if not story:
        return ""
    if _render_week_grid(story):
        return story["kind"]
    html_ = _cover_html(story)
    if not html_:
        return ""
    inside = "".join(
        f'<li><b>{esc(x["headline"])}</b><em>{esc(x["sub"])} &middot; '
        f'<a href="{x["link"]}{_keep()}" target="_self">read &rarr;</a></em></li>' for x in story["others"])
    theme.bar("This week's cover", "issue %d &middot; the week's biggest story" % cur)
    st.markdown(cover.CSS, unsafe_allow_html=True)
    st.markdown(
        f'<div class="wc-row">{html_}<div class="wc-in"><span class="wc-k">Week {cur} &middot; the cover story</span>'
        f'<h3>{esc(story["headline"])}</h3><p>{_cap(esc(story["sub"]))}.</p>'
        + (f'<span class="wc-k" style="margin-top:10px">Also in this issue</span><ol>{inside}</ol>' if inside else "")
        + f'<a class="wc-all" href="?p=inseason&g=league&t=covers{_keep()}" target="_self">Every issue this season &rarr;</a>'
        + '</div></div>', unsafe_allow_html=True)
    return story["kind"]


def _render_recap_download(week: int) -> None:
    """Week in Review as one image for the group chat."""
    try:
        png = _recap_png(week, VIEW)
    except Exception:          # noqa: BLE001 - a missing font or face must not cost the page
        png = b""
    if not png:
        return
    c1, c2 = st.columns([1, 2])
    with c1:
        st.image(png, width="stretch")
    with c2:
        st.markdown('<div class="tiny" style="margin-bottom:8px">The week in one picture, sized for a '
                    'group chat: the skyline, the five stories, and this week&rsquo;s Game of the Week. '
                    'Your tower is the red one.</div>', unsafe_allow_html=True)
        st.download_button("Download the week %d recap" % week, png,
                           file_name="7half-men-week-%d.png" % week, mime="image/png")


def _render_gotw(cur: int, me=None, full: bool = True) -> None:
    """Live's deep dive on the Game of the Week. The poster itself is Home's;
    here it's the tale of the tape and who it moves."""
    g, games = _gotw(cur)
    if not g:
        return
    ctx = get_week_ctx(cur)
    st.markdown(_ThemeShim.section_head('Game of the <span class="g">Week</span>',
                                        f"{_first(g['a'])} v {_first(g['b'])} &middot; "
                                        f"{g['stakes']} points of playoff odds on the line"),
                unsafe_allow_html=True)
    tape = _tape_html(ctx, g)
    ride = _riding_html(g) if full else ""
    if tape and ride:
        st.markdown(f'<div class="wk-cols gw-cols"><div><div class="weyebrow">Tale of the tape</div>{tape}</div>'
                    f'<div><div class="weyebrow">What&rsquo;s riding on it</div>{ride}</div></div>',
                    unsafe_allow_html=True)
    elif tape or ride:
        st.markdown(f'<div class="gw-cols"><div class="weyebrow">'
                    f'{"Tale of the tape" if tape else "What&rsquo;s riding on it"}</div>'
                    f'{tape or ride}</div>', unsafe_allow_html=True)


@st.cache_data(ttl=3600, show_spinner=False)
def get_week_review(week: int) -> dict:
    """Last week's story out of its final box scores: the blowout, the
    nail-biter, the upset (against Sleeper's own pre-game projections), points
    left on every bench, and the luckiest win. Ported from the Kreeper League.
    """
    if week < 1 or not season.week_is_final(LG, week):
        return {}
    ctx = get_week_ctx(week)
    pos_of, _tm = _pos_team_maps()
    pre = gameday.week_projections(SEASON, week) or {}
    pts, proj_tot, bench = {}, {}, {}
    for o, sd in ctx["sides"].items():
        st_ = [pl for pl in sd["starters"] if pl and pl != "0"]
        pts[o] = sum(sd["actual"].get(pl, 0.0) for pl in st_)
        proj_tot[o] = sum(float(pre.get(pl, 0) or 0) for pl in st_)
        best = gameday.optimal_lineup(sd["players"], ctx["slots"], sd["actual"], pos_of, prefer=st_)
        bench[o] = sum(sd["actual"].get(pl, 0.0) for _sl, pl in best if pl) - pts[o]
    games = []
    for sa, sb in _pairs(ctx):
        a, b = sa["owner"], sb["owner"]
        w, l = (a, b) if pts[a] >= pts[b] else (b, a)
        games.append({"w": w, "l": l, "margin": pts[w] - pts[l]})
    if not games:
        return {}
    star = max(((pl, o, sd["actual"].get(pl, 0.0)) for o, sd in ctx["sides"].items()
                for pl in sd["starters"] if pl and pl != "0"), key=lambda x: x[2], default=None)
    # One leg of a two-week playoff game has no winner, so no upset or lucky win
    leg = bool(ctx["bracket"])
    upsets = [] if leg else [g for g in games if proj_tot[g["w"]] < proj_tot[g["l"]]]
    upset = max(upsets, key=lambda g: proj_tot[g["l"]] - proj_tot[g["w"]]) if upsets else None
    lucky = min(games, key=lambda g: pts[g["w"]])
    beaten_by = sum(1 for o in pts if pts[o] > pts[lucky["w"]])
    return {"week": week, "pts": pts, "bench": bench, "leg": leg,
            "blowout": max(games, key=lambda g: g["margin"]),
            "close": min(games, key=lambda g: g["margin"]),
            "upset": upset, "upset_gap": proj_tot[upset["l"]] - proj_tot[upset["w"]] if upset else 0,
            "lucky": lucky, "lucky_beaten": 0 if leg else beaten_by,
            "top": max(pts, key=pts.get), "star": star,
            "benchiest": max(bench, key=bench.get)}


def _render_week_review(week: int) -> None:
    r = get_week_review(week)
    if not r:
        return
    pts, bench = r["pts"], r["bench"]
    st.markdown(_ThemeShim.section_head(f'Week {week} in <span class="g">Review</span>',
                                        "the final box scores"), unsafe_allow_html=True)
    order = sorted(pts.items(), key=lambda kv: -kv[1])
    top_v = max(1.0, order[0][1])
    towers = []
    for i, (o, v) in enumerate(order):
        c = "var(--kr2)" if o == VIEW else "var(--kg)" if i == 0 else "#57505a"
        towers.append(f'<div class="sky-t" style="--c:{c}">{_mgr_face(o)}<b>{v:.0f}</b>'
                      f'<div class="sky-s" style="--h:{140 * v / top_v:.0f}px;--dl:{i * .06:.2f}s"></div>'
                      f'<span>{esc(_first(o))}</span></div>')
    st.markdown('<div class="kx sky">' + "".join(towers) + '</div>', unsafe_allow_html=True)
    b, c, lk = r["blowout"], r["close"], r["lucky"]
    leg = r.get("leg")
    tiles = [("Biggest gap" if leg else "Blowout", f'{_first(b["w"])} by {b["margin"]:.1f}',
              f'{pts[b["w"]]:.1f} to {_first(b["l"])}&rsquo;s {pts[b["l"]]:.1f}' if leg else
              f'{pts[b["w"]]:.1f} over {_first(b["l"])}', ""),
             ("Closest" if leg else "Nail-biter", f'{_first(c["w"])} by {c["margin"]:.1f}',
              f'{pts[c["w"]]:.1f} to {_first(c["l"])}&rsquo;s {pts[c["l"]]:.1f}' if leg else
              f'{pts[c["w"]]:.1f}&ndash;{pts[c["l"]]:.1f} over {_first(c["l"])}', "")]
    if r["upset"]:
        u = r["upset"]
        tiles.append(("Upset", f'{_first(u["w"])} over {_first(u["l"])}',
                      f'projected {r["upset_gap"]:.1f} worse before kickoff', "amber"))
    if r["star"]:
        pid, o, v = r["star"]
        tiles.append(("Player of the week", esc(_pname(pid)), f'{v:.1f} for {_first(o)}', ""))
    if leg:
        tiles.append(("Top score", f'{_first(r["top"])} {pts[r["top"]]:.1f}', esc(team_of(r["top"])), ""))
    else:
        tiles.append(("Luckiest win", f'{_first(lk["w"])} {pts[lk["w"]]:.1f}',
                      (f'{r["lucky_beaten"]} team{"s" if r["lucky_beaten"] != 1 else ""} scored more '
                       f'and he still won' if r["lucky_beaten"] else "the week's top score, no luck needed"), ""))
    # fill whole rows: 6 tiles = 3 across, 7-8 = 4 across with the last widened
    cols = 3 if len(tiles) in (3, 6) else 4
    gap = (-len(tiles)) % cols
    wide = f' style="grid-column:span {gap + 1}"' if gap else ""
    html = "".join(f'<div{wide if i == len(tiles) - 1 else ""}>'
                   f'<span>{k}</span><b class="{cl}">{v}</b><i>{s_}</i></div>'
                   for i, (k, v, s_, cl) in enumerate(tiles))
    st.markdown(f'<div class="kx xb-tiles wr" style="--wr-cols:{cols}">{html}</div>',
                unsafe_allow_html=True)
    rows = sorted(bench.items(), key=lambda kv: -kv[1])
    st.markdown('<div class="kx wr-bench"><div class="weyebrow">Points left on the bench</div>'
                + "".join(f'<div class="wr-b">{_mgr_face(o)}<b>{esc(_first(o))}</b>'
                          f'<div class="wr-bar"><i style="width:{100 * v / max(1.0, rows[0][1]):.0f}%"></i></div>'
                          f'<em>{v:.1f}</em></div>' for o, v in rows) + '</div>', unsafe_allow_html=True)


def _render_around_league(cur: int, me=None, cover: bool = False) -> None:
    """Every game this week, biggest stakes first: the live score, a meter for
    how much it moves the league's playoff odds, and who `me` should root for.
    With `cover`, the Game of the Week leads as the poster and its own row is
    left out of the list below it rather than shown twice."""
    ctx = get_week_ctx(cur)
    pairs = _pairs(ctx, me)
    if not pairs:
        return
    done = gameday.week_complete(ctx["games"])
    games = get_stakes(cur).get("games") or []
    by_pair = {frozenset((x["a"], x["b"])): x for x in games}
    top = max((x["stakes"] for x in games), default=0) or 1
    gotw = frozenset((games[0]["a"], games[0]["b"])) if games and games[0]["stakes"] else None
    roots = stakes.rooting(games, me)
    st.markdown(_ThemeShim.section_head(
        'Around the <span class="g">League</span>',
        f"week {cur} &middot; {'final' if done else 'biggest stakes first' if games else f'all {len(pairs)} games'}"),
        unsafe_allow_html=True)
    pairs = sorted(pairs, key=lambda pr: -(by_pair.get(frozenset((pr[0]["owner"], pr[1]["owner"]))) or {}).get("stakes", 0))
    if cover and gotw:
        st.markdown(_gotw_cover(ctx, games[0], games, me, cur), unsafe_allow_html=True)
        pairs = [pr for pr in pairs if frozenset((pr[0]["owner"], pr[1]["owner"])) != gotw]
    rows = []
    for sa, sb in pairs:
        a, b = _outlook(ctx, sa), _outlook(ctx, sb)
        to_play = a["left"] + b["left"]
        key = frozenset((sa["owner"], sb["owner"]))
        gm = by_pair.get(key)
        hot = key == gotw

        def team(o, right=False, won=False):
            rec = _rec_of(o)
            txt = (f'<div><b{" class=w" if won else ""}>{esc(_team_of(o))}</b>'
                   f'<span>{esc(_first(o))}{" &middot; " + rec if rec else ""}</span></div>')
            return (f'<div class="gw-lt{" r" if right else ""}">'
                    + (txt + _mgr_face(o) if right else _mgr_face(o) + txt) + '</div>')
        if gm:
            meter = (f'<div class="gw-meter"><i style="width:{100 * gm["stakes"] / top:.0f}%"></i></div>'
                     f'<span>{gm["stakes"]} pts of playoff odds at stake</span>'
                     + ('<em class="gw-tag">Game of the Week</em>' if hot else ""))
        else:
            meter = ""
        r = roots.get((gm["a"], gm["b"])) if gm else "none"
        if me in (sa["owner"], sb["owner"]) and gm:
            root = (f'<span class="gw-root you">your game &middot; '
                    f'&plusmn;{abs(gm["if_a"].get(me, 0) - gm["if_b"].get(me, 0))}</span>')
        elif r and r != "none" and r[1] >= 1:
            root = f'<span class="gw-root">root for <b>{esc(_first(r[0]))}</b> +{r[1]}</span>'
        elif r and r != "none":
            root = '<span class="gw-root">doesn&rsquo;t move you</span>'
        else:
            root = ""
        rows.append(
            f'<div class="gw-lr{" hot" if hot else ""}">{team(sa["owner"], won=a["final"] > b["final"])}'
            f'<div class="gw-mid"><div class="gw-sc"><b>{a["points"]:.1f}</b><i>&ndash;</i>'
            f'<b>{b["points"]:.1f}</b></div>'
            f'<span class="gw-tp2">{f"{to_play} to play" if to_play else "final"}</span>{meter}</div>'
            f'{team(sb["owner"], right=True, won=b["final"] > a["final"])}{root}</div>')
    if rows:
        st.markdown('<div class="kx gw-ladder">' + "".join(rows) + "</div>", unsafe_allow_html=True)
    if me and games:
        st.caption("Root for = which result helps your own playoff odds, and by how much "
                   "(the playoff sim run both ways).")


def _faceoff_html(ctx: dict, sa: dict, sb: dict) -> str:
    pos_of, team_of = _pos_team_maps()

    def cell(side, pid, right=False):
        if not pid or pid == "0":
            return f'<div class="fo{" r" if right else ""}"><div class="fn"><b>Empty</b><em>&mdash;</em></div><div class="fp">0.0</div></div>'
        tm = team_of.get(pid, "")
        s = gameday.status(ctx["games"], tm)
        val = (f'{side["actual"].get(pid, 0.0):.1f}' if s in ("post", "in", "bye")
               else f'<span class="proj">{ctx["proj"].get(pid, 0.0):.1f}</span>')
        cls = {"pre": "live", "in": "inplay"}.get(s, "")
        return (f'<div class="fo {"r" if right else ""} {cls}"><div class="fn"><b>{_pname(pid)}</b>'
                f'<em>{pos_of.get(pid, "")} &middot; <span class="gl">{gameday.game_label(ctx["games"], tm)}</span>'
                f'<span class="gs">{gameday.game_label(ctx["games"], tm, short=True)}</span></em></div>'
                f'<div class="fp">{val}</div></div>')

    rows = []
    for slot, pa, pb in zip(ctx["slots"], sa["starters"], sb["starters"]):
        done = all(gameday.status(ctx["games"], team_of.get(p, "")) in ("post", "bye") for p in (pa, pb))
        d = sa["actual"].get(pa, 0.0) - sb["actual"].get(pb, 0.0) if done else None
        mid = _slot_chip(pos_of.get(pa) or pos_of.get(pb, ""), slot) + (
            f'<i class="{"pos" if d > 0 else "neg" if d < 0 else ""}">{d:+.1f}</i>' if d is not None else "<i>&middot;</i>")
        rows.append(f'<div class="forow">{cell(sa, pa)}<div class="fm">{mid}</div>{cell(sb, pb, True)}</div>')
    return "".join(rows)


def _h2h_html(ctx: dict, sa: dict, sb: dict) -> str:
    """Slot by slot as head-to-head rows: points (actual once his game has
    started, projection before) and an edge bar that fills toward the winner."""
    pos_of, team_of = _pos_team_maps()

    def val(side, pid):
        if not pid or pid == "0":
            return 0.0, False
        stt = gameday.status(ctx["games"], team_of.get(pid, ""))
        if stt in ("in", "post"):
            return side["actual"].get(pid, 0.0), True
        return ctx["proj"].get(pid, 0.0), False
    rows = []
    for slot, pa, pb in zip(ctx["slots"], sa["starters"], sb["starters"]):
        va, la = val(sa, pa)
        vb, lb = val(sb, pb)
        d = va - vb
        w = min(100.0, abs(d) / 20 * 100)
        fill = f'<i style="width:{w:.0f}%"></i>'
        na, nb = _two_names(pa), _two_names(pb)
        rows.append(
            f'<div class="khs"><span class="xl-s">{slot}</span><b class="hn">{na}</b>'
            f'<b class="hp{" win" if d > 0 else ""}{"" if la else " pj"}">{va:.1f}</b>'
            f'<div class="he"><div class="hh l">{fill if d > 0 else ""}</div><span>{d:+.1f}</span>'
            f'<div class="hh r">{fill if d < 0 else ""}</div></div>'
            f'<b class="hp{" win" if d < 0 else ""}{"" if lb else " pj"}{" zero" if vb == 0 else ""}">{vb:.1f}</b>'
            f'<b class="hn r">{nb}</b></div>')
    return "".join(rows)


def _two_names(pid) -> str:
    """The full name, and "B. Robinson" for a phone, where the full one is cut."""
    if not pid or pid == "0":
        return "Empty"
    full = _pname(pid)
    first, _, rest = full.partition(" ")
    return f'<span class="f0">{full}</span><span class="f1">{first[:1]}. {rest}</span>' if rest else full


def render_live() -> None:
    st.markdown(_ThemeShim.section_head('<span class="g">Live</span>', "every matchup in the league", page=True),
                unsafe_allow_html=True)
    cur = _play_week()
    if not cur:
        st.info("Live scores show up here once the season kicks off.")
        return
    me = _me()
    auto = st.toggle("Auto-refresh while a game is on", value=True, key="live_auto")
    every = 30 if (auto and get_week_ctx(cur)["live"]) else None

    @st.fragment(run_every=every)
    def _body():
        ctx = get_week_ctx(cur)
        _remember_week(ctx)
        import datetime as dt
        from zoneinfo import ZoneInfo
        now = dt.datetime.now(ZoneInfo("America/New_York"))
        st.caption(f"Updated {now:%-I:%M:%S %p} ET · "
                   + ("refreshes every 30s while a game is on" if every
                      else "no game on right now — reload to update" if auto else "auto-refresh off"))
        homes = sorted(((t, g) for t, g in ctx["games"].items() if g.get("home")),
                       key=lambda tg: ({"in": 0, "pre": 1, "post": 2}.get(tg[1]["state"], 3),
                                       gameday.kickoff_ts(tg[1])))
        tiles = "".join(
            f'<div class="gm {g["state"]}"><span>{g["opp"]}</span><b>{"" if g["state"] == "pre" else int(g["opp_score"])}</b>'
            f'<span>{t}</span><b>{"" if g["state"] == "pre" else int(g["score"])}</b>'
            f'<em>{gameday.game_label(ctx["games"], t, short=True)}</em></div>' for t, g in homes)
        if tiles:
            st.markdown(f'<div class="weyebrow">The slate &middot; week {cur}</div><div class="wstrip">{tiles}</div>',
                        unsafe_allow_html=True)
        pairs = _pairs(ctx, me)
        st.markdown(_ThemeShim.section_head("Every <span class=\"g\">Matchup</span>",
                                       "yours first &middot; what each one is worth" if me else ""),
                    unsafe_allow_html=True)
        # What each game moves: the stakes meter and the rooting tip ride on
        # the card itself instead of a second list of the same four games.
        sk = get_stakes(cur).get("games") or []
        by_pair = {frozenset((x["a"], x["b"])): x for x in sk}
        top_st = max((x["stakes"] for x in sk), default=0) or 1
        roots = stakes.rooting(sk, me)
        cards = []
        for i, (sa, sb) in enumerate(pairs):
            a, b = _outlook(ctx, sa), _outlook(ctx, sb)
            wp = _game_wp(ctx, sa, a, b)
            g = ctx["bracket"].get(sa["owner"])
            mine = me is not None and sa["owner"] == me
            gm = by_pair.get(frozenset((sa["owner"], sb["owner"])))
            if gm:
                hot = sk and gm is sk[0] and gm["stakes"] > 0
                r_ = roots.get((gm["a"], gm["b"]))
                tip = ("your game &middot; &plusmn;%d" % abs(gm["if_a"].get(me, 0) - gm["if_b"].get(me, 0))
                       if mine else ("root for <b>%s</b> +%d" % (esc(_first(r_[0])), r_[1]) if r_ and r_[1] >= 1
                                     else "doesn&rsquo;t move you" if r_ else ""))
                stake_html = (f'<div class="mm-stk{" hot" if hot else ""}"><div class="gw-meter">'
                              f'<i style="width:{100 * gm["stakes"] / top_st:.0f}%"></i></div>'
                              f'<span>{gm["stakes"]} pts of playoff odds at stake'
                              + (' &middot; <em class="gw-tag">Game of the Week</em>' if hot else "")
                              + f'</span><span class="gw-root">{tip}</span></div>')
            else:
                stake_html = ""

            def half(side, o, cls):
                r = _rec_of(side["owner"])
                img = (_mgr_face(side["owner"], "mm-mf") if _mgr_photo(str(side["owner"]))
                       else _ph_img(_top_pid(ctx, side), "mm-f"))
                last = st.session_state.setdefault("_flaps", {})
                old = last.get((cur, side["owner"]))
                last[(cur, side["owner"])] = o["points"]
                gain = (f'<em class="fl-d">+{o["points"] - old:.1f}</em>'
                        if isinstance(old, (int, float)) and o["points"] - old >= 0.05 else "")
                txt = (f'<div><span>{_team_of(side["owner"])}{" &middot; " + r if r else ""}</span>'
                       f'<b class="flb">{_flap(o["points"], old)}{gain}</b>'
                       f'<i>proj {o["final"]:.0f} &middot; {o["left"]} to play</i></div>')
                return f'<div class="mm-s {cls}">' + (img + txt if cls == "a" else txt + img) + '</div>'
            if g:
                before = [l for l in g["legs"] if l["week"] < cur]
                carry = tuple(sum(l[k][1] for l in before)
                              for k in (("a", "b") if g["a"] == sa["owner"] else ("b", "a")))
                cards.append(f'<div class="weyebrow pad">{_PO_TITLES[g["key"]]} &middot; '
                             f'leg {len(before) + 1} of {len(g["legs"])}'
                             + (f' &middot; {carry[0]:.1f}&ndash;{carry[1]:.1f} coming in' if before else "") + '</div>')
            cards.append(
                f'<div class="mm{" me" if mine else ""}">{half(sa, a, "a")}'
                f'<div class="mm-m"><b>{wp * 100:.0f}<sup>%</sup></b><div class="mm-bar"><i style="width:{wp * 100:.0f}%"></i></div></div>'
                f'{half(sb, b, "b")}</div>' + stake_html
                + (f'<div class="weyebrow pad">Your matchup &middot; slot by slot</div>{_h2h_html(ctx, sa, sb)}' if mine else ""))
        st.markdown('<div class="kx">' + "".join(cards) + '</div>', unsafe_allow_html=True)
        if ctx["bracket"]:
            st.caption("Scores are this week's. A playoff game is decided on its two-week total, "
                       "so the win % is for the whole game.")

        render_now_playing()   # so the bar's score moves with each refresh

    _body()
    # Outside the fragment: none of these change on a 30-second refresh.
    _render_gotw(cur, me)
    _render_week_review(cur - 1)
    _render_recap_download(cur - 1)


def render_matchup() -> None:
    st.markdown(_ThemeShim.section_head('<span class="g">Matchup</span>', "your next game &middot; start / sit", page=True),
                unsafe_allow_html=True)
    me = _need_me("Matchup")
    cur = _play_week()
    if me is None:
        return
    if not cur:
        st.info("Matchups show up here once the season kicks off.")
        return
    aw = min(gameday.advice_week(cur, get_week_ctx(cur)["games"]), playoff_home.playoff_window(LG)[1])
    adv = _advice(me, aw)
    ctx = get_week_ctx(aw)
    _remember_week(ctx)
    pair = next((ab for ab in _pairs(ctx, me) if ab[0]["owner"] == me), None)
    if not adv or not pair:
        st.info(f"No matchup for you in Week {aw}.")
        return
    sa, sb = pair
    a, b = _outlook(ctx, sa), _outlook(ctx, sb)
    best = [p for _, p in adv["best"] if p]
    fixed = _outlook(ctx, sa, starters=best)
    pre = sorted((g for g in ctx["games"].values() if g.get("state") == "pre"), key=gameday.kickoff_ts)
    started = _week_started(ctx)
    g = ctx["bracket"].get(me)
    st.markdown(_hero_html(
        me, sb["owner"], photo_a=_top_pid(ctx, sa), photo_b=_top_pid(ctx, sb),
        pill=(f'{_PO_TITLES[g["key"]]} &middot; ' if g else "") + f"Week {aw}" + (" &middot; live" if started else ""),
        big_a=a["final"], big_b=b["final"], kicker="projected", wp=_game_wp(ctx, sa, a, b),
        sub_a="you &middot; lineup as set", sub_b="their lineup as set",
        cells=[("Lineup", f'{len(adv["swaps"])} change{"s" if len(adv["swaps"]) != 1 else ""}'
                + (f' + {len(adv["holes"])} hole' if adv["holes"] else ""),
                f'worth +{adv["best_total"] - adv["set_total"]:.1f} pts'
                + (f' &middot; no {", ".join(adv["holes"])}' if adv["holes"] else ""),
                "amber" if adv["swaps"] or adv["holes"] else "good"),
               ("On bye", str(len(adv["byes"])), "of your skill players", "bad" if adv["byes"] else ""),
               ("Next lock", gameday.kickoff_label(pre[0]) if pre else "&mdash;",
                "first game still to kick off" if pre else "every game has started", ""),
               (f"Week {aw} alone if fixed" if g else "Win prob if fixed", f"{_wp(fixed, b) * 100:.0f}%",
                f"from {_wp(a, b) * 100:.0f}% as it stands", "good")]),
        unsafe_allow_html=True)
    pos_of, team_of = _pos_team_maps()
    flag_out = {o for _, o, _g in adv["swaps"]}
    flag_in = {i for i, _o, _g in adv["swaps"]}
    bench = sorted((p for p in sa["players"] if p not in sa["starters"] and pos_of.get(p) in gameday.SKILL),
                   key=lambda p: -ctx["proj"].get(p, 0.0))
    brows = "".join(
        f'<div class="xl nb{" start" if p in flag_in else ""}"><span class="xl-s">{pos_of.get(p, "")}</span>{_ph_img(p, "xl-f")}'
        f'<div class="xl-n"><b>{_pname(p)}{_START_CHIP if p in flag_in else ""}</b>'
        f'<i>{team_of.get(p, "")} &middot; {gameday.game_label(ctx["games"], team_of.get(p, ""), short=True)}</i></div>'
        + _risk_td(ctx, p).replace('<td class="risk"', '<div class="xl-r"').replace("</td>", "</div>")
        + f'<b class="xl-p">{ctx["proj"].get(p, 0.0):.1f}</b></div>'
        for p in bench)
    st.markdown(
        f'<div class="lockline"></div><div class="wk-cols">'
        f'<div><div class="weyebrow">What to do &middot; Week {aw}</div>{_todo_html(me, adv)}'
        f'<div class="weyebrow pad">Your bench</div><div class="kx xl-wrap">{brows}</div></div>'
        f'<div><div class="weyebrow">Your lineup as set on Sleeper</div>'
        f'{_lineup_rows(ctx, sa, flag=flag_out, show_actual=started)}</div></div>',
        unsafe_allow_html=True)
    with st.expander(f"{_team_of(sb['owner'])}'s lineup as set"):
        st.markdown(_lineup_rows(ctx, sb, show_actual=started), unsafe_allow_html=True)
    if g:
        st.caption(f'The win probability up top is for the whole game, weeks {g["weeks"][0]}–{g["weeks"][-1]}, '
                   "on total points.")
    st.caption(f'As set: {adv["set_total"]:.1f} projected; best available {adv["best_total"]:.1f}. '
               "Projections from Sleeper; a player on bye projects 0. Players whose game has started "
               "stay where they are. " + _RISK_NOTE + " Win probability treats each lineup's total as a range, wider "
               "for riskier positions — Draft Room's model.")




# ------------------------------------------------------------- keeper outlook
# The Kreeper hub's "next year's keepers" screen on this league's engine: what
# each player on your roster would cost to keep next season, how the price
# climbs, and which you'd keep. Built off valueboard.rows, so the prices,
# owned-pick bumps and rookie-slot assignment are exactly the keeper board's.
def _surname(name: str) -> str:
    parts = [w for w in name.split() if w.rstrip(".") not in ("Jr", "Sr", "II", "III", "IV", "V")]
    return parts[-1] if parts else name


def _ladder_steps(r: dict) -> list:
    """[(season, price), ...] for keeping `r` every year he can be kept, then
    the wall. Rookie keepers have no clock. Shared by the keeper outlook and
    the contract cards on Home, so the two can never disagree."""
    nxt = SEASON + 1
    max_years = int(config.keeper_rules()["max_years"])
    if r.get("kind") == "taxi":
        # Two seasons at most, and next year is his second.
        return [(str(nxt), "taxi, free"), (str(nxt + 1), "a keeper slot")]
    if r.get("kind") == "rookie":
        return [(str(nxt), "R%d" % r["cost"]), ("then", "no clock")]
    y = int(r.get("year") or 1)
    anchor = r.get("drafted_round")
    steps = [(str(nxt), "R%d" % r["cost"])]
    for k in range(y + 1, max_years + 1):
        opts = engine.regular_options(anchor, k, r.get("adp"),
                                      from_rookie_draft=bool(r.get("from_rookie_draft")))
        rec = engine.recommended(opts) if opts else None
        steps.append((str(nxt + k - y), "ADP if it helps" if k >= 3 else ("R%d" % rec if rec else "&mdash;")))
    steps.append(("", "the wall" if y < max_years else "franchise or gone"))
    return steps


_BUMPED = " &middot; bumped to a pick you own"


def _keeper_outlook_rows(owner: str, repriced: Dict[str, "engine.Price"] = None) -> list:
    """`repriced` replaces the board's price for anybody the page has moved,
    which is a player brought up off taxi."""
    nxt = SEASON + 1
    kr = config.keeper_rules()
    max_years = int(kr["max_years"])
    pmap = players_map()
    rows = []
    for r in value_rows():
        if str(r["owner_id"]) != str(owner) or r.get("position") not in ("QB", "RB", "WR", "TE"):
            continue
        p_ = (repriced or {}).get(str(r["player_id"]))
        if p_:
            r = {**r, "kind": p_.kind, "cost": p_.final_round, "year": p_.year, "surplus": p_.surplus,
                 "bumped": p_.bumped, "eligible": p_.eligible, "reason": p_.reason,
                 "from_rookie_draft": p_.from_rookie_draft}
        meta = pmap.get(str(r["player_id"])) or {}
        x = {"_pid": str(r["player_id"]), "name": r["name"], "Pos": r["position"],
             "adp": r.get("adp_rank"), "adp_rd": r.get("adp"), "nfl": meta.get("team") or "",
             "Rookie": r["kind"] == "rookie", "cost": r.get("cost"), "Value": r.get("surplus"),
             "ladder": [], "how": "", "blocked": "", "Taxi": r["kind"] == "taxi"}
        if x["Taxi"]:
            x["ladder"] = _ladder_steps(r)
            x["how"] = "On taxi &middot; no pick, no keeper slot"
        elif not r.get("eligible") or not r.get("cost"):
            x["blocked"] = esc(r.get("reason") or "can't be kept")
            x["Value"] = None
        elif x["Rookie"]:
            x["ladder"] = [(str(nxt), "R%d" % r["cost"]), ("then", "no clock")]
            x["how"] = "Rookie keeper &middot; your last picks, no clock"
        else:
            y = int(r.get("year") or 1)
            anchor = r.get("drafted_round")
            x["ladder"] = _ladder_steps(r)
            x["how"] = ("Year %d%s%s" % (y, " &middot; from the rookie draft" if r.get("from_rookie_draft") else "",
                                        (" &middot; drafted R%d" % anchor) if anchor
                                        else "" if r.get("from_rookie_draft") else " &middot; undrafted pickup"))
            if r.get("bumped"):
                x["how"] += _BUMPED
        rows.append(x)

    # The slip: rookie slots from rookie-designated keepers, regular slots from
    # everyone else, best keeper value first.
    n_reg, n_rook = int(kr["regular"]), int(kr["rookie"])
    # A keeper worth less than the pick he costs isn't kept: leave the slot open.
    cands = [x for x in rows if x["Value"] is not None and x["Value"] > 0 and not x["Taxi"]]
    rook = sorted((x for x in cands if x["Rookie"]), key=lambda x: -x["Value"])[:n_rook]
    reg = sorted((x for x in cands if not x["Rookie"]), key=lambda x: -x["Value"])[:n_reg]
    keep_ids = [x["_pid"] for x in rook + reg]
    for x in rows:
        x["verdict"] = "taxi" if x["Taxi"] else "keep" if x["_pid"] in keep_ids else "blocked" if x["blocked"] else "cut"
        x["slot"] = "rookie" if x in rook else "regular"
    cuts = sorted((x for x in rows if x["verdict"] == "cut" and x["Value"] is not None), key=lambda x: -x["Value"])
    if cuts:
        cuts[0]["verdict"] = "next"
    order = _VERDICT_ORDER
    rows.sort(key=lambda x: (order[x["verdict"]], -(x["Value"] if x["Value"] is not None else -99)))
    return rows


def _headshot(pid: str) -> str:
    return (f'<img class="kh-img" src="https://sleepercdn.com/content/nfl/players/thumb/{pid}.jpg" '
            f'onerror="this.style.visibility=\'hidden\'" alt="">')


_VERDICT = {"keep": ("keep", "good"), "next": ("first out", "amber"), "cut": ("cut", ""),
            "blocked": ("blocked", "bad"), "taxi": ("taxi", "good")}
_VERDICT_ORDER = {"keep": 0, "taxi": 1, "next": 2, "cut": 3, "blocked": 4}


def _keeper_card_html(r: dict) -> str:
    lab, tone = _VERDICT[r["verdict"]]
    steps = "".join(
        f'<span class="ks{" now" if i == 0 else ""}"><i>{yr}</i><b>{price}</b></span>'
        + ('<span class="ka">&rarr;</span>' if i < len(r["ladder"]) - 1 else "")
        for i, (yr, price) in enumerate(r["ladder"]))
    if r["blocked"]:
        steps = f'<span class="kb">{r["blocked"]}</span>'
    v = r["Value"]
    val = (f'<div class="kv {"good" if v > 0 else "bad" if v < 0 else ""}"><b>{v:+d}</b><i>value</i></div>'
           if v is not None else
           f'<div class="kv"><b>&mdash;</b><i>{"blocked" if r["blocked"] else "no ADP"}</i></div>')
    adp = f'{SEASON + 1} ADP R{r["adp_rd"]} (#{int(r["adp"])})' if r["adp"] else "no ADP"
    return (f'<div class="kcard2 {r["verdict"]}">{_headshot(r["_pid"])}<div class="kc-main">'
            f'<div class="kc-top"><b>{r["name"]}</b><span class="pos">{r["Pos"]} &middot; {r["nfl"] or "FA"}</span>'
            f'<span class="wchip {tone}">{lab}</span></div>'
            f'<div class="kladder">{steps}</div>'
            f'<div class="kc-how">{r["how"] or "&nbsp;"} &middot; {adp}</div></div>{val}</div>')


_SLOT_LABEL = {"rookie": "Rookie slot", "regular": "Keep", "franchise": "Franchise", "taxi": "Taxi"}
_LET_GO = "Let go"


def _when(stamp) -> str:
    """A saved UTC stamp, or a datetime, in the league's own time."""
    import datetime as _dt
    from zoneinfo import ZoneInfo
    if not hasattr(stamp, "astimezone"):
        try:
            stamp = _dt.datetime.strptime(str(stamp), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=_dt.timezone.utc)
        except ValueError:
            return ""
    zone = ZoneInfo(config.league().get("keeper_timezone") or "America/Indiana/Indianapolis")
    return stamp.astimezone(zone).strftime("%a %-d %b, %-I:%M %p")


def _slip_pick(f, pid: str, choice: str, price) -> None:
    """One player: what he costs, and the buttons for what to do with him."""
    meta = f.pmap.get(pid) or {}
    can = slips.options(f, pid)
    if price is not None and price.final_round:
        cost = "<b>R%d</b>%s" % (price.final_round, " &middot; bumped from R%d" % price.base_round if price.bumped else "")
    elif choice == "taxi":
        cost = "<b>Free</b> on taxi"
    else:
        alone = []
        for slot in (x for x in can if x != "taxi"):
            q = next(iter(slips.price(f, {pid: slot})), None)
            if q and q.final_round:
                alone.append("R%d%s" % (q.final_round, " in a rookie slot" if slot == "rookie" else ""))
        if "taxi" in can:
            alone.append("free on taxi")
        cost = "would cost " + " or ".join(alone) if alone else "can&rsquo;t be kept"
    c1, c2 = st.columns([3, 2], vertical_alignment="center")
    with c1:
        st.markdown('<div class="kpick%s">%s<div><b>%s</b><span>%s &middot; %s &middot; %s</span></div></div>' % (
            " on" if choice else "", _headshot(pid), esc(f.name(pid)), esc(meta.get("position") or ""),
            esc(meta.get("team") or "FA"), cost), unsafe_allow_html=True)
    with c2:
        if can:
            st.segmented_control(f.name(pid), [_SLOT_LABEL[x] for x in can] + [_LET_GO],
                                 key="ks_%s_%s" % (f.owner, pid), label_visibility="collapsed")


def _suggested(f) -> Dict[str, str]:
    """The best legal slip, with everybody who can stay on taxi left there."""
    active = [p for p in f.roster if p not in f.staying]
    best = {str(p.player_id): p.kind for p in valueboard.slip(active, f.owned, hist=f.hist, pmap=f.pmap)
            if p.eligible}
    return {**best, **{p: "taxi" for p in f.staying}}


def _slip_set(owner: str, roster: list, choices: dict) -> None:
    for pid in roster:
        st.session_state["ks_%s_%s" % (owner, pid)] = _SLOT_LABEL.get(choices.get(pid), _LET_GO)


def _save_slip(year: int, choices: dict) -> None:
    try:
        with st.spinner("Checking with Sleeper and saving\u2026"):
            slips.file(VIEW, choices, year, LG)
    except storage.Refused as no:
        st.session_state["slip_said"] = ("bad", "Not saved. %s" % no)
    except Exception as exc:          # noqa: BLE001
        st.session_state["slip_said"] = ("bad", "Not saved: GitHub did not take it. What you filed before, if "
                                                "anything, still stands. Try again in a minute. (%s)" % type(exc).__name__)
    else:
        st.session_state["slip_said"] = ("good", "Saved.")
    st.rerun()


def render_slip_editor() -> None:
    """Choose keepers, see what they cost, and file them. The page only offers
    and explains: slips.file decides what can be saved, from Sleeper, again."""
    year = SEASON + 1
    kr = config.keeper_rules()
    f = slips.facts(VIEW, year, LG, hist=page_history(), pmap=players_map())
    value_rows()                      # installs the keeper-value curve
    try:
        data = storage.load(year)
    except Exception:                 # noqa: BLE001
        data = {}
    mine, final = storage.teams(data).get(VIEW), slips.locked(year, data)
    filed = slips.choices_of(mine) if mine is not None else None

    if filed is not None and not final:       # whoever has left is flagged below, not an unsaved change
        filed = {p: x for p, x in filed.items() if p in f.roster}
    start = filed if filed is not None else {} if final else _suggested(f)
    if ("ks_%s" % VIEW) not in st.session_state:
        st.session_state["ks_%s" % VIEW] = True
        _slip_set(VIEW, f.roster, start)
    back = {v: k for k, v in _SLOT_LABEL.items()}
    choices = filed or {} if final else {
        p: back[st.session_state["ks_%s_%s" % (VIEW, p)]] for p in f.roster
        if st.session_state.get("ks_%s_%s" % (VIEW, p)) in back}
    here = {p: x for p, x in choices.items() if p in f.roster and x in slips.options(f, p)}
    priced = slips.price(f, here)
    by = {str(p.player_id): p for p in priced}
    errs = [] if final else slips.problems(f, choices)

    n = Counter("rookie" if x == "rookie" else "taxi" if x == "taxi" else "regular" for x in choices.values())
    best = max(priced, key=lambda p: p.surplus or -99, default=None)
    st.markdown(_bh("ink", "Your slip · %d of %d keepers · %d of %d regular, %d of %d rookie" % (
        n["regular"] + n["rookie"], int(kr["total"]), n["regular"], int(kr["regular"]), n["rookie"], int(kr["rookie"]))
                    + (" · %d on taxi" % n["taxi"] if n["taxi"] else ""),
                    theme.signed(engine.total_surplus(priced)),
                    "keeper value across the slip" + (
                        f' — <b>{esc(best.name)}</b> at R{best.final_round} is the best of it'
                        if best and best.final_round else ""),
                    photo=best.player_id if best else None), unsafe_allow_html=True)

    when = slips.deadline(year)
    stand = ("Filed %s." % _when(mine.get("submitted_at")) if mine is not None else
             "Nothing was filed, so nobody is kept." if final else
             "<b>Not filed.</b> What is below is a suggestion until you save it.")
    if mine is not None and not final and filed != choices:
        stand += " <b>You have changes that are not saved.</b>"
    elif mine is not None and not (mine.get("entries")):
        stand += " <b>Keeping nobody.</b>"
    st.markdown('<div class="banner">%s %s %s</div>' % (
        stand,
        "Keepers are locked." if final else
        "Due %s. You can change it until then." % _when(when) if when else
        "No deadline is set yet, so you can still change it.",
        filed_line(year) + ("" if final else " The site tells other teams that you filed, not who you kept, until keepers lock.")),
        unsafe_allow_html=True)
    changed = slips.review(mine, f) if mine is not None else []
    if changed:
        for line in changed:
            st.markdown('<div class="banner" style="border-color:var(--warn)"><b>Since you filed:</b> %s%s</div>' % (
                esc(line), "" if final else " Your slip is as you left it. Save again to update it."),
                unsafe_allow_html=True)

    if final:
        _slip_cards(mine, f)
    else:
        theme.bar("Choose your keepers", "%d regular &middot; %d rookie &middot; %d taxi" % (
            int(kr["regular"]), int(kr["rookie"]), int(config.taxi_rules()["slots"])))
        value = {str(x["player_id"]): x["surplus"] if x["surplus"] is not None else -99 for x in value_rows()}
        with st.container(key="kpicks"):
            for pid in sorted(f.roster, key=lambda p: -value.get(p, -99)):
                _slip_pick(f, pid, choices.get(pid, ""), by.get(pid))
        theme.bar("What you are filing", "for the %d draft" % year)
        st.markdown("".join(contract_card(p) for p in priced) or
                    '<div class="banner"><b>No keepers.</b> Saving this keeps nobody.</div>', unsafe_allow_html=True)
        parked = [p for p, x in here.items() if x == "taxi"]
        spots = int(config.taxi_rules()["slots"])
        theme.bar("Your taxi in %d" % year, "%d of %d spots &middot; free, and outside your %d keepers" % (
            len(parked), spots, int(kr["total"])))
        st.markdown("".join(contract_card(valueboard.price_for(p, hist=f.hist, pmap=f.pmap, stays_on_taxi=True))
                            for p in parked) + (
            '<div class="banner"><b>%d open spot%s.</b> Only a rookie you draft in %d can fill %s.</div>' % (
                spots - len(parked), "" if spots - len(parked) == 1 else "s", year,
                "it" if spots - len(parked) == 1 else "one") if len(parked) < spots else ""),
            unsafe_allow_html=True)
        for e in errs:
            st.markdown('<div class="banner" style="border-color:var(--bad);color:var(--bad)">%s</div>' % esc(e),
                        unsafe_allow_html=True)
        said = st.session_state.pop("slip_said", None)
        if said:
            st.markdown('<div class="banner" style="border-color:var(--%s)" role="status"><b>%s</b></div>' % (
                said[0], esc(said[1])), unsafe_allow_html=True)
        if not _qp("team"):
            # A bare link opens on the default team, and must not file for it.
            st.markdown('<div class="tiny" style="margin:8px 0">Pick your team to save.</div>'
                        + _picker_html(compact=True), unsafe_allow_html=True)
        else:
            c1, c2, c3 = st.columns([2, 1, 1])
            if c1.button("Save %s\u2019s slip%s" % (_first(VIEW), "" if priced else ": keep nobody"),
                         type="primary", disabled=bool(errs) or (filed == choices and not changed), use_container_width=True,
                         key="slip_save"):
                _save_slip(year, choices)
            c2.button("Use the suggestion", use_container_width=True, key="slip_suggest",
                      on_click=_slip_set, args=(VIEW, f.roster, _suggested(f)))
            if filed is not None:
                c3.button("Back to what I filed", use_container_width=True, key="slip_back",
                          on_click=_slip_set, args=(VIEW, f.roster, filed), disabled=filed == choices)
        storage_note()

    # Everybody whose status the page moved: off taxi, or into another slot.
    moved = {p: by.get(p) or engine.allocate([valueboard.price_for(p, hist=f.hist, pmap=f.pmap)], f.owned)[0]
             for p in f.staying if choices.get(p) != "taxi"}
    _render_slip_outlook(VIEW, by, moved)


def _slip_cards(mine, f) -> None:
    """A locked slip, at the prices it was filed with."""
    rows = [(e.get("name") or f.name(e["player_id"]), "R%d" % e["round"] if e.get("round") else "&mdash;",
             {"rookie": "Rookie keeper", "franchise": "Franchise"}.get(e["kind"], "Regular keeper"))
            for e in (mine or {}).get("entries") or []] + [
            (f.name(p), "Free", "Stays on taxi") for p in (mine or {}).get("taxi") or []]
    if rows:
        theme.bar("Your keepers", "as filed")
        ledger_table(["Player", "Cost", ""], [[
            '<div style="font-weight:650">%s</div>' % esc(a), '<span class="mono">%s</span>' % b,
            '<span class="tiny">%s</span>' % c] for a, b, c in rows])


def _render_slip_outlook(me: str, on_slip: Dict[str, "engine.Price"],
                         repriced: Dict[str, "engine.Price"] = None) -> None:
    """What used to be the in-season "2027 Keepers" page, under the slip it
    duplicated: what the slip means for the rest of this season, and every
    player on the roster priced year by year. Keep / first-out / cut come from
    the slip above, so the two can never tell you different things."""
    nxt = SEASON + 1
    rows = _keeper_outlook_rows(me, repriced)
    if not rows:
        return
    for r in rows:
        if r["verdict"] not in ("blocked", "taxi"):
            r["verdict"] = "keep" if r["_pid"] in on_slip else "cut"
        # The bump depends on who else is on the slip, so a player on THIS slip
        # shows the round he lands on here, not in the league-wide projection.
        p_ = on_slip.get(r["_pid"])
        if p_ and p_.final_round and r["ladder"]:
            r["ladder"][0] = (r["ladder"][0][0], "R%d" % p_.final_round)
            r["Value"] = p_.surplus
            r["how"] = r["how"].replace(_BUMPED, "") + (_BUMPED if p_.bumped else "")
    cuts = sorted((r for r in rows if r["verdict"] == "cut" and r["Value"] is not None),
                  key=lambda r: -r["Value"])
    if cuts:
        cuts[0]["verdict"] = "next"
    order = _VERDICT_ORDER
    rows.sort(key=lambda r: (order[r["verdict"]], -(r["Value"] if r["Value"] is not None else -99)))
    keeps = [r for r in rows if r["verdict"] == "keep"]
    blocked = [r for r in rows if r["verdict"] == "blocked"]
    notes = []
    for b in blocked[:1]:
        notes.append(("&#8856;", f'{b["name"]} can\'t be kept in {nxt}',
                      f'{b["blocked"].replace("&middot;", "—")}. From here he\'s a rental, so his trade value only falls.',
                      "bad"))
    cheap = [r for r in keeps if (r["Value"] or 0) >= 25]
    if cheap:
        notes.append(("&#9678;", ", ".join(r["name"] for r in cheap[:3]),
                      "Cost a late pick and are worth an early one — build trades around them, don't sell them.",
                      "good"))
    nxt_out = next((r for r in rows if r["verdict"] == "next"), None)
    if nxt_out:
        notes.append(("!", f'{nxt_out["name"]} is the first one out',
                      f'{nxt_out["Value"]:+d} value. If a keeper above gets hurt or traded, he\'s the replacement.',
                      ""))
    notes.append(("$", "An undrafted waiver add keeps at your last pick",
                  "So a mid-season breakout is the cheapest keeper there is. Anyone drafted here keeps the price he had.", "good"))
    st.markdown('<div class="weyebrow pad">What this changes now</div>' + "".join(
        f'<div class="todo {c}"><span class="ic">{ic}</span><div><b>{t}</b><span>{s_}</span></div></div>'
        for ic, t, s_, c in notes), unsafe_allow_html=True)
    st.markdown(_ThemeShim.section_head("Your roster, <span class=\"g\">priced year by year</span>",
                                        "keep / first out / cut, straight off the slip above"),
                unsafe_allow_html=True)
    st.markdown('<div class="kgrid">' + "".join(_keeper_card_html(r) for r in rows) + "</div>",
                unsafe_allow_html=True)


@st.cache_data(ttl=900, show_spinner="Simulating the rest of the season…")
def get_playoff_outlook(me, week):
    return playoffs.outlook(league_id=config.league_id(), season=SEASON, week=week, me=me)


@st.cache_data(ttl=3600, show_spinner=False)
def get_playoff_slate(me, week, slots, weeks):
    return playoffs.playoff_slate(config.league_id(), SEASON, week, me, list(slots), list(weeks))


def _render_lit_bracket() -> None:
    """Both brackets as they stand, on one tilted plane. The top four play for
    the title; the bottom four are the Chase, and they are the ones that glow -
    in this league they play for the FAAB pot and for lottery balls."""
    try:
        rows = season.standings()
    except Exception:          # noqa: BLE001
        return
    if not rows or not any(r["results"] for r in rows):
        return
    cut = int(config.league()["playoff_teams"])

    def seat(r, i, cls):
        o = r["owner_id"]
        return (f'<div class="seat {cls}{" me" if o == VIEW else ""}" style="--dl:{i * .07:.2f}s">'
                f'<em>{r["place"]}</em>{_mgr_face(o)}<b>{esc(team_of(o))}</b>'
                f'<span>{esc(r["record"])} &middot; {r["points_for"]:,.0f}</span></div>')
    top = [r for r in rows if r["place"] <= cut]
    rest = [r for r in rows if r["place"] > cut]
    theme.bar("Both brackets", "as it stands &middot; top %d for the title, the rest for the pot" % cut)
    st.markdown('<div class="kx brk"><div class="brk-c"><span>The bracket</span>'
                + "".join(seat(r, i, "pot") for i, r in enumerate(top))
                + '</div><div class="brk-c cz"><span>The Chase &middot; FAAB pot + lottery balls</span>'
                + "".join(seat(r, i + len(top), "chase") for i, r in enumerate(rest))
                + '</div></div>', unsafe_allow_html=True)


@st.cache_data(ttl=300, show_spinner=False)
def _chase_points(weeks: tuple) -> dict:
    """{roster_id: points} summed over `weeks` - a Chase round is two weeks."""
    out = {}
    for wk in weeks:
        try:
            rows = sleeper.get_matchups(LG, int(wk), ttl=120) or []
        except Exception:      # noqa: BLE001
            continue
        for r in rows:
            out[int(r["roster_id"])] = out.get(int(r["roster_id"]), 0.0) + float(r.get("points") or 0)
    return out


def render_chase() -> None:
    """The Chase: the four teams that miss the playoffs, weeks 14-17, playing
    for the FAAB pot and for lottery balls. Before week 14 it is the bracket as
    Sleeper has it seeded today; from week 14 it is live, round by round."""
    s_ = playoffs._settings(LG)
    pw = list(s_["playoff_weeks"])
    rw = list(s_.get("round_weeks") or [2, 2])
    cur = season.current_week() or 1
    r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in sleeper.get_rosters(LG) or []}
    try:
        bracket = sleeper.get_losers_bracket(LG) or []
    except Exception:          # noqa: BLE001
        bracket = []
    rows = season.standings()
    spent = sum(r["spent"] for r in rows)
    cap = int(pot.cap_amount()[0])
    # the settlement's own number: the pot up to the cap, plus his cut of anything over it
    to_winner = int(_po_money()["cash"][5])
    started = cur >= pw[0] if pw else False
    weights = config.lottery_weights()
    cut = int(config.league()["playoff_teams"])
    chase_balls = list(weights[:len(rows) - cut])          # [lost out, third, runner-up, winner]

    st.markdown(_bh("royal", "The Chase · weeks %d–%d" % (pw[0], pw[-1]) if pw else "The Chase",
                    "$%d" % to_winner,
                    "to the Chase winner %s &mdash; and %d lottery balls instead of %d" % (
                        "right now" if spent < cap else "(the $%d cap and a cut of the overflow)" % cap if to_winner > cap
                        else "(the cap, full)",
                        chase_balls[-1] if chase_balls else 0, chase_balls[0] if chase_balls else 0)),
                unsafe_allow_html=True)
    if not started:
        st.markdown('<div class="tiny" style="margin:0 0 12px">The Chase starts in week %d. Until '
                    'then this is the bracket as Sleeper has it seeded <b>today</b> &mdash; the bottom '
                    'four of the table &mdash; and it moves every Sunday.</div>' % pw[0],
                    unsafe_allow_html=True)

    def round_weeks(r):
        a = sum(rw[:r - 1])
        return tuple(pw[a:a + rw[r - 1]]) if r - 1 < len(rw) else ()

    def team(rid, pts, won, live_):
        o = r2o.get(int(rid)) if rid else None
        if not o:
            return '<div class="ch-t tbd"><b>To be decided</b></div>'
        sc = ("%.1f" % pts) if live_ else ""
        return (f'<div class="ch-t{" w" if won else ""}{" me" if o == VIEW else ""}">{_mgr_face(o)}'
                f'<div><b>{esc(team_of(o))}</b><span>{esc(_first(o))} &middot; {_rec_of(o)}</span></div>'
                f'<em>{sc}</em></div>')

    names = {1: "Semi-final", 2: "Final"}
    for r in sorted({m["r"] for m in bracket}):
        wks = round_weeks(r)
        live_ = bool(wks) and cur >= wks[0]
        pts = _chase_points(wks) if live_ else {}
        done = bool(wks) and cur > wks[-1]
        theme.bar("Round %d · %s" % (r, names.get(r, "Round %d" % r)),
                  "weeks %s &middot; %s" % ("–".join(str(w) for w in (wks[0], wks[-1])) if wks else "?",
                                            "final" if done else "live" if live_ else "two weeks of points"))
        cards = []
        for m in sorted((m for m in bracket if m["r"] == r), key=lambda m: m.get("p") or 0):
            t1, t2 = m.get("t1"), m.get("t2")
            p1, p2 = pts.get(int(t1), 0.0) if t1 else 0.0, pts.get(int(t2), 0.0) if t2 else 0.0
            w = m.get("w")
            label = {1: "for the pot", 3: "doesn&rsquo;t count"}.get(m.get("p"), "")
            stake = ""
            if m.get("p") == 1:
                stake = ("winner takes $%d and %d balls &middot; loser %d balls"
                         % (to_winner, chase_balls[-1], chase_balls[-2])) if len(chase_balls) >= 2 else ""
            elif m.get("p") == 3 and len(chase_balls) >= 4:
                a_, b_ = (r2o.get(int(t)) if t else None for t in (t1, t2))
                stake = _po_flat_txt(a_, b_, {x["owner_id"]: x["place"] for x in rows}, chase_balls[1], chase_balls[0])
            else:
                stake = "winner plays for the pot &middot; loser gets %d or %d balls, by regular season" % (
                    chase_balls[1], chase_balls[0]) if len(chase_balls) >= 4 else "winner plays for the pot"
            cards.append(
                f'<div class="ch-m">{team(t1, p1, w and int(w) == int(t1 or -1), live_)}'
                f'<div class="ch-v">{label or "v"}</div>{team(t2, p2, w and int(w) == int(t2 or -1), live_)}'
                f'<div class="ch-s">{stake}</div></div>')
        st.markdown('<div class="kx ch-r">' + "".join(cards) + '</div>', unsafe_allow_html=True)

    _render_lit_bracket()
    st.markdown('<div class="tiny" style="margin-top:6px">The pot is every FAAB dollar bid this '
                'season; the Chase winner takes the first $%d of it, and anything over that '
                'is split between the top three and him. Balls are next year\'s lottery weight &mdash; winning '
                'the Chase costs you %d of them against finishing last. The two that lose in round 1 '
                'finish 7th and 8th by regular season; the game between them does not count.</div>' % (
                    cap, (chase_balls[0] - chase_balls[-1]) if chase_balls else 0),
                unsafe_allow_html=True)


def _render_title_bracket(state: dict) -> None:
    """The Playoffs page once the bracket is what's being played: the title
    side's games, then where each of its teams can still finish. The Chase's
    side of the same simulation has its own page."""
    money = _po_money()
    now, later = _po_round_keys(state)
    games = [k for k in now + later if state["games"][k]["kind"] == "W"]
    done = [k for k in ("sf1", "sf2") if state["round"] and k in state["games"]]
    st.markdown(_PO_CSS, unsafe_allow_html=True)
    theme.bar("The title bracket", "two-week games, total points")
    st.markdown('<div class="pomain"><div class="pocs">'
                + "".join(_po_card(state, state["games"][k], money) for k in games) + "</div></div>",
                unsafe_allow_html=True)
    if done:
        theme.bar("How they got here", "the semifinals")
        st.markdown('<div class="pomain"><div class="pocs">'
                    + "".join(_po_card(state, state["games"][k], money) for k in done) + "</div></div>",
                    unsafe_allow_html=True)
    title = playoff_home.title_odds(state)
    side = [o for o in state["seeds"] if state["seed_of"][o] <= int(config.league()["playoff_teams"])]
    rows = "".join(
        f'<div class="ptod{" me" if o == VIEW else ""}"><div class="nm">{_mgr_face(o)}<div><b>{esc(_first(o))}</b>'
        f'<small>seed {state["seed_of"][o]} &middot; {_po_rec(o)}</small></div></div>'
        + "".join(f'<span class="{"t" if p == 1 else ""}">'
                  f'{_po_pct(state["place"][o].get(p, 0)) if p > 1 or title[o]["alive"] else "out"}</span>' for p in (1, 2, 3, 4))
        + "</div>" for o in sorted(side, key=lambda o: [-state["place"][o].get(p, 0) for p in (1, 2, 3, 4)]))
    theme.bar("Where they finish", "the same 12,000 simulations as Home")
    st.markdown('<div class="pomain"><div class="potab"><div class="ptod th"><b>Team</b><b>Title</b><b>2nd</b>'
                f'<b>3rd</b><b>4th</b></div>{rows}</div></div>', unsafe_allow_html=True)


def render_playoffs() -> None:
    """The Draft Room's Playoffs tab: the rest of the season 10,000 times on the
    real schedule — your seed spread, win % each week, the biggest game, the
    league table and your starters' playoff-week matchups. The Chase bracket's
    money is on The Pot; this is only who gets in."""
    wk = _play_week()
    out = get_playoff_outlook(VIEW, wk)
    state = None if out.get("sim") else _bracket_now()
    if state and state.get("games"):
        _render_title_bracket(state)
    slate = None
    if VIEW and out["settings"]["playoff_weeks"]:
        try:
            slate = get_playoff_slate(VIEW, wk, tuple(out["settings"]["slots"]),
                                      tuple(out["settings"]["playoff_weeks"]))
        except Exception:  # noqa: BLE001 — a schedule hiccup must not take the page down
            slate = {"rows": []}
    playoffs_view.render(out, VIEW, who, slate, bracket=bool(state),
                         pick_team_hint="Pick your team from the masthead to see where you finish.")


def render_week(leaf=None):
    {"live": render_live, "matchup": render_matchup,
     }.get(leaf or "live", render_live)()


# ------------------------------------------------------------- playoff Home
# From the last regular-season week until the final, Home is the playoff
# page, in the shape Babies and Boomer's has: the Bracket Grid hero
# (halfmen/static/grid_playoffs.html), your game, this round leg by leg, the
# games still to come, what every finish is worth - cash AND next year's
# lottery balls - and the season's honours. Every number comes from
# halfmen/playoff_home.py (Sleeper's own brackets, played out). This league's
# format, not B&B's: 1 v 4 and 2 v 3 for the title, 5 v 8 and 6 v 7 in the
# Chase, every round two weeks on the two-week total.
# It follows the real NFL week (playoff_home.nfl_week), from the last
# regular-season week through the week after the final. Preview any time
# with ?playoffs=1, or ?po_week=N to see week N (the weeks before it that
# haven't been played yet count at their projections); ?playoffs=0 turns
# it off.
_PO_SHORT = {"sf1": "Semifinal", "sf2": "Semifinal", "title": "The final", "third": "3rd place", "c1": "Chase round 1",
             "c2": "Chase round 1", "cfinal": "Chase final", "seventh": "Doesn't count"}
_PO_TITLES = {"sf1": "Semifinal", "sf2": "Semifinal", "title": "The final", "third": "3rd-place game",
              "c1": "The Chase &middot; round 1", "c2": "The Chase &middot; round 1",
              "cfinal": "The Chase final", "seventh": "7th-place game (doesn&rsquo;t count)"}
# where a game's winner and loser go (or what they finish), for the WIN / LOSE lines
_PO_DEST = {"sf": ("the final", "the 3rd-place game"), "title": ("champion", "runner-up"),
            "third": ("3rd place", "4th place"), "c": ("the Chase final", "7th or 8th, by regular season"),
            "cfinal": ("the Chase and the pot", "6th place")}
_PO_PLACE = {1: "Champion", 2: "Runner-up", 3: "3rd", 4: "4th", 5: "Chase winner", 6: "6th", 7: "7th", 8: "8th"}


def _po_week():
    """(the week the playoff Home shows, the real NFL week), or None for the
    regular Home. Never raises."""
    try:
        q = st.query_params
        lo, hi = playoff_home.playoff_window(LG)
        nfl = playoff_home.nfl_week()
        wk = playoff_home.home_week(nfl, lo, hi, q.get("po_week"), q.get("playoffs"))
    except Exception:          # noqa: BLE001
        return None
    return None if wk is None else (wk, nfl)


@st.cache_data(ttl=180, show_spinner=False)
def get_playoff_home(cur: int, played: int = 0):
    """Both brackets simulated from week `cur` (cached three minutes);
    `played` is the real NFL week, for a preview of a later one."""
    order = [r["owner_id"] for r in season.standings()]
    return playoff_home.bracket_state(LG, SEASON, cur, order, n_sims=12000, played=played or None)


def _po_money() -> dict:
    """What every finish pays today: the prize pool plus the live FAAB pot,
    settled the way the pot page settles it."""
    try:
        spends = pot.spend_from_rosters(LG)
        traded = pot.traded_net(LG)
    except Exception:          # noqa: BLE001
        spends, traded = {}, {}
    s = pot.settle({o: spends.get(o, 0) for o in owner_ids()}, traded=traded)
    first, second, third = (int(round(pot.prize(k) or 0)) for k in ("first", "second", "third"))
    w = config.lottery_weights()            # worst first: 8th place takes w[0]
    return {"cash": {1: first + s.to_champion, 2: second + s.to_second, 3: s.third_total, 5: s.chase_total},
            "pot": s.total, "cap": s.cap, "balls": {p: w[len(w) - p] for p in range(1, len(w) + 1)},
            "drum": sum(w)}


def _po_pct(x: float) -> str:
    return f"{x:.0f}%" if 1 <= x <= 99 or x in (0, 100) else "&lt;1%" if x < 1 else "&gt;99%"


def _po_wks(weeks) -> str:
    return f"Wk {weeks[0]}" if len(weeks) == 1 else f"Wks {weeks[0]}&ndash;{weeks[-1]}"


def _po_recs() -> dict:
    return {r["owner_id"]: r for r in season.standings()}


def _po_rec(o) -> str:
    return (_po_recs().get(o) or {}).get("record", "")


def _po_cash_txt(amounts) -> str:
    """[590, 240] -> "$590 or $240"; a 0 reads "nothing"; all 0 -> "no cash"."""
    if not any(amounts):
        return "no cash"
    return " or ".join(f"${a:,}" if a else "nothing" for a in amounts)


def _po_balls_txt(balls) -> str:
    n = " or ".join(str(b) for b in balls)
    return f"{n} ball{'s' if balls[-1] != 1 else ''}"


def _po_result(g: dict, money: dict, win: bool) -> str:
    """What winning (or losing) this game is worth in this league: where it
    sends you, the cash and the 2027 lottery balls."""
    key = g["key"]
    dest = _PO_DEST["sf" if key in ("sf1", "sf2") else "c" if key in ("c1", "c2") else key][0 if win else 1]
    oc = playoff_home.outcome(playoff_home.PLACES[key][0 if win else 1], money["cash"], money["balls"])
    when = f' ({_po_wks([w + 2 for w in g["weeks"]])})' if g["round"] == 1 and (win or g["kind"] == "W") else ""
    most = ", the most in the drum" if max(oc["balls"]) == max(money["balls"].values()) and len(oc["balls"]) == 1 else ""
    fewest = ", the fewest" if oc["balls"] == [min(money["balls"].values())] else ""
    return (f'{dest}{when} &middot; <b>{_po_cash_txt(oc["cash"])}</b> &middot; '
            f'<b>{_po_balls_txt(oc["balls"])}</b> in the {SEASON + 1} drum{most}{fewest}')


def _po_flat_txt(a, b, seed_of: dict, balls7: int, balls8: int) -> str:
    """What the 7th-place game is worth, which is nothing."""
    if not (a and b):
        return (f"Nothing at stake. The two that lose in round 1 finish 7th ({balls7} balls) and 8th "
                f"({balls8} balls) by regular season.")
    up, down = playoff_home.last_two(a, b, seed_of)
    return (f"Nothing at stake. Lottery set by regular season: <b>{esc(_first(up))} 7th, {balls7} balls</b> &middot; "
            f"<b>{esc(_first(down))} 8th, {balls8} balls</b>.")


def _po_stakes(g: dict, money: dict, seed_of: dict, cls: str = "pos") -> str:
    if not g["counts"]:
        return (f'<div class="{cls} flat"><p>'
                f'{_po_flat_txt(g["a"], g["b"], seed_of, money["balls"][7], money["balls"][8])}</p></div>')
    return (f'<div class="{cls}"><span class="w">WIN</span><p>{_po_result(g, money, True)}</p></div>'
            f'<div class="{cls}"><span class="l">LOSE</span><p>{_po_result(g, money, False)}</p></div>')


def _po_title(state: dict, g: dict) -> str:
    s = state["seed_of"]
    if g["a"] and g["b"] and g["round"] == 1:
        return f'{_PO_TITLES[g["key"]]} &middot; {s.get(g["a"], "")} v {s.get(g["b"], "")}'
    return _PO_TITLES[g["key"]]


def _po_leg(leg: dict, side: str) -> str:
    kind, pts = leg[side]
    if kind == "final":
        return f'<u class="final"><small>wk {leg["week"]}</small>{pts:.1f}</u>'
    if kind == "live":
        return f'<u class="live"><small>wk {leg["week"]} &middot; live</small>{pts:.1f}</u>'
    return f'<u class="fut"><small>wk {leg["week"]}</small>proj {pts:.0f}</u>'


def _po_row(state: dict, g: dict, side: str) -> str:
    """One team in a game card: face, seed + name, record, both legs, the
    total so far, the projection, win %."""
    o = g[side]
    win = (g["winner"] == o) if g["state"] == "final" else None
    p = g.get("p_a")
    pct = None if p is None else (p if side == "a" else 100 - p)
    tot = g["tot_" + side] if g["state"] != "future" else g["proj_" + side]
    sub = "final" if g["state"] == "final" else "projected" if g["state"] == "future" else f'proj {g["proj_" + side]:.0f}'
    legs = "".join(_po_leg(l, side) for l in g["legs"])
    return (f'<div class="por{" me" if o == VIEW else ""}{" won" if win else " lost" if win is False else ""}">'
            f'{_mgr_face(o)}<div class="pn"><b><i>{state["seed_of"].get(o, "")}</i>{esc(_first(o))}'
            f'{" (you)" if o == VIEW else ""}</b><small>{esc(team_of(o))} &middot; {_po_rec(o)}</small></div>'
            f'<div class="plg">{legs}</div><div class="ptot"><strong>{tot:.1f}</strong><small>{sub}</small></div>'
            + (f'<em>{_po_pct(pct)}</em>' if pct is not None and g["state"] != "final" else
               f'<em class="{"adv" if win else "out"}">{"WON" if win else "LOST"}</em>' if win is not None else "<em></em>")
            + '</div>')


def _po_pending(state: dict, g: dict) -> str:
    """A round-2 game before its teams are set: who can be in it, and how likely."""
    reach = g.get("reach") or {}
    groups = [x for x in (g.get("cands_a"), g.get("cands_b")) if x]
    s = state["seed_of"]
    out = []
    for grp in groups:
        chips = "".join(f'<span class="who{" me" if o == VIEW else ""}">{_mgr_face(o)}<b><i>{s.get(o, "")}</i>'
                        f'{esc(_first(o))}</b> <em>{_po_pct(reach.get(o, 0))}</em></span>' for o in grp)
        out.append(f'<div class="pog">{chips}</div>')
    feed = {"title": "the winners of 1 v 4 and 2 v 3", "third": "the losers of 1 v 4 and 2 v 3",
            "cfinal": "the winners of 5 v 8 and 6 v 7", "seventh": "the losers of 5 v 8 and 6 v 7"}[g["key"]]
    return (f'<div class="popend">{"<i>v</i>".join(out)}</div>'
            f'<div class="pnote">{feed}, over the two weeks &middot; % = chance each gets there</div>')


def _po_card(state: dict, g: dict, money: dict) -> str:
    mine = VIEW in (g["a"], g["b"])
    if g["a"] and g["b"]:
        body = _po_row(state, g, "a") + _po_row(state, g, "b")
        if g["state"] == "live":
            done = sum(1 for l in g["legs"] if l["a"][0] != "proj")
            sub = f'{_po_wks(g["weeks"])} &middot; two-week total &middot; leg {max(done, 1)} of {len(g["weeks"])}'
        else:
            sub = f'{_po_wks(g["weeks"])} &middot; two-week total'
        bar = (f'<div class="pobar"><i style="width:{g["p_a"]:.0f}%"></i></div>'
               if g["p_a"] is not None and g["state"] != "final" else "")
    else:
        body, sub, bar = _po_pending(state, g), _po_wks(g["weeks"]), ""
    badge = {"live": '<span class="pobadge live">LIVE</span>', "final": '<span class="pobadge">FINAL</span>'}.get(g["state"], "")
    return (f'<div class="poc {g["kind"]}{" mine" if mine else ""}"><div class="poh"><b>{_po_title(state, g)}</b>'
            f'{badge}<span>{sub}</span></div>{body}{bar}{_po_stakes(g, money, state["seed_of"])}</div>')


def _po_round_keys(state: dict):
    """(this round's games, the games still to come)."""
    if state["round"] == 0:
        return ["sf1", "sf2", "c1", "c2"], ["title", "third", "cfinal", "seventh"]
    return ["title", "third", "cfinal", "seventh"], []


def _po_my_card(state: dict, money: dict) -> str:
    """The viewer's game as a fight card: you in this site's print from the
    left, them mirrored from the right, both legs, the projection, and what
    a win and a loss are each worth."""
    key = playoff_home.my_game(state["games"], VIEW)
    if not key:
        return ""
    g = state["games"][key]
    my_side = "a" if g["a"] == VIEW else "b"
    opp_side = "b" if my_side == "a" else "a"
    opp = g[opp_side]
    p_me = None if g["p_a"] is None else (g["p_a"] if my_side == "a" else 100 - g["p_a"])
    my_look = "blue" if g["kind"] == "W" else "riso"

    def side(o, sd, look, flip):
        src, _m = _mgr_body(str(o), look)
        art = (f'<img class="cut{" flip" if flip else ""}" src="{src}" alt="">' if src
               else f'<div class="cutf">{_mgr_face(o)}</div>')
        legs = " &middot; ".join(
            f'wk {l["week"]} ' + (f'{l[sd][1]:.1f}' if l[sd][0] != "proj" else f'proj {l[sd][1]:.0f}') for l in g["legs"])
        tot = g["tot_" + sd] if g["state"] != "future" else g["proj_" + sd]
        return (f'<div class="pmy-s{" me" if o == VIEW else ""}{" r" if flip else ""}"><div class="pmy-art {look}">{art}</div>'
                f'<div class="pmy-n"><i>{state["seed_of"].get(o, "")}</i>{esc(_first(o))}{"<u> &middot; you</u>" if o == VIEW else ""}</div>'
                f'<small>{esc(team_of(o))} &middot; {_po_rec(o)}</small>'
                f'<div class="pmy-t">{tot:.1f}</div><small class="lg">{legs}</small></div>')
    n = len(g["weeks"])
    if g["state"] == "final":
        mid = f'<b>{"WON" if g["winner"] == VIEW else "LOST"}</b><span>final</span>'
    else:
        done = sum(1 for l in g["legs"] if l["a"][0] != "proj")
        mid = (f'<b>{_po_pct(p_me) if p_me is not None else "&mdash;"}</b><span>to win the two-week game</span>'
               f'<small>proj {g["proj_" + my_side]:.0f}&ndash;{g["proj_" + opp_side]:.0f}</small>'
               + (f'<small>leg {max(done, 1)} of {n}</small>' if g["state"] == "live" else ""))
    head = f'Your game &middot; {_po_title(state, g)} &middot; {_po_wks(g["weeks"])}'
    return (f'<div class="pmy {g["kind"]}"><div class="pmy-h">{head}</div><div class="pmy-g">'
            f'{side(VIEW, my_side, my_look, False)}<div class="pmy-m"><em>VS</em>{mid}</div>{side(opp, opp_side, "bw", True)}</div>'
            f'<div class="pmy-f">{_po_stakes(g, money, state["seed_of"])}</div></div>')


def _po_worth(state: dict, money: dict) -> str:
    """The finishes that pay, with who can still land there; then every
    team's 2027 lottery outlook, from the place distribution."""
    place, cash, balls = state["place"], money["cash"], money["balls"]

    def chips(p):
        rows = sorted(((o, v[p]) for o, v in place.items() if v[p] >= 0.5), key=lambda x: -x[1])
        return "".join(f'<span class="who{" me" if o == VIEW else ""}">{_mgr_face(o)}<b>{esc(_first(o))}</b> '
                       f'<em>{_po_pct(v)}</em></span>' for o, v in rows) or '<span class="who"><em>decided</em></span>'
    note = {1: "$%d prize + 60%% of pot overflow" % int(pot.prize("first") or 0),
            2: "$%d prize + 20%% of overflow" % int(pot.prize("second") or 0),
            3: "$%d prize + 10%% of overflow" % int(pot.prize("third") or 0),
            5: f"the FAAB pot up to ${money['cap']} + 10% of overflow"}
    rows = "".join(
        f'<div class="pol p{p}"><div class="lp"><b>{_PO_PLACE[p]}</b><small>{"the title bracket" if p <= 4 else "the Chase"}</small></div>'
        f'<div class="lc"><b>${cash[p]:,}</b><small>{note[p]}</small></div>'
        f'<div class="lb"><b>{balls[p]}</b><small>balls in the drum</small></div><div class="lw">{chips(p)}</div></div>'
        for p in (1, 2, 3, 5))
    lab = {"title": "title alive", "chase": "Chase alive", "third": "3rd-place game", "out": "out"}
    trs = []
    hi = max(balls.values())
    for o in reversed(state["seeds"]):
        stt = playoff_home.status(o, state["games"])
        cells = "".join(f'<span class="bl{" hi" if b == hi else ""}"><b>{b}</b> {_po_pct(v)}</span>'
                        for b, v in playoff_home.ball_odds(place.get(o, {}), balls) if v >= 0.5) or "&mdash;"
        trs.append(f'<div class="ptr{" me" if o == VIEW else ""}"><b class="sd">{state["seed_of"][o]}</b>'
                   f'<div class="nm">{_mgr_face(o)}<b>{esc(_first(o))}</b><small>{_po_rec(o)}</small></div>'
                   f'<div><em class="st {stt}">{lab[stt]}</em></div><div class="bls">{cells}</div></div>')
    order = ", ".join(f"{_PO_PLACE[p].lower() if p in (1, 2, 5) else _PO_PLACE[p]} {balls[p]}" for p in range(8, 0, -1))
    foot = (f'One drum of {money["drum"]} balls for the {SEASON + 1} draft order, by where you finish, worst first: '
            f'{order}. Winning the Chase costs you balls. The two that lose in its first round finish 7th and 8th '
            'by regular season, so nobody gains by losing to the other.')
    return (f'<div class="pold">{rows}</div><div class="potab"><div class="ptr th"><b>#</b><b>Team</b>'
            f'<b>Now</b><b>{SEASON + 1} lottery balls &middot; chance</b></div>{"".join(trs)}</div>'
            f'<div class="pfoot">{foot}</div>')


def _po_honors(state: dict) -> str:
    h, recs = state["honors"], _po_recs()
    last = state["rounds"][-1][-1]

    def tile(kick, o, sub, cls=""):
        if o:
            return (f'<div class="poh-t {cls}">{_mgr_face(o)}<div><small>{kick}</small>'
                    f'<b>{esc(who(o))}</b><span>{sub}</span></div></div>')
        return f'<div class="poh-t {cls} tbd"><div><small>{kick}</small><b>{sub}</b></div></div>'
    rc = h["reg_champ"]
    r = recs.get(rc) or {}
    return '<div class="pohs">' + "".join([
        tile(f"{SEASON} regular-season champ", rc,
             f'{r.get("record", "")} &middot; {float(r.get("points_for") or 0):,.0f} pts &middot; seed 1' if rc
             else "Decided when the regular season is final", "g"),
        tile(f"{SEASON} champion", h["champion"], "won the final" if h["champion"] else f"Decided Wk {last}", "t"),
        tile(f"{SEASON} Chase winner", h["chase_winner"], "won the Chase and the pot" if h["chase_winner"]
             else f"Decided Wk {last}", "c")]) + "</div>"


_PO_CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Anton&family=Archivo:wdth,wght@62..125,500..900&display=swap');
iframe[srcdoc*="halfmen-playoff-grid"]{display:block}
/* phone: from wherever the bracket starts (it says so itself, --po-top) down to the bottom bar and its game strip
   (132px), so the weeks and the view buttons are on screen when Home opens */
@media (max-width:760px){ :root{ --po-h:clamp(320px, calc(100vh - var(--po-top, 159px) - 142px - env(safe-area-inset-bottom, 0px)), 600px); }
  @supports (height:1svh){ :root{ --po-h:clamp(320px, calc(100svh - var(--po-top, 159px) - 142px - env(safe-area-inset-bottom, 0px)), 600px); } }
  iframe[srcdoc*="halfmen-playoff-grid"]{ height:var(--po-h) !important; }
  [data-testid="stElementContainer"]:has(> iframe[srcdoc*="halfmen-playoff-grid"]){ height:var(--po-h) !important; max-height:var(--po-h); overflow:hidden; } }
.pomain i.mf{width:34px;height:34px}
/* your game */
.pmy{margin:14px 0 6px;background:var(--card);border:1px solid var(--line);border-top:4px solid #ffd400;border-radius:4px;overflow:hidden}
.pmy-h{background:#000;color:#fff;padding:7px 14px;font:400 15px 'Anton',sans-serif;letter-spacing:.06em;text-transform:uppercase}
.pmy-g{display:grid;grid-template-columns:minmax(0,1fr) 170px minmax(0,1fr);align-items:end;padding:0 14px 12px}
.pmy-s{min-width:0;text-align:left}.pmy-s.r{text-align:right}
.pmy-art{height:190px;position:relative;overflow:hidden;
 -webkit-mask-image:linear-gradient(180deg,#000 62%,transparent);mask-image:linear-gradient(180deg,#000 62%,transparent)}
.pmy-art img.cut{position:absolute;top:10px;left:50%;transform:translateX(-50%);height:320px;width:auto;max-width:none}
.pmy-art.riso img.cut{filter:drop-shadow(6px 3px 0 #d8141c)}
.pmy-art.blue img.cut{filter:drop-shadow(0 0 10px rgba(87,142,213,.55))}
.pmy-s.r .pmy-art img.cut{transform:translateX(-50%) scaleX(-1)}
.pmy-art .cutf{position:absolute;bottom:20px;left:0}.pmy-s.r .pmy-art .cutf{left:auto;right:0}
.pmy-art .cutf i.mf{width:120px;height:120px;border-width:4px}
.pmy-n{margin-top:-30px;position:relative;display:inline-block;background:#000;color:#fff;padding:3px 10px;
 font:400 24px 'Anton',sans-serif;letter-spacing:.04em;text-transform:uppercase;transform:rotate(-2deg)}
.pmy-n u{text-decoration:none}.pmy-n i{font-style:normal;margin-right:8px;color:var(--acc2)}.pmy.L .pmy-n i{color:var(--acc)}
.pmy-s.me .pmy-n{color:#ffd400}
.pmy-s small{display:block;font:500 12.5px Archivo,sans-serif;color:var(--ink2);margin-top:4px;overflow-wrap:anywhere}
.pmy-t{font:400 46px/1.05 'Anton',sans-serif;color:var(--ink);margin-top:4px;font-variant-numeric:tabular-nums}
.pmy-s.me .pmy-t{color:#ffd400}
.pmy-s small.lg{color:var(--ink)}
.pmy-m{text-align:center;display:grid;gap:3px;align-self:center;padding-top:30px}
.pmy-m em{justify-self:center;font:400 26px 'Anton',sans-serif;font-style:normal;background:var(--acc);color:var(--acc-ink);padding:2px 12px;transform:skew(-8deg);margin-bottom:8px}
.pmy-m b{font:400 42px/1 'Anton',sans-serif;color:#ffd400}
.pmy-m span{font:600 12px Archivo,sans-serif;color:var(--ink)}
.pmy-m small{font:500 12px Archivo,sans-serif;color:var(--ink2)}
.pmy-f{padding:10px 14px 12px;display:grid;gap:6px;border-top:1px solid var(--line);background:var(--card2)}
/* WIN / LOSE */
.pos{display:grid;grid-template-columns:auto minmax(0,1fr);gap:8px;align-items:baseline;font:500 13px/1.45 Archivo,sans-serif;color:var(--ink)}
.pos.flat{grid-template-columns:minmax(0,1fr)}.pos p{margin:0}.pos b{font-weight:700}
.pos span{font:400 12px 'Anton',sans-serif;letter-spacing:.08em;padding:1px 7px}
.pos span.w{background:var(--acc);color:var(--acc-ink)}.pos span.l{background:#000;color:#fff;box-shadow:inset 0 0 0 1px var(--line2)}
/* game cards */
.pocs{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,440px),1fr));gap:12px;margin:10px 0 8px}
.pocs.sm{grid-template-columns:repeat(auto-fill,minmax(min(100%,262px),1fr))}
.poc{background:var(--card);border:1px solid var(--line);border-top:3px solid var(--acc2);border-radius:4px;padding:10px 14px 12px;display:grid;gap:6px;align-content:start}
.poc.L{border-top-color:var(--acc)}.poc.mine{border-top-color:#ffd400;box-shadow:inset 0 0 0 1px rgba(255,212,0,.35)}
.poh{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
.poh b{font:400 15px 'Anton',sans-serif;letter-spacing:.06em;text-transform:uppercase;background:#000;color:#fff;padding:2px 9px}
.poh span{font:500 12px Archivo,sans-serif;color:var(--ink2)}
.pobadge{font:400 11px 'Anton',sans-serif!important;letter-spacing:.1em;padding:1px 7px;background:var(--card2);color:var(--ink2)!important}
.pobadge.live{background:var(--acc);color:var(--acc-ink)!important}
.por{display:grid;grid-template-columns:34px minmax(0,1fr) auto 66px 44px;gap:4px 10px;align-items:center;padding:7px 0;border-top:1px solid var(--line)}
.poh+.por{border-top:0}
.por .pn{min-width:0;line-height:1.25}
.por .pn b{display:block;font:400 17px 'Anton',sans-serif;letter-spacing:.03em;text-transform:uppercase;color:var(--ink);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.por .pn b i{font-style:normal;color:var(--acc2);margin-right:7px}.poc.L .por .pn b i{color:var(--acc)}
.por.me .pn b{color:#ffd400}
.por .pn small{display:block;font:500 12px Archivo,sans-serif;color:var(--ink2);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.plg{display:flex;gap:8px}
.plg u{text-decoration:none;min-width:54px;text-align:right;font:700 13px Archivo,sans-serif;color:var(--ink);font-variant-numeric:tabular-nums}
.plg u small{display:block;font:600 12px Archivo,sans-serif;color:var(--dim)}
.plg u.live{color:var(--acc2)}.plg u.fut{color:var(--dim)}
.ptot{text-align:right;line-height:1.05}.ptot strong{font:400 22px 'Anton',sans-serif;color:var(--ink);font-variant-numeric:tabular-nums}
.por.me .ptot strong{color:#ffd400}
.ptot small{display:block;font:500 11px Archivo,sans-serif;color:var(--ink2)}
.por>em{font:800 13px Archivo,sans-serif;font-style:normal;color:var(--ink);text-align:right;font-variant-numeric:tabular-nums}
.por>em.adv{color:#7fd8b4;font-size:12px;letter-spacing:.06em}.por>em.out{color:var(--dim);font-size:12px;letter-spacing:.06em}
.por.lost{opacity:.6}
.pobar{height:4px;background:var(--acc2-soft);overflow:hidden}.poc.L .pobar{background:var(--acc-soft)}
.pobar i{display:block;height:100%;background:var(--acc2)}.poc.L .pobar i{background:var(--acc)}
.popend{display:grid;justify-items:start;gap:4px;padding:6px 0 2px}
.popend>i{font:400 15px 'Anton',sans-serif;font-style:normal;color:var(--dim);padding-left:10px}
.pog{display:flex;flex-wrap:wrap;gap:6px}
.pnote{font:500 12px Archivo,sans-serif;color:var(--ink2)}
.pocs-h{font:400 15px 'Anton',sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#fff;background:#000;display:inline-block;padding:2px 10px;margin:14px 0 2px;transform:rotate(-1deg)}
/* who chips */
.who{flex:none;white-space:nowrap;display:inline-flex;align-items:center;gap:6px;padding:2px 10px 2px 2px;border-radius:99px;background:var(--card2);
 font:500 12.5px Archivo,sans-serif;color:var(--ink)}
.pomain .who i.mf{width:24px;height:24px;border-width:1.5px}.who b{font-weight:700}.who b i{font-style:normal;color:var(--dim);margin-right:4px}
.who em{font-style:normal;font-weight:800;color:var(--ink2)}.who.me{box-shadow:inset 0 0 0 1.5px #ffd400}.who.me b{color:#ffd400}
/* what every finish is worth */
.pold{display:grid;gap:6px;margin:10px 0}
.pol{display:grid;grid-template-columns:150px 200px 110px minmax(0,1fr);gap:14px;align-items:center;padding:10px 14px;border-radius:4px;background:var(--card);border:1px solid var(--line)}
.pol.p1{background:var(--card);border-color:rgba(240,195,94,.45)}
.pol.p5{background:var(--acc-soft)}
.pol .lp b{display:block;font:400 19px 'Anton',sans-serif;letter-spacing:.03em;text-transform:uppercase;color:var(--ink)}
.pol small{display:block;font-size:12px;color:var(--dim)}
.pol .lc b{font:400 22px 'Anton',sans-serif;color:#f0c35e;font-variant-numeric:tabular-nums}.pol.p5 .lc b{color:var(--acc)}
.pol .lb b{font:400 22px 'Anton',sans-serif;color:var(--ink);font-variant-numeric:tabular-nums}
.pol .lw{display:flex;flex-wrap:wrap;gap:6px}
.potab{background:var(--card);border:1px solid var(--line);border-radius:4px;overflow:hidden}
.ptr{display:grid;grid-template-columns:36px minmax(0,1.1fr) 130px minmax(0,1.6fr);gap:4px 12px;align-items:center;
 padding:7px 14px;border-top:1px solid var(--line);font:500 13px Archivo,sans-serif;color:var(--ink)}
.ptr.th{border-top:0;background:#000;font:400 13px 'Anton',sans-serif;letter-spacing:.08em;text-transform:uppercase;color:#fff}
.ptr.th b{font:inherit;color:inherit}
.ptr.me{background:rgba(255,212,0,.08)}
.ptr b.sd{font:400 18px 'Anton',sans-serif;color:var(--ink2)}
.ptr .nm{display:flex;align-items:center;gap:8px;min-width:0;white-space:nowrap}.pomain .ptr .nm i.mf{width:28px;height:28px}
.ptr .nm b{font:400 16px 'Anton',sans-serif;letter-spacing:.03em;text-transform:uppercase;overflow:hidden;text-overflow:ellipsis}
.ptr.me .nm b{color:#ffd400}.ptr .nm small{color:var(--ink2)}
.ptr .st{font:400 11.5px 'Anton',sans-serif;font-style:normal;letter-spacing:.08em;text-transform:uppercase;padding:2px 8px;white-space:nowrap}
.ptr .st.title{background:var(--acc2);color:var(--acc2-ink)}.ptr .st.chase{background:var(--acc);color:var(--acc-ink)}
.ptr .st.third{background:var(--card2);color:var(--ink)}.ptr .st.out{background:transparent;color:var(--dim);box-shadow:inset 0 0 0 1px var(--line2)}
.bls{display:flex;flex-wrap:wrap;gap:4px 12px}
.bl{white-space:nowrap;color:var(--ink2);font-variant-numeric:tabular-nums}.bl b{font:400 16px 'Anton',sans-serif;color:var(--ink);margin-right:2px}.bl.hi b{color:var(--acc)}
.ptod{display:grid;grid-template-columns:minmax(0,1fr) repeat(4,84px);gap:4px 8px;align-items:center;padding:8px 14px;
 border-top:1px solid var(--line);font:600 14px Archivo,sans-serif;color:var(--ink2);font-variant-numeric:tabular-nums}
.ptod.th{border-top:0;background:#000;color:#fff;font-size:13px}.ptod.th b{font:inherit;color:inherit}
.ptod>span,.ptod.th b:not(:first-child){text-align:right}.ptod>span.t{color:var(--ink);font-weight:800}
.ptod.me{background:rgba(255,212,0,.08)}.ptod.me .nm b{color:#ffd400}
.ptod .nm{display:flex;align-items:center;gap:10px;min-width:0}.pomain .ptod .nm i.mf{width:32px;height:32px}
.ptod .nm b{display:block;font:400 17px 'Anton',sans-serif;letter-spacing:.03em;text-transform:uppercase;color:var(--ink)}
.ptod .nm small{display:block;font:500 12px Archivo,sans-serif;color:var(--ink2)}
.pfoot{font:500 12.5px/1.55 Archivo,sans-serif;color:var(--ink2);margin:10px 2px 0}
.pomain>.pfoot:last-child{margin-bottom:26px}
/* honours */
.pohs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,240px),1fr));gap:10px;margin:10px 0 8px}
.poh-t{display:flex;gap:12px;align-items:center;background:var(--card);border:1px solid var(--line);border-left:4px solid #f0c35e;border-radius:4px;padding:10px 12px}
.poh-t.t{border-left-color:var(--acc2)}.poh-t.c{border-left-color:var(--acc)}
.pomain .poh-t i.mf{width:48px;height:48px}
.poh-t small{display:block;font:400 12px 'Anton',sans-serif;letter-spacing:.08em;text-transform:uppercase;color:var(--ink2)}
.poh-t b{display:block;font:400 21px 'Anton',sans-serif;letter-spacing:.03em;text-transform:uppercase;color:var(--ink)}
.poh-t span{font:500 12px Archivo,sans-serif;color:var(--ink2)}
.poh-t.tbd b{color:var(--dim);font-size:17px}
@media (max-width:760px){
 .ptod{grid-template-columns:minmax(0,1fr) repeat(4,38px);padding:8px 10px;font-size:13px}.ptod .nm{gap:8px}
 .pmy-g{grid-template-columns:minmax(0,1fr) 84px minmax(0,1fr);padding:0 10px 10px}
 .pmy-art{height:130px}.pmy-art img.cut{height:220px}.pmy-art .cutf i.mf{width:84px;height:84px}
 .pmy-n{font-size:17px;padding:2px 7px;margin-top:-24px}.pmy-t{font-size:30px}.pmy-m b{font-size:28px}.pmy-m em{font-size:18px}
 .pmy-s small{font-size:12px}.pmy-m span,.pmy-m small{font-size:12px}.pmy-n u{display:none}
 .por{grid-template-columns:30px minmax(0,1fr) 58px 38px;gap:4px 8px}.por .plg{grid-column:2/-1;grid-row:2;gap:14px}.por .plg u{text-align:left;min-width:0;display:flex;gap:6px;align-items:baseline}.por .plg u small{display:inline}.pomain .por i.mf{width:30px;height:30px}
 .pol{grid-template-columns:1fr 1fr 64px;gap:10px}.pol .lw{grid-column:1/-1}
 .ptr{grid-template-columns:22px minmax(0,1fr) auto;padding:7px 10px}.ptr .bls{grid-column:2/-1}
 .ptr.th b:nth-child(3){display:none}.ptr.th b:nth-child(4){grid-column:2/-1}
}
</style>"""


def _po_hero_data(state: dict, money: dict) -> dict:
    """Everything the Grid template draws, keyed by seed (its __DATA__)."""
    so, G0 = state["seed_of"], state["games"]
    h = state["honors"]
    recs = _po_recs()
    S = {}
    for o in state["seeds"]:
        stt = playoff_home.status(o, G0)
        S[so[o]] = {"k": o, "last": _first(o).upper(), "name": who(o), "team": team_of(o),
                    "rec": (recs.get(o) or {}).get("record", ""), "me": o == VIEW, "out": stt == "out",
                    "ini": _initials(o)}
    sd = lambda o: so.get(o) if o else None  # noqa: E731
    wks = lambda ws: f"Wk {ws[0]}" if len(ws) == 1 else f"Wks {ws[0]}–{ws[-1]}"  # noqa: E731
    plain = lambda x: re.sub(r"<[^>]+>", "", x).replace("&middot;", "·").replace("&ndash;", "–").replace("&rsquo;", "’").replace("&amp;", "&")  # noqa: E731
    mine = playoff_home.my_game(G0, VIEW)
    chip_lab = {"sf1": "SEMI", "sf2": "SEMI", "c1": "CHASE R1", "c2": "CHASE R1", "title": "THE FINAL",
                "third": "3RD PLACE", "cfinal": "CHASE FINAL", "seventh": "7TH PLACE"}
    pct = lambda x: html.unescape(_po_pct(x))  # noqa: E731 - drawn on a canvas, so no entities
    G = {}
    for k in playoff_home.GAME_ORDER:
        g = G0[k]
        e = {"side": g["kind"], "state": g["state"], "mine": k == mine, "round": plain(_po_title(state, g)),
             "wks": wks(g["weeks"]), "plays": plain(_po_result(g, money, True)) if g["counts"] else "",
             "note": plain(_po_result(g, money, False)) if g["counts"] else "",
             "flat": "" if g["counts"] else plain(_po_flat_txt(g["a"], g["b"], so, money["balls"][7], money["balls"][8])),
             "a": sd(g["a"]), "b": sd(g["b"]), "winner": sd(g["winner"])}
        if g["round"] == 1:
            e["pa_seed"], e["pb_seed"] = sd(g["a"]), sd(g["b"])
        if g["a"] and g["b"]:
            pa = g["p_a"] if g["p_a"] is not None else 50.0
            e["chip"] = ("YOUR GAME" if k == mine else chip_lab[k]) + f' · {sd(g["a"])} V {sd(g["b"])}'
            # each team's legs for the tapped-game card: "wk 14 live 7.5 · wk 15 proj 131"
            leg_txt = lambda side: " · ".join(  # noqa: E731
                f'wk {l["week"]} ' + (f'{l[side][1]:.1f}' if l[side][0] == "final" else
                                      f'live {l[side][1]:.1f}' if l[side][0] == "live" else f'proj {l[side][1]:.0f}')
                for l in g["legs"])
            e["la"], e["lb"] = leg_txt("a"), leg_txt("b")
            if g["state"] == "future":
                e["sa"], e["sb"] = f'{g["proj_a"]:.0f}', f'{g["proj_b"]:.0f}'
                e["line"] = f"PROJECTED · WIN {pct(pa)} / {pct(100 - pa)}"
                e["pj"] = f'projected {g["proj_a"]:.0f}–{g["proj_b"]:.0f} · win {pct(pa)} / {pct(100 - pa)}'
            else:
                e["sa"], e["sb"] = f'{g["tot_a"]:.1f}', f'{g["tot_b"]:.1f}'
                if g["state"] == "final":
                    e["line"] = f'FINAL · {_first(g["winner"]).upper()} WINS'
                    e["pj"] = "final · two-week total"
                else:
                    legs_in = sum(1 for l in g["legs"] if l["a"][0] != "proj")
                    e["line"] = f'PROJ {g["proj_a"]:.0f}–{g["proj_b"]:.0f} · {pct(pa)} / {pct(100 - pa)}'
                    e["pj"] = (f'score so far · leg {max(legs_in, 1)} of {len(g["weeks"])} · '
                               f'proj {g["proj_a"]:.0f}–{g["proj_b"]:.0f} · win {pct(pa)} / {pct(100 - pa)}')
            if not g["counts"]:
                e["line"] = "DOESN'T COUNT"
        else:
            e["chip"] = f'{chip_lab[k]} · {wks(g["weeks"]).upper()}'
            e["from"] = [[sd(o) for o in (g.get("cands_a") or [])], [sd(o) for o in (g.get("cands_b") or [])]]
        G[k] = e
    cur, rounds = state["cur"], state["rounds"]
    labels = {}
    for i, ws in enumerate(rounds):
        for j, w in enumerate(ws):
            labels[w] = f'{"semis + Chase R1" if i == 0 else "finals"} · leg {j + 1}'
    plan = [{"week": w, "label": labels[w], "short": labels[w].replace("semis + Chase R1", "R1"),
             "cls": "now" if w == cur else "done" if w < cur else ""}
            for ws in rounds for w in ws]
    title_done, chase_done = h["champion"] is not None, h["chase_winner"] is not None
    if state["projected_seeds"]:
        title = f"7½ MEN <em>•</em> {SEASON} PLAYOFFS <em>•</em> <b>PROJECTED</b>"
        sub = f"if the season ended today · the bracket locks after wk {rounds[0][0] - 1}"
    elif title_done and chase_done:
        title = f"7½ MEN <em>•</em> {SEASON} PLAYOFFS <em>•</em> <b>FINAL</b>"
        sub = "the title and the Chase are decided"
    else:
        title = f"7½ MEN <em>•</em> {SEASON} PLAYOFFS <em>•</em> <b>WK {cur}</b> OF {rounds[-1][-1]}"
        sub = labels.get(cur, "")
    if state.get("preview"):
        title += " <em>•</em> <b>PREVIEW</b>"
        sub = "unplayed weeks counted at their projections"
    chips = []
    if h["reg_champ"]:
        chips.append({"seed": sd(h["reg_champ"]), "label": "Reg-season champ",
                      "text": f'{_first(h["reg_champ"])} {(recs.get(h["reg_champ"]) or {}).get("record", "")}'})
    if title_done:
        chips.append({"seed": sd(h["champion"]), "label": f"{SEASON} champ", "text": _first(h["champion"])})
    if chase_done:
        chips.append({"seed": sd(h["chase_winner"]), "label": f"{SEASON} Chase", "text": _first(h["chase_winner"])})
    last = rounds[-1][-1]
    cash, balls = money["cash"], money["balls"]
    q = st.query_params
    return {"S": S, "G": G, "faces": {o: _mgr_photo(o) for o in state["seeds"] if _mgr_photo(o)},
            "semis": [[G["sf1"]["a"], G["sf1"]["b"]], [G["sf2"]["a"], G["sf2"]["b"]]],
            "pairs": [[G["c1"]["a"], G["c1"]["b"]], [G["c2"]["a"], G["c2"]["b"]]],
            "me": sd(VIEW), "mineKey": mine, "potCash": int(cash[5]),
            "trophy": {"l1": f"CHAMPION · ${cash[1]:,}",
                       "l2": who(h["champion"]).upper() if title_done else f"DECIDED WK {last}"},
            "pot": {"l1": f"CHASE WINNER · ${cash[5]:,}",
                    "l2": who(h["chase_winner"]).upper() if chase_done else f"DECIDED WK {last}"},
            "tags": {"third": f"3RD · ${cash[3]:,}", "seventh": "NO STAKES"},
            "hud": {"title": title, "sub": sub, "chips": chips, "weeks": plan},
            "take": q.get("po_take") or "", "still": q.get("po_still") == "1"}


@st.cache_data(ttl=900, show_spinner=False)
def _po_grid_html(data_json: str, tpl_mtime: float) -> str:
    tpl = (Path(__file__).parent / "halfmen" / "static" / "grid_playoffs.html").read_text()
    return tpl.replace("__DATA__", data_json.replace("</", "<\\/"))


def _po_hero_html(state: dict, money: dict) -> str:
    """The 3D Bracket Grid, or "" if anything about it fails - the cards
    below carry every number anyway."""
    try:
        tpl = Path(__file__).parent / "halfmen" / "static" / "grid_playoffs.html"
        return _po_grid_html(json.dumps(_po_hero_data(state, money)), tpl.stat().st_mtime)
    except Exception:          # noqa: BLE001
        return ""


def _render_playoff_home(cur: int, played: int = 0) -> bool:
    """Home in playoff mode. False when it's not the playoffs yet (or
    anything fails), so Home shows the week's set instead."""
    try:
        state = get_playoff_home(cur, played)
        if not state or not state.get("games"):
            return False
        if cur == _play_week() and cur == played:
            _remember_games(nav.bracket_games(cur, playoff_home.week_games(state, cur), _PO_SHORT,
                                              live=gameday.any_live(gameday.load_week(SEASON, cur))))
        money = _po_money()
        hero = _po_hero_html(state, money)
        my = _po_my_card(state, money) if VIEW in state["seed_of"] else ""
        now, nxt = _po_round_keys(state)
        cards = '<div class="pocs">' + "".join(_po_card(state, state["games"][k], money) for k in now) + "</div>"
        if nxt:
            cards += ('<div class="pocs-h">Still to come</div><div class="pocs sm">'
                      + "".join(_po_card(state, state["games"][k], money) for k in nxt) + "</div>")
        worth = _po_worth(state, money)
        honors = _po_honors(state)
    except Exception:          # noqa: BLE001 - the playoff Home is decoration; never take Home down
        return False
    if hero:
        components.html(hero, height=640)
    st.markdown(_PO_CSS, unsafe_allow_html=True)
    if my:
        st.markdown(f'<div class="pomain">{my}</div>', unsafe_allow_html=True)
    rounds = state["rounds"]
    if state["projected_seeds"]:
        head, cap = 'If the season ended <span class="g">today</span>', "projected seeds"
    elif state["round"] == 0:
        head, cap = 'This <span class="g">round</span>', f"the semis + Chase round 1 &middot; wks {rounds[0][0]}&ndash;{rounds[0][-1]}"
    elif all(state["games"][k]["state"] == "final" for k in ("title", "third", "cfinal", "seventh")):
        head, cap = 'Final <span class="g">results</span>', f"the finals &middot; wks {rounds[-1][0]}&ndash;{rounds[-1][-1]}"
    else:
        head, cap = 'This <span class="g">round</span>', f"the finals &middot; wks {rounds[-1][0]}&ndash;{rounds[-1][-1]}"
    st.markdown(_ThemeShim.section_head(head, cap), unsafe_allow_html=True)
    st.markdown(f'<div class="pomain">{cards}</div>', unsafe_allow_html=True)
    st.markdown(_ThemeShim.section_head('What every finish is <span class="g">worth</span>',
                                        f"the prize pool, the FAAB pot and the {SEASON + 1} lottery"), unsafe_allow_html=True)
    st.markdown(f'<div class="pomain">{worth}</div>', unsafe_allow_html=True)
    st.markdown(_ThemeShim.section_head('<span class="g">Honors</span>', "the first season's, so far"),
                unsafe_allow_html=True)
    st.markdown(f'<div class="pomain">{honors}</div>', unsafe_allow_html=True)
    notes = ["Seeds are the final regular-season standings. Records count the weekly league-median game, so every "
             "week is two results: your opponent and the median."]
    if state["projected_seeds"]:
        notes.append("Projected seeds: the bracket locks when the last regular-season week is final.")
    if state.get("preview"):
        notes.append(f"Preview of week {cur}: the weeks from {played} on that haven't been played yet are counted "
                     "at their projections, so the results above are made up. Drop ?po_week to see the real week.")
    notes.append("Every playoff round is two weeks, decided on the two-week total; a tie goes to the higher seed. "
                 "Win % plays every remaining week out 12,000 times from each lineup's projection, with live weeks "
                 "starting from the points already scored.")
    st.markdown('<div class="pomain"><div class="pfoot">' + "<br>".join(notes) + "</div></div>", unsafe_allow_html=True)
    return True


def render_home(leaf=None):
    """The in-season front page.

    Ordered the way the question gets asked on a Sunday: who am I playing, what
    are the other games worth to me, where does that leave the table, what is
    the money doing, and what has everyone else been up to. Everything deeper
    has one home elsewhere - the lineup on Matchup, last week's story and the
    Game of the Week's tale of the tape on Live, the contracts on the Wire. The league votes used to live here and have come off - all
    four are called, and a settled rule belongs in the rulebook rather than on a
    running list of recent news. The results are still on the Rules page with
    the tallies intact.
    """
    cur = season.current_week()
    try:
        has_game = bool(cur and get_week_ctx(cur)["sides"].get(VIEW))
    except Exception:          # noqa: BLE001 - no weekly data: fall back, don't crash Home
        has_game = False
    _tick = _tb_ticker_html()
    if _tick:
        st.markdown(_tick, unsafe_allow_html=True)
    # Home leads with the playoffs once they're on (both brackets, what every
    # finish pays); before that, the week's set: the star, the towers, the
    # week's high points
    led = ""
    po = _po_week()
    if po and po[0] > playoff_home.playoff_window(LG)[0]:
        # The regular season is over, and so is everything built on it: your
        # weekly matchup, around the league, power rankings, the FAAB strip.
        render_alerts()
        if not _render_playoff_home(*po):
            st.info("The playoff brackets aren't loading right now. Give it a minute and reload.")
        render_keeper_deadline()
        render_transactions()
        return
    if not (po and _render_playoff_home(*po)):
        led = render_cover(cur) if has_game else ""
    render_keeper_deadline()
    if has_game:
        _render_home_my_week(VIEW, cur)
    else:
        my_card(VIEW)          # before kickoff there's no matchup to lead with
    render_taxi_deadline()
    if has_game:
        # The Game of the Week is the top row of Around the League rather than
        # a section of its own - unless it is already this week's cover.
        _render_around_league(cur, VIEW, cover=(led != "gotw"))
    else:
        render_matchups()
    render_power()
    render_pot_strip()
    render_transactions()


# ---------------------------------------------------------------------------
# RULES  - the reference document
# ---------------------------------------------------------------------------

def render_block(kind, *rest) -> str:
    if kind == "p":
        return "<p>%s</p>" % rest[0]
    if kind == "list":
        return "<ul>%s</ul>" % "".join("<li>%s</li>" % i for i in rest[0])
    if kind == "note":
        return '<div class="banner" style="margin:0 0 14px">%s</div>' % rest[0]
    if kind == "table":
        headers, rows = rest
        head = "".join("<th>%s</th>" % h for h in headers)
        body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in r) for r in rows)
        return "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>" % (head, body)
    if kind == "worked":
        title, lines = rest
        rows = "".join(
            '<div class="wr"><div class="l">%s</div><div class="v">%s</div>'
            '<div class="d">%s</div></div>' % (l, v, d) for l, v, d in lines)
        return '<div class="worked"><div class="wh">%s</div>%s</div>' % (title, rows)
    return ""


def render_settled_votes() -> None:
    """Every called vote, with the options that lost still attached.

    The rulebook carries the RULE. This carries how the room got to it: what
    the alternatives were, what each one would have meant, how the count fell,
    and who did not vote. A results line that says only "Week 12" throws away
    the reason Week 10 and Week 13 were on the ballot, which is the part
    somebody re-reading this in March actually needs.

    Driven off agenda.py rather than a hand-written table, so the questions and
    the answers cannot drift apart.
    """
    items = agenda.closed_items()
    if not items:
        return
    theme.bar("Put to a vote", "%s &middot; %s" % (agenda.settled_on(), agenda.turnout()))
    for it in items:
        opts = []
        for i, (label, note) in enumerate(it["options"]):
            won = (i == it["won"])
            opts.append(
                '<div class="o%s"><div class="lab">%s%s</div><div class="d">%s</div></div>' % (
                    " lead" if won else "", esc(label),
                    ' <span class="you">carried</span>' if won else "", note))
        st.markdown(
            '<div class="agenda"><div class="it">'
            '<div class="h"><span class="t">%s</span></div>'
            '<div class="why">%s</div><div class="opts">%s</div>'
            '<div class="foot"><b>%s</b> &mdash; %s. %s</div></div></div>' % (
                esc(it["title"]), it["why"], "".join(opts),
                esc(it["answer"]), esc(it["tally"]), it["verdict"]),
            unsafe_allow_html=True)


def render_rules(leaf=None):
    secs = rulebook.sections()
    theme.bar("The short version", "everything the engine enforces, in one screen")
    st.markdown('<div class="card">%s</div>' % "".join(
        '<div style="padding:11px 0;border-top:%s">'
        '<div style="font-weight:650;font-size:13.5px;margin-bottom:2px">%s</div>'
        '<div class="tiny" style="font-size:12.5px">%s</div></div>' % (
            "none" if i == 0 else "1px solid var(--line)", t, d)
        for i, (t, d) in enumerate(RULES_LEDGER)), unsafe_allow_html=True)
    theme.bar("The long version", "%d sections" % len(secs))
    st.markdown(
        '<div class="banner">This is the rulebook. Everything here is what the dashboard '
        'actually enforces — the numbers are read out of the same config the engine runs on, so '
        'the two cannot drift apart. It is our first season, so treat the last section as '
        'genuinely open.</div>', unsafe_allow_html=True)
    st.markdown('<div class="toc">%s%s</div>' % (
        "".join('<a href="#%s">%s</a>' % (a, esc(t)) for a, t, _, _ in secs),
        '<a href="#minutes-%s">Minutes</a>' % esc(minutes.latest().get("date", ""))
        if minutes.count() else ""), unsafe_allow_html=True)

    render_settled_votes()

    for anchor_id, title, stand, blocks in secs:
        theme.bar(title, "")
        st.markdown(
            '<div class="rule" id="%s"><div class="stand">%s</div>%s</div>' % (
                anchor_id, stand, "".join(render_block(*b) for b in blocks)),
            unsafe_allow_html=True)

    render_minutes()


def outline(items) -> str:
    """Nested list, kept at whatever depth it was written at."""
    return "<ul>%s</ul>" % "".join(
        "<li>%s%s</li>" % (line, outline(kids) if kids else "") for line, kids in items)


def render_minutes() -> None:
    """The other record of a meeting.

    The rulebook above says what was decided. This says what it was like, which
    is the one anybody will actually reread in three years. Transcribed verbatim
    - tidying somebody else's jokes is how you kill them.
    """
    if not minutes.count():
        return
    theme.bar("Minutes", "%d meeting%s &middot; verbatim" % (
        minutes.count(), "" if minutes.count() == 1 else "s"))
    for m in minutes.MEETINGS:
        st.markdown(
            '<div class="mins" id="minutes-%s"><div class="head">'
            '<div class="t"><small>%s</small>%s</div>'
            '<div class="by">minuted by %s</div></div>%s%s</div>' % (
                esc(m["date"]), esc(m["date"]), esc(m["title"]), esc(m["minuted_by"]),
                ('<div class="note">%s</div>' % m["note"]) if m.get("note") else "",
                outline(m["items"])), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# KEEPERS
# ---------------------------------------------------------------------------

def contract_path(draft_round, becomes):
    """Cost path for a player drafted in `draft_round` who plays like a
    round-`becomes` player from then on. Year 4 is the wall."""
    return [engine.recommended(engine.regular_options(draft_round, y, becomes))
            for y in (1, 2, 3)]


def three_year_surplus(draft_round, becomes):
    """Rounds of value banked over the full three-year run.

    Year three always prices at the market, so it contributes exactly nothing -
    which is the single most useful thing to know about this ruleset. All the
    profit is in years one and two.
    """
    return sum((c - becomes) for c in contract_path(draft_round, becomes) if c)


def render_adp_sources() -> None:
    """Which season the ADP above is from, and how each source is doing."""
    from halfmen import adp_sources
    theme.bar("Where these numbers come from", "season, date and status of each source")
    st.markdown('<div class="note" style="margin-bottom:10px">%s</div>'
                % adp_sources.note(adp_sources.projection()), unsafe_allow_html=True)
    ledger_table(
        ["Source", "Season", "Last changed", "Status"],
        [['<div style="font-weight:650">%s</div>' % esc(r["name"]), esc(r["season"]) or "&mdash;",
          esc(r["when"]) or "&mdash;",
          esc(r["status"]) + ('<div class="tiny">%s</div>' % esc(r["why"]) if r["why"] else "")]
         for r in adp_sources.rows()])


def render_keepers(leaf=None):
    kr = config.keeper_rules()
    # Only true before the draft: once rosters exist the slip below is priced
    # and this would contradict it - and on the Wire it was never the topic.
    if FIRST and leaf in (None, "matrix") and not _draft_done("veteran"):
        st.markdown(
            '<div class="banner"><b>Nothing to keep yet.</b> Your first slip is due after this '
            'season. What matters right now is the draft: where you take a player decides what he '
            'costs you to hold for the next three years, and the gap between that price and what '
            'he turns out to be worth is the only thing that ever makes a keeper worth a '
            'slot.</div>', unsafe_allow_html=True)

    if leaf in (None, "matrix"):
        st.markdown(
            '<div class="note" style="margin-bottom:12px">Rows are the round you draft him in. '
            'Columns are what he turns into. The cell is the rounds of value you bank across the '
            'whole three-year run, before he hits the wall. Two things fall out of it: a pick that '
            'performs exactly to its draft slot is worth <b>nothing</b> to keep, and year three is '
            'always priced at the market, so every rounds of profit you will ever make comes from '
            'years one and two.</div>', unsafe_allow_html=True)

        becomes_cols = [1, 2, 3, 5, 8]
        _n = config.keeper_rounds()
        grid = {(r, b): three_year_surplus(r, b) for r in range(1, _n + 1) for b in becomes_cols if b < r}
        _vmax = max([abs(v) for v in grid.values()] + [1])
        _best = max(grid.items(), key=lambda kv: kv[1], default=None)
        if _best:
            (_r, _b), _v = _best
            st.markdown(_bh("ink", "Where the value is · rounds banked over a three-year hold", theme.signed(_v),
                            f"rounds banked by an <b>R{_r}</b> pick who turns into an R{_b} — "
                            "a pick that plays to its slot banks nothing"), unsafe_allow_html=True)
        head = '<div class="hmx-r hd"><span>Drafted in</span>' + "".join(
            f"<span><i>Becomes </i>R{b}</span>" for b in becomes_cols) + "</div>"
        body = ""
        for r in range(1, _n + 1):
            cells = ""
            for b in becomes_cols:
                if b >= r:
                    cells += '<span class="hmx-c none">&middot;</span>'
                    continue
                v = grid[(r, b)]
                cells += (f'<span class="hmx-c" style="--h:{max(0.0, v) / _vmax:.2f}">'
                          f'{theme.signed(v)}</span>')
            body += f'<div class="hmx-r"><span class="hmx-t">R{r}</span>{cells}</div>'
        st.markdown(f'<div class="kx hmx">{head}{body}</div>', unsafe_allow_html=True)
        st.markdown(
            '<div class="tiny" style="margin-top:8px">Blank cells are players who never beat where '
            'you took them. Reading down any column shows the thesis: the later you find him, the '
            'more he is worth to hold - a round-3 player found in the 12th banks %d rounds, the same '
            'player taken in the 4th banks %d.</div>' % (
                three_year_surplus(12, 3), three_year_surplus(4, 3)), unsafe_allow_html=True)

        # Once this season's draft has run, "the round you are about to spend" is
        # one of next season's.
        _rds = config.keeper_rounds() if _draft_done("veteran") else config.veteran_rounds()
        theme.bar("Who is actually there", "consensus board by round")
        c1, c2 = st.columns([1, 3])
        with c1:
            rd = st.number_input("Round", 1, _rds, 8, key="board_round")
        with c2:
            pos_filter = st.multiselect("Positions", ["QB", "RB", "WR", "TE"],
                                        default=["QB", "RB", "WR", "TE"], key="board_pos")
        pool = [v for v in adp_board.by_round(rounds=_rds).get(int(rd), [])
                if (v.get("position") or "").upper() in pos_filter]
        if pool:
            breaks = max(1, int(rd) - 5)
            hold = contract_path(int(rd), int(rd))
            boom = contract_path(int(rd), breaks)
            st.markdown(
                '<div class="banner" style="margin-bottom:10px">Take one of these at R%d and hold '
                'him. If he stays an R%d player you pay <b>%s</b> and he was never worth a keeper '
                'slot. If he turns into an R%d player you pay <b>%s</b> - the year-two price drops to '
                'your draft round minus three the moment that is cheaper than his market - and you '
                'bank <b>%s rounds</b>.</div>' % (
                    rd, rd, " / ".join("R%s" % c for c in hold),
                    breaks, " / ".join("R%s" % c for c in boom),
                    theme.signed(three_year_surplus(int(rd), breaks))),
                unsafe_allow_html=True)
            ledger_table(
                ["Player", "Pos", "ADP", "Overall rank"],
                [['<div style="font-weight:650">%s</div>' % esc(v["name"]),
                  '<span class="chip">%s</span>' % esc(v["position"]),
                  '<span class="mono">%.1f</span>' % (v.get("adp") or 0.0),
                  '<span class="mono">%d</span>' % int(v["rank"])] for v in pool[:40]])
        else:
            st.markdown('<div class="banner">Nobody at those positions in round %d.</div>' % rd,
                        unsafe_allow_html=True)
        render_adp_sources()

        # ---- live slip (only once there is a roster to build one from) ----------

        # The grid above answers "which rounds are worth keeping". This
        # answers "what am I signing if I spend THIS one", which is the
        # question you have with a board in front of you.

        theme.bar("What this pick locks you into", "the draft is where keeper value is made")
        st.markdown(
            '<div class="note" style="margin-bottom:12px">The draft is offline, so this is the bit '
            'to have open next to the board. Pick the round you are about to spend and it shows the '
            'contract you are signing: what he costs to hold each year, and what you bank if he turns '
            'out better than where you took him.</div>', unsafe_allow_html=True)

        pick_round = st.slider("Round", 1, _rds, min(9, _rds),
                               key="draft_round")
        path = contract_path(pick_round, None)
        ladder = [
            ("Year 1", path[0], "the round you took him, or his market \u2014 whichever is cheaper"),
            ("Year 2", path[1], "R%d minus %d" % (pick_round, int(config.keeper_rules()["year2_bump"]))),
            ("Year 3", "ADP", "the market, no choice \u2014 which is why it banks nothing"),
            ("Year 4", "the wall", "gone unless he is your one franchise player"),
        ]
        st.markdown(
            '<div class="worked"><div class="wh">If you take him in round %d</div>%s</div>' % (
                pick_round, "".join(
                    '<div class="wr"><div class="l">%s</div><div class="v">%s</div>'
                    '<div class="d">%s</div></div>' % (
                        lbl, ("R%d" % v) if isinstance(v, int) else v, note)
                    for lbl, v, note in ladder)), unsafe_allow_html=True)

        lev = [(b, three_year_surplus(pick_round, b)) for b in (1, 2, 3, 5, 8)
               if b < pick_round]
        if lev:
            st.markdown(
                '<div class="card" style="margin-top:10px"><div class="eyebrow">If he outperforms</div>'
                '<div class="glance" style="grid-template-columns:repeat(%d,minmax(0,1fr));gap:10px">'
                '%s</div><div class="tiny" style="margin-top:10px">Rounds banked across the whole '
                'three-year hold. This is the argument for spending a late pick on upside rather than '
                'a safe floor: the same player is worth far more to hold if you found him late.</div>'
                '</div>' % (len(lev), "".join(
                    '<div style="text-align:center"><div style="font-family:var(--f-display);'
                    'font-weight:800;font-size:30px;color:var(--acc)">%s</div>'
                    '<div class="tiny">becomes an R%d</div></div>' % (theme.signed(v), b)
                    for b, v in lev)), unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="banner">A round-1 pick cannot outperform where you took him, so there is '
                'no keeper value in it at all. That is not a bug in the maths \u2014 it is the whole '
                'reason the early rounds are about winning now and the late rounds are about next '
                'year.</div>', unsafe_allow_html=True)

        here = adp_board.by_round(rounds=_rds).get(pick_round, [])[:12]
        if here:
            st.markdown(
                '<div class="tiny" style="margin:12px 0 6px">Who the market has in round %d</div>'
                '<div style="display:flex;gap:6px;flex-wrap:wrap">%s</div>' % (
                    pick_round, "".join(
                        '<span class="chip">%s <span style="opacity:.6">%s</span></span>' % (
                            esc(p["name"]), esc(p["position"])) for p in here)),
                unsafe_allow_html=True)
    if leaf in (None, "slip"):
        my_roster = next((r for r in (state["rosters"] or [])
                          if str(r.get("owner_id")) == VIEW), None)
        my_players = (my_roster or {}).get("players") or []
        if not my_players:
            theme.bar("Your slip", "%d regular · %d rookie · %d franchise" % (
                int(kr["regular"]), int(kr["rookie"]), int(config.franchise_rules()["slots"])))
            st.markdown(
                '<div class="banner">Your roster is empty, so there is no slip to submit. It opens '
                'after the %d season, when everyone has held someone for a year. The engine, the '
                'bump rule and the franchise optimiser are all wired and unit-tested — they just have '
                'nothing to price yet.</div>' % SEASON, unsafe_allow_html=True)
        else:
            if next_draft_year() == SEASON + 1:
                render_slip_editor()
            else:
                # The site has moved on to the draft's own year, and every price
                # here would be for the draft after it.
                f = slips.facts(VIEW, SEASON, LG, hist=page_history(), pmap=players_map())
                _slip_cards(filed_slips(SEASON).get(VIEW), f)
                st.markdown('<div class="banner"><b>Keepers for the %d draft are closed.</b> They open for '
                            '%d once this draft is done.</div>' % (SEASON, SEASON + 1), unsafe_allow_html=True)

        # ---------------------------------------------------------------- value board
    if leaf in (None, "wire"):
        # Both destinations price off the same history, so build it once out
        # here - the wire needs it even when the rostered board is not shown.
        try:
            hist_all = history.build(LG)
            board = valueboard.rows(LG, SEASON, hist=hist_all)
        except Exception:
            hist_all, board = None, []

        if True:
            theme.bar("Value board", "what everyone would cost to keep next year")

            if board:
                scope = st.radio("Scope", ["Whole league", "Just my team"],
                                 horizontal=True, label_visibility="collapsed", key="vb_scope")
                shown = board if scope == "Whole league" else [
                    r for r in board if r["owner_id"] == VIEW]
                ranked = sorted(shown, key=lambda x: -(x["surplus"] if x["surplus"] is not None else -99))[:60]
                best5 = [r for r in ranked if r.get("eligible") and r.get("cost")
                         and r.get("surplus") is not None][:5]
                if best5:
                    st.markdown('<div class="weyebrow">%s &middot; tap one for the ladder</div>'
                                % ("The best contracts in the league" if scope == "Whole league"
                                   else "Your best contracts"), unsafe_allow_html=True)
                    st.markdown(_contract_flips_html(best5), unsafe_allow_html=True)
                shown_ids = {r["player_id"] for r in best5}
                ranked = [r for r in ranked if r["player_id"] not in shown_ids]
                if ranked:
                    st.markdown('<div class="weyebrow pad">Everyone else, by keeper value</div>',
                                unsafe_allow_html=True)
                vmax = max([abs(r["surplus"] or 0) for r in ranked] + [1])
                rows_vb = []
                for r in ranked:
                    tags = []
                    if r["kind"] == "taxi":
                        tags.append("on taxi")
                    if r["kind"] == "rookie":
                        tags.append("rookie slot")
                    if r["from_rookie_draft"]:
                        tags.append("R%d premium" % engine.rookie_draft_premium())
                    if r["bumped"]:
                        tags.append("bumped")
                    if not r["eligible"]:
                        tags.append("wall")
                    sv = r["surplus"]
                    rows_vb.append(
                        f'<div class="wv{" me" if r["owner_id"] == VIEW else ""}">{_ph_img(r["player_id"], "xl-f")}'
                        f'<div class="wv-n"><b>{esc(r["name"])}</b><span>{esc(r["position"])} &middot; {esc(team_of(r["owner_id"]))}</span></div>'
                        f'<div class="wv-c"><b>{"R%d" % r["cost"] if r["cost"] else "Free" if r["kind"] == "taxi" else "&mdash;"}</b>'
                        f'<span>{_dtxt(r)} &middot; market {"R%d" % r["adp"] if r["adp"] else "&mdash;"}</span></div>'
                        f'<div class="wv-b"><i class="{"neg" if (sv or 0) < 0 else ""}" style="width:{max(3, 100 * abs(sv or 0) / vmax):.0f}%"></i></div>'
                        f'<em class="{"neg" if (sv or 0) < 0 else ""}">{theme.signed(sv)}</em>'
                        f'<span class="wv-t">{" &middot; ".join(tags)}</span></div>')
                st.markdown('<div class="kx">' + "".join(rows_vb) + "</div>", unsafe_allow_html=True)
                st.markdown(
                    '<div class="tiny" style="margin-top:8px">Sorted by keeper value &mdash; his '
                    'talent minus what his cost round\'s pick would actually land once every '
                    'team\'s keepers are off the board, so an elite player kept early counts too. A '
                    'drafted player keeps at <b>the round he was drafted in</b>, so his price no '
                    'longer moves with ADP and the two columns say genuinely different things. '
                    'Market is next summer\'s ADP, projected from FantasyCalc\'s trade market &mdash; '
                    'dynasty and redraft value averaged, dynasty alone for a player on IR or out for '
                    'the year &mdash; with the preseason board for anyone it doesn\'t price. Prices include the bump, so they are true in the context of the rest '
                    'of that manager\'s slip.</div>', unsafe_allow_html=True)
            else:
                st.markdown(
                    '<div class="banner"><b>Nobody is on a roster yet.</b> The moment the veteran draft '
                    'ends this fills with every player in the league, priced for whoever holds him and '
                    'sorted by keeper value \u2014 which is the thing worth checking before you spend FAAB in '
                    'week 6, because a claim here is the first year of a three-year contract.</div>',
                    unsafe_allow_html=True)

        # The cheap list is the tail of the same board, off the same history
        # build - it was never worth its own tap.
        if (not FIRST or (state["rosters"]
                          and any(r.get("players") for r in state["rosters"]))):
            theme.bar("Cheapest available", "unrostered, priced as if you claimed him today")
            try:
                fa = valueboard.free_agents(LG, limit=20, hist=hist_all)
            except Exception:
                fa = []
            ledger_table(["Player", "Would keep at", "Market", "Surplus", ""], [[
                '<div style="font-weight:650">%s</div><div class="tiny">%s</div>' % (
                    esc(f["name"]), esc(f["position"])),
                '<span class="mono">R%d</span>' % f["cost"],
                '<span class="mono">R%d</span>' % f["adp"],
                '<span class="surplus %s">%s</span>' % (
                    theme.surplus_class(f["surplus"]), theme.signed(f["surplus"])),
                ('<span class="chip warn">carries R%d</span>' % f["cost"]) if f["carried"]
                else '<span class="chip good">never drafted here</span>',
            ] for f in fa])
            st.markdown(
                '<div class="tiny" style="margin-top:8px">Only a player who has <b>never been drafted '
                'in this league</b> is genuinely cheap \u2014 he keeps at your last available round. '
                'Anyone who has been drafted here carries that round and his clock straight onto your '
                'roster, because dropping a player does not launder his keeper price. A 2nd-rounder '
                'somebody cut in a bye week is still a 2nd-round keeper.</div>',
                unsafe_allow_html=True)
            _render_bid_helper()

        # ---------------------------------------------------------------- franchise
    # The tag is a decision made about the same five slots, so it belongs on the
    # slip rather than a page of its own.
    if leaf in (None, "slip"):
        try:
            hist_all = history.build(LG)
        except Exception:
            hist_all = None
        theme.bar("Franchise tag", "one player, years %d and %d, price frozen" % (
            int(kr["max_years"]) + 1, int(kr["max_years"]) + int(config.franchise_rules()["extra_years"])))
        try:
            cands = valueboard.franchise_candidates(VIEW, LG, hist=hist_all)
        except Exception:
            cands = []
        if cands:
            best = cands[0]

            def contract(c):
                tagged = c is best and c["banked"] > 0 and c["at_the_wall"]
                # The recommended tag gets the stamp: it presses down the Z
                # axis and the row shakes, because this is a once-ever call.
                stamp = ('<div class="stamp"><b>R%d</b><span>Franchise</span></div>' % c["frozen"]
                         if tagged else "")
                return (
                    '<div class="contract %s"><div class="who">'
                    '<div class="nm">%s <span class="tiny">%s</span></div>'
                    '<div class="meta">%s &#183; frozen at R%d &#183; market R%d</div>'
                    '<div class="tags2">%s<span class="chip">Freeze R%d</span>'
                    '<span class="chip">ADP R%d</span></div></div>'
                    '<div class="price"><div class="rd" style="color:%s">%s</div>'
                    '<div class="sub">rds over yr %d-%d</div></div>%s</div>' % (
                        ("fr frs go" if tagged else "fr") if c is best and c["banked"] > 0 else "",
                        esc(c["name"]), esc(c["position"]),
                        ("year %d \u2014 at the wall" % c["year"]) if c["at_the_wall"]
                        else "year %d \u2014 not eligible until year %d" % (
                            c["year"], int(kr["max_years"]) + 1),
                        c["frozen"], c["adp"],
                        '<span class="chip solid">Tag this one</span>' if tagged else "",
                        c["frozen"], c["adp"],
                        "var(--good)" if c["banked"] > 0 else "var(--dim)",
                        theme.signed(c["banked"]), int(kr["max_years"]) + 1,
                        int(kr["max_years"]) + int(config.franchise_rules()["extra_years"]),
                        stamp))
            if not any(c["at_the_wall"] for c in cands):
                first_tag = SEASON + int(kr["max_years"]) + 1
                st.markdown(
                    '<div class="frs go"><div class="stamp"><b>%d</b><span>first tag</span></div>'
                    '<div class="banner" style="padding-right:140px;margin-bottom:10px"><b>Nobody here is '
                    'at the wall yet.</b> The tag only works on a player who has already been kept %d '
                    'times, so the first one anybody can use is in %d. These are the players who would '
                    'bank the most from it, if their clocks ran that far.</div></div>'
                    % (first_tag, int(kr["max_years"]), first_tag), unsafe_allow_html=True)
            st.markdown("".join(contract(c) for c in cands[:6]), unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="frs go"><div class="stamp"><b>%d</b><span>first tag</span></div>'
                '<div class="banner" style="padding-right:140px"><b>Nobody is eligible, and nobody will be until %d.</b> The tag '
                'only does anything for a player who has already been kept three times, so the first '
                'real decision is four offseasons away. What it will rank then is which of your '
                'year-four players banks the most, and the answer is counterintuitive: the freeze is '
                'at the <em>most expensive</em> round you ever paid, so the tag is worth the most on a '
                'late find whose market ran away from him and exactly nothing on a career '
                'first-rounder.</div></div>' % (SEASON + int(kr["max_years"]) + 1, SEASON + int(kr["max_years"]) + 1),
                unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# TAXI BAY
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# THE POT
# ---------------------------------------------------------------------------

def render_pot(leaf=None):
    fr = config.faab_rules()
    # Page-level: settlement is what both the burn-down and the ledger read.
    spends = {}
    try:
        spends = pot.spend_from_rosters(LG)
        try:
            traded = pot.traded_net(LG)
        except Exception:
            traded = {}
    except Exception:
        spends = {}
    spends = {o: spends.get(o, 0) for o in owner_ids()}
    settlement = pot.settle(spends, traded=traded)
    complete = (lg.get("status") or "") == "complete"

    if leaf in (None, "pot"):
        if complete:
            theme.bar("The pot", "what you bid is what you owe")
        played = sum(b.spent for b in settlement.bills) > 0

        if FIRST:
            st.markdown(
                '<div class="banner"><b>The pot pays out this season.</b> The %d Chase winner gets '
                'the first $%d and %d%% of anything above it. Every dollar you bid is a dollar you '
                'owe.</div>' % (SEASON, int(settlement.cap), int(config.overflow_split()["chase"])),
                unsafe_allow_html=True)

        if complete:
            glance([
                {"pct": 1.0, "color": "var(--bad)", "big": "$%d" % settlement.total,
                 "label": "Comes due", "note": "every dollar bid, all 8 teams"},
                {"pct": settlement.to_chase / max(1, settlement.cap), "color": "var(--acc)",
                 "big": "$%d" % settlement.chase_total,
                 "label": "To the Chase winner",
                 "note": "$%d capped at the third-place prize, plus $%d of overflow &mdash; "
                         "the same as third place takes home" % (
                             settlement.to_chase, settlement.to_chase_bonus)},
                {"pct": 1.0 if settlement.overflow else 0.0, "color": "var(--acc2)",
                 "big": "$%d" % settlement.overflow,
                 "label": "Back to the bracket",
                 "note": "above the cap \u2014 $%d / $%d / $%d / $%d to champion, runner-up, "
                         "third and the Chase winner" % (
                             settlement.to_champion, settlement.to_second,
                             settlement.to_third, settlement.to_chase_bonus)},
                {"pct": 1.0, "color": "var(--acc2)", "big": "$%d" % int(fr["budget"]),
                 "label": "Budget each",
                 "note": "before any FAAB changed hands by trade"},
            ])
        else:
            spent_total = settlement.total
            pool = int(fr["budget"]) * len(settlement.bills)
            _ovr = config.overflow_split()
            cap = int(settlement.cap)
            over = settlement.overflow
            to_chase = settlement.chase_total      # the cap and his cut of the overflow
            mine = next((b for b in settlement.bills if b.owner_id == VIEW), None)
            budget = int(fr["budget"])
            # The pot fills against the WHOLE pool, not against the cap. Scaled
            # to the cap it pins full the moment the cap is met and then tells
            # you nothing for the rest of the season.
            _bidders = sum(1 for b in settlement.bills if b.spent > 0)
            st.markdown(_bh(
                "ink", "The pot · what you bid is what you owe", f"${spent_total}",
                "in the pot — " + (f"<b>${to_chase}</b> to the <b>Chase</b> winner, ${spent_total - to_chase} to the top three"
                                   if over else f"the first ${cap} goes to the <b>Chase</b> winner"),
                grid=[("Chase takes", f"${to_chase}", f"${settlement.to_chase} + ${settlement.to_chase_bonus} of overflow"
                       if over else f"of the ${cap} cap"),
                      ("Overflow", f"${over}", ("splits %d/%d/%d/%d into the bracket" % (
                          int(_ovr["first"]), int(_ovr["second"]), int(_ovr["third"]), int(_ovr["chase"])))
                       if over else "nothing above the cap yet"),
                      ("Your bill", f"${mine.owed if mine else 0}", f"of your ${budget}"),
                      ("Teams bidding", str(_bidders), f"of {len(settlement.bills)}")]),
                unsafe_allow_html=True)
            # The vessel: every spender's coin drops in, biggest first; it fills
            # against the whole pool, with the Chase cap marked on the glass.
            spenders = sorted((b for b in settlement.bills if b.spent > 0), key=lambda b: -b.spent)
            if spenders:
                # Scaled to twice the cap rather than the whole pool: against
                # $800 the first $135 is a puddle, and the cap - the line that
                # actually decides where money goes - sits on the floor.
                room = min(pool, max(2 * cap, int(spent_total * 1.25)))
                lvl = min(100.0, 100.0 * spent_total / max(1, room))
                cap_at = min(100.0, 100.0 * cap / max(1, room))
                spill = min(70, 18 + int(140 * over / max(1, pool))) if over else 0
                coins = "".join(
                    f'<div class="coin" style="--dl:{.2 + i * .28:.2f}s">{_mgr_face(b.owner_id)}'
                    f'<b>${b.spent}</b>{esc(_first(b.owner_id))}</div>'
                    for i, b in enumerate(spenders[:8]))
                st.markdown(
                    f'<div class="kx vbox"><div class="coins">{coins}</div>'
                    f'<div class="vessel"><div class="vs-in"><div class="glassv"><div class="fillv" style="--lvl:{lvl:.0f}%"></div></div>'
                    f'<div class="capv" style="bottom:{cap_at:.0f}%"><span>${cap} Chase cap</span></div>'
                    f'<div class="spill" style="--sp:{spill}px"></div></div></div>'
                    f'<div class="vnote"><b>${spent_total}</b>of the ${pool} anyone could spend. '
                    + (f'The Chase winner&rsquo;s ${cap} is full and <b style="display:inline;font-size:inherit;'
                       f'font-family:inherit;color:var(--kg)">${over}</b> has run over into the bracket.'
                       if over else f'Everything up to the dashed line goes to the Chase winner; past it, it '
                                    f'spills into the bracket.')
                    + '</div></div>', unsafe_allow_html=True)
            # (this used to say "nobody has bid yet" whatever the pot held)
            if spent_total == 0:
                st.markdown(
                    '<div class="tiny" style="margin-top:8px">Nobody has bid yet, so the pot is '
                    'empty and the "owed" column below is zero for everyone. It fills as claims '
                    'land.</div>', unsafe_allow_html=True)

        theme.bar("Into the pot", "week 1 \u2192 %d &middot; what each has bid, running total" % WEEKS)
        try:
            weekly = pot.weekly_spend(LG, list(range(1, WEEKS + 1)))
            curves = pot.running_total(weekly)
        except Exception:
            curves = {}
        if any(any(v) for v in curves.values()):
            worst = max(settlement.bills, key=lambda b: b.owed).owner_id
            series = []
            for oid in owner_ids():
                key = oid in (VIEW, worst)
                series.append({
                    "name": who(oid).split(" ")[0] + " " + who(oid).split(" ")[-1][:1],
                    "values": curves.get(oid) or [0],
                    "colour": ("var(--acc)" if oid == VIEW else
                               "var(--bad)" if oid == worst else "var(--dim)"),
                    "key": key})
            st.markdown('<div class="card">%s</div>' % theme.burndown(
                series, int(fr["budget"]), WEEKS), unsafe_allow_html=True)
            st.markdown(
                '<div class="tiny" style="margin-top:8px">The height of a line in the final week '
                '<em>is</em> the bill. A flat stretch is a week nobody bid.</div>',
                unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="banner">Nothing to plot yet \u2014 waivers open in week 2. From then on '
                'this draws every team\'s cumulative spend against the $%d ceiling, and the '
                'height of your line at week %d is what you will owe.</div>' % (
                    int(fr["budget"]), WEEKS), unsafe_allow_html=True)

    # Settlement is where the burn-down ends up; two views of one pot.
    if leaf in (None, "pot"):
        theme.bar("Settlement", "who owes what")
        _bud = max(1, int(fr["budget"]))
        rows = "".join(
            f'<div class="sp{" me" if b.owner_id == VIEW else ""}"><b>{esc(who(b.owner_id))}</b>'
            f'<div class="sp-b"><i class="live" style="width:{min(100, 100 * b.spent / _bud):.0f}%"></i></div>'
            f'<em>${b.owed}</em><span>owed &middot; ${b.spent} bid</span></div>'
            for b in sorted(settlement.bills, key=lambda b: -b.owed))
        st.markdown('<div class="kx">' + rows + "</div>", unsafe_allow_html=True)

        _ov = config.overflow_split()
        st.markdown(
            '<div class="banner" style="margin-top:12px"><b>The cap is a ceiling, not a discount.</b> '
            'Every dollar you bid comes due. The first <b>$%d</b> goes to whoever wins the Chase '
            'bracket &mdash; that is the third-place prize. Everything above it is split '
            '<b>%d/%d/%d/%d</b> between the champion, the runner-up, third place and the Chase '
            'winner, so a big-spending year lifts the whole bracket rather than one person. The '
            'arithmetic lands somewhere neat: once the pot clears the cap the Chase winner and '
            'third place take home <b>exactly the same amount</b>, and below it the Chase winner '
            'takes the whole smaller pot. The consolation ties a playoff finish at best and '
            'never beats one.</div>' % (
                settlement.cap, int(_ov["first"]), int(_ov["second"]),
                int(_ov["third"]), int(_ov["chase"])),
            unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# DRAFT
# ---------------------------------------------------------------------------


def board_note(kind: int, drawn: bool) -> None:
    """Say which of the three things this board is showing.

    The drum draws a SELECTION order - who picks a slot first - and first choice
    takes any spot they want. So there are three states, and conflating them is
    how you get somebody arguing that the board is wrong: the slots people
    actually chose, the drum order standing in before they have, or nothing at
    all.
    """
    chosen = _live_order(kind)
    if chosen:
        st.markdown(
            '<div class="tiny" style="margin-bottom:8px">These are the slots managers '
            '<b>actually chose</b>, straight off Sleeper. The drum decided who picked a slot '
            'first, not who picks where &mdash; so this is not meant to match the draw.</div>',
            unsafe_allow_html=True)
    elif drawn:
        st.markdown(
            '<div class="tiny" style="margin-bottom:8px">Standing in the drum\'s <b>selection '
            'order</b> until managers pick their slots. First choice can take any spot on the '
            'board, so this will change.</div>', unsafe_allow_html=True)
    else:
        st.markdown(
            '<div class="banner">No drum and no board yet &mdash; this is config order. Draw it '
            'on <b>Pre-Season &rsaquo; Lottery</b>.</div>', unsafe_allow_html=True)


def _live_order(kind: int) -> List[str]:
    """The slot order Sleeper is actually running, if it has one."""
    try:
        s = live.state(kind, LG)
    except Exception:
        return []
    order = s.get("order") or []
    return [str(o) for o in order] if order and all(order) else []


def live_draft(kind: int) -> None:
    """The board while it is running.

    A 24-hour pick clock makes the draft a fortnight-long background event, so
    the two things worth putting at the top are whose pick it is and how long
    they have left. Everything below it is the board as drawn.
    """
    try:
        s = live.state(kind, LG)
    except Exception:
        return
    if not s:
        return

    for warn in live.disagreements(s, kind):
        st.markdown('<div class="banner" style="border-color:var(--bad);color:var(--bad)">'
                    '<b>Sleeper and the rulebook disagree.</b> %s Sleeper is what the league '
                    'actually drafts on, so it wins until somebody changes it.</div>' % warn,
                    unsafe_allow_html=True)

    if s["status"] == "pre_draft":
        st.markdown('<div class="tiny" style="margin-bottom:8px">Not started on Sleeper yet.</div>',
                    unsafe_allow_html=True)
        return

    # Count against what the LEAGUE is running, not what Sleeper is set to.
    if s["stop_now"]:
        st.markdown(
            '<div class="clockcard late"><div class="l"><div class="k">Stop the draft</div>'
            '<div class="w">All %d picks are in</div>'
            '<div class="tm">Pause it on Sleeper &mdash; anything from here is not a pick in '
            'this league, and the boards below ignore it.</div></div>'
            '<div class="r"><div class="k">Overrun</div><div class="v">%d</div>'
            '<div class="tm">picks past the rulebook</div></div></div>' % (
                s["league_total"], s["voided"]), unsafe_allow_html=True)
    elif s["on_clock"]:
        left = live.countdown(s["deadline"])
        late = left.startswith("on the clock past")
        st.markdown(
            '<div class="clockcard%s"><div class="l">'
            '<div class="k">On the clock</div><div class="w">%s</div>'
            '<div class="tm">%s</div></div>'
            '<div class="r"><div class="k">Pick</div><div class="v">%d.%02d</div>'
            '<div class="tm">%d of %d made</div></div></div>' % (
                " late" if late else "", esc(who(s["on_clock"])),
                esc(team_of(s["on_clock"])), s["round"], s["pick"],
                s["made"], s["league_total"]),
            unsafe_allow_html=True)
        bits = [esc(left) if left else "no pick timer set"]
        if s["last_before_stop"]:
            bits.append("<b>last pick before you pause it</b>")
        st.markdown('<div class="tiny" style="margin:6px 0 10px;color:%s">%s</div>' % (
            "var(--bad)" if late else "var(--warn)", " &middot; ".join(bits)),
            unsafe_allow_html=True)
    elif s["made"] >= s["league_total"] and s["league_total"]:
        st.markdown('<div class="banner" style="border-color:var(--good)"><b>Draft complete.</b> '
                    'All %d picks are in.</div>' % s["league_total"], unsafe_allow_html=True)

    picked = live.slots_chosen(s, kind)
    if picked and any(p for _, _, p in picked):
        theme.bar("Who took what", "the drum picked the order &middot; they picked the spot")
        ledger_table(["Slot", "Manager", "Drum"], [[
            '<span class="mono">%d</span>' % slot,
            '<div style="font-weight:650">%s</div><div class="tiny">%s</div>' % (
                esc(who(owner)), esc(team_of(owner))),
            ('<span class="chip acc">%s choice</span>' % ordinal(pos)) if pos
            else '<span class="tiny">&mdash;</span>',
        ] for slot, owner, pos in picked],
            me_row=next((i for i, (_, o, _) in enumerate(picked) if o == VIEW), None))

    got = live.rows(s, players_map())
    if got:
        theme.bar("Picks so far", "newest first")
        ledger_table(["Pick", "Player", "To"], [[
            '<span class="mono">%d.%02d</span>' % (r["round"], r["pick"] or 0),
            '<div style="font-weight:650">%s</div><div class="tiny">%s%s</div>' % (
                esc(r["name"]), esc(r["position"]),
                (" &middot; " + esc(r["team"])) if r["team"] else ""),
            '<span class="tiny">%s</span>' % esc(who(r["owner_id"]) if r["owner_id"] else "&mdash;"),
        ] for r in got[:40]])


@st.cache_resource(show_spinner=False)
def _voice_component():
    """A real component, so the transcript arrives over the websocket Streamlit
    already has open instead of by navigating the page. Cached because
    declare_component registers a route and must not run twice."""
    return components.declare_component(
        "hm_voice", path=str(Path(__file__).resolve().parent / "halfmen" / "components" / "voice"))


def player_pool() -> List[dict]:
    """Everyone draftable, once. Built from Sleeper's map, skinny on purpose -
    this list is searched on every keystroke in a room full of people."""
    try:
        pmap = players_map()
    except Exception:
        pmap = {}
    out = []
    for pid, m in (pmap or {}).items():
        pos = (m.get("position") or "").upper()
        if pos not in ("QB", "RB", "WR", "TE"):
            continue
        if not m.get("full_name") or not m.get("team"):
            continue
        out.append({"id": str(pid), "name": m["full_name"], "position": pos,
                    "team": m.get("team") or ""})
    out.sort(key=lambda r: r["name"])
    return out


@st.cache_data(ttl=120, show_spinner=False)
def _pick_owners(year: int) -> dict:
    return draftboard.pick_owners(LG, year, ttl=120)


@st.cache_data(ttl=1800, show_spinner=False)
def _taxi_squads(year: int) -> dict:
    return draftboard.taxi_squads(LG, year, history.build(LG))


@st.cache_resource(show_spinner=False)
def _last_good() -> dict:
    """What Sleeper last said, so a failed read cannot blank a board mid-draft."""
    return {}


def _room(year: int):
    """`year`'s draft, or None when Sleeper will not say who owns its picks.
    There is no safe guess to make there: it would put the wrong team on the
    clock."""
    if not config.one_draft(year):
        order = ((_live_order(live.VETERAN) if year == SEASON else []) or config.veteran_slots()
                 or first_draw().get("veteran") or owner_ids())
        return picklist.Room(season=year, order=order, rounds=config.veteran_rounds(year),
                             snake=bool(config.drafts().get("snake", True)))
    kept = _last_good()
    for what, read in (("owners", _pick_owners), ("taxi", _taxi_squads)):
        try:
            kept[what, year] = read(year)
        except Exception:          # noqa: BLE001
            pass
    if ("owners", year) not in kept or ("taxi", year) not in kept:
        return None
    return draftboard.room(year, owners=kept["owners", year], taxi=kept["taxi", year],
                           open=slips_open_to_all(year), name=_pname)


def _room_years() -> List[int]:
    """The boards there are to look at: this season's, the next one once this
    season's draft has been held, and 2026's for as long as it is last year's."""
    out = [SEASON]
    if next_draft_year() > SEASON and config.one_draft(SEASON + 1):
        out.append(SEASON + 1)
    if SEASON > int(config.league()["first_season"]) and not config.one_draft(SEASON - 1):
        out.insert(0, SEASON - 1)
    return out


def draft_room(leaf=None) -> None:
    """Eight people round a table, one screen, one pick at a time.

    No ADP, no suggestions, no rankings - somebody walks up, says or types a
    name, and it goes on the board. Everything here is the record: picks are
    written to the season blob, which the value board and every keeper price
    read from.
    """
    years = _room_years()
    # The next draft takes over the page the moment its order is set.
    year = next((y for y in years if str(y) == _qp("y")),
                years[-1] if None not in (config.draft_slots(years[-1]) or [None]) else SEASON)
    if len(years) > 1:
        st.markdown('<div class="yrs">%s</div>' % "".join(
            '<a class="chip%s" href="%s" target="_self">%d draft</a>' % (
                " solid" if y == year else "", esc(_href_with(y=y)), y) for y in years),
            unsafe_allow_html=True)
    room = _room(year)
    if room is None:
        theme.bar("Draft room", "the %d draft" % year)
        st.markdown('<div class="banner" style="border-color:var(--bad)"><b>Sleeper is not answering.</b> '
                    'Without its traded picks this page cannot say who owns what, so it is not '
                    'guessing. Refresh in a minute.</div>', unsafe_allow_html=True)
        return
    board = room.board()
    live_board = board.ready and room.open and not board.done
    theme.bar("Draft room", "%s%d rounds &middot; %d picks &middot; %s" % (
        "%d &middot; " % year if config.one_draft(year) else "", room.rounds, len(board.picks),
        "live &middot; refreshing every %ds" % _ROOM_POLL if live_board
        else "order not set yet" if not board.ready else "waiting for keepers to lock" if not room.open
        else "complete &middot; this app is the record"))
    (room_live if live_board else room_done)(year)


# How often an open draft room repaints itself for everyone watching.
#
# Deliberately a shade longer than remote._TTL (5s), so the process-wide read
# cache absorbs the whole room: eight people polling on their own timers still
# cost one GitHub read per cache window, not eight. Babies and Boomer ran this
# at 5s with no cache in front of it and burned the 5,000/hour REST quota - per
# GitHub USER, shared across every token - in minutes on draft night, which
# blanked the board for the rest of the hour.
#
# Only an UNFINISHED board polls. See draft_room.
_ROOM_POLL = 6


def save_or_say(what: str, fn, *args, **kwargs) -> bool:
    """Run a write that goes to GitHub, and SAY SO when it fails.

    Every one of these used to raise straight through the fragment, which in
    Streamlit means the board vanishes for that viewer until something else
    triggers a rerun - during a live draft, with eight people watching, and
    with no clue that the pick did not land.

    Throttling is the realistic cause: the REST quota is per GitHub user and a
    room full of refreshes eats it. The board itself keeps rendering from cache,
    so the right answer is to keep the page up and tell whoever pressed the
    button what to do next.
    """
    try:
        fn(*args, **kwargs)
        return True
    except picklist.Refused as no:
        # Nothing went wrong: the board moved first. Repaint it, and say so there.
        st.session_state["room_said"] = str(no)
        return True
    except Exception as exc:
        st.error(
            "Couldn't save %s \u2014 GitHub is throttling writes. The board stays live and "
            "nothing already recorded is lost. Write this one down and log it again in a "
            "minute. (%s)" % (what, type(exc).__name__))
        return False


@st.fragment(run_every=_ROOM_POLL)
def room_live(year) -> None:
    """The open board, repainting itself every few seconds for the whole room.

    Without this only the person who entered the pick saw it land; everyone
    else sat on a stale board until they touched something. `run_every` is what
    makes it a shared screen rather than eight private ones.
    """
    room_body(year)


def room_done(year) -> None:
    """The finished board, or one with no order yet. Same render, no polling - a
    completed draft cannot change, and a page that reruns every few seconds
    forever is a page that keeps asking GitHub about a file nobody is writing."""
    room_body(year)


def room_body(year) -> None:
    """Clock, entry and board, all in one fragment.

    Everything that changes when a pick lands lives in here, so
    `st.rerun(scope="fragment")` repaints exactly this and leaves the masthead,
    the nav and the rest of the page alone. Together with the voice component
    handing its transcript back over the websocket, entering a pick stopped
    being a page load and became a small update to the part that changed.
    """
    room = _room(year)
    data = storage.load(year)
    board = room.board(data, None if room.open else VIEW)
    made = (data.get("picks") or {}).get(room.kind) or []
    one = config.one_draft(year)
    seat = board.on_clock if room.open else None

    said = st.session_state.pop("room_said", None)
    if said:
        st.markdown('<div class="heardline bad">%s</div>' % esc(said), unsafe_allow_html=True)

    if seat is not None:
        st.markdown(
            '<div class="clockcard"><div class="l"><div class="k">On the clock</div>'
            '<div class="w">%s</div><div class="tm">%s%s</div></div>'
            '<div class="r"><div class="k">Pick</div><div class="v">%s</div>'
            '<div class="tm">%d of %d &middot; round %d %s</div></div></div>' % (
                esc(who(seat.owner_id)), esc(team_of(seat.owner_id)),
                " &middot; %s&rsquo;s pick" % esc(_first(seat.origin)) if seat.traded else "", seat.label,
                board.made, board.to_make, seat.round,
                "&larr; snaking back" if (room.snake and seat.round % 2 == 0) else "&rarr;"),
            unsafe_allow_html=True)
        if one:
            room_next(board, seat)
    elif board.ready and room.open:
        st.markdown('<div class="banner" style="border-color:var(--good)"><b>Draft complete.</b> '
                    'All %d picks are in.</div>' % board.to_make, unsafe_allow_html=True)
    if one:
        room_state(year, room, board, data)

    # Undo has to outlast the final pick, or a mistake in it could never be fixed.
    if seat is not None or (one and board.ready and room.open):
        if not room_unlocked():
            room_lock_ui()
        else:
            room_controls(room, board, made)
        storage_note()

    room_board(room, board, seat)
    if one:
        room_teams(board, room.open)


def room_next(board, seat) -> None:
    """Who is up after this one, with the keepers' picks they skip over."""
    coming, left = [], 3
    for p in board.after(seat):
        if p.keeper:
            coming.append('<span class="chip skip">%s %s, kept</span>' % (p.label, esc(p.keeper["name"])))
        elif p.open:
            coming.append('<span class="chip">%s <b>%s</b></span>' % (p.label, esc(_first(p.owner_id))))
            left -= 1
            if not left:
                break
    if coming:
        st.markdown('<div class="upnext"><span class="k">Next</span>%s</div>' % "".join(coming),
                    unsafe_allow_html=True)


def room_state(year, room, board, data) -> None:
    """What is still missing before the board can be trusted."""
    if not board.ready:
        chosen = [(i + 1, o) for i, o in enumerate(config.draft_slots(year)) if o]
        st.markdown(
            '<div class="banner"><b>The %d draft order is not set yet.</b> The lottery decides who '
            'chooses first, then each manager takes a slot. %s Until then the board shows who owns '
            'each pick, but not when it comes up.</div>' % (
                year, "%d of %d chosen: %s." % (len(chosen), len(board.order), ", ".join(
                    "%s has slot %d" % (esc(_first(o)), n) for n, o in chosen))
                if chosen else "Nobody has chosen yet."),
            unsafe_allow_html=True)
    if not room.open:
        when = slips.deadline(year)
        st.markdown('<div class="banner"><b>Keepers are not locked yet.</b> %s Yours are on this board. The other '
                    'teams&rsquo; show up when keepers lock, and the draft can start then.%s</div>' % (
                        filed_line(year), " They lock %s." % _when(when) if when else
                        " No deadline is set yet."), unsafe_allow_html=True)
    elif not board.done:
        none = [esc(_first(o)) for o in owner_ids() if o not in storage.teams(data)]
        if none:
            st.markdown('<div class="tiny" style="margin:8px 0;color:var(--warn)">No slip was filed by %s, so %s '
                        'nobody.</div>' % (", ".join(none), "they keep" if len(none) > 1 else "that team keeps"),
                        unsafe_allow_html=True)
    if not board.done:
        where = {str(p): str(r.get("owner_id")) for r in state["rosters"] or [] for p in r.get("players") or []}
        for o, t in storage.teams(data).items():
            if room.open or o == VIEW:
                board.problems += ["%s: %s" % (who(o), x) for x in slips.left(t, o, where, _pname)]
    for line in board.problems:
        st.markdown('<div class="banner" style="border-color:var(--bad);margin-bottom:6px">%s</div>'
                    % esc(line), unsafe_allow_html=True)


def rerun_here() -> None:
    """Repaint the fragment if we are inside a fragment rerun, else the page.

    `st.rerun(scope="fragment")` is only legal DURING a fragment rerun - on the
    first full script run that happens to render the fragment it raises, which
    means the very first pick of the night would have thrown rather than
    landing. Try the cheap repaint, fall back to the whole page.
    """
    try:
        st.rerun(scope="fragment")
    except Exception:
        st.rerun()


def room_controls(room, board, made) -> None:
    """Say it or type it. Called from inside the fragment, so every path here
    reruns the fragment rather than the page."""
    seat = board.on_clock

    def undo_button():
        if st.button("Undo last pick", disabled=not made):
            if save_or_say("the undo", picklist.undo, room, made[-1]):
                rerun_here()

    if seat is None:
        return undo_button()

    pool = player_pool()
    said = _voice_component()(key="hm_voice", default=None)
    if said and said.get("seq") != st.session_state.get("voice_seq"):
        st.session_state["voice_seq"] = said.get("seq")
        heard = said.get("text", "")
        got = voice.match(heard, pool, exclude=set(board.taken))
        if got and got["sure"]:
            if save_or_say("that pick", picklist.enter, room, got["player"], seat.overall):
                rerun_here()
        elif got:
            st.session_state["room_pick"] = got["player"]["name"]
            st.markdown('<div class="heardline"><span class="k">Heard</span>&ldquo;%s&rdquo; '
                        '&rarr; <b>%s</b> &mdash; not sure enough, confirm below.</div>' % (
                            esc(heard), esc(got["player"]["name"])), unsafe_allow_html=True)
        else:
            st.markdown('<div class="heardline bad"><span class="k">Heard</span>&ldquo;%s&rdquo; '
                        '&mdash; no match. Say the surname again, or type it.</div>'
                        % esc(heard), unsafe_allow_html=True)

    labels = {"%s  \u00b7  %s %s" % (p["name"], p["position"], p["team"]): p
              for p in pool if p["id"] not in board.taken}
    keys = list(labels)
    pre = st.session_state.pop("room_pick", None)
    idx = next((i for i, k in enumerate(keys) if k.startswith(pre + "  \u00b7")), None) \
        if pre else None
    chosen = st.selectbox("Player", keys, index=idx,
                          placeholder="Say the name, or start typing\u2026",
                          label_visibility="collapsed", key="room_search_%d" % len(made))
    c1, c2 = st.columns([1, 3])
    with c1:
        if st.button("Lock it in", type="primary", disabled=not chosen,
                     use_container_width=True):
            if save_or_say("that pick", picklist.enter, room, labels[chosen], seat.overall):
                rerun_here()
    with c2:
        undo_button()


def room_board(room, board, seat) -> None:
    """The grid. A column is the slot a pick came from, so a traded one says who
    has it now, and a manager's own colour follows the picks he holds."""
    st.markdown('<div class="poskey">%s</div>' % "".join(
        '<span><i style="background:var(--%s)"></i>%s</span>' % (p.lower(), p)
        for p in ("QB", "RB", "WR", "TE")), unsafe_allow_html=True)

    cells = []
    for r in range(1, board.rounds + 1):
        row = ["<td class='rh'>R%d</td>" % r]
        for owner in board.order:
            p = board.cell(r, owner)
            got = p.made
            if p.keeper and not got:
                _nm, pos, nfl = get_player_meta().get(p.keeper["player_id"], ("", "", ""))
                got = {"name": p.keeper["name"], "position": pos, "team": nfl}
            cls = []
            if got:
                cls += ["dhas", "p-%s" % (got.get("position") or "")]
            if p.keeper:
                cls.append("dkept")
            if p is seat:
                cls.append("dnow")
            if p.owner_id == VIEW:
                cls.append("dmine")
            row.append(
                "<td class='%s'><div class='dcell'><div class='l'>%s%s%s</div>%s</div></td>" % (
                    " ".join(cls), p.label if board.ready else "",
                    " <b>&rarr; %s</b>" % esc(_first(p.owner_id)) if p.traded else "",
                    " <em>%s</em>" % ("kept, slot to be set" if p.keeper["provisional"] else "kept")
                    if p.keeper else "",
                    ("<div class='n'>%s</div><div class='p pos-%s'>%s</div>" % (
                        esc(got["name"]), got.get("position", ""),
                        " &middot; ".join(
                            esc(x) for x in (got.get("position"), got.get("team")) if x)))
                    if got else ""))
        cells.append("<tr>%s</tr>" % "".join(row))
    st.markdown(
        '<div class="dboard"><table class="dboard"><colgroup><col class="rh">%s</colgroup>'
        '<tr><th class="rh"></th>%s</tr>%s</table></div>' % (
            "".join("<col>" for _ in board.order),
            "".join("<th title='%s'>%s</th>" % (esc(team_of(o)), esc(who(o).split()[0]))
                    for o in board.order),
            "".join(cells)), unsafe_allow_html=True)


def room_teams(board, everyone: bool) -> None:
    """Each team's list so far, and what it has left to pick with."""
    theme.bar("The teams", "picks left &middot; who they have")
    cards = []
    for o in sorted(board.order, key=lambda o: o != VIEW):
        mine = board.of(o)
        left = [p for p in mine if p.open]
        held = Counter(p.round for p in mine)
        none = [r for r in range(1, board.rounds + 1) if not held[r]]
        extra = [r for r in held if held[r] > 1]
        taxied = board.taxi.get(o) or []
        rows = ["<li><i>%s</i>%s%s</li>" % (
                    p.label if board.ready else "R%d" % p.round,
                    esc((p.made or p.keeper)["name"]), "<em>kept</em>" if p.keeper else "")
                for p in mine if not p.open] + [
                "<li><i>Taxi</i>%s</li>" % esc(_pname(x)) for x in taxied]
        cards.append(
            '<div class="rteam%s"><b>%s</b><span>%d pick%s left &middot; %s &middot; %d on taxi</span>'
            '%s%s<ul>%s</ul></div>' % (
                " me" if o == VIEW else "", esc(who(o)), len(left), "" if len(left) == 1 else "s",
                "%d kept" % sum(1 for p in mine if p.keeper) if everyone or o == VIEW else "keepers not shown yet",
                len(taxied),
                "<span>No pick in %s</span>" % ", ".join("R%d" % r for r in none) if none else "",
                "<span>Extra pick in %s</span>" % ", ".join("R%d" % r for r in sorted(extra)) if extra else "",
                "".join(rows)))
    st.markdown('<div class="rteams">%s</div>' % "".join(cards), unsafe_allow_html=True)


def draft_entry(which: str, pick_order, rounds: int, snake: bool) -> None:
    """Record a draft held in a room, under the board it belongs to.

    This had its own nav leaf, which meant choosing rookie-or-veteran from
    a radio when the page you came from already knew the answer.
    """
    theme.bar("Enter results", "%d rounds &middot; %d picks" % (
        rounds, rounds * len(pick_order)))
    unlocked = draw_lock_ui(
        "password to record picks",
        "Reading only. Anyone can see what has been entered; only the commissioner types it "
        "in, so eight people cannot overwrite the board at once.")
    st.markdown(
        '<div class="banner" style="margin-top:14px">Every live board in this app reads rosters from Sleeper. If '
        'the draft happened in a room and never got keyed in anywhere, the value board, the '
        'wire, the taxi bay and every keeper price stay empty <b>permanently</b>. Enter the '
        'results in Sleeper if you can &mdash; that is the real record. This is here so a '
        'paper draft is not a dead end.</div>', unsafe_allow_html=True)

    existing = picks.load(which, SEASON)
    st.markdown('<div class="tiny" style="margin:6px 0">%d of %d picks recorded. Paste one '
                'player per line, in pick order &mdash; or prefix a line with its slot '
                '(<code>3.05 Bijan Robinson</code>) to place it exactly. Round and pick are '
                'optional; everything else is read as a name.</div>' % (
                    len(existing), rounds * len(pick_order)), unsafe_allow_html=True)

    pasted = st.text_area("Results", height=180, key="paste_%s" % which,
                          placeholder="Ja'Marr Chase\nBijan Robinson\n3.05 Puka Nacua",
                          label_visibility="collapsed", disabled=not unlocked)
    c1, c2 = st.columns([1, 4])
    with c1:
        do_import = st.button("Import", key="imp_%s" % which,
                                 disabled=not unlocked or not pasted.strip())
    with c2:
        if st.button("Clear this draft", key="clr_%s" % which,
                         disabled=not unlocked or not existing):
            picks.clear(which, SEASON); st.rerun()
    storage_note(check=unlocked)

    if do_import:
        got = picks.parse(pasted, pick_order, rounds, snake)
        if got["problems"]:
            st.markdown("".join(
                '<div class="banner" style="border-color:var(--bad);color:var(--bad);'
                'margin-bottom:6px">%s</div>' % esc(p) for p in got["problems"][:12]),
                unsafe_allow_html=True)
        if got["picks"] and save_or_say("those picks", picks.save, which,
                                        got["picks"], SEASON):
            st.markdown('<div class="banner" style="border-color:var(--acc)">Recorded '
                        '<b>%d</b> of %d picks. Anything flagged above was skipped &mdash; '
                        'fix the name and paste those lines again.</div>' % (
                            len(got["picks"]), len(got["picks"]) + len(got["problems"])),
                        unsafe_allow_html=True)
            st.rerun()

    if existing:
        ledger_table(["Pick", "Player", "To"], [[
            '<span class="mono">%d.%02d</span>' % (p["round"], p["pick"]),
            '<div style="font-weight:650">%s</div><div class="tiny">%s</div>' % (
                esc(p["name"]), esc(p.get("position", ""))),
            '<span class="tiny">%s</span>' % esc(who(p["owner_id"])),
        ] for p in existing])


def render_draft(leaf=None):
    # Page-level: the capital strip needs the same order the board draws in.
    draw = first_draw()
    order = _live_order(live.VETERAN) or draw.get("veteran") or owner_ids()
    if leaf in (None, "room"):
        draft_room()

    if leaf in (None, "rookie"):
        # Sleeper's own order wins once the draft exists there. The drum decides
        # what the order SHOULD be; Sleeper is what the picks are actually
        # landing against, and a board that disagreed with the picks listed
        # above it would just look broken.
        rk_order = _live_order(live.ROOKIE) or draw.get("rookie") or owner_ids()
        theme.bar("Rookie draft", "%d rounds &middot; %d picks &middot; held first" % (
            config.rookie_rounds(), draftboard.rookie_pick_count()))
        live_draft(live.ROOKIE)
        board_note(live.ROOKIE, bool(draw.get("rookie")))

        rk_done = _draft_done("rookie")
        rk = [] if rk_done else draftboard.rookie_grid(rk_order, SEASON)
        head = "".join('<th title="%s">%s</th>' % (esc(team_of(o)), esc(who(o).split(" ")[0]))
                       for o in rk_order)
        body = "".join(
            '<tr><td class="rd">R%d</td>%s</tr>' % (
                r + 1, "".join('<td><div class="cell open">%s</div></td>' % c.pick_label
                               for c in row))
            for r, row in enumerate(rk))
        # Once the draft is done, "Who took what" above IS the board; an empty
        # grid of open cells underneath it was the same draft drawn blank.
        if not rk_done:
            st.markdown('<div class="boardwrap"><table class="board">'
                        '<thead><tr><th></th>%s</tr></thead><tbody>%s</tbody></table></div>' % (
                            head, body), unsafe_allow_html=True)
            st.markdown(
                '<div class="tiny" style="margin-top:8px">No keeper ever strikes a pick off this '
                'board &mdash; a keeper costs a <b>veteran</b> round. Round two %s.</div>' % (
                    "snakes back" if config.drafts().get("rookie_snake", True)
                    else "repeats round one"), unsafe_allow_html=True)

        # The point of this board is not the grid, it is what a pick here is
        # worth to hold - which is different from every other pick in the league.
        prem = engine.rookie_draft_premium()
        last = config.keeper_rounds()      # kept into NEXT season's draft
        st.markdown(
            '<div class="card" style="margin-top:12px"><div class="eyebrow">What a pick here '
            'buys you</div>%s</div>' % "".join(
                '<div class="buys">'
                '<div style="font-size:13.5px;color:var(--ink2)">%s</div>'
                '<div style="font-family:var(--f-display);font-weight:800;font-size:21px;'
                'color:var(--acc)">%s</div><div class="tiny">%s</div></div>' % (a, b, c)
                for a, b, c in (
                    ("In a rookie keeper slot", "R%d / R%d" % (last, last - 1),
                     "no clock, yours for his career &mdash; but only two slots a team"),
                    ("In a regular keeper slot", "R%d" % prem,
                     "flat in year one, then %d, then the market. He has no veteran round, "
                     "so the premium stands in for one" % max(1, prem - 3)),
                    ("Stashed on taxi", "free",
                     "two years, no keeper slot, and promoting him keeps the rookie "
                     "designation"),
                    ("Left in the pool", "&mdash;",
                     "he goes into the veteran draft and anybody can take him at a real round"),
                )), unsafe_allow_html=True)
        st.markdown(
            '<div class="tiny" style="margin-top:10px">Only <b>%d</b> of the %d players taken '
            'here can end up in rookie keeper slots on any one team. The rest are R%d regular '
            'keepers, taxi stashes, or cuts &mdash; which is what makes the back half of this '
            'board a different decision from the front.</div>' % (
                int(config.keeper_rules()["rookie"]), draftboard.rookie_pick_count(), prem),
            unsafe_allow_html=True)

        if not rk_done:        # the entry form is for a draft still being held
            draft_entry("rookie", rk_order, config.rookie_rounds(),
                        bool(config.drafts().get("rookie_snake", True)))

    if leaf in (None, "capital"):
        # Once this season's draft has run, its picks are spent - the capital
        # that matters is next year's, and from 2027 that is the one 16-round board.
        # Keeper slips can open while SEASON is still the year just played.
        cap_year = next_draft_year()
        owned_by = draftboard.owned_rounds(LG, cap_year)
        everyone = slips_open_to_all(cap_year)
        keep_by = {o: t.get("entries") or [] for o, t in filed_slips(cap_year).items() if everyone or o == VIEW}
        rounds_n = config.veteran_rounds(cap_year)
        _mine = owned_by.get(VIEW, Counter())
        _missing = [r for r in range(1, rounds_n + 1) if _mine.get(r, 0) <= 0]
        _extra = [r for r in range(1, rounds_n + 1) if _mine.get(r, 0) > 1]
        theme.bar("Draft capital", "every pick for the %d draft, and who holds it" % cap_year)
        if VIEW:
            st.markdown(_bh("ink", f"Your picks · the {cap_year} draft"
                            + (" · one board" if config.single_drum(cap_year) else " · veteran draft"),
                            str(sum(_mine.values())),
                            "picks you hold" + (
                                f" — missing R{', R'.join(map(str, _missing))}" if _missing else " — every round of your own")
                            + (f", plus extra R{', R'.join(map(str, _extra))}" if _extra else "")),
                        unsafe_allow_html=True)
        # Rookies are on the one board from the consolidated draft on.
        rookies = not config.one_draft(cap_year)
        cap_rows = []
        for c in draftboard.capital(order, keep_by, cap_year, LG):
            oid = c["owner_id"]
            held = owned_by.get(oid, Counter())
            cap_rows.append([
                '<div style="font-weight:650">%s</div><div class="tiny">%s</div>' % (
                    esc(who(oid)), esc(team_of(oid))),
                theme.capital_strip(theme.capital_states(held, c["eaten_rounds"], rounds_n)),
                '<span class="mono" style="font-weight:700">%d</span>' % c["live"],
            ] + (['<span class="mono">%d</span>' % c["rookie_picks"]] if rookies else []))
        ledger_table(["Owner", "Round 1 \u2192 %d" % rounds_n, "Live"] + (["Rookie"] if rookies else []), cap_rows)
        if not everyone and config.one_draft(cap_year):
            st.markdown('<div class="tiny" style="margin-top:8px">%s Only your own keepers are taken off here until '
                        'keepers lock.</div>' % filed_line(cap_year), unsafe_allow_html=True)
        st.markdown(
            '<div class="legend" style="margin-top:10px">'
            '<span><b style="background:var(--line2)"></b> Held</span>'
            '<span><b style="background:var(--acc)"></b> Eaten by a keeper</span>'
            '<span><b style="box-shadow:inset 0 0 0 1px var(--warn)"></b> Traded away</span>'
            '<span><b style="background:var(--acc2)"></b> Extra, acquired in a trade</span>'
            '</div>'
            '<div class="tiny" style="margin-top:8px">Which rounds are missing matters more than how '
            'many. A team without its 1st and 2nd is in a completely different position from one '
            'without its %dth and %dth, and a count cannot say so.</div>' % (
                rounds_n - 1, rounds_n), unsafe_allow_html=True)


# ---------------------------------------------------------------------------
# LOTTERY
# ---------------------------------------------------------------------------

@st.cache_data(ttl=900, show_spinner=False)
def _final_places() -> dict:
    """{owner: final_rank} once the brackets have results: 1-4 from the
    winners bracket, 5-8 from the Chase. Empty until then, and the drum falls
    back to the table as it stands. playoff_home.final_places has the rules."""
    try:
        r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in sleeper.get_rosters(LG) or []}
        return playoff_home.final_places(
            sleeper.get_winners_bracket(LG) or [], sleeper.get_losers_bracket(LG) or [], r2o,
            [r["owner_id"] for r in season.standings()], int(config.league()["playoff_teams"]))
    except Exception:          # noqa: BLE001
        return {}


def _drum_standings() -> list:
    """The drum's inputs as of now: final places where the brackets have
    settled them, the table where they have not. Nobody is champion until the
    final has a winner, so nobody is floored until then."""
    rows = season.standings()
    fin = _final_places()
    champ = next((o for o, r in fin.items() if r == 1), None)
    rank = playoff_home.drum_places([r["owner_id"] for r in rows], fin, int(config.league()["playoff_teams"]))
    return [{"owner_id": r["owner_id"], "wins": r["wins"], "final_rank": rank[r["owner_id"]],
             "champion": r["owner_id"] == champ} for r in rows]


def _prev_first(draft_year: int):
    """First choice of the draw that ordered the PREVIOUS year's draft."""
    try:
        d = storage.load_draw(draft_year - 1) or {}
    except Exception:          # noqa: BLE001
        d = {}
    order = d.get("drum") or d.get("veteran") or []
    return order[0] if order else None


def render_lottery(leaf=None):
    """One drum from 2027: the consolidated draft has one board, so it has
    one order. The 2026 two-drum draw is kept below, folded away, as history."""
    lr = config.lottery_rules()
    nxt = SEASON + 1                      # the draft this season's results order
    st.markdown(
        '<div class="banner"><b>One drum from %d.</b> One board means one order. The drum runs '
        'on <b>final standing</b>: the four playoff teams by where they finish, the champion '
        'always on the smallest weight; the four Chase teams by where they finish the Chase, so '
        'winning it pays up to $%d and costs you balls. The two that lose in its first round finish 7th '
        'and 8th by <b>regular season</b>, not by playing each other. The drum picks a <b>selection order</b>, '
        'not a slot &mdash; first choice takes any spot on the board. Nobody wins first choice two '
        'years running.</div>' % (config.lottery_rules().get("single_drum_from", 2027),
                                  int(pot.cap_amount()[0])), unsafe_allow_html=True)

    use_alt = st.toggle("Use the steeper spread (%s)" % ", ".join(
        str(x) for x in config.lottery_weights(alt=True)), value=False, key="alt_weights")
    weights = config.lottery_weights(alt=use_alt)

    try:
        today = _drum_standings()
    except Exception:          # noqa: BLE001
        today = []
    prev = _prev_first(nxt)
    locked = lottery.locked_out_for(nxt, prev, nxt - 1)
    seats = lottery.build_single(today, weights=weights, locked_out=locked) if today else []
    complete = (lg.get("status") or "") == "complete"
    fin = _final_places()

    if leaf in (None, "drums") and seats:
        theme.bar("The drum", "for the %d draft &middot; %s &middot; ball size is the weight" % (
            nxt, "final" if complete else "if the season ended now"))
        st.markdown('<div class="kx drums">' + _drum3d(seats, "var(--kr2)", "rgba(251,8,73,.22)",
                    "%d draft &middot; one drum" % nxt) + '</div>', unsafe_allow_html=True)

        def why(s_, t):
            if s_.champion:
                return "champion &middot; floored"
            if s_.locked_out:
                return "won first choice last year &middot; barred from it"
            if t["final_rank"] in fin.values() and s_.owner_id in fin:
                return "finished %s%s" % (ordinal(t["final_rank"]),
                                          " &middot; by regular season" if t["final_rank"] >= 7 else "")
            cut = int(config.league()["playoff_teams"])
            return ("%s &middot; in the bracket" % ordinal(t["final_rank"]) if t["final_rank"] <= cut
                    else "%s &middot; in the Chase" % ordinal(t["final_rank"]))
        rows_ = []
        for s_ in seats:
            t = next(d for d in today if d["owner_id"] == s_.owner_id)
            rows_.append(
                '<div class="lotrow"><div class="lotname">%s<small>%s</small></div>'
                '<div class="lotbars"><i style="width:%d%%;background:%s">%s</i>%s</div></div>' % (
                    esc(who(s_.owner_id)), why(s_, t), s_.weight * 3,
                    "var(--dim)" if s_.locked_out else ("var(--acc2)" if s_.champion else "var(--acc)"),
                    # a short bar has no room for its own label
                    "%d balls" % s_.weight if s_.weight >= 10 else "",
                    "<b>%d balls</b>" % s_.weight if s_.weight < 10 else ""))
        st.markdown('<div class="card"><div class="lot">%s</div></div>' % "".join(rows_),
                    unsafe_allow_html=True)
        cut = int(config.league()["playoff_teams"])
        chase_w = list(weights[:len(seats) - cut])[::-1]
        st.markdown(
            '<div class="tiny" style="margin-top:8px">Chase teams: win it and you hold <b>%d</b> '
            'balls, finish last and you hold <b>%d</b>. Playoff teams hold %s by finish. %d selections '
            'are drawn; everyone after that falls in ball order.%s</div>' % (
                chase_w[0] if chase_w else 0, chase_w[-1] if chase_w else 0,
                " / ".join(str(w) for w in weights[len(seats) - cut:]),
                int(lr.get("lottery_slots", 2)),
                (" %s won first choice of the %d draw, but that draw was flat and random, so it does "
                 "not lock him out." % (esc(who(prev)), nxt - 1)) if prev and not locked else ""),
            unsafe_allow_html=True)

        # The draw itself: opens once the Chase is over and the order is real.
        theme.bar("The %d draw" % nxt, "after slips lock &middot; read from the back")
        drawn = {}
        try:
            drawn = storage.load_draw(nxt) or {}
        except Exception:      # noqa: BLE001
            drawn = {}
        unlocked = draw_lock_ui()
        c1, c2 = st.columns([1, 2])
        with c1:
            seed = st.number_input("Draw seed", 0, 10 ** 6, int(drawn.get("seed", 0)),
                                   key="seed_one", disabled=not (unlocked and complete))
            if st.button("Run the draw", disabled=not (unlocked and complete)):
                order = lottery.draw(seats, rng=__import__("random").Random(int(seed)))
                storage.save_single_draw(int(seed), order, nxt)
                st.rerun()
        with c2:
            if not complete:
                st.markdown('<div class="tiny">Opens when the Chase final is played: the order has '
                            'to come from final standing, and the drum above is still the table as '
                            'it stands.</div>', unsafe_allow_html=True)
        order = drawn.get("drum") or []
        if order:
            n = len(order)
            shown = int(drawn.get("reveal", 0))
            cA, cB = st.columns([1, 3])
            with cA:
                if st.button("Open next", disabled=(shown >= n or not unlocked), use_container_width=True):
                    storage.set_reveal(shown + 1, nxt); st.rerun()
            with cB:
                if st.button("Reset the reveal", disabled=(not shown or not unlocked)):
                    storage.set_reveal(0, nxt); st.rerun()
            if shown < n:
                st.markdown('<div class="hat">%s</div>' % "".join(
                    '<span>%s</span>' % esc(who(o)) for o in order[:n - shown]), unsafe_allow_html=True)
            st.markdown('<div class="draw">%s</div>' % "".join(
                theme.draw_slot(i + 1, esc(who(o)), esc(team_of(o)), revealed=(i >= n - shown),
                                fresh=(i == n - shown), final=(i == 0))
                for i, o in enumerate(order)), unsafe_allow_html=True)
            if shown >= n:
                st.markdown('<div class="tiny" style="margin-top:8px">Seed <b style="color:var(--acc)">%s</b> '
                            '&mdash; anyone can reproduce this exact order.</div>' % esc(str(drawn.get("seed"))),
                            unsafe_allow_html=True)

    if leaf in (None, "sim") and seats:
        theme.bar("Simulate the %d drum" % nxt, " / ".join(str(w) for w in weights))
        n_ = st.select_slider("Runs", [2000, 5000, 20000], value=5000, key="sim_n")
        res = lottery.simulate_one(seats, n=int(n_), seed=17)
        out = []
        for s_ in seats:
            row = res["drum"][s_.owner_id]
            p1, p2 = row[0], row[1]
            rest = 100 - p1 - p2
            out.append(
                '<div class="lotrow"><div class="lotname">%s<small>1st %.1f%% · median %d</small>'
                '</div><div class="lotbars">%s%s'
                '<i style="width:%.1f%%;background:var(--card2);color:var(--dim)">%s</i>'
                '</div></div>' % (
                    esc(who(s_.owner_id)), p1, lottery.median_slot(row),
                    '<i style="width:%.1f%%;background:var(--acc)">%s</i>' % (
                        p1, "%.0f%%" % p1 if p1 > 13 else "") if p1 > 0.05 else "",
                    '<i style="width:%.1f%%;background:var(--acc2)">%s</i>' % (
                        p2, "%.0f%%" % p2 if p2 > 13 else "") if p2 > 0.05 else "",
                    rest, "3rd+" if rest > 30 else ""))
        st.markdown('<div class="card"><div class="eyebrow">%d draft</div><h3 class="k">Selection odds'
                    '</h3><div class="lot">%s</div></div>' % (nxt, "".join(out)), unsafe_allow_html=True)
        st.markdown('<div class="tiny" style="margin-top:8px">%d runs on the table as it stands. First '
                    'choice in red, second in blue.</div>' % res["n"], unsafe_allow_html=True)

    if not seats:
        st.info("The drum fills in once there are standings to weight it.")

    # The draw that ordered THIS season's draft, kept as history rather than
    # left on top of the page it no longer runs.
    if leaf in (None, "drums") and (FIRST or storage.load_draw(SEASON)):
        with st.expander("The %d draw — done%s" % (SEASON, " (two drums, drawn flat)" if FIRST else "")):
            _render_first_draw()


def _render_first_draw() -> None:
    """Season one's flat two-drum draw: the seed, the controls, the envelopes."""
    draw = None
    if True:
        unlocked = draw_unlocked()   # the page already shows the one unlock box
        c1, c2 = st.columns([1, 2])
        with c1:
            existing = first_draw()
            seed = st.number_input("Draw seed", 0, 10 ** 6,
                                   int(existing.get("seed", 0)), key="seed_first",
                                   disabled=not unlocked)
            if st.button("Draw both orders", disabled=not unlocked):
                storage.save_draw(
                    int(seed),
                    lottery.first_season_order(owner_ids(), seed=int(seed)),
                    lottery.first_season_order(owner_ids(), seed=int(seed) + 1),
                    SEASON)
                st.rerun()
            if existing:
                st.markdown(
                    '<div class="tiny" style="margin-top:8px">Drawn from seed '
                    '<b style="color:var(--acc)">%s</b> on %s. Anyone can put that seed in '
                    'and get this exact order back &mdash; the draw is reproducible, not '
                    'something you have to take on trust. Re-drawing overwrites it.</div>' % (
                        existing.get("seed"), esc((existing.get("drawn_at") or "")[:10])),
                    unsafe_allow_html=True)
            storage_note()
        draw = first_draw()

    if draw:
        unlocked = draw_unlocked()
        # Read out LAST pick first and work up to first choice. That is how a
        # lottery is meant to be run: the room learns who is stuck at the back
        # while the prize is still in the hat, and the last envelope is the
        # only one anybody remembers.
        acts = [("rookie", "Rookie draft"), ("veteran", "Veteran draft")]
        n = len(owner_ids())
        total = n * len(acts)
        shown = int(draw.get("reveal", 0))

        theme.bar("The draw", "read from the back &mdash; %d of %d opened" % (shown, total))
        cA, cB, cC, cD = st.columns([1, 1, 1, 2])
        with cA:
            if st.button("Open next", disabled=(shown >= total or not unlocked),
                         use_container_width=True):
                storage.set_reveal(shown + 1, SEASON); st.rerun()
        with cB:
            auto = st.toggle("Auto", value=False, key="auto_reveal",
                             disabled=(shown >= total or not unlocked))
        with cC:
            pause = st.number_input("Pause", 1, 20, 6, key="reveal_pause",
                                    label_visibility="collapsed", disabled=not unlocked)
        with cD:
            if st.button("Reset the reveal", disabled=(not shown or not unlocked)):
                storage.set_reveal(0, SEASON); st.rerun()
            st.markdown('<div class="tiny">Seconds between envelopes when Auto is on. '
                        'Nothing is random here &mdash; the order was fixed by the seed '
                        'before the first envelope opened.</div>', unsafe_allow_html=True)

        for act, (key, label) in enumerate(acts):
            order = draw.get(key) or []
            done_here = max(0, min(n, shown - act * n))
            st.markdown('<div class="eyebrow" style="margin-top:16px">%s &mdash; selection '
                        'order</div>' % label, unsafe_allow_html=True)
            if done_here < n:
                left = order[:n - done_here]
                st.markdown('<div class="hat">%s</div>' % "".join(
                    '<span>%s</span>' % esc(who(o)) for o in left), unsafe_allow_html=True)
            st.markdown('<div class="draw">%s</div>' % "".join(
                theme.draw_slot(
                    i + 1, esc(who(o)), esc(team_of(o)),
                    revealed=(i >= n - done_here),
                    fresh=(i == n - done_here and shown == act * n + done_here),
                    final=(i == 0))
                for i, o in enumerate(order)), unsafe_allow_html=True)

        if shown >= total:
            st.markdown(
                '<div class="banner" style="border-color:var(--acc);margin-top:14px">'
                '<b>That is the board.</b> Both orders are selection order, not slots &mdash; '
                'first choice takes any spot they want, second choice takes any that is left. '
                'Seed <b style="color:var(--acc)">%s</b>, so anyone can reproduce this exact '
                'draw.</div>' % esc(str(draw.get("seed"))), unsafe_allow_html=True)
        elif auto:
            time.sleep(int(pause))
            storage.set_reveal(shown + 1, SEASON)
            st.rerun()



# ---------------------------------------------------------------------------
# the bottom bar
# ---------------------------------------------------------------------------

def _keep() -> str:
    """The query bits that have to survive a navigation.

    The bottom bar rebuilds the whole query string from scratch, so anything not
    named here is dropped - which is how choosing a team and then tapping a page
    silently put you back on your own.
    """
    bits = []
    if VIEW and VIEW != DEFAULT_VIEW:
        bits.append("team=%s" % VIEW)
    if _qp("k"):                       # keep the draft room unlocked across pages
        bits.append("k=%s" % _qp("k"))
    return ("&" + "&".join(bits)) if bits else ""


# Installed once in the PAGE's own JS realm (window.parent.eval), not the
# components iframe's: Streamlit rebuilds the iframe on reruns, so listeners
# bound from it go stale. The bar's own script is halfmen/static/nav.js.
_MOTION_JS = r"""
(function(){
  if (document.__hmMotion) return;
  document.__hmMotion = true;
  // manager cards and contract cards flip on tap / Enter / Space; the taxi
  // turntable turns to the other slot
  function act(c){
    if (c.classList.contains('txc-stage')) {
      var t = c.querySelector('.txc-in');
      var n = (parseInt(t.style.getPropertyValue('--turn') || '0', 10) + 1) % 2;
      t.style.setProperty('--turn', n);
    } else c.classList.toggle('on');
  }
  document.addEventListener('click', function(e){
    var c = e.target.closest && e.target.closest('.mcard, .kflip, .txc-stage');
    if (c) act(c);
  });
  document.addEventListener('keydown', function(e){
    var c = e.target.closest && e.target.closest('.mcard, .kflip, .txc-stage');
    if (c && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); act(c); }
  });
  // tilt + shine: the covers and award cards lean toward the pointer (or a
  // dragging finger) and a glint follows it across
  var still = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  var cur = null;
  function reset(el){ if (!el) return; el.style.transform = ''; el.style.setProperty('--sx', '130%'); }
  if (!still) {
    document.addEventListener('pointermove', function(e){
      var el = e.target.closest && e.target.closest('.kx.gw, .kx.xb, .kx .sup');
      if (el !== cur) { reset(cur); cur = el; }
      if (!el) return;
      var r = el.getBoundingClientRect();
      var x = (e.clientX - r.left) / r.width - 0.5, y = (e.clientY - r.top) / r.height - 0.5;
      var k = el.classList.contains('sup') ? 2 : 1;
      el.style.transform = 'perspective(1100px) rotateY(' + (x * 8 * k).toFixed(2) + 'deg) rotateX(' + (-y * 6 * k).toFixed(2) + 'deg)';
      el.style.setProperty('--sx', (110 - (x + 0.5) * 90).toFixed(1) + '%');
    }, {passive: true});
    ['pointerleave', 'pointerup', 'pointercancel'].forEach(function(t){
      document.addEventListener(t, function(e){ if (t !== 'pointerleave' || !e.relatedTarget) { reset(cur); cur = null; } }, true);
    });
  }
})();
"""


def render_bottom_bar() -> None:
    """The site's only nav (halfmen/nav.py). Drawn before the page so it's
    there while a slow page works, and again only when the page, team or phase
    changes.

    st.markdown strips <script>, so this is a components.html frame: same
    origin, it reaches the app's document as window.parent and puts the bar
    THERE, where position:fixed means the real viewport. Community Cloud's own
    badge lives one level further out, in Cloud's wrapper page, so hiding it
    needs window.top. The frame is sandboxed without allow-top-navigation, so
    everything that navigates runs through P.eval in the page's realm."""
    asked = _qp("team")
    cfg = nav.config(_phase(), FIRST, [(o, who(o), team_of(o)) for o in owner_ids()], PAGE_KEY, VIEW,
                     asked=asked if asked in config.managers() else None, default=DEFAULT_VIEW, was=OLD_KEY)
    components.html(
        "<script>(function(){"
        "try { const topDoc = window.top.document;"
        "if (!topDoc.getElementById('hm-hide-cloud')) {"
        "  const s = topDoc.createElement('style'); s.id = 'hm-hide-cloud';"
        "  s.textContent = '[class*=\"viewerBadge\"],[class*=\"profileContainer\"],[class*=\"profilePreview\"],"
        "[data-testid=\"manage-app-button\"],a[href*=\"share.streamlit.io\"]"
        "{display:none !important;}';"
        "  topDoc.head.appendChild(s);"
        "} } catch (e) {}"
        + nav.script(cfg) + f"P.eval({json.dumps(_MOTION_JS)});"
        "})();</script>", height=0)


# ---- your game, in the slim bar over the tabs (nav.NOW_PLAYING takes it off).
# Home, Live and Matchup already work out the week; they leave it here and
# every other page reads it, so the bar never costs a call to Sleeper.
@st.cache_resource(show_spinner=False)
def _now_games() -> dict:
    return {}


def _remember_games(games: dict) -> None:
    now = time.time()
    _now_games().update({o: {**g, "at": now} for o, g in games.items()})


def _remember_week(ctx: dict) -> None:
    """Every team's game out of a get_week_ctx, if it's the week being played."""
    if not nav.NOW_PLAYING or ctx["week"] != _play_week():
        return
    if ctx["bracket"]:
        games = list({g["key"]: g for g in ctx["bracket"].values()}.values())
        _remember_games(nav.bracket_games(ctx["week"], games, _PO_SHORT, live=ctx["live"]))
        return
    _remember_games(nav.week_games(
        ctx["week"], [(a["owner"], _outlook(ctx, a), b["owner"], _outlook(ctx, b)) for a, b in _pairs(ctx)],
        started=_week_started(ctx), live=ctx["live"], done=gameday.week_complete(ctx["games"])))


def render_now_playing() -> None:
    if not nav.NOW_PLAYING:
        return
    view = None
    try:
        if _phase() == "in_season":
            view = nav.now_view(_now_games().get(VIEW), _play_week())
        if view:
            view["faces"] = _mgr_face(VIEW) + _mgr_face(view["opp"])
            view["name"] = _first(view["opp"])
    except Exception:          # noqa: BLE001 - the game bar must never take a page down
        view = None
    components.html(f"<script>(function(){{{nav.now_script(view)}}})();</script>", height=0)


# ---------------------------------------------------------------------------
# THE LEAGUE  - who everyone is, what they have done, and what they've traded
# ---------------------------------------------------------------------------
# Four pages ported from the Kreeper League. Season one means two of them are
# thin on purpose rather than broken: the record book has no completed season
# to look back on, and the trade log is only as long as the deals made so far.
# Both fill themselves as the league runs - nothing here needs revisiting in
# 2027.

@st.cache_data(ttl=1800, show_spinner=False)
def build_record_book():
    """(seasons newest-first, per-manager aggregate) from every Sleeper season
    BEFORE this one, walking previous_league_id. In 2026 that is empty, and the
    page says so rather than inventing a history."""
    chain = sleeper.league_chain(LG)
    seasons = []
    agg = {o: {"w": 0, "l": 0, "pf": 0.0, "titles": 0, "runner": 0, "seasons": 0}
           for o in config.managers()}
    for c in chain:
        if str(c["season"]) == str(SEASON):
            continue
        rosters = sleeper.get_rosters(c["league_id"]) or []
        r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in rosters}
        champ = runner = None
        try:
            for m in sleeper.get_winners_bracket(c["league_id"]) or []:
                if m.get("p") == 1:
                    champ, runner = r2o.get(m.get("w")), r2o.get(m.get("l"))
        except Exception:          # noqa: BLE001 - a season with no bracket still counts
            pass
        standings = []
        for r in rosters:
            o = str(r.get("owner_id"))
            cfg = r.get("settings", {}) or {}
            w, l = cfg.get("wins", 0) or 0, cfg.get("losses", 0) or 0
            pf = (cfg.get("fpts", 0) or 0) + (cfg.get("fpts_decimal", 0) or 0) / 100
            standings.append({"owner": o, "name": who(o), "w": w, "l": l, "pf": round(pf, 1)})
            if o in agg:
                agg[o]["w"] += w
                agg[o]["l"] += l
                agg[o]["pf"] += pf
                agg[o]["seasons"] += 1
                if o == champ:
                    agg[o]["titles"] += 1
                if o == runner:
                    agg[o]["runner"] += 1
        standings.sort(key=lambda x: (-x["w"], -x["pf"]))
        seasons.append({"season": c["season"], "standings": standings,
                        "champ": who(champ) if champ else None,
                        "runner": who(runner) if runner else None})
    return seasons, agg


def render_managers() -> None:
    """The league as trading cards: the photo and this season's record on the
    front, the record book on the back. Tap one to flip it."""
    st.markdown(_ThemeShim.section_head('The <span class="g">Managers</span>',
                                        "tap a card to flip it", page=True), unsafe_allow_html=True)
    table = season.standings()
    try:
        _seasons, agg = build_record_book()
    except Exception:              # noqa: BLE001 - no history is not a broken page
        agg = {}
    cur = season.current_week()
    odds = {}
    if cur:
        try:
            odds = {o: v for o, v in
                    ((get_playoff_outlook(None, cur).get("sim") or {}).get("teams") or {}).items()}
        except Exception:          # noqa: BLE001
            odds = {}
    title = playoff_home.title_odds(_bracket_now())

    def odds_rows(o):
        if title:              # the bracket is set: who can still win it, Home's own numbers
            t = title.get(o) or {}
            return [("Title odds", _po_pct(t["pct"]) if t.get("alive") else "out")]
        return [("Playoff odds", f'{odds[o]["playoff_pct"]}%' if o in odds else "&mdash;"),
                ("Title odds", f'{odds[o].get("title_pct", 0):.0f}%' if o in odds else "&mdash;")]
    by_pf = {r["owner_id"]: i + 1 for i, r in
             enumerate(sorted(table, key=lambda r: -r["points_for"]))}
    me = VIEW
    cards = []
    for r in table:
        o = r["owner_id"]
        a = agg.get(o) or {}
        ph = _mgr_photo(str(o))
        front = f'<img src="{ph}" alt="">' if ph else f'<em class="mc-ini">{_initials(o)}</em>'
        w_all, l_all = a.get("w", 0) + r["wins"], a.get("l", 0) + r["losses"]
        titles, runner = a.get("titles", 0), a.get("runner", 0)
        rows = [("This season", esc(r["record"])),
                ("Points for", f'{r["points_for"]:,.0f} &middot; #{by_pf.get(o, "-")}')]
        if a.get("seasons"):      # in season one "all-time" is this season again
            rows += [("All-time", f'{w_all}&ndash;{l_all}'),
                     ("Titles", f'{titles}' + (f' &middot; {runner}&times; runner-up' if runner else ""))]
        rows += odds_rows(o) + [
                ("FAAB spent", f'${int(r["spent"])} of ${int(r["entitlement"])}')]
        if me and o != me and cur:
            h = get_h2h(me, o, cur)
            if h["games"]:
                rows.append(("vs you", f'{h["b"]}&ndash;{h["a"]}'))
        seasons_in = a.get("seasons", 0) + 1
        note = (f"{titles}-time champion" if titles else
                f"{seasons_in} season{'s' if seasons_in != 1 else ''} in the league")
        cards.append(
            f'<div class="mcard{" me" if o == me else ""}" data-mgr="{o}" tabindex="0" role="button" '
            f'aria-label="Flip {esc(team_of(o))}">'
            f'<div class="mc-in"><div class="mc-f"><em class="mc-rk">#{r["place"]}</em>{front}'
            f'<div class="mc-ft"><b>{esc(team_of(o))}</b>'
            f'<small>{esc(who(o))} &middot; {esc(r["record"])}</small></div></div>'
            f'<div class="mc-b"><b class="mc-h">{esc(team_of(o))}</b>'
            + "".join(f'<div class="mc-row"><small>{k}</small><b>{v}</b></div>' for k, v in rows)
            + f'<small class="mc-note">{note}</small></div></div></div>')
    st.markdown('<div class="kx mcards">' + "".join(cards) + "</div>", unsafe_allow_html=True)
    st.caption(("All-time counts every regular season on Sleeper, this one included. "
                if not FIRST else "The record book joins this page's backs once a season has finished. ")
               + ("Title odds are the playoff brackets played out, the same numbers as Home." if title else
                  "Playoff and title odds come from the same sim the Playoffs page runs."))


def render_record_book() -> None:
    st.markdown(_ThemeShim.section_head('League <span class="g">Record Book</span>', page=True),
                unsafe_allow_html=True)
    seasons, agg = build_record_book()
    live = season.standings()
    if not seasons:
        st.markdown(
            '<div class="tiny" style="margin-bottom:14px">No season has finished yet, so there is '
            'nothing to look back on. What follows is <b>2026 as it stands</b> - the first page '
            'of the book. It closes when the Chase does, and from then on this page carries every '
            'season before the current one.</div>', unsafe_allow_html=True)
    else:
        champs = {x["champ"] for x in seasons if x["champ"]}
        first = min(x["season"] for x in seasons)
        st.markdown(
            f'<div class="tiny" style="margin-bottom:10px">Since {first} &middot; '
            f'{len(champs)} champion{"s" if len(champs) != 1 else ""} in {len(seasons)} '
            f'season{"s" if len(seasons) != 1 else ""}.</div>', unsafe_allow_html=True)
        st.markdown('<div class="kx chs">' + "".join(
            f'<div class="ch"><em>{x["season"]}</em><b>{esc(x["champ"] or "—")}</b>'
            f'<span>{("over " + esc(x["runner"])) if x.get("runner") else ""}</span></div>'
            for x in seasons) + '</div>', unsafe_allow_html=True)

    theme.bar("All-time standings", "every regular season on record, this one included")
    agg_rows = []
    for r in live:
        o = r["owner_id"]
        a = agg.get(o) or {}
        w, l = a.get("w", 0) + r["wins"], a.get("l", 0) + r["losses"]
        agg_rows.append({"owner": o, "w": w, "l": l,
                         "pf": a.get("pf", 0.0) + r["points_for"],
                         "titles": a.get("titles", 0), "finals": a.get("titles", 0) + a.get("runner", 0),
                         "wp": w / max(1, w + l)})
    agg_rows.sort(key=lambda x: (-x["titles"], -x["wp"], -x["pf"]))
    body = []
    for i, x in enumerate(agg_rows, 1):
        rings = ('<span class="chip acc">&times;%d</span>' % x["titles"]) if x["titles"] else ""
        body.append([
            '<span class="mono">%d</span>' % i,
            '<div style="font-weight:%d">%s</div><div class="tiny">%s</div>' % (
                700 if x["owner"] == VIEW else 550, esc(who(x["owner"])), esc(team_of(x["owner"]))),
            '<span class="mono">%d&ndash;%d</span>' % (x["w"], x["l"]),
            '<span class="mono">%.3f</span>' % x["wp"],
            '<span class="mono">%s</span>' % f'{x["pf"]:,.0f}',
            rings or '<span class="tiny">&mdash;</span>',
        ])
    ledger_table(["", "Manager", "All-time", "Win%", "Points", "Titles"], body,
                 me_row=next((i for i, x in enumerate(agg_rows) if x["owner"] == VIEW), None))

    if seasons:
        theme.bar("Season by season", "")
        for s_ in seasons:
            with st.expander(f'{s_["season"]} — {s_["champ"] or "—"}'):
                ledger_table(["", "Team", "Record", "Points"],
                             [['<span class="mono">%d</span>' % i, esc(r["name"]),
                               '<span class="mono">%d&ndash;%d</span>' % (r["w"], r["l"]),
                               '<span class="mono">%.1f</span>' % r["pf"]]
                              for i, r in enumerate(s_["standings"], 1)])


def _ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


@st.cache_data(ttl=1800, show_spinner=False)
def get_recent_trades(limit: int = 12) -> list:
    """Completed trades, newest first, with every asset each side received.

    Players, picks AND faab - Kreeper's version drops the FAAB leg, which
    doesn't matter there. It matters here: traded FAAB moves a manager's
    entitlement, and that is what keeps the pot honest (halfmen/pot.py).
    """
    r2o = {int(r["roster_id"]): str(r.get("owner_id")) for r in sleeper.get_rosters(LG) or []}
    raw = []
    for wk in range(0, 19):
        try:
            txs = sleeper.get_transactions(LG, wk)
        except Exception:          # noqa: BLE001 - a future week simply has none
            continue
        raw.extend(t for t in (txs or [])
                   if t.get("type") == "trade" and t.get("status") == "complete")
    raw.sort(key=lambda t: t.get("status_updated") or 0, reverse=True)

    out = []
    for tx in raw[:limit]:
        roster_ids = tx.get("roster_ids") or []
        receives = {rid: [] for rid in roster_ids}
        pid_of = {}
        for pid, rid in (tx.get("adds") or {}).items():
            if rid in receives:
                nm = _pname(str(pid))
                receives[rid].append(nm)
                pid_of[nm] = str(pid)
        for pk in (tx.get("draft_picks") or []):
            owner = pk.get("owner_id")
            if owner in receives:
                orig = r2o.get(int(pk.get("roster_id") or 0))
                whose = (who(orig).split() or [""])[0] + "'s " if orig else ""
                receives[owner].append(
                    f'{whose}{pk.get("season")} {_ordinal(int(pk.get("round", 0)))}')
        for wb in (tx.get("waiver_budget") or []):
            to = wb.get("receiver")
            if to in receives:
                frm = r2o.get(int(wb.get("sender") or 0))
                whose = (who(frm).split() or [""])[0] + "'s " if frm else ""
                receives[to].append(f'${int(wb.get("amount") or 0)} of {whose}FAAB')
        teams = [(r2o.get(rid, ""), receives.get(rid, [])) for rid in roster_ids]
        ts = tx.get("status_updated")
        import datetime as _dt
        date = _dt.datetime.fromtimestamp(ts / 1000).strftime("%b %-d, %Y") if ts else ""
        out.append({"teams": teams, "date": date, "pid_of": pid_of})
    return out


def render_trades() -> None:
    st.markdown(_ThemeShim.section_head('The <span class="g">Trades</span>', page=True),
                unsafe_allow_html=True)
    st.caption("Every deal carries the keeper round with it - a traded player costs his new "
               "team the round he was drafted in, not a fresh price. Traded FAAB moves the "
               "spender's entitlement with it, so a dollar can only be owed once.")
    trades = get_recent_trades()
    if not trades:
        st.info("No completed trades on record yet.")
        return

    def chips(assets, pid_of):
        return "".join(
            f'<span class="ktp">{_ph_img(pid_of[a], "ktp-f")}{esc(a)}</span>' if a in pid_of
            else f'<span class="ktp pk">{esc(a)}</span>' for a in assets
        ) or '<span class="ktp pk">nothing</span>'
    cards = []
    for t in trades:
        (oa, aa), (ob, ab) = (t["teams"] + [("", [])])[:2]
        na, nb = who(oa) or "?", who(ob) or "?"
        cards.append(
            f'<div class="tc"><div class="tc-h"><b>{esc(na)}</b><span>traded with</span>'
            f'<b>{esc(nb)}</b><em>{t["date"]}</em></div>'
            f'<div class="tc-c"><div><span class="tl">{esc(na)} gets</span>'
            f'{chips(aa, t.get("pid_of", {}))}</div>'
            f'<div class="tc-x">&#8644;</div><div><span class="tl">{esc(nb)} gets</span>'
            f'{chips(ab, t.get("pid_of", {}))}</div></div></div>')
    st.markdown('<div class="kx">' + "".join(cards) + '</div>', unsafe_allow_html=True)

    moved = pot.faab_trades(LG)
    if moved:
        theme.bar("FAAB that changed hands", "it moves the entitlement, not just the balance")
        ledger_table(["From", "To", "Amount"],
                     [[esc(who(m["from"])), esc(who(m["to"])), '<span class="mono">$%d</span>' % m["amount"]]
                      for m in moved])
    _render_faab_owed()


def _render_faab_owed() -> None:
    """Traded FAAB as cash between the two managers, netted per pair. The
    pot is untouched by it: whoever bids the dollars is still billed."""
    theme.bar("Traded FAAB, owed in cash", "settled between the two of you, not the pot")
    owed = pot.faab_owed(LG)
    if not owed:
        st.caption("No FAAB has changed hands in a trade yet. When it does (say Mike sends Tanner $10 with "
                   "a player), Mike owes Tanner $10 in cash at season's end. The pot doesn't change: "
                   "it still bills whoever bids the money.")
        return
    ledger_table(["Owes", "To", "Amount", "From"],
                 [[esc(who(o["owes"])), esc(who(o["to"])), '<span class="mono">$%d</span>' % o["amount"],
                   esc(", ".join("week %d" % m["week"] for m in o["moves"]))] for o in owed])


@st.cache_data(ttl=1800, show_spinner=False)
def finished_week_points(through: int) -> dict:
    """{week: {owner: starter points}} for every FINISHED week before `through`.

    One pass, cached: the awards below ask the same question of the same weeks
    twice over, and each uncached week is a full matchup context.
    """
    out = {}
    for wk in range(1, max(1, through)):
        try:
            if not season.week_is_final(LG, wk):
                continue
            ctx = get_week_ctx(wk)
        except Exception:          # noqa: BLE001 - one bad week shouldn't lose the page
            continue
        pts = {o: sum(sd["actual"].get(p, 0.0) for p in sd["starters"] if p and p != "0")
               for o, sd in ctx["sides"].items()}
        if len(pts) >= 2:
            out[wk] = pts
    return out


def _talent(rank) -> float:
    """Draft-value curve, the #1 player ~ 100 - the same units keeper value is in."""
    return 100.0 * (0.965 ** (max(1.0, float(rank)) - 1)) if rank else 4.0


# ------------------------------------------------------------- trade block
# Ported from the Kreeper League's Trade Block; halfmen/tradeblock.py is the
# same logic file. The blob lives at data/trade_block.json, on the data branch
# when remote storage is on (see remote.py), else in DATA_DIR.
_TB_PATH = "data/trade_block.json"


def _tbm(pid):
    from types import SimpleNamespace
    m = players_map().get(str(pid)) or {}
    return SimpleNamespace(name=m.get("full_name") or str(pid), position=m.get("position") or "",
                           team=m.get("team") or "FA")


def _tb_rounds() -> int:
    return max([int(r) for o in draftboard.owned_rounds(LG, SEASON + 1).values() for r in o] or [4])


def _tb_load() -> dict:
    got = remote.read(_TB_PATH) if remote.enabled() else None
    if not got:
        p = config.DATA_DIR / "trade_block.json"
        try:
            got = json.loads(p.read_text()) if p.exists() else None
        except ValueError:
            got = None
    got = got or {}
    got.setdefault("listings", [])
    return got


def _tb_mutate(fn) -> dict:
    def run(d):
        d = d or {}
        d.setdefault("listings", [])
        return fn(d)
    if remote.enabled():
        got = remote.mutate(_TB_PATH, run, "trade block")
        if got is not None:
            return got
    p = config.DATA_DIR / "trade_block.json"
    config.DATA_DIR.mkdir(exist_ok=True)
    data = run(json.loads(p.read_text()) if p.exists() else {})
    p.write_text(json.dumps(data, indent=2))
    return data

# ------------------------------------------------------------- trade block
_TB_CSS = """<style>
.tbk{display:grid;gap:9px;padding:14px;border-radius:12px;background:var(--panel);border:1px solid rgba(255,255,255,.08);margin-bottom:6px}
.tbk .sl{display:flex;align-items:center;gap:8px;font-size:13px;color:var(--ink)}
.tbk .sl span{color:var(--dim);font-variant-numeric:tabular-nums}
.tbk .kd{margin-left:auto;font:600 12px var(--font-body,Inter);padding:3px 8px;border-radius:999px}
.tbk .kd.sell{background:rgba(251,8,73,.16);color:var(--acc)} .tbk .kd.want{background:rgba(106,166,240,.16);color:var(--acc2)}
.tbk .kd.agreed{background:rgba(127,216,180,.16);color:var(--teal)}
.tbk .pt{display:flex;gap:12px;align-items:center;padding:10px;border-radius:10px;background:var(--panel2)}
.tbk .pt img{width:64px;height:48px;object-fit:cover;object-position:top;border-radius:8px;flex:none}
.tbk .pt b{display:block;font-family:var(--font-display);font-size:19px;text-transform:uppercase;line-height:1.1;color:var(--ink)}
.tbk .pt small{display:block;font-size:12px;color:var(--muted)} .tbk .pt em{display:block;font-size:12px;color:var(--dim);font-style:normal}
.tbk .wl{font:600 12px var(--font-body,Inter);color:var(--dim)}
.tbk .ws{display:flex;flex-wrap:wrap;gap:6px}
.tbk .w{font-size:12px;font-weight:600;padding:4px 9px;border-radius:6px;background:var(--panel2);color:var(--ink);box-shadow:inset 0 0 0 1px rgba(255,255,255,.08)}
.tbk .w.ok{background:rgba(127,216,180,.13);color:var(--teal);box-shadow:inset 0 0 0 1px rgba(127,216,180,.45)}
.tbk .nt{font-size:13px;font-style:italic;color:var(--muted);margin:0}
.tbk .ml{font-size:12.5px;padding:7px 10px;border-radius:8px;background:rgba(127,216,180,.09);color:var(--muted)}
.tbk .ml b{color:var(--teal)} .tbk .ml.me{background:rgba(251,8,73,.1)} .tbk .ml.me b{color:var(--acc)}
.tbk .ft{font-size:12px;color:var(--dim)}
.tbt{display:flex;align-items:center;gap:14px;overflow-x:auto;white-space:nowrap;padding:9px 14px;border-radius:10px;
     background:var(--card);box-shadow:inset 0 0 0 1px var(--line);margin:4px 0 10px;text-decoration:none}
.tbk .pt b .kv{display:inline-block;vertical-align:middle;margin-left:8px;font:700 12px var(--font-body,Inter);letter-spacing:.02em;
  text-transform:none;padding:2px 7px;border-radius:999px;background:rgba(127,216,180,.15);color:var(--teal)}
.tbk .pt b .kv.neg{background:rgba(255,143,163,.15);color:var(--red)}
.st-key-tbpost [data-testid="stExpander"] details,.st-key-tbpost [data-testid="stExpander"] summary,
.st-key-tbpost [data-testid="stExpander"] summary:hover{background:var(--panel) !important;color:var(--ink) !important}
.st-key-tbpost [data-testid="stExpander"] summary *{color:var(--ink) !important}
[data-testid="stPopover"] button{background:var(--panel2) !important;color:var(--ink) !important;
  border:1px solid var(--line) !important}
[data-testid="stPopover"] button p,[data-testid="stPopover"] button span{color:var(--ink) !important}
[data-testid="stPopover"] button:hover{border-color:var(--acc) !important}
[data-testid="stPopoverBody"] div{background-color:transparent !important}
[data-testid="stPopoverBody"] [data-baseweb="select"]>div,[data-testid="stPopoverBody"] [data-baseweb="input"],
[data-testid="stPopoverBody"] [data-baseweb="base-input"],[data-testid="stPopoverBody"] input,
[data-testid="stPopoverBody"] [data-testid^="stNumberInputStep"]{background-color:var(--panel2) !important;
  color:var(--ink) !important;border-color:var(--line) !important}
[data-testid="stPopoverBody"] [data-baseweb="select"] div,[data-testid="stPopoverBody"] [data-baseweb="select"] svg,
[data-testid="stPopoverBody"] [data-testid^="stNumberInputStep"] svg{color:var(--ink) !important;fill:currentColor}
[data-testid="stPopoverBody"] input::placeholder{color:var(--dim) !important}
[data-testid="stPopoverBody"] [data-baseweb="tag"]{background-color:var(--acc) !important}
[data-testid="stPopoverBody"] [data-baseweb="tag"] span{color:#14110a !important}
[data-testid="stPopoverBody"]{background:var(--panel) !important;color:var(--ink) !important;border:1px solid var(--line)}
[data-testid="stPopoverBody"] p,[data-testid="stPopoverBody"] label,[data-testid="stPopoverBody"] [data-testid="stMarkdownContainer"]{color:var(--ink) !important}
[data-testid="stPopoverBody"] [data-testid="stCaptionContainer"]{color:var(--muted) !important}
.tbt .l{font-family:var(--font-display);letter-spacing:.1em;color:var(--acc);font-size:13px}
.tbt span{font-size:13px;color:#fff} .tbt i{opacity:.65;font-style:normal}
</style>"""


@st.cache_data(ttl=20, show_spinner=False)
def get_trade_block() -> dict:
    return _tb_load()


def _tb_write(fn, ok_msg: str) -> None:
    try:
        _tb_mutate(fn)
    except Exception as e:  # noqa: BLE001
        st.error(f"Couldn't save that: {e}")
        return
    get_trade_block.clear()
    st.toast(ok_msg)
    st.rerun()


def _tb_league_state():
    """(closed, deadline_week): trading is closed between the Sleeper trade
    deadline and the end of the season. The block reopens in the offseason."""
    lg = sleeper.get_league(LG) or {}
    s = lg.get("settings") or {}
    dl, leg = int(s.get("trade_deadline") or 0), int(s.get("leg") or 0)
    return (lg.get("status") in ("in_season", "post_season") and dl and leg > dl), dl


def _tb_rosters() -> dict:
    return {str(r.get("owner_id")): [str(p) for p in (r.get("players") or [])]
            for r in sleeper.get_rosters(LG)}


def _tb_pick_years() -> list:
    return [SEASON + 1, SEASON + 2]


def _tb_my_picks(oid: str) -> list:
    out = []
    for yr in _tb_pick_years():
        owned = draftboard.owned_rounds(LG, yr).get(oid) or {}
        for rnd in sorted(owned):
            n = int(owned.get(rnd, 0) or 0)
            for i in range(n):
                out.append({"year": yr, "round": int(rnd),
                            "label": f"{yr} R{rnd}" + (f" (#{i + 1})" if n > 1 else "")})
    return out


def _tb_assets(oid: str, rosters: dict) -> dict:
    """What `oid` could hand over right now: picks, bench players by position
    (starters listed after), and FAAB left."""
    lid = LG
    r = next((x for x in sleeper.get_rosters(lid) if str(x.get("owner_id")) == oid), {}) or {}
    starters = {str(p) for p in (r.get("starters") or [])}
    spare = {}
    for pid in sorted(rosters.get(oid, []), key=lambda p: (p in starters,)):
        pm = _tbm(pid)
        if pm.position in tradeblock.POSITIONS:
            spare.setdefault(pm.position, []).append(pm.name)
    row = next((x for x in season.standings() if x["owner_id"] == oid), None)
    left = row["budget_left"] if row else 0
    return {"picks": _tb_my_picks(oid), "spare": spare, "faab": int(left or 0), "slot": False}


def _taxi_now() -> dict:
    """owner -> who is on his taxi squad today."""
    try:
        return valueboard.on_taxi(LG)
    except Exception:          # noqa: BLE001
        return {}


def _tb_value_chip(pid: str) -> str:
    """The round he can be kept in next year, for whoever gets him."""
    r = next((x for x in value_rows() if str(x.get("player_id")) == str(pid)), None)
    if r and r["kind"] == "rookie" and not any(str(pid) in t for t in _taxi_now().values()):
        p = valueboard.after_trade(str(pid), on_taxi=False, room=False, hist=page_history(), pmap=players_map())
        return (f' <span class="kv" title="A trade off the active roster ends his rookie status, so he is a '
                f'regular keeper at this round">{SEASON + 1} R{p.final_round}</span>')
    if r and r.get("eligible") and r.get("cost"):
        return f' <span class="kv" title="Keepable in {SEASON + 1} at this round">{SEASON + 1} R{r["cost"]}</span>'
    if r and r["kind"] == "taxi":
        return f' <span class="kv" title="Free on your taxi if you have a spot, with his two years carried over. Off it he is a rookie keeper">{SEASON + 1} taxi</span>'
    return f' <span class="kv neg" title="No {SEASON + 1} keeper price">Rental</span>'


def _tb_offer_text(o: dict) -> str:
    bits = [_tbm(p).name for p in o["players"]] + [p["label"] for p in o["picks"]]
    if o["faab"]:
        bits.append(f'${o["faab"]} FAAB')
    return ", ".join(bits) or "nothing"


def _tb_card(x: dict, me, assets) -> str:
    seller = who(x["owner"])
    kind = "agreed" if x["status"] == "agreed" else x["kind"]
    kl = {"sell": "Selling", "want": "Buying", "agreed": "Agreed"}[kind]
    head = (f'<div class="sl">{_mgr_face(x["owner"])}<b>{seller}</b>'
            f'<span>{_rec_of(x["owner"])}</span><em class="kd {kind}">{kl}</em></div>')
    if x["kind"] == "sell":
        pm = _tbm(x["player_id"])
        top = (f'<div class="pt">{_ph_img(x["player_id"], "")}<div><b>{pm.name}{_tb_value_chip(x["player_id"])}</b>'
               f'<small>{pm.position} &middot; {pm.team}</small></div></div>')
        checks = tradeblock.check_asks(x, assets) if assets and me != x["owner"] else \
            [{"text": tradeblock.ask_text(a), "ok": False, "have": ""} for a in x["asks"]]
        ws = "".join(f'<span class="w{" ok" if c["ok"] else ""}">{"&#10003; " if c["ok"] else ""}{c["text"]}</span>'
                     for c in checks)
        body = f'<div class="wl">Would take</div><div class="ws">{ws}</div>'
        hits = [c for c in checks if c["ok"]]
        ml = (f'<div class="ml">You have it: <b>{"</b> &middot; <b>".join(c["have"] or c["text"] for c in hits)}</b></div>'
              if hits else "")
    else:
        top = (f'<div class="pt"><div><small>Looking for</small><b>A{"n" if x["want_pos"] == "RB" else ""} '
               f'{x["want_pos"]}</b></div></div>')
        ws = "".join(f'<span class="w">{o}</span>' for o in x["offering"]) or '<span class="w">Make an offer</span>'
        body = f'<div class="wl">Offering</div><div class="ws">{ws}</div>'
        have = (assets or {}).get("spare", {}).get(x["want_pos"]) if me and me != x["owner"] else None
        ml = f'<div class="ml">You have {x["want_pos"]}s: <b>{", ".join(have[:2])}</b></div>' if have else ""
    if me == x["owner"]:
        n = sum(1 for o in x["offers"] if o["status"] == "pending")
        ml = f'<div class="ml me">Your listing &middot; <b>{n} offer{"s" if n != 1 else ""} waiting</b></div>'
    mine = next((o for o in x["offers"] if o["from"] == me and o["status"] in ("pending", "accepted")), None) if me else None
    if mine:
        ml += f'<div class="ft">Your offer: {_tb_offer_text(mine)} &middot; {mine["status"]}</div>'
    note = f'<p class="nt">&ldquo;{x["note"]}&rdquo;</p>' if x.get("note") else ""
    live = sum(1 for o in x["offers"] if o["status"] in ("pending", "accepted"))
    until = ("until Sunday kickoff" if x["until"] == "sunday" else
             "until the trade deadline" if x["until"] == "deadline" else "until taken down")
    foot = f'<div class="ft">{live} offer{"s" if live != 1 else ""} &middot; up {until}</div>'
    return f'<div class="tbk">{head}{top}{body}{note}{ml}{foot}</div>'


def _tb_offer_form(x: dict, me: str, rosters: dict, assets: dict) -> None:
    k = x["id"]
    my_players = {f'{_tbm(p).name} ({_tbm(p).position})': p for p in rosters.get(me, [])
                  if _tbm(p).position in tradeblock.POSITIONS}
    picks = {p["label"]: p for p in assets["picks"]}
    pl = st.multiselect("Players", list(my_players), key=f"tbo_pl_{k}")
    pk = st.multiselect("Picks", list(picks), key=f"tbo_pk_{k}")
    fa = st.number_input("FAAB", 0, max(0, assets["faab"]), 0, step=1, key=f"tbo_fa_{k}",
                         help="Traded FAAB is cash you'd owe them at year end, not pot money.")
    nt = st.text_input("Note (optional)", key=f"tbo_nt_{k}", max_chars=200)
    offer = tradeblock.new_offer(me, [my_players[p] for p in pl], [picks[p] for p in pk], fa, nt)
    if pl or pk or fa:
        if tradeblock.offer_covers(x, offer, lambda p: _tbm(p).position):
            st.success("Covers what they asked for.")
        else:
            st.caption("Doesn't match any of their asks. You can still send it.")
    if st.button("Send offer", key=f"tbo_go_{k}", type="primary", disabled=not (pl or pk or fa)):
        _tb_write(lambda d: tradeblock.add_offer(d, k, offer), "Offer sent")


def _tb_inbox(x: dict, me: str) -> None:
    k = x["id"]
    pend = [o for o in x["offers"] if o["status"] in ("pending", "accepted")]
    if not pend:
        st.caption("No offers yet.")
    for o in pend:
        st.markdown(f'**{who(o["from"])}** offers {_tb_offer_text(o)}'
                    + (f' &middot; _{o["note"]}_' if o.get("note") else ""), unsafe_allow_html=True)
        if o["faab"]:
            st.caption(f'Accepting means {who(o["from"]).split()[0]} owes you ${o["faab"]} '
                       "in cash at year end (shown on The Pot page once the trade is in Sleeper).")
        if o["status"] == "accepted":
            st.success("Agreed. Send it in Sleeper; this listing closes by itself once the trade goes through.")
            continue
        c1, c2 = st.columns(2)
        if c1.button("Accept", key=f"tba_{o['id']}", type="primary"):
            _tb_write(lambda d: tradeblock.respond(d, k, o["id"], "accept", me), "Accepted. Now send it in Sleeper")
        if c2.button("Decline", key=f"tbd_{o['id']}"):
            _tb_write(lambda d: tradeblock.respond(d, k, o["id"], "decline", me), "Declined")
    if st.button("Take it down", key=f"tbw_{k}"):
        _tb_write(lambda d: tradeblock.withdraw(d, k, me), "Taken down")


def _tb_post_form(me: str, rosters: dict, assets: dict) -> None:
    kind = st.radio("I'm", ["Selling a player", "Looking for a player"], horizontal=True, key="tbp_kind")
    asks, offering, pid, want = [], [], None, None
    if kind == "Selling a player":
        mine = {f'{_tbm(p).name} ({_tbm(p).position} · {_tbm(p).team})': p
                for p in rosters.get(me, []) if _tbm(p).position in tradeblock.POSITIONS}
        if not mine:
            st.caption("No players on your roster.")
            return
        pid = mine[st.selectbox("Player", list(mine), key="tbp_pl")]
        want_kinds = st.multiselect("I'd take", ["A pick", "A QB", "An RB", "A WR", "A TE", "FAAB", "Make me an offer"],
                                    default=["A pick"], key="tbp_asks")
        if "A pick" in want_kinds:
            c1, c2 = st.columns(2)
            yr = c1.selectbox("Pick year", _tb_pick_years(), key="tbp_yr")
            rd = c2.selectbox("Round or better", list(range(1, _tb_rounds() + 1)), index=4, key="tbp_rd")
            asks.append({"t": "pick", "year": int(yr), "round": int(rd)})
        for w in want_kinds:
            if w.split()[-1] in tradeblock.POSITIONS:
                asks.append({"t": "pos", "pos": w.split()[-1]})
        if "FAAB" in want_kinds:
            asks.append({"t": "faab", "min": int(st.number_input("At least this much FAAB", 1, 100, 5, key="tbp_fa"))})
        if "Make me an offer" in want_kinds or not asks:
            asks.append({"t": "offer"})
    else:
        want = st.selectbox("Position", list(tradeblock.POSITIONS), index=1, key="tbp_pos")
        mine = [f'{_tbm(p).name}' for p in rosters.get(me, []) if _tbm(p).position in tradeblock.POSITIONS]
        offering = st.multiselect("Offering", mine + [p["label"] for p in assets["picks"]], key="tbp_off")
        fa = st.number_input("FAAB you'd add", 0, max(0, assets["faab"]), 0, key="tbp_offa")
        if fa:
            offering.append(f"${fa} FAAB")
    until = st.radio("Up until", ["Sunday kickoff", "The trade deadline", "I take it down"], index=1,
                     horizontal=True, key="tbp_until")
    note = st.text_input("Note (optional)", max_chars=200, key="tbp_note")
    if st.button("Post to the block", type="primary", key="tbp_go"):
        x = tradeblock.new_listing(me, "sell" if pid else "want", player_id=pid, want_pos=want, asks=asks,
                                   offering=offering, note=note,
                                   until={"Sunday kickoff": "sunday", "The trade deadline": "deadline"}.get(until, "manual"))
        _tb_write(lambda d: tradeblock.add_listing(d, x), "Posted to the block")


def _tb_ticker_html(limit: int = 6) -> str:
    """The Home strip: what's on the block right now. Empty when nothing is."""
    try:
        live = tradeblock.active(get_trade_block())
    except Exception:  # noqa: BLE001
        return ""
    if not live:
        return ""
    bits = []
    for x in live[:limit]:
        nm = who(x["owner"]).split()[0]
        if x["kind"] == "sell":
            ask = ", ".join(tradeblock.ask_text(a) for a in x["asks"][:1])
            bits.append(f'<span>{_tbm(x["player_id"]).name} <i>&middot; {nm} wants {ask.lower()}</i></span>')
        else:
            bits.append(f'<span>{nm} <i>&middot; looking for a{"n" if x["want_pos"] == "RB" else ""} {x["want_pos"]}</i></span>')
    me = VIEW
    href = "?p=inseason&g=league&t=block" + (f"&team={me}" if me else "")
    return f'{_TB_CSS}<a class="tbt" href="{href}" target="_self"><span class="l">ON THE BLOCK</span>{"".join(bits)}</a>'


def render_trade_block() -> None:
    st.markdown(_TB_CSS + _ThemeShim.section_head('Trade <span class="g">Block</span>', page=True), unsafe_allow_html=True)
    st.caption("Put a player up for trade and say what you'd take, or post what you're looking for. "
               "Green checks mark the asks you could cover right now. Deals still happen in Sleeper; "
               "a listing closes by itself once its player moves.")
    me = VIEW
    closed, dl = _tb_league_state()
    rosters = _tb_rosters()
    blob = get_trade_block()
    if tradeblock.refresh(blob, rosters, closed_for_season=closed):
        try:
            _tb_mutate(lambda d: (tradeblock.refresh(d, rosters, closed_for_season=closed), d)[1])
        except Exception:  # noqa: BLE001
            pass
        get_trade_block.clear()
        blob = get_trade_block()
    if closed:
        st.info(f"Trading is closed: the Sleeper trade deadline was week {dl}. The block reopens after the season.")
        return
    assets = _tb_assets(me, rosters) if me else None
    live = tradeblock.active(blob)

    def is_match(x):
        if not me or x["owner"] == me:
            return False
        if x["kind"] == "sell":
            return any(c["ok"] for c in tradeblock.check_asks(x, assets))
        return bool(assets["spare"].get(x["want_pos"]))

    n_match = sum(1 for x in live if is_match(x))
    opts = [f"Everything · {len(live)}", f"You have what they want · {n_match}",
            f"Buying · {sum(x['kind'] == 'want' for x in live)}", f"Yours · {sum(x['owner'] == me for x in live)}"]
    f = st.radio("Show", opts, horizontal=True, label_visibility="collapsed", key="tb_filter")
    view = [x for x in live if f == opts[0] or (f == opts[1] and is_match(x))
            or (f == opts[2] and x["kind"] == "want") or (f == opts[3] and x["owner"] == me)]
    if not live:
        st.info("Nothing on the block yet. Be the first to post below.")
    elif not view:
        st.caption("Nothing here.")
    cols = st.columns(3)
    for i, x in enumerate(view):
        with cols[i % 3]:
            st.markdown(_tb_card(x, me, assets), unsafe_allow_html=True)
            if not me:
                continue
            if x["owner"] == me:
                with st.popover(f'Offers ({sum(o["status"] in ("pending", "accepted") for o in x["offers"])})',
                                use_container_width=True):
                    _tb_inbox(x, me)
            elif x["status"] == "open":
                with st.popover("Make an offer" if x["kind"] == "sell" else "Offer a player",
                                use_container_width=True):
                    _tb_offer_form(x, me, rosters, assets)
            mine = next((o for o in x["offers"] if o["from"] == me and o["status"] in ("pending", "accepted")), None)
            if mine and st.button("Withdraw my offer", key=f"tbx_{mine['id']}", use_container_width=True):
                _tb_write(lambda d, k=x["id"], oid=mine["id"]: tradeblock.respond(d, k, oid, "withdraw", me),
                          "Offer withdrawn")

    st.markdown(_ThemeShim.section_head('Post', 'a player for sale, or what you need'), unsafe_allow_html=True)
    if not me:
        st.caption("Pick your team from the masthead to post or make offers.")
        return
    with st.container(key="tbpost"):
        with st.expander("Put a player on the block", expanded=not live):
            _tb_post_form(me, rosters, assets)


def render_trade_analyzer() -> None:
    """Build a deal and grade it the way this league prices players: what he
    is worth now, plus what his contract is worth to keep - because the round
    he keeps at travels with him. FAAB is shown for what it does to the pot,
    not folded into the grade: to the pot a traded dollar is spending room,
    and between the two managers it is cash the sender owes (pot.faab_owed)."""
    st.markdown(_ThemeShim.section_head('Trade <span class="g">analyzer</span>',
                                        "grade a deal before you send it", page=True),
                unsafe_allow_html=True)
    cur = season.current_week() or 1
    dl = str((config.settled().get("votes") or {}).get("deadline", {}).get("answer") or "")
    dl_wk = int(re.sub(r"\D", "", dl) or 0) or None
    if dl_wk:
        left = dl_wk - cur
        st.markdown('<div class="tiny" style="margin:-4px 0 10px">Trade deadline: <b>week %d</b> &mdash; %s.'
                    '</div>' % (dl_wk, "%d week%s left" % (left, "s" if left != 1 else "") if left > 0
                                else "this is the last week" if left == 0 else "passed"),
                    unsafe_allow_html=True)
    rows_by_pid = {str(r["player_id"]): r for r in value_rows()}
    pmap = players_map()
    rosters = {str(r.get("owner_id")): r.get("players") or [] for r in (state["rosters"] or [])}
    ids = list(config.managers())
    label = {o: "%s — %s" % (team_of(o), who(o)) for o in ids}
    c1, c2 = st.columns(2)
    with c1:
        a = st.selectbox("Team A", ids, index=ids.index(VIEW) if VIEW in ids else 0,
                         format_func=lambda o: label[o], key="ta_a")
    with c2:
        others = [o for o in ids if o != a]
        b = st.selectbox("Team B", others, format_func=lambda o: label[o], key="ta_b")

    nxt = SEASON + 1
    pick_years = [nxt, nxt + 1]
    owned = {y: draftboard.owned_rounds(LG, y) for y in pick_years}

    def pick_value(year, rnd):
        n = len(ids)
        return _talent((rnd - 1) * n + n // 2) * (0.8 ** (year - nxt))

    def player_opts(o):
        out = {}
        for pid in rosters.get(o, []):
            m = pmap.get(str(pid)) or {}
            if m.get("position") in ("QB", "RB", "WR", "TE"):
                out[str(pid)] = "%s (%s)" % (m.get("full_name") or pid, m.get("position"))
        return dict(sorted(out.items(), key=lambda kv: kv[1]))

    def pick_opts(o):
        out = {}
        for y in pick_years:
            for rnd, cnt in sorted((owned[y].get(o) or {}).items()):
                for k in range(max(0, cnt)):
                    out["%d|%d|%d" % (y, rnd, k)] = "%d R%d%s" % (y, rnd, " (#%d)" % (k + 1) if cnt > 1 else "")
        return out

    def budget_left(o):
        r = next((x for x in season.standings() if x["owner_id"] == o), None)
        return int(r["budget_left"]) if r else 0

    sides = {}
    for col, o, other in ((c1, a, b), (c2, b, a)):
        with col:
            po, pk = player_opts(o), pick_opts(o)
            pl = st.multiselect("%s sends — players" % team_of(o), list(po), format_func=lambda x, po=po: po[x],
                                key="ta_pl_%s" % o)
            pc = st.multiselect("%s sends — picks" % team_of(o), list(pk), format_func=lambda x, pk=pk: pk[x],
                                key="ta_pk_%s" % o)
            fb = st.number_input("%s sends — FAAB $" % team_of(o), 0, max(0, budget_left(o)), 0,
                                 key="ta_fb_%s" % o)
            sides[o] = {"players": pl, "picks": pc, "faab": int(fb), "po": po, "pk": pk}

    if not any(sides[o]["players"] or sides[o]["picks"] or sides[o]["faab"] for o in (a, b)):
        st.info("Pick players, picks or FAAB for each side to grade the deal.")
        return

    def worth(pid):
        r = rows_by_pid.get(str(pid)) or {}
        rank = r.get("adp_rank") or valueboard._market_rank(str(pid), pmap)
        talent = _talent(rank if rank and rank < 1e9 else None)
        keep = max(0, r.get("surplus") or 0) if r.get("eligible") else 0
        return talent, keep, r

    squads = _taxi_now()

    def receives(o_from):
        sd = sides[o_from]
        o_to = b if o_from == a else a
        lines, total = [], 0.0
        riding = [p for p in sd["players"] if p in squads.get(o_from, [])]
        settled = taxi.placed(riding, squads.get(o_to), sides[o_to]["players"])
        for pid in sd["players"]:
            t, k, r = worth(pid)
            price = ("keeps at R%d" % r["cost"]) if r.get("cost") and r.get("eligible") else (
                "can't be kept" if r else "price unknown")
            if r.get("kind") in ("taxi", "rookie"):
                # Free only if he has a taxi year left as well as a spot.
                p = valueboard.after_trade(pid, on_taxi=pid in riding, hist=page_history(), pmap=pmap,
                                           room=pid in settled and r["kind"] == "taxi", owned=owned[nxt].get(o_to))
                k = max(0, p.surplus or 0) if p.eligible else 0
                if p.kind == "taxi":
                    price = "stays on taxi, year %d of %d in %d" % (
                        taxi.year_of(pid, page_history(), nxt), int(config.taxi_rules()["years"]), nxt)
                elif not p.final_round:
                    price = "can't be kept"
                elif p.kind == "rookie":
                    price = "%srookie keeper at R%d" % ("" if pid in settled else "no taxi spot free, ", p.final_round)
                else:
                    price = "rookie status ends, keeps at R%d" % p.final_round
            total += t + k
            lines.append((sd["po"][pid], t + k, "%s &middot; %d now + %d contract" % (price, round(t), round(k))))
        for key in sd["picks"]:
            y, rnd, _k = (int(x) for x in key.split("|"))
            v = pick_value(y, rnd)
            total += v
            lines.append((sd["pk"][key], v, "a pick" + (" a year out, discounted" if y > nxt else "")))
        return total, lines

    a_gets, a_lines = receives(b)
    b_gets, b_lines = receives(a)
    diff = a_gets - b_gets
    even = abs(diff) <= max(10, 0.08 * max(a_gets, b_gets, 1))
    verdict = "Even deal" if even else "Edge to %s" % _first(a if diff > 0 else b)
    share = 100 * a_gets / max(1.0, a_gets + b_gets)
    st.markdown(
        f'<div class="kx xb"><div class="xb-s me"><div class="xb-t"><span>{esc(team_of(a))} receives</span>'
        f'<b>{round(a_gets)}</b><i>{len(a_lines)} asset{"s" if len(a_lines) != 1 else ""}</i></div></div>'
        f'<div class="xb-m"><span class="xb-k">trade grade</span><b style="font-size:40px">{verdict}</b>'
        f'<em>{"both sides roughly equal" if even else "by about %d" % abs(round(diff))}</em>'
        f'<div class="xb-bar"><i style="width:{share:.0f}%"></i></div></div>'
        f'<div class="xb-s op"><div class="xb-t"><span>{esc(team_of(b))} receives</span>'
        f'<b>{round(b_gets)}</b><i>{len(b_lines)} asset{"s" if len(b_lines) != 1 else ""}</i></div></div></div>',
        unsafe_allow_html=True)

    cc1, cc2 = st.columns(2)
    for col, o, lines in ((cc1, a, a_lines), (cc2, b, b_lines)):
        with col:
            st.markdown('<div class="weyebrow pad">%s gets</div><div class="kx">' % esc(team_of(o)) + "".join(
                f'<div class="ta-l"><b>{esc(n)}</b><em>{round(v)}</em><span>{d}</span></div>'
                for n, v, d in lines) + '</div>' if lines else "", unsafe_allow_html=True)

    # FAAB: what it does to the pot, which is the part people get wrong
    for o_from, o_to in ((a, b), (b, a)):
        amt = sides[o_from]["faab"]
        if amt:
            st.markdown(
                '<div class="banner"><b>$%d of FAAB from %s to %s.</b> It is spending room, not money '
                'owed: %s can now spend up to $%d more, and %s&rsquo;s ceiling drops by the same. Nobody owes '
                'a dollar of it until it is bid on a player &mdash; and the pot only ever counts what was '
                'actually spent, so the trade itself moves nothing into it.</div>' % (
                    amt, esc(_first(o_from)), esc(_first(o_to)), esc(_first(o_to)), amt, esc(_first(o_from))),
                unsafe_allow_html=True)
    st.caption("Grade = talent now (the draft-value curve, #1 ≈ 100) + what his contract is worth to keep, "
               "for every player; picks by the round's typical value, next year's at a 20% discount. "
               "A kept player costs his new team the round he was drafted in, landing on the nearest "
               "pick they own. It doesn't model roster need.")


def _render_bid_helper() -> None:
    """What a FAAB bid costs you before you place it. In this league you owe
    what you spend, so a bid is a real-money decision - and where that money
    ends up (the Chase winner up to the cap, the bracket after it) is worth
    seeing at the moment you type the number."""
    rows = season.standings()
    me = next((r for r in rows if r["owner_id"] == VIEW), None)
    if not me:
        return
    spent_all = sum(r["spent"] for r in rows)
    cap = int(pot.cap_amount()[0])
    left = int(me["budget_left"])
    theme.bar("Before you bid", "what it adds to your bill, and where the money goes")
    c1, c2 = st.columns([1, 2])
    with c1:
        bid = st.number_input("Your bid ($)", 0, max(0, left), min(10, left), key="bid_helper",
                              disabled=left <= 0)
    to_chase = max(0, min(int(bid), cap - spent_all))
    over = int(bid) - to_chase
    ov = config.overflow_split()
    with c2:
        if bid:
            split = ", ".join("$%.0f to the %s" % (over * ov[k] / 100.0, n) for k, n in
                              (("first", "champion"), ("second", "runner-up"),
                               ("third", "third place"), ("chase", "Chase winner")) if ov.get(k)) if over else ""
            st.markdown(
                '<div class="kx bidh"><div><span>Your bill</span><b>$%d &rarr; $%d</b></div>'
                '<div><span>Budget left</span><b>$%d &rarr; $%d</b></div>'
                '<div><span>The pot</span><b>$%d &rarr; $%d</b></div></div>'
                '<div class="tiny" style="margin-top:6px">%s%s</div>' % (
                    me["spent"], me["spent"] + int(bid), left, left - int(bid), spent_all, spent_all + int(bid),
                    ("$%d of it fills the Chase winner&rsquo;s $%d. " % (to_chase, cap)) if to_chase else
                    "The Chase winner&rsquo;s $%d is already full. " % cap,
                    ("$%d runs over into the bracket: %s." % (over, split)) if over else ""),
                unsafe_allow_html=True)
        else:
            st.markdown('<div class="tiny">Type a bid to see your bill and where the money goes.</div>',
                        unsafe_allow_html=True)


def render_alerts() -> None:
    """Your lineup problems, on every page: an Out or high-risk starter whose
    game hasn't kicked off, an empty slot, a starter on bye, or a swap worth
    real points. One line, linked to Matchup - silent when there's nothing."""
    try:
        cur = season.current_week()
        if not cur or _phase() != "in_season":
            return
        aw = gameday.advice_week(cur, get_week_ctx(cur)["games"])
        if aw > playoff_home.playoff_window(LG)[1]:
            return             # the last week is locked: nothing left to fix
        adv = _advice(VIEW, aw)
    except Exception:          # noqa: BLE001 - an alert must never take a page down
        return
    if not adv:
        return
    ctx_ = adv["ctx"]
    _pos, team_of_ = _pos_team_maps()
    starters = [p for p in adv["side"]["starters"] if p and p != "0"]
    unlocked = [p for p in starters
                if gameday.status(ctx_["games"], team_of_.get(p, "")) not in ("in", "post")]
    items = []
    for p in unlocked:
        r = _risk(ctx_, p)
        if r["level"] == "out":
            items.append("<b>%s</b> is %s" % (esc(_pname(p)), esc(r["label"] or "out")))
        elif r["level"] == "high":
            items.append("<b>%s</b> is %s (%s%% risk)" % (esc(_pname(p)), esc(r["label"] or "a doubt"), r["pct"]))
    byes = [p for p in adv["byes"] if p in starters]
    if byes:
        items.append("<b>%s</b> on bye" % ", ".join(esc(_pname(p)) for p in byes[:2]))
    for h in adv["holes"]:
        items.append("no <b>%s</b>" % esc(h))
    big = [x for x in adv["swaps"] if x[2] >= 3]
    if big and not items:
        i, o, g = big[0]
        items.append("Start <b>%s</b> over %s (+%.1f)" % (esc(_pname(i)), esc(_pname(o)), g))
    if not items:
        return
    st.markdown(
        '<a class="alert-strip" href="?p=inseason&g=week&t=matchup%s" target="_self">'
        '<span>Week %d</span><i>%s</i><em>Fix it on Matchup &rarr;</em></a>' % (
            _keep(), aw, " &middot; ".join(items[:3])), unsafe_allow_html=True)


def render_keeper_deadline() -> None:
    """The keeper-slip countdown, while slips are open. Driven entirely by
    league.keeper_deadline in config.yaml - silent until it is set."""
    when = phase.keeper_deadline()
    if not when:
        return
    import datetime as _dt
    now = _dt.datetime.now(when.tzinfo)
    if now >= when:
        return
    left = when - now
    days = left.days
    hrs = left.seconds // 3600
    big = ("%d day%s" % (days, "s" if days != 1 else "")) if days else ("%d hour%s" % (hrs, "s" if hrs != 1 else ""))
    st.markdown(_bh("royal", "Keeper slips · due %s" % when.strftime("%a %-d %b, %-I:%M %p"), big,
                    "to lock your %d keepers &mdash; %d regular, %d rookie, franchise tag if you are using it. "
                    '<a href="?p=offseason&g=keepers&t=slip%s" target="_self" style="color:inherit">Set my keepers &rarr;</a>'
                    % (int(config.keeper_rules()["regular"]) + int(config.keeper_rules()["rookie"]),
                       int(config.keeper_rules()["regular"]), int(config.keeper_rules()["rookie"]), _keep())),
                unsafe_allow_html=True)


def render_superlatives() -> None:
    """The league's awards, all of them read off data already on other pages.

    Written for this league rather than ported: Kreeper's version leans on its
    own ADP-movement feed and draft-capital builders, neither of which means
    anything here in October of season one.
    """
    st.markdown(_ThemeShim.section_head('<span class="g">Superlatives</span>', page=True),
                unsafe_allow_html=True)
    table = season.standings()
    cur = season.current_week()
    cards = []

    def card(title, winner, sub, cls=""):
        cards.append(f'<div class="sup{" " + cls if cls else ""}">{_mgr_face(winner) if winner else ""}'
                     f'<div><span>{title}</span><b>{esc(who(winner)) if winner else "&mdash;"}</b>'
                     f'<i>{sub}</i></div></div>')

    try:
        board = [r for r in value_rows()
                 if r.get("eligible") and r.get("cost") and r.get("surplus") is not None]
    except Exception:              # noqa: BLE001
        board = []
    if board:
        top = board[0]
        card("Biggest keeper steal", top["owner_id"],
             f'{esc(top["name"])} at R{top["cost"]} &middot; {theme.signed(top["surplus"])}')

    title = playoff_home.title_odds(_bracket_now())
    if title:
        fav, t = max(title.items(), key=lambda kv: kv[1]["pct"])
        left = sum(1 for v in title.values() if v["alive"])
        card("Champion" if left == 1 else "Title favourite", fav,
             "won the final" if left == 1 else f'{_po_pct(t["pct"])} to win it &middot; {left} teams left')
    elif cur:
        try:
            sim = (get_playoff_outlook(None, cur).get("sim") or {}).get("teams") or {}
        except Exception:          # noqa: BLE001
            sim = {}
        if sim:
            fav = max(sim.items(), key=lambda kv: kv[1].get("title_pct", 0))
            card("Title favourite", fav[0],
                 f'{fav[1].get("title_pct", 0):.1f}% to win it &middot; '
                 f'{fav[1].get("playoff_pct", 0)}% to make the bracket')

    # Luck: this league plays the median every week, so "expected wins" has to
    # count both results. A team's expected H2H wins in a week is the share of
    # the league it outscored; the median win is simply scoring above it.
    weeks = finished_week_points(cur or 1)
    exp = {r["owner_id"]: 0.0 for r in table}
    # The table stops counting wins after the last regular-season week, so the
    # wins expected of it have to stop there too.
    regular = {w: p for w, p in weeks.items() if w <= playoff_home.playoff_window(LG)[0]}
    for pts in regular.values():
        order = sorted(pts.values())
        mid = (order[len(order) // 2 - 1] + order[len(order) // 2]) / 2
        for o, v in pts.items():
            beat = sum(1 for x in pts.values() if v > x)
            exp[o] = exp.get(o, 0.0) + beat / (len(pts) - 1) + (1.0 if v > mid else 0.0)
    if regular:
        luck = sorted(((r["owner_id"], r["wins"] - exp.get(r["owner_id"], 0.0)) for r in table),
                      key=lambda kv: kv[1])
        unl, lk = luck[0], luck[-1]
        card("Unluckiest", unl[0],
             f'{dict((r["owner_id"], r["wins"]) for r in table)[unl[0]]} wins on '
             f'{exp[unl[0]]:.1f} expected', "bad")
        card("Luckiest", lk[0],
             f'{dict((r["owner_id"], r["wins"]) for r in table)[lk[0]]} wins on '
             f'{exp[lk[0]]:.1f} expected')

    best_wk = None
    for wk, pts in weeks.items():
        for o, v in pts.items():
            if best_wk is None or v > best_wk[2]:
                best_wk = (o, wk, v)
    if best_wk:
        card("Biggest week", best_wk[0], f'{best_wk[2]:.1f} in week {best_wk[1]}')

    spenders = [r for r in table if r["spent"]]
    if spenders:
        big = max(spenders, key=lambda r: r["spent"])
        card("Deepest pockets", big["owner_id"],
             f'${int(big["spent"])} of FAAB spent &middot; that is ${int(big["spent"])} he owes the pot')
    quiet = [r for r in table if not r["spent"]]
    if quiet and spenders:
        card("Tightest wallet", max(quiet, key=lambda r: r["points_for"])["owner_id"],
             "has not spent a dollar of FAAB all season")

    try:
        pods = season.taxi() or []
    except Exception:              # noqa: BLE001
        pods = []
    if pods:
        full = max(pods, key=lambda t: t["used"])
        if full["used"]:
            card("Best stocked taxi", full["owner_id"],
                 f'{full["used"]} rookie{"s" if full["used"] != 1 else ""} parked for the season')
        wasting = [t for t in pods if t.get("wasting")]
        if wasting:
            card("Left a slot empty", wasting[0]["owner_id"],
                 f'{wasting[0]["open"]} taxi slot{"s" if wasting[0]["open"] != 1 else ""} open '
                 f'with a rookie who could have filled {"them" if wasting[0]["open"] != 1 else "it"}',
                 "bad")


    st.markdown('<div class="kx sups">' + "".join(cards) + "</div>", unsafe_allow_html=True)
    st.caption("Expected wins account for the median match: your share of the league you "
               "outscored, plus the median win if you cleared it. Everything here comes off "
               "finished weeks only - this week's games are still moving.")


def render_covers() -> None:
    """Every weekly cover this season, newest first, as a rack of issues."""
    st.markdown(_ThemeShim.section_head('The <span class="g">covers</span>',
                                        "every issue this season, newest first", page=True),
                unsafe_allow_html=True)
    cur = _issue_week()
    issues = []
    for w in range(cur, 0, -1):
        try:
            iss = _cover_issue(w, live=(w == cur))
        except Exception:      # noqa: BLE001 - one bad week must not empty the rack
            iss = {}
        if iss:
            issues.append(iss)
    if not issues:
        st.info("The first cover runs once there is a week of results to put on it.")
        return
    skins = _cover_skins({int(i["week"]): i for i in issues})
    st.markdown(cover.CSS, unsafe_allow_html=True)
    st.markdown('<div class="wc-rack">' + "".join(
        f'<figure>{_cover_html(i, skins.get(int(i["week"])))}<figcaption><b>Week {i["week"]} &middot; {esc(i["headline"])}</b>'
        f'{_cap(esc(i["sub"]))}</figcaption></figure>' for i in issues) + '</div>',
        unsafe_allow_html=True)
    st.caption("Each cover is the week's hottest story, led by the biggest week anyone had, "
               "printed in a look off the skate-mag shelf that hasn't run in the two weeks before it.")


def render_league(leaf=None):
    {"managers": render_managers, "record": render_record_book,
     "trades": render_trades, "block": render_trade_block, "analyzer": render_trade_analyzer,
     "superlatives": render_superlatives, "covers": render_covers}.get(
        leaf or "managers", render_managers)()


PAGES = {"home": render_home, "rules": render_rules}
GROUP_PAGES = {"week": render_week, "keepers": render_keepers, "draft": render_draft,
               "lottery": render_lottery, "wire": render_keepers, "pot": render_pot,
               "taxi": render_taxi_league,
               "playoffs": lambda leaf=None: render_chase() if leaf == "chase" else render_playoffs(),
               "league": render_league}

render_bottom_bar()
player_data_warning()
if not (PAGE == "home" or (PAGE == "inseason" and GROUP == "week" and LEAF in ("matchup", None))):
    render_alerts()        # Home and Matchup already lead with the full to-do

if PAGE in PAGES:
    PAGES[PAGE]()
else:
    GROUP_PAGES[GROUP](LEAF)

render_now_playing()
