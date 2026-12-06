"""효과 측정 화면(#31): AppTest 로 effect.py 결과와의 일치, 즉시 재계산, 거절 메시지, 가정/실측 구분 표시를 확인한다."""
import pytest
from streamlit.testing.v1 import AppTest

from app import effect

FAKE = {  # 실측 대신 쓰는 고정 값(화면이 계산을 복제하지 않고 effect 결과를 그대로 보여 주는지 비교용)
    "workload": {"ax1": 27.018, "ax2": 14, "ax3": 615},
    "auto_seconds": {"ax1": 0.85, "ax2": 0.002, "ax3": 0.06},
    "detection": {"planted": 7, "detected": 7, "rate": 1.0, "false_positives": [], "queued": 9, "total_lines": 14},
    "delays_processed": 615, "csv_rows": 27018, "quarantined_rows": 0,
    "method": {"ax1": "CLI", "ax2": "build_queue 3회 중앙값", "ax3": "process 3회 중앙값", "repeats": 3,
               "clock": "time.perf_counter", "data": "가상"},
    "environment": {"python": "3.x", "os": "test-os", "machine": "x", "sqlite": "3.x"},
}


def _app():
    from app import ui_effect
    ui_effect.render_effect(None)


def _run(measured=FAKE):
    at = AppTest.from_function(_app, default_timeout=60)
    if measured is not None:
        at.session_state["effect_measured"] = measured
    return at.run()


def _text(at):
    return " ".join(m.value for m in at.markdown)


def _num(at, key):
    return next(n for n in at.number_input if n.key == key)


def test_default_matches_effect_module():
    at = _run()
    assert not at.exception
    t = effect.compute_effect(FAKE, None)["data"]["totals"]
    s = _text(at)
    assert f"{t['saved_hours_month']:,.1f}시간" in s
    assert f"{t['net_saving_krw_month']:,.0f}원" in s and f"{t['net_saving_krw_year']:,.0f}원" in s
    assert "7/7건" in s and "615건" in s and "오탐 0건" in s


def test_changing_assumption_recalculates():
    at = _run()
    _num(at, "fx_wage").set_value(50_000.0).run()
    t = effect.compute_effect(FAKE, {"wage_krw_per_hour": 50_000.0})["data"]["totals"]
    assert f"{t['net_saving_krw_month']:,.0f}원" in _text(at)
    assert not at.error


@pytest.mark.parametrize("key,bad", [("fx_wage", 0.0), ("fx_wage", -5.0), ("fx_min_ax3", 0.0), ("fx_min_ax1", -1.0)])
def test_out_of_range_rejected_with_message(key, bad):
    at = _run()
    _num(at, key).set_value(bad).run()
    assert not at.exception
    assert at.error and "입력을 확인해 주세요" in at.error[0].value
    # 거절돼도 기본 가정 결과를 계속 보여 준다
    t = effect.compute_effect(FAKE, None)["data"]["totals"]
    assert f"{t['net_saving_krw_month']:,.0f}원" in _text(at)


def test_assumption_and_measured_labelled():
    s = _text(_run())
    assert "✎ 가정" in s and "⏱ 실측" in s and "가상 데이터 기준 추정이며 실제 현업 효과가 아닙니다" in s
    assert any("측정 방식·환경" in e.label for e in _run().expander)


def test_not_measured_yet_shows_empty_state_not_numbers():
    at = _run(None)
    assert not at.exception and any("아직 실측하지 않았습니다" in i.value for i in at.info)
    assert "월 절감 시간" not in _text(at)


def test_run_button_measures_for_real():
    at = _run(None)
    next(b for b in at.button if b.key == "fx_run").click().run()
    assert not at.exception
    m = at.session_state["effect_measured"]
    t = effect.compute_effect(m, None)["data"]["totals"]
    assert f"{t['saved_hours_month']:,.1f}시간" in _text(at)
    assert "7/7건" in _text(at) and "615건" in _text(at)
