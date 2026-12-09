"""월간 보고서의 보류 사유 설명은 실제 held 행의 사유에서 만든다(청구 누락 포함)."""
from app import db, seed
from app.monthly_report import build

M = "2026-11"


def _report(extra_unbilled: bool) -> str:
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    if extra_unbilled:  # 실적은 있는데 청구행이 없는 1건
        a = c.execute("SELECT * FROM service_actual WHERE substr(service_date,1,7)=? LIMIT 1", (M,)).fetchone()
        c.execute("INSERT INTO service_actual VALUES (?,?,?,?,?,?,?)",
                  ("ACT-NOBILL", a["contract_id"], a["service"], a["direction"], a["service_date"], a["unit"], 1))
    return build(c, M)["markdown"]


def _hold_line(md: str) -> str:
    return next(l for l in md.splitlines() if l.startswith("- 보류는"))


def test_no_billing_reason_is_named_when_present():
    assert "청구 누락" in _hold_line(_report(True))


def test_no_billing_reason_absent_when_none():
    line = _hold_line(_report(False))
    assert "청구 누락" not in line
    assert "계약 단가 없음·단위 불일치·중복 청구 의심" in line  # 11월 기존 문장 유지
