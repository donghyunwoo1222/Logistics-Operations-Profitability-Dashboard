"""C센터 지연 상세(#20)·개선안 비교(#22) 화면: AppTest 로 기대값, 원본 불변, 거절 메시지를 확인한다."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from tests._ui import outside_tabs

APP = Path(__file__).resolve().parents[1] / "streamlit_app.py"


@pytest.fixture()
def at():
    a = AppTest.from_file(str(APP), default_timeout=60).run()
    assert not a.exception
    return a


def md(a):
    return " ".join(m.value for m in a.markdown)


def tbl(a, i):
    return a.table[i].value


def open_c(a):
    next(b for b in a.button if b.label == "영남권 C 상세 보기").click().run()
    assert not a.exception
    return a


def test_report_block_on_dashboard(at):
    t = md(at)
    assert "운영비는 428으로 전월 대비 +11.0%" in t and "추가 확인 필요" in t
    assert any(c.value.startswith("범위: 2026-11") for c in at.caption)


def test_no_center_selected_shows_prompt(at):
    assert not outside_tabs(at, "table") and any("센터를 고르면" in i.value for i in at.info)


def test_center_c_detail_values_and_filters_kept(at):
    open_c(at)
    assert at.session_state["month"] == "2026-11" and at.session_state["delay_center"] == "C"
    t = md(at)
    for v in ("90.5%", "5,885/6,500", "615건", "420건"):
        assert v in t
    causes = tbl(at, 0)
    assert list(causes["건수"]) == ["240", "165", "130", "80", "615"]
    assert "대사: 원인 합계 615 = 지연 출고 615 ✔ 일치" in " ".join(c.value for c in at.caption)
    orders = outside_tabs(at, "dataframe")[-1].value  # 지연 주문 목록(첫 쪽 50건)
    assert len(orders) == 50
    assert list(orders.columns[:7]) == ["주문 ID", "고객", "마감", "실제 출고", "공정", "교대조", "원인"]
    assert "원인 확인 상태" in orders.columns
    unc = orders[orders["원인 확인 상태"] == "미확인"]
    assert set(unc["공정"]) <= {"— (미확인)"}  # 미확인 주문은 공정을 원인처럼 보이지 않는다


def test_cause_filter_narrows_list_and_page_counts(at):
    open_c(at)
    next(s for s in at.selectbox if s.label == "원인으로 좁히기").select("원인 미확인").run()
    assert len(outside_tabs(at, "dataframe")[-1].value) == 50
    assert any("80건 중 1~50" in c.value for c in at.caption) or any("80건 중" in c.value for c in at.caption)


def test_notice_draft_has_no_promises(at):
    open_c(at)
    code = " ".join(c.value for c in at.code)
    assert "[지연 안내]" in code and "보상" not in code and "손익" not in code


def test_scenarios_match_compare_scenarios(at):
    open_c(at)
    s = tbl(at, 2)  # 0 원인표, 1 심각도표, 2 비교표
    assert list(s.index) == ["기준", "안 A", "안 B"]
    assert list(s["예상 정시율"]) == ["90.5%", "97.5%", "95.9%"]
    assert list(s["월 추가비용(백만원)"]) == ["0", "3.6", "1.5"]
    assert list(s["건당 비용(원)"]) == ["—", "8,000", "4,286"]
    assert list(s["목표 97% 달성"]) == ["▼ 미달", "✔ 달성", "▼ 미달"]
    assert list(s["부족 건수"]) == ["420", "0", "70"]
    assert "가상 시나리오" in md(at) and "원본 실적은 바뀌지 않습니다" in md(at)


def test_scenario_input_leaves_actual_cards_unchanged(at):
    at.session_state["delay_center"] = "C"  # 상세 선택만 바꾼다(위 월 필터는 전체 그대로 → 482/428/54 카드 유지)
    at.run()
    before = md(at).split("개선안 비교")[0]
    next(n for n in at.number_input if n.label == "안 B 개선 건수(건)").set_value(400).run()
    assert not at.exception
    assert tbl(at, 2)["예상 정시율"].iloc[2] == "96.7%"
    assert "482" in md(at) and "428" in md(at) and "54" in md(at)
    assert md(at).split("개선안 비교")[0] == before  # 지연 카드·월 손익 카드 그대로


def test_invalid_input_shows_rejection_message(at):
    open_c(at)
    next(n for n in at.number_input if n.label == "안 A 개선 건수(건)").set_value(0).run()
    assert not at.exception
    assert any("개선 건수는 1 이상" in e.value for e in at.error)
    assert list(tbl(at, 2)["예상 정시율"]) == ["90.5%", "97.5%", "95.9%"]  # 예시 값으로 표는 유지
    next(n for n in at.number_input if n.label == "안 A 개선 건수(건)").set_value(700).run()
    assert any("지연 건수 615" in e.value for e in at.error)


def test_oct_has_no_detail_data(at):
    at.session_state["month"] = "2026-10"
    at.session_state["delay_center"] = "C"
    at.run()
    assert not at.exception
    assert any("자료 없음" in i.value for i in at.info)
