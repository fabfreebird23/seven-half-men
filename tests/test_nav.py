"""The bottom bar: every page has one home in every phase, and the game bar
never says something the data doesn't."""
import re
from pathlib import Path

import pytest

from halfmen import nav, phase, theme

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "app.py").read_text()
JS = (ROOT / "halfmen" / "static" / "nav.js").read_text()
FIRST = [True, False]
TEAMS = [("1", "Ann & Co", "<b>Team</b>"), ("2", "Ned", "Business")]


def keys(first=False):
    return [p.key for p in nav.pages(first)]


@pytest.mark.parametrize("ph", phase.PHASES)
@pytest.mark.parametrize("now", [True, False])
@pytest.mark.parametrize("first", FIRST)
def test_every_page_has_exactly_one_tab(ph, now, first):
    tabs = nav.tabs(ph, first, now)
    assert len(tabs) == 4
    assert sorted(k for t in tabs for _l, ks in t.groups for k in ks) == sorted(keys(first))


@pytest.mark.parametrize("ph", phase.PHASES)
def test_every_page_is_two_taps_away(ph):
    """Search lists them all, whatever the tabs do."""
    html = nav.bar_html(ph, False, TEAMS)
    search = html[html.index('id="hb-sheet-search"'):]
    assert set(re.findall(r'data-key="([^"]+)"', search)) == set(keys()) - {"home"}


def test_the_record_book_and_the_rookie_draft_swap_after_season_one():
    assert "offseason/draft/rookie" in keys(True) and "inseason/league/record" not in keys(True)
    assert "offseason/draft/rookie" not in keys(False) and "inseason/league/record" in keys(False)


# ------------------------------------------------------------------ the router
@pytest.mark.parametrize("first", FIRST)
def test_a_pages_own_address_is_left_alone(first):
    for k in keys(first):
        p, g, t = (k.split("/") + ["", ""])[:3]
        assert nav.resolve(p, g, t, first) == (k, None)


@pytest.mark.parametrize("first", FIRST)
@pytest.mark.parametrize("old", list(nav.MOVED))
def test_every_retired_link_lands_on_a_page_that_exists(old, first):
    key, was = nav.resolve("preseason", *old, first=first)
    assert key in keys(first) and was == "preseason/%s/%s" % old


def test_half_an_address_opens_the_groups_first_page():
    assert nav.resolve("", "", "") == ("home", None)
    assert nav.resolve("inseason", "", "") == ("inseason/week/live", "inseason//")
    assert nav.resolve("inseason", "playoffs", "nope")[0] == "inseason/playoffs/playoffs"
    assert nav.resolve("bogus", "", "")[0] == "home"


def test_the_second_tab_follows_the_season():
    assert [t.key for t in nav.tabs("in_season")] == ["home", "live", "league", "team"]
    for ph in set(phase.PHASES) - {"in_season"}:
        assert [t.key for t in nav.tabs(ph)] == ["home", "draft", "league", "team"]


def test_live_opens_a_list_when_the_game_bar_is_off():
    assert nav.tabs("in_season", False, True)[1].href and nav.tabs("in_season", False, False)[1].href is None


def test_bar_is_real_links_and_buttons_with_names():
    html = nav.bar_html("in_season", False, TEAMS, "2")
    for tag in re.findall(r'<(?!a |button )\w+[^>]*class="hb-(?:tab|row|round)[ "]', html):
        raise AssertionError(tag)
    assert html.count("aria-expanded") == 3 and 'aria-label="Search"' in html
    assert "<b>Team</b>" not in html and "Ann &amp; Co" in html
    assert 'class="hb-row here" href="?p=home&amp;team=2"' in html
    assert "aria-current" in JS and "Escape" in JS


def test_every_icon_is_drawn():
    for p in nav.pages(True) + nav.pages(False):
        assert p.icon in nav._LINE
    assert {t.key for ph in phase.PHASES for t in nav.tabs(ph)} <= set(nav._LINE) & set(nav._FILL)


def test_script_cannot_close_its_own_tag():
    cfg = nav.config("in_season", False, [("1", "</script>", "")], "home", "1")
    assert "</script" not in nav.script(cfg) and "</" not in nav.now_script(None)


# ------------------------------------------------------------ the game bar
def _game(**kw):
    pts = {"points": 80.25, "final": 120.4}, {"points": 70.0, "final": 118.6}
    return nav.week_games(9, [("1", pts[0], "2", pts[1])], **{"started": True, "live": True, "done": False, **kw})


