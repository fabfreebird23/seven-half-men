"""Draft capital: a rookie column only while there is a rookie draft."""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from halfmen import config, draftboard, phase, storage

APP = str(Path(__file__).resolve().parent.parent / "app.py")
BRANDON = "964703051971887104"


@pytest.fixture(autouse=True)
def fresh():
    st.cache_data.clear()
    yield
    st.cache_data.clear()


def capital():
    at = AppTest.from_file(APP, default_timeout=300)
    at.query_params["team"] = BRANDON
    at.query_params["p"] = "offseason/draft/capital"
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    return " ".join(m.value for m in at.markdown)


@pytest.mark.parametrize("now", ["in_season", "offseason", "keepers_open"])
def test_2027_has_no_rookie_column(monkeypatch, now):
    monkeypatch.setattr(phase, "current_phase", lambda *a, **k: now)
    body = capital()
    assert "the 2027 draft" in body and "<th>Live</th>" in body
    assert "<th>Rookie</th>" not in body


def test_2026_keeps_it(monkeypatch):
    """Before this season's draft the page is about this season's picks."""
    monkeypatch.setattr(phase, "current_phase", lambda *a, **k: "pre_draft")
    body = capital()
    assert "the 2026 draft" in body and "<th>Rookie</th>" in body


def test_two_keepers_on_two_sevenths(monkeypatch):
    """Brandon holds two 7ths in 2027. Both keepers show, and both picks go."""
    owned = draftboard.owned_rounds(config.league_id(), 2027)[BRANDON]
    if owned[7] != 2:
        pytest.skip("his 2027 picks have moved")
    real = storage.load
    monkeypatch.setattr(storage, "load", lambda season=None: dict(real(season), teams={
        BRANDON: {"entries": [{"player_id": "1", "round": 7}, {"player_id": "2", "round": 7}]}}))
    body = capital()
    assert "R7 &#183; eaten + eaten" in body
    assert f'font-weight:700">{sum(owned.values()) - 2}<' in body


@pytest.mark.parametrize("season, rookies", [(2026, 2), (2027, 0), (2028, 0)])
def test_the_count_behind_it(monkeypatch, season, rookies):
    monkeypatch.setattr(draftboard, "owned_rounds", lambda *a, **k: {})
    assert draftboard.capital(["a"], {}, season)[0]["rookie_picks"] == rookies
    assert config.one_draft(season) is (rookies == 0)
