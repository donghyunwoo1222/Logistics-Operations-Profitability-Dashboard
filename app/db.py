"""SQLite 연결과 스키마 적용. 모든 데이터는 가상이다."""
import sqlite3
from pathlib import Path

SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(path=":memory:"):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite 는 연결마다 켜야 FK 가 작동한다
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    have = {r["name"] for r in conn.execute("PRAGMA table_info(audit_log)")}
    for col in ("target", "before_state", "after_state", "reason"):  # 옛 DB 호환: 없는 열만 추가
        if col not in have:
            conn.execute(f"ALTER TABLE audit_log ADD COLUMN {col} TEXT")


def insert_billing_line(conn, row):
    """같은 (invoice_id, line_no) 재입력은 무시한다. 새로 들어갔으면 True."""
    cols = ("invoice_id", "line_no", "actual_id", "direction", "service", "unit",
            "billed_qty", "billed_unit_price", "billed_amount_krw")
    cur = conn.execute(
        f"INSERT INTO billing_line ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
        "ON CONFLICT(invoice_id, line_no) DO NOTHING",
        [row[c] for c in cols],
    )
    return cur.rowcount == 1
