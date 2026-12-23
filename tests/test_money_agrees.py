"""What the Chase pays is one number, and every page that says it reads the
settlement. 2026 pays out: the pot page used to say year one had no pot."""
import re

import pytest
from streamlit.testing.v1 import AppTest

from halfmen import config, lottery, pot, rulebook
from tests.test_routes import APP, SRC


def _text(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


@pytest.mark.parametrize("bids, chase", [([67, 28, 27, 26, 21, 17, 4, 0], 127), ([40, 20, 0, 0, 0, 0, 0, 0], 60)])
def test_the_pot_page_shows_what_the_chase_winner_takes(monkeypatch, bids, chase):
    owners = list(config.managers())
    monkeypatch.setattr(pot, "spend_from_rosters", lambda *_a, **_k: dict(zip(owners, bids)))
    monkeypatch.setattr(pot, "traded_net", lambda *_a, **_k: {})
    assert pot.settle(dict(zip(owners, bids))).chase_total == chase
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params.update({"p": "inseason", "g": "pot", "t": "pot"})
    at.run()
    assert not at.exception
    body = _text("".join(m.value for m in at.markdown))
    assert "Chase takes $%d" % chase in body or "$%d To the Chase winner" % chase in body, body[:3000]
    assert "all of it to the Chase winner" not in body
    assert "No pot in year one" not in body and "nothing is billed" not in body


def test_the_rules_say_the_pot_pays_from_season_one():
    body = _text(str(rulebook.sections()))
    assert "No pot." not in body
    assert "The pot pays out from the start. The 2026 Chase winner gets the first $120" in body


def test_every_page_reads_the_settlement():
    """No page works the Chase's share out for itself."""
    assert "min(spent, cap)" not in SRC and "min(spent_total, cap)" not in SRC


def test_one_drum_from_2027():
    assert not config.single_drum(2026)
    assert config.single_drum(2027) and config.single_drum(2030)
    assert "draw_both" not in SRC and "lottery.simulate(" not in SRC
    seats = lottery.build_single([{"owner_id": str(i), "wins": 9 - i, "final_rank": i, "champion": i == 1}
                                  for i in range(1, 9)])
    assert [s.weight for s in seats] == [24, 21, 18, 15, 10, 7, 3, 2]
    assert seats[-1].owner_id == "1" and len(lottery.draw(seats)) == 8


def test_the_money_strip_on_home_pays_the_same(monkeypatch, tmp_path):
    """The regular season's Home: prizes with the overflow in, like the pot page."""
    import streamlit as st

    from halfmen import playoff_home
    owners = list(config.managers())
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(playoff_home, "nfl_week", lambda: 0)
    monkeypatch.setattr(pot, "spend_from_rosters", lambda *_a, **_k: dict(zip(owners, [67, 28, 27, 26, 21, 17, 4, 0])))
    monkeypatch.setattr(pot, "traded_net", lambda *_a, **_k: {})
    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.query_params["p"] = "home"
    at.run()
    st.cache_data.clear()
    assert not at.exception
    strip = _text(next(m.value for m in at.markdown if 'class="mstrip"' in m.value))
    assert "Winner $522 $480 + $42" in strip and "Runner-up $214 $200 + $14" in strip
    assert "Third $127 $120 + $7" in strip and "The Chase $127 $120 + $7" in strip


def test_the_shares_add_up_to_the_whole_pot():
    """The written split: the first $120 to the Chase winner, then 60/20/10/10
    to champion, runner-up, third and the Chase winner, to the dollar."""
    assert config.overflow_split() == {"first": 60, "second": 20, "third": 10, "chase": 10}
    for total in range(0, 801):
        bids = {str(i): min(100, max(0, total - 100 * i)) for i in range(8)}
        s = pot.settle(bids)
        shares = (s.chase_total, s.to_champion, s.to_second, s.to_third)
        assert s.total == total and sum(shares) == total and min(shares) >= 0
        assert s.to_chase == min(total, 120)
        assert total < 120 or s.chase_total == s.third_total
