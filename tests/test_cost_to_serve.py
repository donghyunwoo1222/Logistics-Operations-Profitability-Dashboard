"""고객별 주문당 원가(cost-to-serve). 기대값은 seed 원장·출고 건수로 손계산한 값(원 단위 반올림)."""
import pytest

from app import calc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _by(r):
    return {x["customer"]: x for x in r["data"]["customers"]}


def test_per_order_values_match_ledger_divided_by_orders(conn):
    r = calc.get_cost_to_serve(conn, "2026-11")
    assert r["status"] == "ok"
    c = _by(r)
    # D: 매출 70,000,000 / 2,900건, 운영비 85,000,000 / 2,900건
    assert (c["D"]["orders"], c["D"]["revenue_per_order"], c["D"]["opex_per_order"], c["D"]["profit_per_order"]) == (2900, 24138, 29310, -5172)
    assert c["D"]["cost_per_order"] == {"labor": 11379, "transport": 13793, "other": 4138}
    assert (c["C"]["revenue_per_order"], c["C"]["opex_per_order"]) == (30556, 26667)
    assert (c["A"]["orders"], c["B"]["orders"]) == (12000, 8500)
    # 회사(필터 고객 합계): 482,000,000 / 27,000건, 이익 54,000,000 / 27,000건
    assert r["data"]["company"] == {"orders": 27000, "revenue_per_order": 17852, "opex_per_order": 15852, "profit_per_order": 2000}


def test_sorted_by_profit_per_order_with_loss_customer_first(conn):
    assert [x["customer"] for x in calc.get_cost_to_serve(conn, "2026-11")["data"]["customers"]] == ["D", "A", "B", "C"]


def test_gap_to_center_average_splits_price_side_and_cost_side(conn):
    c = _by(calc.get_cost_to_serve(conn, "2026-11"))
    # 영남권 C 센터 평균: 매출 180,000,000 / 6,500건 = 27,692, 운영비 181,000,000 / 6,500건 = 27,846
    assert c["D"]["center_avg"] == {"revenue_per_order": 27692, "opex_per_order": 27846}
    assert (c["D"]["gap_revenue"], c["D"]["gap_opex"]) == (-3554, 1464)
    assert (c["A"]["gap_revenue"], c["A"]["gap_opex"]) == (0, 0)  # 센터에 고객이 하나면 평균과 같다


def test_center_filter_keeps_center_average_over_all_its_customers(conn):
    r = calc.get_cost_to_serve(conn, "2026-11", center="C", customer="D")
    assert [x["customer"] for x in r["data"]["customers"]] == ["D"]
    assert r["data"]["customers"][0]["center_avg"] == {"revenue_per_order": 27692, "opex_per_order": 27846}


def test_all_totals_month_and_bad_inputs(conn):
    assert calc.get_cost_to_serve(conn, "2026-10")["status"] == "no_data"  # 6~10월은 회사 합계만 있다
    assert calc.get_cost_to_serve(conn, "2026-11", center="Z")["status"] == "no_data"
    assert calc.get_cost_to_serve(conn, "2026-13")["status"] == "invalid"


def test_customer_without_orders_shows_none_and_does_not_skew_company(conn):
    conn.execute("INSERT INTO customer VALUES ('E', '고객 E', 'A')")
    conn.execute("INSERT INTO monthly_ledger VALUES ('2026-11', 'E', 'revenue', 9000000)")
    c = _by(r := calc.get_cost_to_serve(conn, "2026-11"))
    # 운영 실적 행이 없으면 0건이 아니라 '자료 없음'(None)
    assert c["E"]["orders"] is None and c["E"]["revenue_per_order"] is None and c["E"]["gap_revenue"] is None
    assert c["A"]["center_avg"]["revenue_per_order"] == 14167  # 건수 없는 E 매출이 센터 A 평균 분자에 섞이지 않는다
    assert [x["customer"] for x in r["data"]["customers"]][-1] == "E"  # 값 없는 고객은 맨 뒤
    assert r["data"]["company"]["revenue_per_order"] == 17852  # E 매출이 분자에 섞이지 않는다


def test_repricing_for_loss_customer_at_target_margin(conn):
    r = calc.get_repricing(conn, "2026-11", "D", 10)
    assert r["status"] == "ok"
    d = r["data"]
    # 반올림은 총액에서 한 번만. 운영비 8,500만 ÷ 2,900건 = 29,310.3 → 올림 29,311(이 단가면 확실히 손익분기)
    # 목표 10% = 8,500만 ÷ 0.9 ÷ 2,900 = 32,567.05 → 32,568. 월 부족 = 32,568 × 2,900 − 매출 7,000만 = 24,447,200
    assert (d["breakeven_price"], d["target_price"], d["price_gap"], d["monthly_revenue_gap"]) == (29311, 32568, 8430, 24_447_200)
    # 단가 그대로면 운영비 총액이 7,000만 × 0.9 = 6,300만 이하여야 한다 → 주문당 21,724, 월 2,200만 초과
    assert (d["max_cost_at_current_price"], d["cost_gap"], d["monthly_cost_gap"]) == (21724, 7586, 22_000_000)
    assert d["target_price"] * 2900 * 0.9 >= 85_000_000  # 목표 단가로 실제 목표 이익률이 나온다


def test_repricing_profitable_customer_has_no_gap_and_bad_inputs(conn):
    d = calc.get_repricing(conn, "2026-11", "C", 10)["data"]  # C: 30,556 받고 26,667 든다 → 목표 단가 29,630 < 현재
    assert d["target_price"] == 29630 and d["price_gap"] == 0 and d["monthly_revenue_gap"] == 0 and d["cost_gap"] == 0
    assert calc.get_repricing(conn, "2026-11", "D", 100)["status"] == "invalid"
    assert calc.get_repricing(conn, "2026-11", "Z", 10)["status"] == "no_data"
    assert calc.get_repricing(conn, "2026-10", "D", 10)["status"] == "no_data"


def test_rounding_is_symmetric_for_losses():
    assert calc._per(5, 2) == 3 and calc._per(-5, 2) == -3 and calc._per(4, 3) == 1 and calc._per(-4, 3) == -1


def test_analysis_page_shows_cost_to_serve_tab():
    from tests._ui import app_at
    at = app_at("analysis")
    assert any(t.label == "주문당 원가" for t in at.tabs)
    text = " ".join(df.value.to_string() for df in at.dataframe)
    assert "24,138" in text and "29,310" in text and "-5,172" in text
    page = " ".join(m.value for m in at.markdown)
    assert "32,568" in page and "24,447,200원" in page  # 기본 = 적자 고객 D, 목표 10%
