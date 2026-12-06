"""글로벌 가상 운송 1건(#24, #25): 3일 지연 도출, 환율 효과와 변경 비용 분리, 확정값 불변.
대상 모듈: app/global_ship.py. 같은 대상의 기존 테스트 파일 없음(환율 단독 계산은 test_ac_006_quote_fx.py)."""
import hashlib

import pytest

from app import calc, db, global_ship as g, seed

SID = seed.GLOBAL_SHIPMENT_ID


@pytest.fixture
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def digest(c):
    return hashlib.sha256("\n".join(c.iterdump()).encode()).hexdigest()


def test_delay_derived_from_dates(conn):
    d = g.delay_status(conn, SID)["data"]
    assert d["dep_delay_days"] == 3 and d["expected_arr"] == "2026-11-26"
    assert d["is_late"] and d["late_days"] == 2
    conn.execute("UPDATE shipment SET actual_dep='2026-11-21'")  # 날짜를 바꾸면 지연 일수가 따라간다
    d = g.delay_status(conn, SID)["data"]
    assert d["dep_delay_days"] == 1 and not d["is_late"]


def test_compare_alternatives(conn):
    r = g.compare_alternatives(conn, SID)["data"]
    assert r["original"]["meets_due"] is False
    (alt,) = r["alternates"]
    assert (alt["extra_freight_krw"], alt["days_saved"], alt["meets_due"]) == (1_200_000, 2, True)


def test_fx_effect_and_freight_are_separate(conn):
    d = g.fx_split(conn, SID, 1575)["data"]
    assert (d["base_krw"], d["scenario_krw"]) == (3_000_000, 3_150_000)
    assert d["fx_effect_krw"] == 150_000 and d["freight_change_cost_krw"] == 1_200_000
    assert d["net_profit_impact_krw"] == 150_000 - 1_200_000
    assert (d["currency"], d["base_date"], d["base_rate"]) == ("EUR", "2026-11-20", 1500)
    assert g.fx_split(conn, SID, 1575, "cost")["data"]["fx_effect_krw"] == -150_000


def test_reuses_calc_fx_effect(conn, monkeypatch):
    monkeypatch.setattr(calc, "fx_effect", lambda *a: calc.invalid("sentinel"))
    assert g.fx_split(conn, SID, 1575)["reason"] == "sentinel"


@pytest.mark.parametrize("rate", [None, 0, -1500])
def test_bad_scenario_rate_rejected_and_data_kept(conn, rate):
    before = digest(conn)
    assert g.fx_split(conn, SID, rate)["status"] == "invalid"
    assert digest(conn) == before


def test_missing_base_rate_rejected(conn):
    conn.execute("UPDATE shipment SET revenue_fx_id=NULL")
    before = digest(conn)
    assert g.fx_split(conn, SID, 1575)["status"] == "invalid"
    assert digest(conn) == before


def test_scenarios_do_not_change_confirmed_values(conn):
    summary = calc.get_month_summary(conn, "2026-11")["data"]
    before = digest(conn)
    for rate in (1400, 1575, 1700, 0):
        for kind in ("revenue", "cost"):
            g.fx_split(conn, SID, rate, kind)
    g.compare_alternatives(conn, SID)
    g.get_shipment(conn, SID)
    assert digest(conn) == before
    row = conn.execute("SELECT rate_krw, amount_krw FROM fx_snapshot").fetchone()
    assert (row[0], row[1]) == (1500, 3_000_000)
    assert calc.get_month_summary(conn, "2026-11")["data"] == summary


def test_global_case_not_in_november_totals(conn):
    s = calc.get_month_summary(conn, "2026-11")["data"]
    assert s["revenue"] == 482_000_000 and s["operating_profit"] == 54_000_000


def test_seed_idempotent_and_assumptions_listed(conn):
    seed.seed(conn)
    assert conn.execute("SELECT COUNT(*) FROM shipment").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM notification").fetchone()[0] == 4
    d = g.get_shipment(conn, SID)["data"]
    assert {a["item"] for a in d["assumptions"]} >= {"due_date", "extra_freight_krw", "notification_times"}


def test_unknown_shipment_is_no_data(conn):
    assert g.fx_split(conn, "NOPE", 1575)["status"] == "no_data"
    assert g.delay_status(conn, "NOPE")["status"] == "no_data"
