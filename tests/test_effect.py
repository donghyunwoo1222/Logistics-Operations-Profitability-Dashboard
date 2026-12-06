"""이슈 #31(AX-5) 계산 계층: 가정 기반 산식(손계산 일치), 입력 거절, 실측 함수 실제 실행.
실측 시간은 실행마다 달라지므로 범위로만 검증하고, 산식은 실측값을 고정 주입해 정확히 검증한다."""
import math

import pytest

from app import effect

FIXED = {  # 실측값을 흉내 낸 고정 입력(산식 검증용)
    "workload": {"ax1": 30.0, "ax2": 200, "ax3": 615},
    "auto_seconds": {"ax1": 36, "ax2": 18, "ax3": 72},
    "detection": {"planted": 7, "detected": 7, "rate": 1.0, "false_positives": []},
    "delays_processed": 615,
}


def _ok(r):
    assert r["status"] == "ok", r["reason"]
    return r["data"]


def test_default_assumptions_hand_calculation():
    d = _ok(effect.compute_effect(FIXED))
    # 손계산(기본 가정: 시급 25,000 / 운영비 50,000 / 5분·1분·4분)
    #  수작업 분: AX-1 30×5=150, AX-2 200×1=200, AX-3 615×4=2,460 → 합 2,810분 = 46.8333h
    #  자동 시간: 36초+18초+72초 = 126초 = 0.035h
    #  절감 시간: 2.5−0.01=2.49 / 3.33333−0.005=3.32833 / 41−0.02=40.98 → 합 46.79833h
    #  총 절감 = 46.79833×25,000 = 1,169,958.33원, 순 = −50,000 = 1,119,958.33원, 연 = ×12 = 13,439,500원
    m = {r["module"]: r for r in d["modules"]}
    assert [m[k]["manual_minutes"] for k in ("ax1", "ax2", "ax3")] == [150, 200, 2460]
    assert m["ax1"]["saved_hours"] == pytest.approx(2.49)
    assert m["ax3"]["saved_hours"] == pytest.approx(40.98)
    t = d["totals"]
    assert t["manual_hours"] == pytest.approx(2810 / 60)
    assert t["auto_hours"] == pytest.approx(0.035)
    assert t["saved_hours_month"] == pytest.approx(46.798333, abs=1e-5)
    assert t["gross_saving_krw_month"] == pytest.approx(1_169_958.33, abs=0.01)
    assert t["net_saving_krw_month"] == pytest.approx(1_119_958.33, abs=0.01)
    assert t["net_saving_krw_year"] == pytest.approx(13_439_500, abs=0.1)
    assert t["saved_hours_year"] == pytest.approx(46.798333 * 12, abs=1e-4)


def test_user_inputs_override_everything():
    # 손계산: 세 모듈 모두 60분, 자동 0초, 시급 20,000 → 3h×20,000 = 60,000 − 운영비 10,000 = 50,000 / 연 600,000
    inputs = {"wage_krw_per_hour": 20_000, "automation_cost_krw_month": 10_000,
              "modules": {"ax1": {"units_per_month": 10, "minutes_per_unit": 6},
                          "ax2": {"units_per_month": 120, "minutes_per_unit": 0.5},
                          "ax3": {"units_per_month": 30, "minutes_per_unit": 2}}}
    fixed = {**FIXED, "auto_seconds": {"ax1": 0, "ax2": 0, "ax3": 0}}
    d = _ok(effect.compute_effect(fixed, inputs))
    t = d["totals"]
    assert (t["saved_hours_month"], t["gross_saving_krw_month"], t["net_saving_krw_month"]) == (3, 60_000, 50_000)
    assert (t["net_saving_krw_year"], t["saved_hours_year"]) == (600_000, 36)
    assert {r["units_source"] for r in d["modules"]} == {"입력"}


