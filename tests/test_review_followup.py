"""2차 리뷰 후속(R11·R16): 확정 환율·대체편 운임·견적은 calc 창구 값, 목표 정시율은 한 곳(delay.TARGET_RATE_PCT)에서만 정한다."""
from streamlit.testing.v1 import AppTest

from app import calc, db, delay, monthly_report, report, seed
from tests import _ui
from tests.test_ui_global import ni, ti

SID = seed.GLOBAL_SHIPMENT_ID


def _conn(rate=None):
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    if rate is not None:  # 확정 환율이 소수인 경우(예: 1,500.4원)
        c.execute("UPDATE fx_snapshot SET rate_krw=?", (rate,))
    return c


def _txt(a):
    parts = [m.value for m in a.markdown] + [c.value for c in a.caption] + [e.value for e in a.error]
    parts += [t.value.to_string() for t in a.table] + [d.value.to_string() for d in a.dataframe]
    return " ".join(parts)


# --- R11 -------------------------------------------------------------------------------

def _global_app():
    from app import ui_global
    from tests.test_review_followup import _conn
    ui_global.render_global(_conn(1500.4))


def test_r11_screen_shows_confirmed_fractional_rate_unrounded():
    a = AppTest.from_function(_global_app, default_timeout=60).run()
    assert not a.exception
    t = _txt(a)
    assert "3,000,800원" in t and "+149,200원" in t   # 2,000 EUR x 1,500.4 / 1,575 시나리오와의 차이
    assert "3,000,000원" not in t
    assert "1,500.4" in t


def test_r11_facade_exposes_confirmed_rate_freight_and_quote():
    c = _conn(1500.4)
    r = calc.shipment_fx(c, SID, 1575)["data"]
    assert (r["confirmed_rate"], r["base_krw"], r["fx_effect_krw"], r["freight_change_cost_krw"]) == (1500.4, 3_000_800, 149_200, 1_200_000)
    assert r["base_is_assumption"] is False
    s = calc.shipment_fx(c, SID, 1575, base_rate=1500)["data"]  # 편집한 기준 환율은 가정으로 표시
    assert (s["base_krw"], s["fx_effect_krw"], s["base_is_assumption"]) == (3_000_000, 150_000, True)
    assert calc.shipment_alternatives(c, SID)["data"]["chosen_extra_freight_krw"] == 1_200_000
    q = calc.quote_estimate(10_000, 900, 500, 5000, 1_000_000, 20)["data"]
    assert (q["cost_krw"], q["price_krw"], q["profit_krw"]) == (12_500_000, 15_625_000, 3_125_000)
    assert calc.quote_estimate(10_000, 900, 500, 5000, 1_000_000, 100)["status"] == "invalid"


def _default_app():
    from app import ui_global
    from tests.test_review_followup import _conn
    ui_global.render_global(_conn())


def test_r11_default_numbers_and_editable_base_labelled_assumption():
    a = AppTest.from_function(_default_app, default_timeout=60).run()
    t = _txt(a)
    for s in ("+150,000원", "1,200,000원", "1,562.5만원", "확정 환율"):
        assert s in t
    ti(a, "gl_base").set_value("1400").run()
    t = _txt(a)
    assert "가정 기준 환율 1,400" in t and "+350,000원" in t
    assert "3,000,000원" in t  # 확정 환율 환산은 가정과 따로 계속 보인다


# --- R16 -------------------------------------------------------------------------------

def test_r16_calc_fields_follow_target_constant(monkeypatch):
    c = _conn()
    d = calc.get_month_summary(c, "2026-11")["data"]
    assert d["on_time"]["target_rate"] == 0.97 and d["on_time"]["meets_target"] is False
    assert d["mom"]["opex_change"] is not None
    monkeypatch.setattr(delay, "TARGET_RATE_PCT", 90)
    d = calc.get_month_summary(c, "2026-11")["data"]
    assert d["on_time"]["target_rate"] == 0.9 and d["on_time"]["meets_target"] is True
    cd = calc.get_center_delay(c, "2026-11", "C")["data"]
    assert cd["target_rate"] == 0.9 and cd["meets_target"] is True and cd["gap_to_target"] == 0
    sc = calc.compare_scenarios(c, "2026-11", "C", [{"name": "A", "extra_on_time": 10, "monthly_cost_krw": 1}])["data"]
    assert sc["baseline"]["meets_target"] is True and sc["results"][0]["extra_on_time"] == 10


def test_r16_reports_follow_target_constant(monkeypatch):
    c = _conn()
    assert "97.0%" in " ".join(report.report_lines(report.build_report(c, "2026-11")))
    monkeypatch.setattr(delay, "TARGET_RATE_PCT", 98)
    lines = " ".join(report.report_lines(report.build_report(c, "2026-11")))
    assert "98.0%" in lines and "97.0%" not in lines
    md = monthly_report.build(c, "2026-11")["markdown"]
    assert "목표 98.0%" in md and "97.0%" not in md
    monkeypatch.setattr(delay, "TARGET_RATE_PCT", 90)
    md = monthly_report.build(c, "2026-11")["markdown"]
    assert "목표 90.0%" in md and "미달" not in md.split("센터별 정시 출고율")[1].split("##")[0]
    assert "목표(90.0%) 충족" in " ".join(report.report_lines(report.build_report(c, "2026-11")))


def test_r16_screens_follow_target_constant(monkeypatch):
    monkeypatch.setattr(delay, "TARGET_RATE_PCT", 98)
    t = _txt(_ui.app_at("overview"))
    assert "98.0%" in t and "97.0%" not in t
    t = _txt(_ui.app_at("analysis"))
    assert "목표 98.0%" in t and "97.0%" not in t
    t = _txt(_ui.app_at("delay", delay_center="C"))
    assert "목표 98%" in t and "97%" not in t


def test_r16_baseline_row_meets_target_when_baseline_already_meets(monkeypatch):
    monkeypatch.setattr(delay, "TARGET_RATE_PCT", 90)  # 센터 C 정시 90.5% 는 이미 목표 이상
    a = _ui.app_at("delay", delay_center="C")
    tab = next(t.value for t in a.table if "기준" in list(t.value.index))
    assert tab.loc["기준", "목표 90% 달성"] == "✔ 달성" and tab.loc["기준", "부족 건수"] == "0"
    assert "✔ 목표 충족" in _txt(a)