def test_both_sides_see_their_own_score_first():
    g = _game()
    assert (g["1"]["me"], g["1"]["them"], g["1"]["opp"]) == (80.25, 70.0, "2")
    assert (g["2"]["me"], g["2"]["them"], g["2"]["opp"]) == (70.0, 80.25, "1")


@pytest.mark.parametrize("kw, tag, score", [
    ({"started": False, "live": False}, "Projected", ("120", "119")),
    ({}, "Live", ("80.2", "70.0")),
    ({"live": False}, "So far", ("80.2", "70.0")),
    ({"live": False, "done": True}, "Final", ("80.2", "70.0")),
])
def test_what_the_score_is_called(kw, tag, score):
    v = nav.now_view({**_game(**kw)["1"], "at": 1000.0}, 9, now=1010.0)
    assert (v["tag"], v["score"], v["on"]) == (tag, score, tag == "Live")


def test_an_old_score_is_never_called_live():
    g = {**_game()["1"], "at": 1_790_000_000.0}
    v = nav.now_view(g, 9, now=g["at"] + 600)
    assert v["tag"].startswith("At ") and not v["on"]
    assert nav.now_view(g, 9, now=g["at"] + 3600)["score"] is None
    done = {**_game(live=False, done=True)["1"], "at": 0.0}
    assert nav.now_view(done, 9, now=9e5)["score"] == ("80.2", "70.0")


def test_no_game_or_another_week_shows_nothing():
    assert nav.now_view(None, 9) is None
    assert nav.now_view({**_game()["1"], "at": 0.0}, 10, now=1.0) is None
    assert 'P.__hbNow=""' in nav.now_script(None)


def test_bracket_games_use_the_whole_games_total():
    g = {"key": "third", "a": "1", "b": "2", "legs": [], "state": "live", "tot_a": 0, "tot_b": 0, "proj_a": 326.2, "proj_b": 291.4}
    pre = nav.bracket_games(16, [g, {"a": None, "b": None}], {"third": "3rd-place game"}, live=False)
    assert pre["2"] == {"week": 16, "opp": "1", "what": "3rd place", "state": "pre", "me": 291.4, "them": 326.2}
    part = nav.bracket_games(16, [{**g, "tot_a": 50.5}], {}, live=False)["1"]
    assert (part["state"], part["me"]) == ("part", 50.5)
    assert nav.bracket_games(16, [{**g, "tot_a": 50.5}], {}, live=True)["1"]["state"] == "live"


# ------------------------------------------------------------------- the look
def test_bar_moves_only_by_transform_and_opacity():
    css = theme.css()[theme.css().index("/* ---- the bottom bar"):theme.css().index("/* ---- streamlit chrome")]
    for t in re.findall(r"transition:([^;}]+)", css):
        for part in re.split(r",(?![^(]*\))", t):
            assert part.split()[0] in {"opacity", "transform", "visibility", "background", "none"}, t
    assert "prefers-reduced-motion" in css and "@supports not" in css and "safe-area-inset-bottom" in css
    for frame in re.findall(r"\.animate\(\[(.*?)\], opt", JS, re.S):
        assert set(re.findall(r"\{(\w+):", frame)) == {"transform"}


def test_bar_stays_under_streamlits_menus_and_dialogs():
    css = theme.css()[theme.css().index("/* ---- the bottom bar"):theme.css().index("/* ---- streamlit chrome")]
    assert max(int(z) for z in re.findall(r"z-index:(\d+)", css)) < 999990


# ------------------------------------------------------------- the back button
# The real thing is walked in Chrome by tests/browser/history_check.py.
def test_an_old_link_is_corrected_without_a_new_entry():
    """Writing st.query_params makes Streamlit push an entry, and Back would
    land on the old link again."""
    # the draft room's key is the one thing the app puts in the address itself
    app = APP.replace('st.query_params["k"] = room_token()', "")
    assert not re.search(r"st\.query_params(?:\[[^]]+\](?:, st\.query_params\[[^]]+\])* = |\.update|\.from_dict)", app)
    assert nav.config("in_season", False, TEAMS, "inseason/taxi/taxi", "1", was="preseason/young/bay")["was"]
    assert "c.was" in JS and "was=OLD_KEY" in APP


def test_on_cloud_the_outer_page_keeps_the_history():
    assert "history[replace || HOST ? 'replaceState' : 'pushState']" in JS
    assert "on(HOST, 'popstate', follow)" in JS and "h.pushState = real" in JS


def test_leaving_the_draft_room_keeps_its_key():
    """?k= is what lets the commissioner's phone run the board."""
    assert "get('k')" in JS and "u.set('k', k)" in JS
