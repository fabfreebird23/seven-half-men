"""The app in a playoff week: what comes off Home and what the other pages say."""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from halfmen import config, playoff_home, sleeper

APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.fixture(autouse=True)
def week_16(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(playoff_home, "nfl_week", lambda: 16)
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def page(**q):
    at = AppTest.from_file(APP, default_timeout=120)
    at.query_params.update(q)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return " ".join(m.value for m in at.markdown) + " ".join(x.value for x in [*at.caption, *at.info])


def test_home_drops_everything_built_on_the_regular_season():
    body = page(p="home")
    assert "Your game" in body or "What every finish" in body
    for gone in ("Around the", "Power rankings", "The money", "win probability"):
        assert gone not in body, gone
    assert "Recent moves" in body


def test_home_says_so_when_the_brackets_will_not_load(monkeypatch):
    monkeypatch.setattr(playoff_home, "bracket_state", lambda *a, **k: None)
    at = AppTest.from_file(APP, default_timeout=120)
    at.run()
    assert not at.exception
    assert any("brackets aren't loading" in i.value for i in at.info)


def test_chase_says_the_seventh_place_game_does_not_count():
    body = page(p="inseason", g="playoffs", t="chase")
    assert "doesn&rsquo;t count" in body and "for third" not in body


def test_a_beaten_team_is_out_of_the_title_not_blank():
    body = page(p="inseason", g="league", t="managers")
    assert "Title odds</small><b>out" in body
    assert "Playoff odds" not in body


def test_a_playoff_leg_is_not_called_a_win():
    body = page(p="inseason", g="week", t="live")
    assert "Luckiest win" not in body and "still won" not in body
    assert "two-week total" in body


def test_the_trade_block_stays_shut_after_the_deadline_in_the_playoffs(monkeypatch):
    real = sleeper.get_league
    monkeypatch.setattr(sleeper, "get_league", lambda *a, **k: {
        **real(*a, **k), "status": "post_season",
        "settings": {**(real(*a, **k).get("settings") or {}), "trade_deadline": 12, "leg": 16}})
    assert "Trading is closed" in page(p="inseason", g="league", t="block")
