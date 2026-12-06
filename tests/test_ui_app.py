"""화면(AC-001·002·004·005) 검증: 개요·고객/센터 분석·시뮬레이터 페이지를 AppTest 로 열어 기대값을 확인한다."""
from tests._ui import app_at, goto, md


def test_overview_cards_chart_and_report():
    at = app_at("overview")
    t = md(at)
    for v in ("482", "428", "54", "11.2%", "96.3%", "26,009/27,000", "전월 대비 +8.2%", "전월 대비 -10.0%"):
        assert v in t
    assert "▼ 목표 미달" in t  # 96.3% < 97.0%: 색(클래스)과 텍스트 함께
    assert at.title[0].value == "개요"
    assert len(at.dataframe[0].value) == 6  # 차트 원값 표 6개월
    assert "운영비는 428으로 전월 대비 +11.0%" in t and "추가 확인 필요" in t  # 리포트
    assert any(c.value.startswith("범위: 2026-11") for c in at.caption)


def test_analysis_tables():
    at = app_at("analysis")
    assert at.title[0].value == "고객·센터 분석"
    centers, cust = at.dataframe[0].value, at.dataframe[1].value
    assert list(centers["정시 출고율"]) == ["98.0%", "98.4%", "90.5%"]
    assert list(centers["판정"]) == ["✔ 충족", "✔ 충족", "▼ 미달"]
    assert list(cust["고객"]) == ["D", "C", "A", "B"]  # 이익률 오름차순
    assert list(cust["이익률"]) == ["-21.4%", "12.7%", "17.1%", "19.7%"]
    assert cust["상태"].iloc[0] == "▼ 적자"


def test_center_c_filter_shows_customers_c_d():
    at = app_at("analysis", center="C")
    assert "90.5%" in md(at)
    assert sorted(at.dataframe[1].value["고객"]) == ["C", "D"]


def test_oct_center_c_is_no_data_with_reset():
    at = app_at("overview", month="2026-10", center="C")
    assert "자료 없음" in " ".join(w.value for w in at.warning)
    reset = [b for b in at.button if b.label == "필터 초기화" and not b.disabled]
    assert reset
    reset[-1].click().run()
    assert (at.session_state["month"], at.session_state["center"]) == ("2026-11", "전체")
    assert "482" in md(at)


def test_customer_drill_keeps_other_filters():
    at = app_at("analysis")
    next(b for b in at.button if b.label == "고객 D 상세 보기").click().run()
    assert at.session_state["customer"] == "D" and at.session_state["month"] == "2026-11"


def test_center_drill_opens_delay_page_with_same_center():
    at = app_at("analysis")
    next(b for b in at.button if b.label == "영남권 C 상세 보기").click().run()
    assert not at.exception
    assert at.session_state["center"] == "C" and at.session_state["delay_center"] == "C"
    assert at.session_state["month"] == "2026-11"
    assert at.title[0].value == "센터 지연·개선안" and "615건" in md(at)


def test_filters_persist_across_pages():
    at = app_at("overview", center="C", customer="D")
    for page in ("analysis", "simulator", "global_ship", "overview"):
        goto(at, page)
        assert (at.session_state["center"], at.session_state["customer"], at.session_state["month"]) == ("C", "D", "2026-11")


def test_simulator_values_and_reset_on_filter_change():
    at = app_at("simulator")
    ins = {n.label: n for n in at.number_input}
    assert all(n.value == 0 for n in ins.values())  # 초기 0/0/0
    ins["인건비 절감률(%)"].set_value(10)
    ins["운송비 절감률(%)"].set_value(5)
    at.run()
    assert [m.value for m in at.metric] == ["24", "288", "78", "16.2%"]
    at.session_state["center"] = "C"  # 필터 변경 → 절감률 0
    at.run()
    assert all(n.value == 0 for n in at.number_input)
    assert not at.exception


def test_simulator_does_not_change_actuals():
    at = app_at("simulator")
    {n.label: n for n in at.number_input}["인건비 절감률(%)"].set_value(20)
    at.run()
    assert "54" in md(at) and "11.2%" in md(at)  # KPI 는 확정 실적 그대로


def test_simulator_howto_uses_real_values():
    at = app_at("simulator")
    t = md(at)
    for v in ("인건비 150", "운송비 180", "기타 98", "운영비 428", "0~20 사이 정수"):
        assert v in t
    ins = {n.label: n for n in at.number_input}
    ins["인건비 절감률(%)"].set_value(10)
    ins["운송비 절감률(%)"].set_value(5)
    at.run()
    t = md(at)
    assert "월 절감 24 → 영업이익 54 + 24 = 78" in t and "11.2% → 16.2%" in t
