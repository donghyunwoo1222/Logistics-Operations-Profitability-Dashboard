import pytest

from app import db, seed


def _fresh():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture(scope="module")
def conn():
    return _fresh()


def _agg(conn, where="1=1"):
    r = conn.execute(f"SELECT COUNT(*) n, SUM(actual_ship_ts <= cutoff_ts) ok FROM orders WHERE cancelled=0 AND {where}").fetchone()
    return r["n"], r["ok"]


def test_order_totals_by_center_and_customer(conn):
    assert _agg(conn) == (27000, 26009)
    assert _agg(conn, "center_id='A'") == (12000, 11760)
    assert _agg(conn, "center_id='B'") == (8500, 8364)
    assert _agg(conn, "center_id='C'") == (6500, 5885)
    assert _agg(conn, "customer_id='C'") == (3600, 3384)
    assert _agg(conn, "customer_id='D'") == (2900, 2501)


def test_monthly_ops_matches_orders(conn):
    rows = {(r[0], r[1]): (r[2], r[3]) for r in conn.execute(
        "SELECT center_id, customer_id, target_cnt, ontime_cnt FROM monthly_ops WHERE service_month='2026-11'")}
    assert rows == {("A", "A"): (12000, 11760), ("B", "B"): (8500, 8364),
                    ("C", "C"): (3600, 3384), ("C", "D"): (2900, 2501)}


def test_c_center_delay_causes(conn):
    causes = dict(conn.execute("SELECT delay_cause, COUNT(*) FROM orders WHERE center_id='C' AND delay_cause IS NOT NULL"
                               " GROUP BY delay_cause").fetchall())
    assert causes == {"picking": 240, "packing": 165, "dispatch": 130, "unknown": 80}
    # 지연 = 마감 초과, 원인 있는 주문만 지연(주문당 원인 1개)
    assert conn.execute("SELECT COUNT(*) FROM orders WHERE (actual_ship_ts > cutoff_ts) <> (delay_cause IS NOT NULL)").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM orders WHERE center_id='C' AND customer_id='C' AND delay_cause IS NOT NULL").fetchone()[0] == 216
    assert conn.execute("SELECT COUNT(*) FROM orders WHERE delay_cause='unknown' AND cause_status<>'unconfirmed'").fetchone()[0] == 0


def test_ledger(conn):
    def total(item, month="2026-11"):
        return conn.execute("SELECT SUM(amount_krw) FROM monthly_ledger WHERE service_month=? AND item=?", (month, item)).fetchone()[0]
    M = 1_000_000
    assert (total("revenue"), total("labor"), total("transport"), total("other")) == (482 * M, 150 * M, 180 * M, 98 * M)
    assert total("labor") + total("transport") + total("other") == 428 * M
    assert conn.execute("SELECT amount_krw FROM monthly_ledger WHERE scope='D' AND item='revenue'").fetchone()[0] == 70 * M
    for month, (rev, opex) in seed.OLD_LEDGER.items():
        assert (total("revenue", month), total("opex", month)) == (int(rev * M), int(opex * M))
    # 6~10월은 고객별 세부가 없다
    assert conn.execute("SELECT COUNT(*) FROM monthly_ledger WHERE service_month<'2026-11' AND scope<>'ALL'").fetchone()[0] == 0


def test_settlement_base_cases(conn):
    q = lambda inv: conn.execute("SELECT billed_qty, billed_unit_price, billed_amount_krw FROM billing_line WHERE invoice_id=? AND line_no=1", (inv,)).fetchone()
    assert tuple(q("INV-S-202611")) == (10000, 1200, 11_900_000)
    assert tuple(q("INV-P-202611")) == (1000, 2500, 2_600_000)


def test_planted_errors_match_answer_key(conn):
    found = []
    # 단가 누락: 청구일에 유효한 계약 단가가 없다
    found += [("missing_rate", r[0], r[1]) for r in conn.execute("""
        SELECT b.invoice_id, b.line_no FROM billing_line b JOIN service_actual a USING(actual_id)
        WHERE NOT EXISTS (SELECT 1 FROM contract_rate r WHERE r.contract_id=a.contract_id AND r.service=b.service
          AND r.direction=b.direction AND a.service_date BETWEEN r.valid_from AND r.valid_to)""")]
    # 단위 불일치: 청구 단위 != 계약 단위
    found += [("unit_mismatch", r[0], r[1]) for r in conn.execute("""
        SELECT b.invoice_id, b.line_no FROM billing_line b JOIN service_actual a USING(actual_id)
        JOIN contract_rate r ON r.contract_id=a.contract_id AND r.service=b.service AND r.direction=b.direction
          AND a.service_date BETWEEN r.valid_from AND r.valid_to
        WHERE b.unit <> r.unit""")]
    # 중복 청구: 같은 실적을 두 번 이상 청구 — 나중 청구서(invoice_id 큰 쪽)를 중복으로 본다
    found += [("duplicate", r[0], r[1]) for r in conn.execute("""
        SELECT b.invoice_id, b.line_no FROM billing_line b
        WHERE EXISTS (SELECT 1 FROM billing_line o WHERE o.actual_id=b.actual_id AND o.invoice_id < b.invoice_id)""")]
    assert sorted(found) == sorted((t, i, n) for i, n, t in seed.PLANTED_ERRORS)
    for kind, n in seed.PLANTED_COUNTS.items():
        assert sum(1 for f in found if f[0] == kind) == n


def test_settlement_not_in_ops_totals(conn):
    # 정산 예제(10,000건)는 주문·실적 합계에 섞이지 않는다
    assert conn.execute("SELECT SUM(target_cnt) FROM monthly_ops").fetchone()[0] == 27000


def _dump(c):
    return {t: c.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in seed._TABLES}


def test_deterministic_and_idempotent():
    a, b = _fresh(), _fresh()
    assert [tuple(r) for r in a.execute("SELECT * FROM orders ORDER BY order_id")] == \
           [tuple(r) for r in b.execute("SELECT * FROM orders ORDER BY order_id")]
    seed.seed(a)  # 같은 DB 에 두 번째 실행해도 같다
    assert {t: [tuple(r) for r in rows] for t, rows in _dump(a).items()} == \
           {t: [tuple(r) for r in rows] for t, rows in _dump(b).items()}
    assert a.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 27000
