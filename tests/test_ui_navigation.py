"""멀티페이지 내비게이션: 8개 페이지가 모두 예외 없이 열리고, 핵심 숫자가 맞는 페이지에 나오는지 확인한다(시연 A·B 흐름)."""
import pytest

from tests._ui import PAGES, app_at, goto, md

TITLES = {"overview": "개요", "analysis": "고객·센터 분석", "simulator": "절감 시뮬레이터", "delay": "센터 지연·개선안",
          "global_ship": "글로벌 운송", "settlement": "정산 대조·검토 큐", "effect": "자동화 효과", "monthly": "월간 보고서"}
STATE = {"delay": {"delay_center": "C"}}  # 센터를 고른 상태로 연다


@pytest.mark.parametrize("page", PAGES)
def test_every_page_renders_with_one_title(page):
    at = app_at(page, **STATE.get(page, {}))
    assert [t.value for t in at.title] == [TITLES[page]]
    assert len(at.caption) >= 1  # 한 줄 목적 설명
    assert "이 화면 읽는 법" in [e.label for e in at.expander]  # 읽는 법 블록


def test_metric_values_may_wrap_not_truncate():
    """회귀: 좁은 칸에서 st.metric 값이 '11.2% → 1…'로 잘렸다. CSS 가 줄바꿈을 허용해야 한다(실제 폭은 브라우저에서 확인)."""
    from app import ui_common
    assert "stMetricValue" in ui_common.CSS and "text-overflow:clip" in ui_common.CSS


@pytest.mark.parametrize("page", PAGES)
def test_every_page_survives_no_data_filters(page):
    """회귀: 2026-10+C센터처럼 KPI 자료가 없어도 독립 페이지(글로벌·효과·보고서·정산)는 그대로 열린다. 필터 페이지는 빈 상태만 보인다."""
    at = app_at(page, month="2026-10", center="C", **STATE.get(page, {}))
    assert not at.exception
    assert [t.value for t in at.title] == [TITLES[page]]
    if page in ("overview", "analysis", "simulator"):
        assert any("자료 없음" in w.value for w in at.warning)


def test_independent_pages_show_content_when_kpi_is_empty():
    at = app_at("global_ship", month="2026-10", center="C")
    assert "+150,000원" in md(at) or any("+150,000원" in t.value.to_string() for t in at.table)
    goto(at, "settlement")
    assert "+100,000원" in md(at)
    goto(at, "monthly")
    assert any("숫자 가드 통과" in s.value for s in at.success)
    goto(at, "effect")
    assert any("아직 실측하지 않았습니다" in i.value for i in at.info)


def test_common_filters_enabled_only_on_filtered_pages():
    """회귀(브라우저에서 발견): 기본 페이지의 url_path 가 빈 문자열이라 개요에서 필터가 잠겨 있었다."""
    for page, enabled in (("overview", True), ("analysis", True), ("simulator", True), ("delay", True),
                          ("global_ship", False), ("settlement", False), ("effect", False), ("monthly", False)):
        at = app_at(page, **STATE.get(page, {}))
        sidebar_boxes = [s for s in at.sidebar.selectbox]
        assert [s.label for s in sidebar_boxes] == ["월", "센터", "고객"]
        assert all(s.disabled is (not enabled) for s in sidebar_boxes), page


def test_demo_a_numbers_by_page():
    t = md(app_at("overview"))
    for v in ("482", "428", "54", "11.2%", "-10.0%"):
        assert v in t
    sim = app_at("simulator")
    {n.label: n for n in sim.number_input}["인건비 절감률(%)"].set_value(10)
    {n.label: n for n in sim.number_input}["운송비 절감률(%)"].set_value(5)
    sim.run()
    assert [m.value for m in sim.metric] == ["24", "288", "78", "16.2%"]
    st = md(app_at("settlement"))
    assert "-100,000원" in st.replace("−", "-") and "+100,000원" in st


def test_demo_b_numbers_by_page():
    c = app_at("delay", delay_center="C")
    assert list(c.table[0].value["건수"]) == ["240", "165", "130", "80", "615"] and "420건" in md(c)
    s = c.table[2].value
    assert list(s["예상 정시율"]) == ["90.5%", "97.5%", "95.9%"] and list(s["부족 건수"]) == ["420", "0", "70"]
    g = app_at("global_ship")
    vals = {i: v for t in g.table for i, v in zip(t.value.index, t.value.get("금액", []))}
    assert vals["① 환율 효과 (환산 차이, 매출 EUR 기준)"] == "+150,000원"
    assert vals["② 대체편 추가 운임 (운송편 변경 비용)"] == "1,200,000원"


def test_approval_on_settlement_page_reaches_monthly_report():
    """회귀: 정산 페이지의 승인은 세션 복사본에만 있어 월간 보고서가 여전히 '승인 0'으로 셌다."""
    at = app_at("monthly")
    assert "미결 9, 승인 0" in md(at)
    goto(at, "settlement")
    at.text_input(key="stl_reason").set_value("계약 변경 합의 확인")
    next(b for b in at.button if b.label == "처리 기록").click().run()
    assert at.success
    goto(at, "monthly")
    assert "미결 8, 승인 1" in md(at)
