"""AC-003 (docs/AC.md): 정산 대조. 이슈 #16."""
import pytest

from app import db, seed
from app.settlement import reconcile_settlement

M = "2026-11"


def _fresh():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture()
def conn():
    return _fresh()


def _data(c, month=M):
    r = reconcile_settlement(c, month)
    assert r["status"] == "ok"
    return r["data"]


def _line(d, line_id):
    return next(x for x in d["lines"] if x["line_id"] == line_id)


def test_sales_under_billed(conn):
    m = {x["line_id"]: x for x in _data(conn)["mismatches"]}["INV-S-202611#1"]
    assert (m["diff_krw"], m["kind"], m["expected_krw"]) == (-100_000, "under_billed", 12_000_000)
    assert m["contract_unit_price"] == 1200 and m["service_date"] == "2026-11-30" and m["evidence_id"] == "ACT-S-BASE"


def test_purchase_over_billed(conn):
    m = {x["line_id"]: x for x in _data(conn)["mismatches"]}["INV-P-202611#1"]
    assert (m["diff_krw"], m["kind"], m["expected_krw"], m["direction"]) == (100_000, "over_billed", 2_500_000, "purchase")


def test_seed_counts(conn):
    d = _data(conn)
    assert len(d["mismatches"]) == 2
    assert d["matched"] == 5  # N1~N5 정상 행(재청구 3건은 중복 보류)
    assert len(d["held"]) == 7


def test_planted_errors_all_detected(conn):
    det = _data(conn)["detection"]
    assert (det["planted"], det["detected"], det["rate"]) == (7, 7, 1.0)
    assert det["false_positives"] == []  # 오탐 0
    assert det["detected"] == sum(seed.PLANTED_COUNTS.values())


def test_held_reasons_and_no_guess(conn):
    d = _data(conn)
    reasons = {h["line_id"]: h["reason"] for h in d["held"]}
    assert reasons["INV-S-202611#7"] == reasons["INV-S-202611#8"] == "no_contract_price"
    assert reasons["INV-S-202611#9"] == reasons["INV-S-202611#10"] == "unit_mismatch"
    assert {reasons[f"INV-S-202611-R#{i}"] for i in (1, 2, 3)} == {"duplicate_billing"}
    for h in d["held"]:  # 보류 행은 기대액·차액을 만들지 않는다
        r = _line(d, h["line_id"])
        assert r["expected_krw"] is None and r["diff_krw"] is None


def test_groups_split_direction_service(conn):
    g = {(x["direction"], x["service"]): x for x in _data(conn)["groups"]}
    assert g[("sales", "outbound")]["currency"] == "KRW"
    assert g[("purchase", "transport")]["diff_krw"] == 100_000
    assert g[("sales", "outbound")]["diff_krw"] == -100_000  # 정상 행 차액 0, 기본 행 -100,000
    assert g[("sales", "storage")]["held"] == 2 and g[("sales", "storage")]["billed_krw"] == 0


def test_reimport_idempotent(conn):
    def snap():
        return conn.execute("SELECT COUNT(*), SUM(billed_amount_krw) FROM billing_line").fetchone()[:]
    before, res = snap(), _data(conn)
    for row in conn.execute("SELECT * FROM billing_line").fetchall():
        assert db.insert_billing_line(conn, row) is False
    assert snap() == before
    assert _data(conn) == res  # 대조는 읽기 전용이라 결과도 같다


def test_reconcile_does_not_change_ledger(conn):
    tables = ["billing_line", "service_actual", "contract_rate", "monthly_ledger"]
    q = lambda: [conn.execute(f"SELECT * FROM {t} ORDER BY 1,2").fetchall() for t in tables]
    before = [[tuple(r) for r in t] for t in q()]
    _data(conn)
    assert [[tuple(r) for r in t] for t in q()] == before


def test_invalid_and_no_data(conn):
    assert reconcile_settlement(conn, "2026-13")["status"] == "invalid"
    assert reconcile_settlement(conn, "2026-12")["status"] == "no_data"


def _boundary_db():
    """단가 1000(~11-14, 종료일 당일 포함), 2000(11-15~): 제공일별로 청구."""
    c = db.connect(); db.init_schema(c)
    c.execute("INSERT INTO contract_rate (contract_id,service,direction,unit,unit_price_krw,valid_from,valid_to)"
              " VALUES ('C','svc','sales','EA',1000,'2026-11-05','2026-11-14')")
    c.execute("INSERT INTO contract_rate (contract_id,service,direction,unit,unit_price_krw,valid_from,valid_to)"
              " VALUES ('C','svc','sales','EA',2000,'2026-11-15','9999-12-31')")
    for i, day in enumerate(["2026-11-04", "2026-11-05", "2026-11-14", "2026-11-15"], 1):
        c.execute("INSERT INTO service_actual VALUES (?,?,?,?,?,?,?)", (f"A{i}", "C", "svc", "sales", day, "EA", 10))
    return c


@pytest.mark.parametrize("i,price", [(2, 1000), (3, 1000), (4, 2000)])
def test_effective_date_boundaries_inclusive(i, price):
    c = _boundary_db()
    c.execute("INSERT INTO billing_line VALUES ('I',?,?, 'sales','svc','EA',10,NULL,?)", (i, f"A{i}", 10 * price))
    r = _line(_data(c), f"I#{i}")
    assert (r["contract_unit_price"], r["verdict"]) == (price, "matched")  # 시작일·종료일 당일은 해당 버전


def test_before_first_valid_from_is_held():
    c = _boundary_db()  # 11-04 는 어떤 버전에도 속하지 않는다
    c.execute("INSERT INTO billing_line VALUES ('I',1,'A1','sales','svc','EA',10,NULL,10000)")
    r = _line(_data(c), "I#1")
    assert (r["verdict"], r["reason"]) == ("held", "no_contract_price")


def test_missing_billing_is_held_not_matched():
    c = _boundary_db()  # 청구행 없음
    d = _data(c)
    assert d["matched"] == 0 and {h["reason"] for h in d["held"]} == {"no_billing"} and len(d["held"]) == 4
