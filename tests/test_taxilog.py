"""The daily look at every taxi squad, and what it says about a trade."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from halfmen import config, taxi, taxilog
from tests.test_dropped_rookie import league, move  # noqa: F401
from tests.test_traded_taxi import says_so, squad  # noqa: F401

HOUR, DAY = 3600 * 1000, 24 * 3600 * 1000
JOSH, LUCAS, THAD = {"josh": ["love"]}, {"lucas": ["love"]}, {"josh": [], "lucas": [], "thad": []}


def stamp(ms):
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def trade(at, frm=6, to=1, offered=None):
    return dict(move("trade", offered or at, adds={"love": to}, drops={"love": frm}), status_updated=at)


@pytest.fixture
def looks(monkeypatch, tmp_path, league, squad):  # noqa: F811
    """looks((ms, squads), ...) writes the file; squads None is an unchanged day."""
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    now = {"taxi": []}
    monkeypatch.setattr("halfmen.sleeper.get_rosters", lambda lid: [
        {"roster_id": 6, "owner_id": "josh"}, {"roster_id": 1, "owner_id": "lucas", "taxi": now["taxi"]},
        {"roster_id": 2, "owner_id": "thad"}])

    def write(*rows, on_taxi_now=(), lid="x"):
        now["taxi"] = list(on_taxi_now)
        (tmp_path / "taxi_squads.jsonl").write_text("".join(json.dumps(
            {"at": stamp(ms)} if t is None else {"at": stamp(ms), "league": lid, "taxi": t}) + "\n" for ms, t in rows))
    return write


# ------------------------------------------------------------------ deciding a trade

def test_seen_on_taxi_then_traded_and_promoted_keeps_his_status(looks, league):  # noqa: F811
    looks((DAY, JOSH))
    assert league(trade(DAY + HOUR)).is_rookie_keeper_eligible("love")


def test_seen_active_then_traded_is_a_regular_keeper_even_on_their_taxi(looks, league):  # noqa: F811
    looks((DAY, THAD), on_taxi_now=["love"])
    h = league(trade(DAY + HOUR))
    assert not h.is_rookie_keeper_eligible("love")
    assert taxi.staying(["love"], h, 2026) == [], "so he is not free there either"
    assert h.is_taxi_eligible("price"), "nobody else is touched"


def test_the_config_list_beats_the_look(looks, league, monkeypatch):  # noqa: F811
    looks((DAY, THAD))
    says_so(monkeypatch, "love")
    h = league(trade(DAY + HOUR))
    assert h.is_rookie_keeper_eligible("love") and h.is_taxi_eligible("love")


@pytest.mark.parametrize("now, want", [(["love"], True), ([], False)])
@pytest.mark.parametrize("why, rows, lid", [
    ("no file yet", [], "x"),
    ("traded before the first look", [(5 * DAY, JOSH)], "x"),
    ("the job was down for days", [(DAY, THAD)], "x"),
    ("last season's league", [(4 * DAY, THAD)], "old")])
def test_with_no_look_that_covers_it_being_on_taxi_now_decides(looks, league, why, rows, lid, now, want):  # noqa: F811
    looks(*rows, on_taxi_now=now, lid=lid)
    h = league(trade(4 * DAY + 4 * HOUR))
    assert h.is_rookie_keeper_eligible("love") is want, why
    assert h.is_taxi_eligible("love"), "nothing says he was active"


@pytest.mark.parametrize("traded, want", [(DAY + 10 * HOUR, True), (DAY + 14 * HOUR, False)])
def test_the_same_day_goes_by_the_clock(looks, league, traded, want):  # noqa: F811
    """Looks at 8:00 (on taxi) and 12:00 (promoted) of one day."""
    looks((DAY + 8 * HOUR, JOSH), (DAY + 12 * HOUR, THAD))
    assert league(trade(traded)).is_rookie_keeper_eligible("love") is want


def test_the_look_after_the_trade_is_not_used(looks, league):  # noqa: F811
    looks((DAY, THAD), (DAY + 2 * HOUR, LUCAS), on_taxi_now=["love"])
    assert not league(trade(DAY + HOUR)).is_rookie_keeper_eligible("love")


def test_it_is_when_the_trade_went_through_not_when_it_was_offered(looks, league):  # noqa: F811
    looks((DAY, JOSH), (3 * DAY, THAD))
    assert not league(trade(3 * DAY + HOUR, offered=DAY + HOUR)).is_rookie_keeper_eligible("love")


def test_on_and_off_between_looks_reads_the_last_one(looks, league):  # noqa: F811
    looks((DAY, THAD), (2 * DAY, JOSH), (3 * DAY, None), (4 * DAY, THAD))
    assert league(trade(3 * DAY + HOUR)).is_rookie_keeper_eligible("love")
    assert not league(trade(4 * DAY + HOUR)).is_rookie_keeper_eligible("love")


def test_an_unchanged_day_still_counts_as_a_look(looks, league):  # noqa: F811
    looks((DAY, JOSH), *[(d * DAY, None) for d in range(2, 11)])
    assert league(trade(10 * DAY + HOUR)).is_rookie_keeper_eligible("love")


@pytest.mark.parametrize("why, rows, want", [
    ("on taxi both times", [(DAY, JOSH), (3 * DAY, LUCAS)], True),
    ("promoted by the second team", [(DAY, JOSH), (3 * DAY, THAD)], False),
    ("off the active roster first, whatever came later", [(DAY, THAD), (3 * DAY, LUCAS)], False)])
def test_traded_twice(looks, league, why, rows, want):  # noqa: F811
    looks(*rows)
    # Sleeper lists the newest first
    h = league(trade(3 * DAY + HOUR, frm=1, to=2), trade(DAY + HOUR))
    assert h.is_rookie_keeper_eligible("love") is want, why


@pytest.mark.parametrize("now, want", [(["love"], True), ([], False)])
def test_traded_twice_between_two_looks_the_second_is_not_covered(looks, league, now, want):  # noqa: F811
    looks((DAY, JOSH), on_taxi_now=now)
    h = league(trade(DAY + HOUR), trade(DAY + 2 * HOUR, frm=1, to=2))
    assert h.is_rookie_keeper_eligible("love") is want
    assert h.is_taxi_eligible("love")


def test_a_drop_ends_it_whatever_was_seen(looks, league):  # noqa: F811
    looks((DAY, JOSH), on_taxi_now=["love"])
    h = league(trade(DAY + HOUR), move("waiver", 2 * DAY, drops={"love": 1}))
    assert not h.is_rookie_keeper_eligible("love") and not h.is_taxi_eligible("love")


def test_a_look_from_before_his_draft_says_nothing(looks, league, monkeypatch):  # noqa: F811
    from tests import test_dropped_rookie as t
    monkeypatch.setattr("halfmen.sleeper.get_drafts", lambda lid: [dict(d, start_time=2 * DAY) for d in t.DRAFTS])
    looks((DAY, THAD), on_taxi_now=["love"])
    assert league(trade(2 * DAY + HOUR)).is_rookie_keeper_eligible("love")


# ------------------------------------------------------------------ writing it down

OWNERS = list(config.managers())


def answer(**taxi_of):
    return [{"owner_id": o, "players": ["9"], "taxi": taxi_of.get("t%d" % i)} for i, o in enumerate(OWNERS)]


@pytest.fixture
def sleeper_says(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    def say(got):
        def get(path):
            if isinstance(got, Exception):
                raise got
            return got
        monkeypatch.setattr("halfmen.sleeper._get", get)
        return tmp_path / "taxi_squads.jsonl"
    return say


def at(day):
    return datetime(2026, 12, day, 17, 0, 5, tzinfo=timezone.utc)


def test_a_full_line_when_something_changed_and_a_short_one_when_not(sleeper_says):
    f = sleeper_says(answer(t0=["2", "1"]))
    taxilog.record("L", at(1))
    sleeper_says(answer(t0=["1", "2"]))
    taxilog.record("L", at(2))
    sleeper_says(answer(t0=["1"]))
    taxilog.record("L", at(3))
    rows = [json.loads(x) for x in f.read_text().splitlines()]
    assert ["taxi" in r for r in rows] == [True, False, True]
    assert rows[1] == {"at": "2026-12-02T17:00:05Z"}
    got = taxilog.load()
    assert [k.taxi[OWNERS[0]] for k in got] == [["1", "2"], ["1", "2"], ["1"]]
    assert got[0].at == int(at(1).timestamp()) * 1000
    assert set(got[0].taxi) == set(OWNERS), "a team with nobody on taxi is written down too"


def test_a_new_league_gets_a_full_line(sleeper_says):
    sleeper_says(answer(t0=["1"]))
    taxilog.record("L", at(1))
    taxilog.record("M", at(2))
    assert [k.league for k in taxilog.load()] == ["L", "M"]


BAD = {
    "down": RuntimeError("down"), "null": None, "empty": [], "error page": {"error": "x"},
    "short": answer(t0=["1"])[:-1],
    "all empty": answer(),
    "no taxi field": [{k: v for k, v in r.items() if k != "taxi"} for r in answer()],
    "no players": [dict(r, players=None) for r in answer(t0=["1"])],
    "no owner": [dict(r, owner_id=None) for r in answer(t0=["1"])],
}


@pytest.mark.parametrize("bad", BAD)
def test_a_bad_answer_writes_nothing(sleeper_says, bad, capsys):
    from scripts import snapshot_taxi
    f = sleeper_says(answer(t0=["1"]))
    taxilog.record("L", at(1))
    before = f.read_text()
    sleeper_says(BAD[bad])
    assert snapshot_taxi.main() == 1
    assert "not recorded" in capsys.readouterr().out
    assert f.read_text() == before


def test_it_never_reads_the_stale_disk_cache(sleeper_says, tmp_path):
    f = sleeper_says(RuntimeError("down"))
    (tmp_path / "cache_rosters_L.json").write_text(json.dumps(answer(t0=["1"])))
    with pytest.raises(RuntimeError):
        taxilog.record("L")
    assert not f.exists()


def test_a_broken_line_is_skipped_and_a_late_correction_is_put_in_order(sleeper_says):
    f = sleeper_says(None)
    f.write_text('{"at":"2026-12-03T00:00:00Z"}\n<<<<<<< nonsense\n{"at":"bad"}\n[]\n'
                 '{"at":"2026-12-01T00:00:00Z","league":"L","taxi":{"a":["1"]}}\n'
                 '{"at":"2026-12-02T00:00:00Z","league":"L","taxi":{"a":[]}}\n')
    assert [k.taxi for k in taxilog.load()] == [{"a": ["1"]}, {"a": []}, {"a": []}]


def test_the_daily_job_records_it_without_risking_the_adp_run():
    import yaml
    root = Path(__file__).resolve().parent.parent
    steps = yaml.safe_load((root / ".github/workflows/adp.yml").read_text())["jobs"]["refresh"]["steps"]
    snap = next(s for s in steps if "snapshot_taxi.py" in s.get("run", ""))
    assert snap["continue-on-error"] is True
    assert "git add data/taxi_squads.jsonl" in steps[-1]["run"]


def test_the_file_in_the_repo_can_be_read():
    root = Path(__file__).resolve().parent.parent
    lines = (root / "data/taxi_squads.jsonl").read_text().splitlines()
    first = json.loads(lines[0])
    assert set(first["taxi"]) == set(OWNERS) and any(first["taxi"].values())
    assert all(json.loads(x)["at"] for x in lines)
