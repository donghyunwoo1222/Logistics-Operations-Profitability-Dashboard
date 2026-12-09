"""'결론 한 줄'과 개요의 시연 흐름: 문장 속 숫자·판정은 calc 결과에서만 나오고, 선택한 월·범위를 따라간다."""
import pytest

from app import calc, db, seed
from app import ui_common as U
from tests._ui import app_at, goto, md

M = 1_000_000
STEPS = ("문제 발견", "센터·고객 좁히기", "원인 보기", "개선안 비교", "정산 확인")


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _d(conn, month, center=None, customer=None):
    return calc.get_month_summary(conn, month, center, customer)["data"]


def _sc(month, center=None, customer=None):
    return U.Scope(month, center, customer)


def test_conclusion_line_nov_company(conn):
    line = U.conclusion_line(_d(conn, "2026-11"), _sc("2026-11"))
    assert line.startswith("결론:") and "2026-11 센터 전체·고객 전체 기준" in line  # 월과 범위를 밝힌다
    for s in ("영업이익 54백만원", "전월 대비 -10.0%", "정시 출고율 96.3%", "목표 97% 미달", "적자 고객 D"):
        assert s in line
    assert "단정하지 않" in line  # 원인을 단정하지 않는다


def test_conclusion_line_follows_the_selected_scope(conn):
    c = U.conclusion_line(_d(conn, "2026-11", center="C"), _sc("2026-11", "C"))
    assert "영남권 C" in c and "정시 출고율 90.5%" in c and "적자 고객 D" in c
    a = U.conclusion_line(_d(conn, "2026-11", center="A"), _sc("2026-11", "A"))
    assert "충족" in a and "적자" not in a  # 충족·적자 없음이면 그 문구가 나오지 않는다


def test_conclusion_line_company_only_month_exact_sentence(conn):
    line = U.conclusion_line(_d(conn, "2026-10"), _sc("2026-10"))
    assert line == ("결론: 2026-10 센터 전체·고객 전체 기준 영업이익 60백만원(전월 대비 -7.7%). "
                    "원인은 단정하지 않고 아래에서 좁혀 봅니다.")  # 없는 자료(정시율·적자 고객)는 말하지 않는다


def test_conclusion_numbers_come_from_calc(conn):
    d = _d(conn, "2026-11")
    line = U.conclusion_line(d, _sc("2026-11"))
    assert U.fm(d["operating_profit"]) in line and U.pct(d["on_time"]["rate"]) in line


def test_delay_conclusion_when_target_met_and_unknown_cause():
    from app import ui_center
    d = {"on_time_rate": 0.98, "target_rate": 0.97, "meets_target": True, "gap_to_target": 0, "delay_count": 10,
         "top_cause": {"cause": "never_seen", "count": 10}, "tied": [], "unknown_count": 0}
    s = ui_center.delay_conclusion("A센터", d, "2026-11")
    assert "충족" in s and "부족" not in s and "never_seen" in s and "2026-11" in s  # 모르는 원인도 죽지 않는다


def test_settlement_counts_add_up(conn):
    from app import settlement
    d = settlement.reconcile_settlement(conn, "2026-11")["data"]
    assert d["matched"] + len(d["mismatches"]) + len(d["held"]) == len(d["lines"])


# --- 화면 ---------------------------------------------------------------------------

def test_overview_has_conclusion_and_demo_flow():
    at = app_at("overview")
    t = md(at)
    assert "결론:" in t and "영업이익 54백만원" in t
    assert "시연 흐름" in t and all(s in t for s in STEPS)


def test_overview_conclusion_follows_month():
    t = md(app_at("overview", month="2026-10"))
    assert "결론:" in t and "영업이익 60백만원" in t and "정시 출고율 96.3%" not in t


def test_analysis_has_conclusion():
    assert "결론:" in md(app_at("analysis")) and "적자 고객 D" in md(app_at("analysis"))


def test_delay_conclusion_uses_calc_numbers():
    at = app_at("delay")
    at.selectbox(key="delay_center").select("C").run()
    t = md(at)
    assert "결론:" in t and "90.5%" in t and "420건" in t and "615건" in t and "피킹" in t
    assert "단정하지 않" in t


def test_settlement_conclusion():
    t = md(app_at("settlement"))
    assert "결론:" in t and "불일치" in t and "보류" in t


# --- 리뷰 1회차 반영 ------------------------------------------------------------------

def test_delay_conclusion_does_not_call_unknown_a_cause():
    from app import ui_center
    d = {"on_time_rate": 0.9, "target_rate": 0.97, "meets_target": False, "gap_to_target": 70, "delay_count": 100,
         "top_cause": None, "tied": [], "unknown_count": 100}
    s = ui_center.delay_conclusion("C센터", d, "2026-11")
    assert "최다 원인" not in s and "원인 미확인 100건" in s
    d.update(top_cause={"cause": "picking_wait", "count": 40}, unknown_count=60)
    s = ui_center.delay_conclusion("C센터", d, "2026-11")
    assert "'피킹 대기'(40건)" in s and "원인 미확인 60건" in s


def test_settlement_conclusion_counts_compared_rows_not_invoice_rows():
    from app import ui_settlement
    d = {"lines": [0] * 15, "matched": 10, "mismatches": [0] * 2, "held": [0] * 3}
    s = ui_settlement.settlement_conclusion("2026-11", d)
    assert "대조 15행" in s and "청구 15행" not in s and "일치 10건" in s and "불일치 2건" in s and "보류 3건" in s


def test_demo_step_destinations():
    dest = {t: p for t, _, p in U.DEMO_STEPS}
    assert dest["개선안 비교"] == ("views/delay.py", "센터 지연 화면의 개선안 A/B 탭")  # A/B 탭은 센터 지연 화면에 있다
    assert dest["정산 확인"][0] == "views/settlement.py" and dest["문제 발견"] is None


def test_delay_conclusion_ignores_zero_count_buckets_like_real_calc():
    from app import ui_center
    d = {"on_time_rate": 0.9, "target_rate": 0.97, "meets_target": False, "gap_to_target": 70, "delay_count": 615,
         "top_cause": None, "tied": [], "unknown_count": 615}  # calc 가 0건·unknown 을 이미 걸러 준다
    s = ui_center.delay_conclusion("C센터", d, "2026-11")
    assert "피킹" not in s and "최다" not in s and "원인 미확인 615건" in s


def test_delay_conclusion_reads_only_calc_fields_and_states_tie():
    from app import ui_center
    d = {"on_time_rate": 0.9, "target_rate": 0.97, "meets_target": False, "gap_to_target": 70, "delay_count": 100,
         "top_cause": {"cause": "picking_wait", "count": 40}, "tied": ["picking_wait", "packing_wait"], "unknown_count": 20}
    s = ui_center.delay_conclusion("C센터", d, "2026-11")  # causes 키가 없어도 문장이 만들어진다
    assert "'피킹 대기'·'포장 대기'(각 40건, 동률)" in s and "원인 미확인 20건" in s and "단정하지 않" in s
    assert "원인 중" not in s
