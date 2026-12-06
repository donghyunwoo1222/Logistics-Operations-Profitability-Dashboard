"""화면(AC-001·002·004·005) 검증: Streamlit AppTest 로 필터·표·시뮬레이터 기대값을 확인한다."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests._ui import outside_tabs


APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


@pytest.fixture()
def at():
    a = AppTest.from_file(str(APP), default_timeout=30).run()
    assert not a.exception
    return a


def md(a):
    return " ".join(m.value for m in a.markdown)


def test_nov_all_cards_and_tables(at):
    t = md(at)
    for v in ("482", "428", "54", "11.2%", "96.3%", "26,009/27,000", "전월 대비 +8.2%", "전월 대비 -10.0%"):
        assert v in t
    assert "▼ 목표 미달" in t  # 96.3% < 97.0%: 색(클래스)과 텍스트 함께
    centers = at.dataframe[1].value
    assert list(centers["정시 출고율"]) == ["98.0%", "98.4%", "90.5%"]
    assert list(centers["판정"]) == ["✔ 충족", "✔ 충족", "▼ 미달"]
    cust = at.dataframe[2].value
    assert list(cust["고객"]) == ["D", "C", "A", "B"]  # 이익률 오름차순
    assert list(cust["이익률"]) == ["-21.4%", "12.7%", "17.1%", "19.7%"]
    assert cust["상태"].iloc[0] == "▼ 적자"
    assert len(at.dataframe[0].value) == 6  # 차트 원값 표 6개월


def test_center_c_filter_shows_customers_c_d(at):
    at.session_state["center"] = "C"
    at.run()
    assert not at.exception
    assert "90.5%" in md(at)
    assert sorted(at.dataframe[2].value["고객"]) == ["C", "D"]


def test_oct_center_c_is_no_data_with_reset(at):
    at.session_state["month"] = "2026-10"
    at.session_state["center"] = "C"
    at.run()
    assert not at.exception
    assert "자료 없음" in " ".join(w.value for w in at.warning)
    reset = [b for b in at.button if b.label == "필터 초기화"]
    assert reset
    reset[-1].click().run()
    assert (at.session_state["month"], at.session_state["center"]) == ("2026-11", "전체")
    assert "482" in md(at)


def test_drill_keeps_other_filters(at):
    next(b for b in at.button if b.label == "영남권 C 상세 보기").click().run()
    assert at.session_state["center"] == "C" and at.session_state["month"] == "2026-11"


def test_simulator_values_and_reset_on_filter_change(at):
    ins = {n.label: n for n in outside_tabs(at, "number_input")}
    assert all(n.value == 0 for n in ins.values())  # 초기 0/0/0
    ins["인건비 절감률(%)"].set_value(10)
    ins["운송비 절감률(%)"].set_value(5)
    at.run()
    assert [m.value for m in at.metric] == ["24", "288", "78", "11.2% → 16.2%"]
    at.session_state["center"] = "C"  # 필터 변경 → 절감률 0
    at.run()
    assert all(n.value == 0 for n in outside_tabs(at, "number_input"))
    assert not at.exception


def test_simulator_does_not_change_actuals(at):
    ins = {n.label: n for n in outside_tabs(at, "number_input")}
    ins["인건비 절감률(%)"].set_value(20)
    at.run()
    assert "54" in md(at) and "11.2%" in md(at)  # KPI 는 확정 실적 그대로
