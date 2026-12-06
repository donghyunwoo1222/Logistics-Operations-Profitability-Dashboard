"""월간 보고서 화면: render_monthly 만 담은 임시 앱을 AppTest 로 돌려 가드 표시·내려받기·자료 없음 문구를 확인한다."""
import pytest
from streamlit.testing.v1 import AppTest


def _app():
    from app import db, seed, ui_monthly
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    ui_monthly.render_monthly(c)


@pytest.fixture()
def at():
    a = AppTest.from_function(_app, default_timeout=60).run()
    assert not a.exception
    return a


def md(a):
    return " ".join(m.value for m in a.markdown)


def test_nov_shows_guard_pass_and_key_numbers(at):
    assert any("숫자 가드 통과" in s.value for s in at.success)
    t = md(at)
    for v in ("| 매출 | 482 |", "428", "| 영업이익 | 54 |", "11.2%", "-10.0%", "96.3%", "615건", "420건 부족"):
        assert v in t


def test_no_data_month(at):
    at.selectbox[0].select("2026-12").run()
    assert not at.exception and any("자료 없음" in i.value for i in at.info)
    assert not any("숫자 가드 통과" in s.value for s in at.success)


def test_guard_checker_blocks_bad_sentence(at):
    at.text_area[0].input("매출은 483입니다.").run()
    assert any("차단" in e.value and "483" in e.value for e in at.error)
    at.text_area[0].input("매출은 482입니다.").run()
    assert any("통과" in s.value for s in at.success)
