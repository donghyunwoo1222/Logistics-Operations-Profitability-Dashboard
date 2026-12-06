"""AC-002 (docs/AC.md): 센터 필터와 '자료 없음'(이슈 #10)."""
import pytest

from app import calc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def test_center_c_shows_only_c_and_d_with_905_percent(conn):
    d = calc.get_month_summary(conn, "2026-11", "C", None)["data"]
    assert {c["customer"] for c in d["customers"]} == {"C", "D"}
    assert (d["on_time"]["on_time"], d["on_time"]["total"]) == (5885, 6500)
    assert round(d["on_time"]["rate"] * 100, 1) == 90.5
    assert (d["revenue"], d["opex"], d["operating_profit"]) == (180_000_000, 181_000_000, -1_000_000)
    assert d["mom"]["available"] is False  # 10월 센터 C 자료가 없으니 증감률도 없다


def test_all_centers_on_time_963_percent(conn):
    d = calc.get_month_summary(conn, "2026-11", None, None)["data"]
    assert (d["on_time"]["on_time"], d["on_time"]["total"]) == (26009, 27000)
    assert round(d["on_time"]["rate"] * 100, 1) == 96.3


def test_customer_filter_and_mismatched_center(conn):
    d = calc.get_month_summary(conn, "2026-11", None, "D")["data"]
    assert d["operating_profit"] == -15_000_000 and [c["customer"] for c in d["customers"]] == ["D"]
    assert calc.get_month_summary(conn, "2026-11", "A", "D")["status"] == "no_data"


@pytest.mark.parametrize("month", ["2026-06", "2026-10"])
@pytest.mark.parametrize("kw", [{"center": "C"}, {"customer": "D"}, {"center": "A", "customer": "A"}])
def test_old_months_with_filter_are_explicit_no_data(conn, month, kw):
    r = calc.get_month_summary(conn, month, **kw)
    assert r["status"] == "no_data" and r["reason"] and r["data"] is None
