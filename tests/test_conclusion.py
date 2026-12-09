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


def test_conclusion_line_nov_company(conn):
    line = U.conclusion_line(_d(conn, "2026-11"))
    assert line.startswith("결론:")
    for s in ("영업이익 54백만원", "전월 대비 -10.0%", "정시 출고율 96.3%", "목표 97% 미달", "적자 고객 D"):
        assert s in line
    assert "단정하지 않" in line  # 원인을 단정하지 않는다


def test_conclusion_line_follows_the_selected_scope(conn):
    c = U.conclusion_line(_d(conn, "2026-11", center="C"))
    assert "정시 출고율 90.5%" in c and "적자 고객 D" in c
    a = U.conclusion_line(_d(conn, "2026-11", center="A"))
    assert "충족" in a and "적자" not in a  # 충족·적자 없음이면 그 문구가 나오지 않는다


def test_conclusion_line_company_only_month_has_no_detail_claims(conn):
    line = U.conclusion_line(_d(conn, "2026-10"))
    assert "영업이익 60백만원" in line
    assert "정시 출고율" not in line and "적자 고객" not in line  # 없는 자료를 지어내지 않는다


def test_conclusion_numbers_come_from_calc(conn):
    d = _d(conn, "2026-11")
    line = U.conclusion_line(d)
    assert U.fm(d["operating_profit"]) in line and U.pct(d["on_time"]["rate"]) in line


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
