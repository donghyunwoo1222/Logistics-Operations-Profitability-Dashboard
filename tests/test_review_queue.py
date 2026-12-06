"""이슈 #17: 정산 검토 큐와 추가 전용 감사 로그."""
import sqlite3

import pytest

from app import db, review_queue as rq, seed

MONTH = "2026-11"
PLANTED = {f"{inv}#{ln}": kind for inv, ln, kind in seed.PLANTED_ERRORS}
_DATA = ["billing_line", "service_actual", "contract_rate", "monthly_ledger", "orders", "monthly_ops"]


@pytest.fixture()
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def _items(c):
    return {i["line_id"]: i for i in rq.build_queue(c, MONTH)["data"]["items"]}


def test_planted_errors_all_reach_queue_and_matched_lines_do_not(conn):
    d = rq.build_queue(conn, MONTH)["data"]
    ids = {i["line_id"] for i in d["items"]}
    assert set(PLANTED) <= ids and len(PLANTED) == 7  # 7/7
    kinds = {PLANTED[i["line_id"]]: 0 for i in d["items"] if i["line_id"] in PLANTED}
    for i in d["items"]:
        if i["line_id"] in PLANTED:
            kinds[PLANTED[i["line_id"]]] += 1
    assert kinds == {"missing_rate": 2, "unit_mismatch": 2, "duplicate": 3}
    # 큐의 나머지 2건은 AC-003 의 차액 불일치(매출 -100,000 / 매입 +100,000). 오탐이 아니다.
    extra = {i["line_id"]: i["diff_krw"] for i in d["items"] if i["line_id"] not in PLANTED}
    assert extra == {"INV-S-202611#1": -100_000, "INV-P-202611#1": 100_000}
    # 일치 건은 큐에 없다: 전체 14 = 큐 9 + 일치 5
    assert d["summary"]["total"] == 14 and d["summary"]["queued"] == 9 and d["summary"]["matched"] == 5
    assert all(i["state"] == "pending" for i in d["items"])
    assert not ids & {f"INV-S-202611#{n}" for n in (2, 3, 4, 5, 6)}
    assert d["detection"]["detected"] == 7 and d["detection"]["false_positives"] == []


def test_decide_writes_audit_row_and_leaves_billing_untouched(conn):
    snap = lambda: {t: [tuple(r) for r in conn.execute(f"SELECT * FROM {t} ORDER BY 1,2")] for t in _DATA}
    before = snap()
    r = rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "  김검토 ", "계약 변경 합의 확인")
    assert r["status"] == "ok" and (r["data"]["before"], r["data"]["after"]) == ("pending", "approved")
    assert snap() == before  # 원 청구·기대액·원장은 그대로
    e = rq.audit_entries(conn, "INV-S-202611#1")
    assert len(e) == 1
    assert (e[0]["actor"], e[0]["action"], e[0]["before_state"], e[0]["after_state"], e[0]["reason"]) == \
           ("김검토", "review.approve", "pending", "approved", "계약 변경 합의 확인")
    assert e[0]["ts"].startswith("20") and "T" in e[0]["ts"]  # 언제(ISO 시각)
    it = _items(conn)["INV-S-202611#1"]
    assert (it["state"], it["decided_by"]) == ("approved", "김검토")
    assert it["diff_krw"] == -100_000  # 승인해도 차액 표시는 그대로


def test_history_chain_and_summary(conn):
    rq.decide(conn, MONTH, "INV-S-202611-R#1", "hold", "A", "증빙 대기")
    rq.decide(conn, MONTH, "INV-S-202611-R#1", "reject", "B", "중복 청구 확정")
    e = rq.audit_entries(conn, "INV-S-202611-R#1")
    assert [(x["actor"], x["before_state"], x["after_state"]) for x in e] == \
           [("A", "pending", "on_hold"), ("B", "on_hold", "rejected")]
    s = rq.build_queue(conn, MONTH)["data"]["summary"]
    assert (s["pending"], s["on_hold"], s["rejected"], s["approved"]) == (8, 0, 1, 0)


def test_invalid_decisions_write_nothing(conn):
    n = lambda: conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    n0 = n()
    bad = [(MONTH, "INV-S-202611#2", "approve", "x", ""),   # 일치 건은 큐에 없다
           (MONTH, "NOPE#1", "approve", "x", ""),
           (MONTH, "INV-S-202611#1", "approve", "  ", ""),  # 처리자 없음
           (MONTH, "INV-S-202611#1", "hold", "x", " "),     # 보류는 사유 필수
           (MONTH, "INV-S-202611#1", "reject", "x", ""),
           (MONTH, "INV-S-202611#1", "delete", "x", "r"),
           ("2026-13", "INV-S-202611#1", "approve", "x", "")]
    assert [rq.decide(conn, *b)["status"] for b in bad] == ["invalid"] * 7
    rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "x")
    assert rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "x")["status"] == "invalid"  # 같은 상태 반복
    assert n() == n0 + 1


def test_audit_log_is_append_only(conn):
    rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "김검토")
    n = conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
    for sql in ("UPDATE audit_log SET actor='위조'", "UPDATE audit_log SET reason='x' WHERE log_id=2",
                "DELETE FROM audit_log", "DELETE FROM audit_log WHERE log_id=2"):
        with pytest.raises(sqlite3.IntegrityError, match="추가 전용"):
            conn.execute(sql)
    assert conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0] == n
    assert conn.execute("SELECT actor FROM audit_log WHERE log_id=2").fetchone()[0] == "김검토"
    conn.execute("INSERT INTO audit_log (ts,actor,action) VALUES ('t','a','x')")  # 추가는 된다


def test_reseed_keeps_audit_log(conn):
    rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "김검토")
    seed.seed(conn)  # seed 는 데이터만 다시 만들고 감사 로그는 건드리지 못한다
    assert len(rq.audit_entries(conn, "INV-S-202611#1")) == 1
    assert conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='seed'").fetchone()[0] == 1


def test_decision_goes_stale_when_underlying_line_changes(conn):
    rq.decide(conn, MONTH, "INV-S-202611#1", "approve", "김검토")
    with conn:  # 청구액이 바뀌어 차액이 달라지면 옛 승인은 효력이 없다
        conn.execute("UPDATE billing_line SET billed_amount_krw=11_000_000 WHERE invoice_id='INV-S-202611' AND line_no=1")
    it = _items(conn)["INV-S-202611#1"]
    assert (it["state"], it["stale"], it["diff_krw"]) == ("pending", True, -1_000_000)


def test_init_schema_upgrades_old_audit_log_table():
    c = db.connect()
    c.execute("CREATE TABLE audit_log (log_id INTEGER PRIMARY KEY, ts TEXT NOT NULL, actor TEXT NOT NULL, "
              "action TEXT NOT NULL, detail TEXT)")  # 옛 모양
    c.execute("INSERT INTO audit_log (ts,actor,action,detail) VALUES ('t','old','x','y')")
    db.init_schema(c)
    db.init_schema(c)  # 두 번 해도 안전
    cols = {r["name"] for r in c.execute("PRAGMA table_info(audit_log)")}
    assert {"target", "before_state", "after_state", "reason"} <= cols
    assert c.execute("SELECT actor, target FROM audit_log").fetchone()[:] == ("old", None)
    with pytest.raises(sqlite3.IntegrityError):
        c.execute("DELETE FROM audit_log")
