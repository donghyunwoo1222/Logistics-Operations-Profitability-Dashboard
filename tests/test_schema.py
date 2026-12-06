import sqlite3

import pytest

from app import db


@pytest.fixture
def conn():
    c = db.connect()
    db.init_schema(c)
    c.execute("INSERT INTO center VALUES ('A','A센터')")
    c.execute("INSERT INTO customer VALUES ('A','고객 A','A')")
    return c


def test_ops_composite_key_unique(conn):
    conn.execute("INSERT INTO monthly_ops VALUES ('2026-11','A','A',100,90)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO monthly_ops VALUES ('2026-11','A','A',200,190)")


@pytest.mark.parametrize("target,ontime", [(100, 101), (100, -1), (-1, 0)])
def test_ops_ontime_must_be_within_target(conn, target, ontime):
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO monthly_ops VALUES ('2026-11','A','A',?,?)", (target, ontime))


def test_ops_boundary_values_allowed(conn):
    conn.execute("INSERT INTO monthly_ops VALUES ('2026-10','A','A',100,100)")
    conn.execute("INSERT INTO monthly_ops VALUES ('2026-09','A','A',100,0)")


def _rate(conn, price, f, t="9999-12-31", service="outbound", direction="sales"):
    conn.execute("INSERT INTO contract_rate (contract_id,service,direction,unit,unit_price_krw,valid_from,valid_to)"
                 " VALUES ('C1',?,?,'EA',?,?,?)", (service, direction, price, f, t))


def test_rate_overlap_rejected_and_adjacent_allowed(conn):
    _rate(conn, 1100, "2026-01-01", "2026-10-31")
    _rate(conn, 1200, "2026-11-01")  # 하루도 안 겹치면 허용
    for f, t in [("2026-10-31", "2026-11-05"), ("2026-03-01", "2026-04-01"), ("2026-12-01", "9999-12-31")]:
        with pytest.raises(sqlite3.DatabaseError, match="중첩"):
            _rate(conn, 999, f, t)
    _rate(conn, 999, "2026-01-01", service="storage")  # 다른 서비스는 같은 기간이어도 허용
    _rate(conn, 999, "2026-01-01", direction="purchase")


def test_rate_update_into_overlap_rejected(conn):
    _rate(conn, 1100, "2026-01-01", "2026-10-31")
    _rate(conn, 1200, "2026-11-01")
    with pytest.raises(sqlite3.DatabaseError, match="중첩"):
        conn.execute("UPDATE contract_rate SET valid_from='2026-10-01' WHERE unit_price_krw=1200")


def test_rate_from_after_to_rejected(conn):
    with pytest.raises(sqlite3.IntegrityError):
        _rate(conn, 1, "2026-05-01", "2026-04-01")


LINE = dict(invoice_id="INV1", line_no=1, actual_id=None, direction="sales", service="outbound",
            unit="EA", billed_qty=10, billed_unit_price=1200, billed_amount_krw=12000)


def test_billing_duplicate_rejected_and_reinsert_is_idempotent(conn):
    assert db.insert_billing_line(conn, LINE) is True
    assert db.insert_billing_line(conn, LINE) is False  # 재입력: 오류 없이 무시
    assert conn.execute("SELECT COUNT(*) FROM billing_line").fetchone()[0] == 1
    with pytest.raises(sqlite3.IntegrityError):  # 일반 INSERT 는 거절
        conn.execute("INSERT INTO billing_line VALUES ('INV1',1,NULL,'sales','outbound','EA',1,1,1)")


def test_fx_rate_must_be_positive(conn):
    conn.execute("INSERT INTO fx_snapshot (snapshot_date,currency,rate_krw,amount_orig,amount_krw)"
                 " VALUES ('2026-11-30','EUR',1500.0,2000,3000000)")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO fx_snapshot (snapshot_date,currency,rate_krw,amount_orig,amount_krw)"
                     " VALUES ('2026-11-30','USD',0,1,0)")


def test_order_rules(conn):
    def ins(oid, actual, cancelled, cause, status):
        conn.execute("INSERT INTO orders VALUES (?,'A','A','2026-11-02','2026-11-02T12:00:00',?,?,?,'picking','day',?)",
                     (oid, actual, cancelled, cause, status))

    ins("O1", "2026-11-02T11:00:00", 0, None, "not_delayed")
    ins("O2", None, 1, None, "not_delayed")  # 취소 주문은 실제 출고 없음 허용
    with pytest.raises(sqlite3.IntegrityError):  # 취소 아닌데 출고시각 없음
        ins("O3", None, 0, None, "not_delayed")
    with pytest.raises(sqlite3.IntegrityError):  # 지연 원인과 상태 불일치
        ins("O4", "2026-11-02T13:00:00", 0, "picking", "not_delayed")
    with pytest.raises(sqlite3.IntegrityError):  # 없는 원인 코드
        ins("O5", "2026-11-02T13:00:00", 0, "weather", "confirmed")
    with pytest.raises(sqlite3.IntegrityError):  # 없는 센터(FK)
        conn.execute("INSERT INTO orders VALUES ('O6','Z','A','2026-11-02','x','y',0,NULL,'picking','day','not_delayed')")


def test_money_columns_are_integer():
    c = db.connect()
    db.init_schema(c)
    for t, col in [("monthly_ledger", "amount_krw"), ("contract_rate", "unit_price_krw"),
                   ("billing_line", "billed_amount_krw"), ("fx_snapshot", "amount_krw")]:
        types = {r["name"]: r["type"] for r in c.execute(f"PRAGMA table_info({t})")}
        assert types[col] == "INTEGER", (t, col)
