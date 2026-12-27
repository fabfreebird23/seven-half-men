"""The taxi clock counts from the season he was drafted in, on every page.

Home and Taxi squads used to say year 1 for everybody, which is only right in
the first season. The seasons after it are simulated here.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from halfmen import config, sleeper, taxi

APP = str(Path(__file__).resolve().parent.parent / "app.py")
LUCAS = "980569987930804224"


class Hist:
    drafted_as_rookie = {"r26": 2026, "r27": 2027}

    def is_taxi_eligible(self, pid): return pid in self.drafted_as_rookie


@pytest.fixture
def bay(monkeypatch):
    monkeypatch.setattr(taxi.sleeper, "get_players", lambda: {})
    monkeypatch.setattr(taxi.sleeper, "get_rosters", lambda lid: [
        {"roster_id": 1, "owner_id": "o", "taxi": ["r26", "r27"]}])
    return lambda season: {p.player_id: p for p in taxi.build("x", season, Hist())["o"].pods}


def test_the_year_moves_with_the_season(bay):
    assert (bay(2026)["r26"].year, bay(2027)["r26"].year, bay(2028)["r26"].year) == (1, 2, 3)
    assert (bay(2027)["r27"].year, bay(2028)["r27"].year) == (1, 2)
    assert bay(2028)["r26"].drafted_season == 2026


def test_year_two_is_the_last_and_year_three_is_over(bay):
    assert not bay(2026)["r26"].expiring
    assert bay(2027)["r26"].expiring and not bay(2027)["r26"].over
    assert bay(2028)["r26"].over


def test_the_pages_and_the_slip_agree(bay):
    """staying() is what the slip asks; the pods are what the pages draw."""
    for season in (2026, 2027, 2028):
        stays = taxi.staying(["r26", "r27"], Hist(), season)
        assert stays == [p for p, pod in bay(season).items() if not pod.expiring]


def test_a_squad_holding_somebody_too_long_is_not_legal():
    build = lambda y: {"o": taxi.Bay("o", [taxi.Pod("r26", "R", "RB", 2026, y)])}  # noqa: E731
    assert taxi.compliance(build(2), Hist()) == {}
    assert [p.name for p in taxi.compliance(build(3), Hist())["o"]] == ["R"]


@pytest.fixture
def in_season(monkeypatch):
    """The real league, played forward: same rosters, everybody a year older."""
    st.cache_data.clear()
    real = sleeper.get_players()

    def go(season):
        extra = season - 2026
        older = {k: ({**v, "years_exp": v["years_exp"] + extra} if v.get("years_exp") is not None else v)
                 for k, v in real.items()}
        monkeypatch.setattr(sleeper, "get_players", lambda: older)
        monkeypatch.setattr(config, "season", lambda: season)

    def page(p):
        at = AppTest.from_file(APP, default_timeout=300)
        at.query_params["team"] = LUCAS
        at.query_params["p"] = p
        at.run()
        assert not at.exception, [e.value for e in at.exception]
        return " ".join(m.value for m in at.markdown)
    go.page = page
    yield go
    st.cache_data.clear()


@pytest.mark.parametrize("season, says", [
    (2026, ["year 1 of 2", "can stay through 2027", "Every taxi squad is legal"]),
    (2027, ["year 2 of 2", "last year &mdash; keep or release him for 2028", "Every taxi squad is legal"]),
    (2028, ["year 3 of 2", "past his last year", "who has used his 2 years"]),
])
def test_the_taxi_page(in_season, season, says):
    in_season(season)
    body = in_season.page("inseason/taxi/taxi")
    for s in says:
        assert s in body, s


def test_the_slip_lets_go_of_him_after_year_two(in_season):
    in_season(2027)
    body = in_season.page("offseason/keepers/slip")
    assert "Your taxi in 2028" in body and "0 of 2 spots" in body


def test_home_counts_last_years_as_decisions(in_season, monkeypatch):
    """The card Home shows before kickoff: 2 of 2 with two decisions due."""
    from halfmen import playoff_home, season as season_mod
    monkeypatch.setattr(playoff_home, "nfl_week", lambda: 0)
    monkeypatch.setattr(season_mod, "taxi_deadline", lambda *a, **k: {})
    monkeypatch.setattr(season_mod, "current_week", lambda *a, **k: 0)
    in_season(2026)
    assert "pods expiring" not in in_season.page("home")
    st.cache_data.clear()
    in_season(2027)
    assert "2 pods expiring" in in_season.page("home")
