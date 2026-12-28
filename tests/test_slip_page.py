"""Set my keepers, on the page: choose, see the price, save, come back to it."""
from __future__ import annotations

import datetime as dt
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest
from streamlit.testing.v1.element_tree import ButtonGroup

from halfmen import config, phase, remote, slips, storage

APP = str(Path(__file__).resolve().parent.parent / "app.py")
BRANDON, THAD = "964703051971887104", "979455520442580992"
YEAR = config.season() + 1


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """The real rosters, off Sleeper's cache, and a season file of our own."""
    monkeypatch.setattr(storage, "_path", lambda season: tmp_path / ("keepers_%d.json" % int(season)))
    monkeypatch.setattr(remote, "enabled", lambda: False)
    monkeypatch.setattr(phase, "current_phase", lambda *a, **k: "offseason")
    monkeypatch.setattr(phase, "keeper_deadline", lambda: None)
    # AppTest reads a one-choice segmented control's value as a list of letters.
    was = ButtonGroup.value.fget

    def value(self):
        v = was(self)
        return [v] if isinstance(v, str) else v or []
    monkeypatch.setattr(ButtonGroup, "value", property(value))
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def page(team=BRANDON):
    at = AppTest.from_file(APP, default_timeout=300)
    at.query_params.update({"p": "offseason", "g": "keepers", "t": "slip", **({"team": team} if team else {})})
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return at


def text(at):
    return " ".join(m.value for m in at.markdown if "<style" not in m.value)


def button(at, key):
    return next((b for b in at.button if b.key == key), None)


def players(at, team=BRANDON):
    return [b for b in at.button_group if str(b.key or "").startswith("ks_%s_" % team)]


def saved(team=BRANDON):
    return storage.teams(storage.load(YEAR)).get(team)


def test_it_opens_on_a_suggestion_that_can_be_saved():
    at = page()
    assert "Not filed" in text(at) and "No deadline is set yet" in text(at) and saved() is None
    button(at, "slip_save").click().run()
    assert not at.exception
    slip = saved()
    assert slip["entries"] and all(e["round"] for e in slip["entries"])
    assert "Saved." in text(at) and "Filed " in text(at)
    assert button(at, "slip_save").disabled, "nothing left to save"


def test_letting_somebody_go_reprices_and_waits_to_be_saved():
    at = page()
    button(at, "slip_save").click().run()
    before = saved()
    gone = before["entries"][0]["player_id"]
    next(b for b in players(at) if b.key.endswith("_" + gone)).set_value(["Let go"]).run()
    assert "changes that are not saved" in text(at) and saved() == before
    button(at, "slip_save").click().run()
    assert gone not in [e["player_id"] for e in saved()["entries"]]
    fresh = page()
    assert "changes that are not saved" not in text(fresh), "a new visit opens on what he filed"


def test_keeping_nobody_can_be_saved():
    at = page()
    for b in players(at):
        b.set_value(["Let go"])
    at.run()
    assert "keep nobody" in button(at, "slip_save").label
    button(at, "slip_save").click().run()
    assert saved()["entries"] == [] and "Keeping nobody" in text(at)


def test_too_many_cannot_be_saved():
    at = page()
    n = 0
    for b in players(at):
        if "Keep" in [o.content for o in b.options]:
            b.set_value(["Keep"]); n += 1
    at.run()
    assert n > 3 and "regular keepers - you get 3" in text(at) and button(at, "slip_save").disabled


def test_a_save_that_failed_says_so(monkeypatch):
    def no(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(storage, "submit", no)
    at = page()
    button(at, "slip_save").click().run()
    assert "Not saved: GitHub did not take it" in text(at) and saved() is None


def test_after_the_deadline_it_is_read_only(monkeypatch):
    storage.submit(BRANDON, [{"player_id": "9509", "name": "Bijan Robinson", "kind": "regular", "round": 1, "base": 1}], YEAR)
    monkeypatch.setattr(slips, "locked", lambda *a, **k: True)
    at = page()
    assert "Keepers are locked." in text(at) and "Bijan Robinson" in text(at)
    assert button(at, "slip_save") is None and not players(at)
    assert "Nothing was filed, so nobody is kept" in text(page(THAD))


def test_a_deadline_ahead_is_shown(monkeypatch):
    monkeypatch.setattr(phase, "keeper_deadline", lambda: dt.datetime(YEAR, 8, 15, 20, tzinfo=dt.timezone.utc))
    assert "Due Sun 15 Aug, 4:00 PM" in text(page())


def test_a_link_with_no_team_cannot_save():
    """It would open on the default team and file for him."""
    at = page(None)
    assert button(at, "slip_save") is None and "Pick your team to save" in text(at)


def test_somebody_elses_page_says_filed_and_not_who():
    storage.submit(THAD, [{"player_id": "9509", "name": "Secret Keeper", "kind": "regular", "round": 1}], YEAR)
    body = text(page())
    assert "1 of 8 teams have filed keepers" in body and "Secret Keeper" not in body