def test_assumptions_and_measured_are_separate():
    d = _ok(effect.compute_effect(FIXED, {"wage_krw_per_hour": 30_000}))
    assert d["assumptions"]["wage_krw_per_hour"] == 30_000 and "auto_seconds" not in d["assumptions"]
    assert d["measured"]["auto_seconds"] == FIXED["auto_seconds"] and "wage_krw_per_hour" not in d["measured"]
    assert "가정" in d["disclaimer"] and "가상" in d["disclaimer"]
    assert effect.DEFAULT_ASSUMPTIONS["wage_krw_per_hour"] == 25_000  # 기본값을 계산이 바꾸지 않는다(복사본 사용)


def test_net_can_be_negative_when_cost_exceeds_saving():
    d = _ok(effect.compute_effect(FIXED, {"automation_cost_krw_month": 5_000_000}))
    assert d["totals"]["net_saving_krw_month"] < 0


@pytest.mark.parametrize("bad", [
    {"wage_krw_per_hour": 0}, {"wage_krw_per_hour": -1}, {"wage_krw_per_hour": True},
    {"wage_krw_per_hour": math.nan}, {"wage_krw_per_hour": "25000"}, {"wage_krw_per_hour": 10**9},
    {"automation_cost_krw_month": -1},
    {"modules": {"ax1": {"minutes_per_unit": 0}}}, {"modules": {"ax2": {"minutes_per_unit": -3}}},
    {"modules": {"ax3": {"units_per_month": -1}}}, {"modules": {"ax9": {"minutes_per_unit": 1}}},
    {"modules": {"ax1": {"label": "x"}}}, {"salary": 1},
])
def test_invalid_inputs_rejected(bad):
    r = effect.compute_effect(FIXED, bad)
    assert r["status"] == "invalid" and r["data"] is None and r["reason"]


def test_zero_units_and_zero_cost_allowed():
    d = _ok(effect.compute_effect(FIXED, {"automation_cost_krw_month": 0,
                                          "modules": {"ax3": {"units_per_month": 0}}}))
    assert d["modules"][2]["manual_minutes"] == 0


def test_run_effect_rejects_before_measuring(monkeypatch):
    monkeypatch.setattr(effect, "measure_automation", lambda *a, **k: pytest.fail("측정하면 안 된다"))
    assert effect.run_effect({"wage_krw_per_hour": 0})["status"] == "invalid"


@pytest.mark.parametrize("n", [0, 21, True, 1.5])
def test_measure_rejects_bad_repeats(n):
    with pytest.raises(ValueError):
        effect.measure_automation(n)


@pytest.fixture(scope="module")
def live():
    return effect.measure_automation(repeats=1)  # 월마감 CLI 를 실제로 실행한다


def test_measurement_really_ran(live):
    s = live["auto_seconds"]
    assert all(0 < s[k] < 120 for k in ("ax1", "ax2", "ax3")), s  # 범위만 검증(기계마다 다름)
    assert live["workload"]["ax3"] == live["delays_processed"] == 615  # C센터 지연 615건 전수 처리
    assert live["csv_rows"] > 0 and live["workload"]["ax1"] == live["csv_rows"] / 1000
    assert live["workload"]["ax2"] == live["detection"]["total_lines"] > 0
    assert live["quarantined_rows"] == 0  # 정상 샘플 CSV 는 격리 행이 없다


def test_detection_reuses_existing_results(live):
    dt = live["detection"]
    assert (dt["planted"], dt["detected"], dt["rate"]) == (7, 7, 1.0)  # 심어둔 오류 7건(결측 2·단위 2·중복 3)
    assert dt["false_positives"] == [] and dt["queued"] >= dt["detected"]


def test_method_and_environment_recorded(live):
    assert {"ax1", "ax2", "ax3", "repeats", "clock", "data"} <= set(live["method"])
    assert {"python", "os", "machine", "sqlite"} <= set(live["environment"])


def test_full_pipeline_with_live_measurement(live):
    d = _ok(effect.compute_effect(live))
    assert d["totals"]["saved_hours_month"] > 0 and d["delays_processed"] == 615
    assert d["modules"][2]["units"] == 615 and d["modules"][2]["units_source"] == "실측 건수"
