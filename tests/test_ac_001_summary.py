"""AC-001 (docs/AC.md): 11월 전체 손익 집계(이슈 #10)."""
import pytest

from app import calc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def test_nov_total_profit_and_margin(conn):
    r = calc.get_month_summary(conn, "2026-11", None, None)
    d = r["data"]
    assert r["status"] == "ok"
    assert (d["revenue"], d["opex"], d["operating_profit"]) == (482_000_000, 428_000_000, 54_000_000)
    assert d["cost"] == {"labor": 150_000_000, "transport": 180_000_000, "other": 98_000_000}
    assert round(d["margin"] * 100, 1) == 11.2


def test_nov_profit_vs_october(conn):
    d = calc.get_month_summary(conn, "2026-11", None, None)["data"]
    assert d["mom"]["available"] and d["mom"]["prev_profit"] == 60_000_000
    assert round(d["mom"]["profit_change"] * 100, 1) == -10.0
    assert round(d["mom"]["revenue_change"] * 100, 1) == 8.2


def test_customer_rows_sum_to_total(conn):
    d = calc.get_month_summary(conn, "2026-11")["data"]
    assert [(c["customer"], c["profit"]) for c in d["customers"]] == [
        ("A", 29_000_000), ("B", 26_000_000), ("C", 14_000_000), ("D", -15_000_000)]
    assert sum(c["profit"] for c in d["customers"]) == d["operating_profit"]


def test_old_month_total_only_and_first_month_has_no_mom(conn):
    r = calc.get_month_summary(conn, "2026-06")
    assert r["status"] == "ok" and r["data"]["cost"] is None and r["data"]["customers"] == []
    assert r["data"]["mom"]["available"] is False and r["data"]["mom"]["profit_change"] is None
    assert r["data"]["on_time"]["rate"] is None  # 분모 0 은 0% 가 아니라 None


def test_prev_profit_zero_hides_change_and_missing_month_is_no_data(conn):
    with conn:
        conn.execute("UPDATE monthly_ledger SET amount_krw=445_500_000 WHERE service_month='2026-10' AND item='opex'")
    d = calc.get_month_summary(conn, "2026-11")["data"]  # 10월 이익 0
    assert d["mom"]["available"] and d["mom"]["profit_change"] is None
    assert calc.get_month_summary(conn, "2026-12")["status"] == "no_data"


def test_bad_month_is_invalid(conn):
    assert calc.get_month_summary(conn, "11월")["status"] == "invalid"
