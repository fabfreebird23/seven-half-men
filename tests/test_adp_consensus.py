"""Unit tests for the ADP merge (halfmen/adp/consensus.py): one row per player
however a source spells him, and a position on every row."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from halfmen import config, sleeper  # noqa: E402
from halfmen.adp import consensus, draftsharks, espn, footballguys  # noqa: E402
from halfmen.adp.base import AdpRow, OutOfSeason  # noqa: E402

PLAYERS = {
    "1": {"full_name": "Kenneth Walker", "position": "RB", "team": "KC", "active": True},
    "2": {"full_name": "Kenneth Walker", "position": "WR", "team": None, "active": False},
    "3": {"full_name": "Jayden Higgins", "position": "WR", "team": "HOU", "active": True},
    "HOU": {"first_name": "Houston", "last_name": "Texans", "position": "DEF", "team": "HOU", "active": True},
}


@pytest.fixture(autouse=True)
def _scratch(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(sleeper, "get_players", lambda: PLAYERS)


def _build(monkeypatch, rows):
    monkeypatch.setattr(consensus, "collect_rows", lambda s, sc: (rows, {"espn": "ok"}))
    consensus.build(2026, "ppr")
    return consensus.load(2026)


def test_ken_walker_and_kenneth_walker_iii_are_one_player(monkeypatch):
    df = _build(monkeypatch, [AdpRow("Underdog", "Ken Walker", "", "", 13.0),
                              AdpRow("ESPN", "Kenneth Walker III", "RB", "", 15.0)])
    assert len(df) == 1
    r = df.iloc[0]
    assert (r["name"], r["position"], r["consensus_adp"], r["n_sources"]) == ("Kenneth Walker III", "RB", 14.0, 2)
    assert consensus.adp_lookup(2026)["kennethwalkeriii"] == 1.0


def test_positions_come_from_sleeper_when_no_source_has_one(monkeypatch):
    df = _build(monkeypatch, [AdpRow("Underdog", n, "", "", a) for n, a in
                              (("Ken Walker", 13.0), ("Jayden Higgins", 90.0), ("Houston Texans", 120.0),
                               ("Nobody Knows", 300.0))])
    assert dict(zip(df["name"], df["position"])) == {
        "Ken Walker": "RB", "Jayden Higgins": "WR", "Houston Texans": "DST", "Nobody Knows": ""}


def test_load_never_returns_nan_even_from_an_old_file_with_sleeper_down(monkeypatch, tmp_path):
    pd.DataFrame([{"key": "x", "name_key": "x", "name": "Ken Walker", "position": None,
                   "consensus_adp": 14.8, "consensus_rank": 1.0}]).to_csv(tmp_path / "adp_2026.csv", index=False)
    assert consensus.load(2026)["position"].tolist() == ["RB"]

    def down():
        raise RuntimeError("no network")
    monkeypatch.setattr(sleeper, "get_players", down)
    assert consensus.load(2026)["position"].tolist() == [""]


def _espn(monkeypatch, adps):
    class R:
        def json(self):
            return {"players": [{"player": {"fullName": f"P{i}", "defaultPositionId": 2,
                                            "ownership": {"averageDraftPosition": a}}} for i, a in enumerate(adps)]}
    monkeypatch.setattr(espn, "http_get", lambda *a, **k: R())
    return espn.fetch(2026)


def test_espns_flat_adp_is_out_of_season_not_a_ranking(monkeypatch):
    with pytest.raises(OutOfSeason, match="drafts are over"):
        _espn(monkeypatch, [170.0, 170.0, 170.0])
    with pytest.raises(OutOfSeason):
        _espn(monkeypatch, [168.2, 170.0, 170.0, 170.0])
    with pytest.raises(OutOfSeason, match="no 2026"):
        _espn(monkeypatch, [0, 0])
    assert [r.adp for r in _espn(monkeypatch, [1.4, 2.2, 0, 170.0])] == [1.4, 2.2, 170.0]


def _history(tmp_path, *days):
    (tmp_path / "adp_history_2026.json").write_text(json.dumps(
        {d: {"a": [10 - i, "A", "RB"]} for i, d in enumerate(days)}))


def test_movement_never_reaches_outside_its_window(tmp_path):
    _history(tmp_path, "2026-06-10", "2026-06-15", "2026-07-28")
    assert consensus.adp_movement(2026, 7)["moves"] == []
    _history(tmp_path, "2026-06-10", "2026-07-25", "2026-07-28")
    mv = consensus.adp_movement(2026, 7)
    assert (mv["prior"], mv["latest"], len(mv["moves"])) == ("2026-07-25", "2026-07-28", 1)


def test_snapshots_are_capped(tmp_path):
    pd.DataFrame([{"name": "A", "position": "RB", "consensus_adp": 1.0, "consensus_rank": 1}]).to_csv(
        tmp_path / "adp_2026.csv", index=False)
    for i in range(1, 6):
        n = consensus.snapshot(2026, day=f"2026-12-0{i}", keep_days=3)
    assert n == 3
    assert sorted(json.loads((tmp_path / "adp_history_2026.json").read_text())) == ["2026-12-03", "2026-12-04", "2026-12-05"]


def test_the_daily_workflow_commits_the_history():
    root = Path(__file__).resolve().parent.parent
    added = [ln for ln in (root / ".github/workflows/adp.yml").read_text().splitlines() if "git add" in ln]
    assert "data/adp_history_*.json" in added[0]


def test_streamlit_is_pinned():
    # the bottom bar reaches into Streamlit's own page (halfmen/static/nav.js)
    root = Path(__file__).resolve().parent.parent
    assert "streamlit==1.69.0" in (root / "requirements.txt").read_text()


# --- DraftSharks: the Sleeper board, found by name -----------------------------

def _shark(monkeypatch, *, day="2026-09-16", boards=None):
    def board(key, source, **k):
        return {"key": key, "source": source, "scoring": "ppr", "size": 12, "superflex": 0, "type": "", **k}
    data = {
        "availability": boards if boards is not None else [
            board("11::111::12", "espn"), board("13::107::12", "sleeper", type="dynasty"),
            board("12::107::12", "sleeper", superflex=1), board("11::107::12", "sleeper")],
        "seed": {"adpSets": {"11::111::12": [{"id": 1, "pick": 99}],
                             "11::107::12": [{"id": 2, "pick": 2}, {"id": 1, "pick": 1}, {"id": 3, "pick": 3},
                                             {"id": 4, "pick": 4}]},
                 "players": {"1": {"fn": "Ja'Marr", "ln": "Chase", "pos": "WR"}, "2": {"fn": "Bijan", "ln": "Robinson", "pos": "RB"},
                             "3": {"fn": "Houston", "ln": "Texans", "pos": "DEF"}, "4": {"fn": "Buffalo", "ln": "Bills", "pos": "TQB"}}}}

    class R:
        text = '"dateModified":"%sT07:00:05+00:00" <script>var vueAppData = %s;\nvar x = {};</script>' % (day, json.dumps(data))
    monkeypatch.setattr(draftsharks, "http_get", lambda *a, **k: R())
    return draftsharks.fetch(2026)


def test_the_sleeper_board_is_sleepers_not_espns(monkeypatch):
    got = _shark(monkeypatch)
    assert [(r.source, r.name, r.position, r.adp, r.as_of) for r in got] == [
        ("Sleeper", "Ja'Marr Chase", "WR", 1.0, "2026-09-16"),
        ("Sleeper", "Bijan Robinson", "RB", 2.0, "2026-09-16"),
        ("Sleeper", "Houston Texans", "DST", 3.0, "2026-09-16")]


def test_a_sleeper_board_from_another_year_is_refused(monkeypatch):
    assert _shark(monkeypatch, day="2027-01-20")        # still the 2026 season
    with pytest.raises(OutOfSeason):
        _shark(monkeypatch, day="2027-05-01")
    with pytest.raises(ValueError):
        _shark(monkeypatch, boards=[])


def test_footballguys_has_to_be_showing_the_season_we_asked_for(monkeypatch):
    class R:
        text = ('<select name="season"><option value="2027" selected>2027</option><option value="2026">2026</option></select>'
                '<table><tr><th>Player</th><th>CBS</th></tr><tr><td>Bijan Robinson ATL (11)</td><td>2</td></tr></table>')
    monkeypatch.setattr(footballguys, "http_get", lambda *a, **k: R())
    with pytest.raises(OutOfSeason, match="2027"):
        footballguys.fetch(2026)
    assert [(r.source, r.name, r.adp) for r in footballguys.fetch(2027)] == [("CBS", "Bijan Robinson", 2.0)]


# --- the job --------------------------------------------------------------------

def _run(monkeypatch, status, *rows):
    monkeypatch.setattr(consensus, "collect_rows", lambda s, sc: (list(rows), status))
    consensus.build(2026, "ppr")
    return consensus.load_meta(2026)


def test_a_source_out_of_season_is_reported_and_kept_off_the_board(monkeypatch):
    def out(*a):
        raise OutOfSeason("drafts are over")
    monkeypatch.setattr(config, "adp_sources", lambda: {"espn": True, "sleeper": True})
    monkeypatch.setitem(consensus.PROVIDERS, "espn", out)
    monkeypatch.setitem(consensus.PROVIDERS, "sleeper", lambda *a: [AdpRow("Sleeper", "A", "RB", "", 1.0, "2026-09-16")])
    consensus.build(2026, "ppr")
    m = consensus.load_meta(2026)
    assert (m["status"]["espn"], m["status"]["sleeper"]) == ("out of season: drafts are over", "ok (1 rows)")
    assert m["sources"] == ["Sleeper"] and m["platforms"]["Sleeper"]["as_of"] == "2026-09-16"


def test_losing_most_sources_keeps_the_last_good_board(monkeypatch):
    five = [AdpRow(s, "A", "RB", "", 1.0) for s in ("CBS", "NFFC", "Underdog", "Drafters", "DraftKings")]
    good = _run(monkeypatch, {"footballguys": "ok"}, *five)
    for rows in ([], [AdpRow("Sleeper", "B", "WR", "", 1.0)]):
        held = _run(monkeypatch, {"footballguys": "FAILED: x"}, *rows)
        assert held["held"] and held["updated_utc"] == good["updated_utc"] and held["sources"] == good["sources"]
        assert consensus.load(2026)["name"].tolist() == ["A"]
    assert "held" not in _run(monkeypatch, {"footballguys": "ok"}, *five)


def test_moved_is_the_day_the_numbers_changed_not_the_day_we_looked():
    names = "abcdefgh"
    before = pd.DataFrame({"name": list(names), "CBS": [float(i) for i in range(1, 9)]})
    same = [AdpRow("CBS", n, "", "", float(i)) for i, n in enumerate(names, 1)]
    old = {"platforms": {"CBS": {"moved": "2026-10-01"}}}
    assert consensus._platforms(2026, same, before, old, "2026-12-28")["CBS"]["moved"] == "2026-10-01"
    assert consensus._platforms(2026, same, before, {}, "2026-12-28")["CBS"]["moved"] == "2026-09-11"
    for r in same:
        r.adp += 3
    assert consensus._platforms(2026, same, before, old, "2026-12-28")["CBS"]["moved"] == "2026-12-28"


# --- what the page says ----------------------------------------------------------

def test_the_page_dates_every_source_and_names_the_season():
    from halfmen import adp_sources
    got = adp_sources.rows({
        "checked_utc": "2026-12-28T12:00:00Z", "sources": ["CBS", "FootballGuys", "Sleeper"],
        "status": {"espn": "out of season: drafts are over", "sleeper": "ok (296 rows)", "footballguys": "FAILED: x",
                   "fantasypros": "disabled"},
        "platforms": {"CBS": {"moved": "2026-09-11"}, "FootballGuys": {}, "Sleeper": {"as_of": "2026-09-16"}}})
    assert [(r["name"], r["season"], r["when"], r["status"], r["counts"]) for r in got] == [
        ("CBS", "2026 preseason", "11 Sep 2026", "in use, but not refreshed today", True),
        ("Sleeper", "2026 preseason", "16 Sep 2026", "in use", True),
        ("ESPN", "", "", "out of season, left out", False),
        ("FootballGuys", "", "", "failed, left out", False)]
    assert got[2]["why"] == "drafts are over. Checked 28 Dec 2026."
    # a file from before any of this was written down still draws
    assert [r["name"] for r in adp_sources.rows({"sources": ["CBS"], "status": {"footballguys": "ok"}})] == ["CBS"]


def test_the_page_says_when_keeper_prices_fall_back_to_the_preseason():
    from halfmen import adp_sources
    assert "2027 projection" in adp_sources.note({"players": 397, "when": "28 Dec 2026"})
    assert "not loading" in adp_sources.note({"players": 0, "when": ""})
