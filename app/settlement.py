"""정산 대조(AC-003, 이슈 #16). 읽기 전용: 어떤 테이블도 수정하지 않고 매출·손익 집계에도 더하지 않는다.

calc.py 연결 제안: `from app.settlement import reconcile_settlement`
적용일 규칙: valid_from <= 서비스 제공일 <= valid_to (양 끝 당일 포함, schema.sql 주석 기준).
허용 오차 0원. 차액 = 청구액 - (확정 물량 x 계약 단가).
"""
from __future__ import annotations

import sqlite3
from collections import defaultdict

from app.calc import month_error
from app.seed import PLANTED_ERRORS

CURRENCY = "KRW"  # 스키마에 통화 열이 없어 원화 고정(환율 대조는 P1 fx 이슈)
# 보류 사유 -> 심은 오류 종류
_PLANTED_KIND = {"no_contract_price": "missing_rate", "unit_mismatch": "unit_mismatch", "duplicate_billing": "duplicate"}


def _ok(data):
    return {"status": "ok", "data": data, "reason": None}


def find_rate(conn, contract_id, service, direction, service_date):
    """제공일에 유효한 계약 단가 행. 없으면 None. 겹침은 스키마 트리거가 막아 최대 1행."""
    return conn.execute(
        "SELECT * FROM contract_rate WHERE contract_id=? AND service=? AND direction=? "
        "AND valid_from<=? AND valid_to>=?", (contract_id, service, direction, service_date, service_date)).fetchone()


def reconcile_settlement(conn: sqlite3.Connection, month: str) -> dict:
    if err := month_error(month):
        return {"status": "invalid", "data": None, "reason": err}
    acts = conn.execute("SELECT * FROM service_actual WHERE substr(service_date,1,7)=?", (month,)).fetchall()
    if not acts:
        return {"status": "no_data", "data": None, "reason": f"{month} 서비스 실적 없음"}
    act_by_id = {a["actual_id"]: a for a in acts}
    lines = conn.execute(
        "SELECT * FROM billing_line WHERE actual_id IN (%s) ORDER BY rowid"  # 입력(삽입) 순서: 먼저 들어온 청구가 원본
        % ",".join("?" * len(act_by_id)), list(act_by_id)).fetchall()

    seen, results = set(), []
    for b in lines:
        a = act_by_id[b["actual_id"]]
        rate = find_rate(conn, a["contract_id"], a["service"], a["direction"], a["service_date"])
        r = {"line_id": f"{b['invoice_id']}#{b['line_no']}", "invoice_id": b["invoice_id"], "actual_id": a["actual_id"],
             "direction": a["direction"], "contract_id": a["contract_id"], "service": a["service"], "currency": CURRENCY,
             "service_date": a["service_date"], "confirmed_qty": a["qty"], "billed_amount_krw": b["billed_amount_krw"],
             "contract_unit_price": rate["unit_price_krw"] if rate else None,
             "expected_krw": None, "diff_krw": None, "verdict": None, "reason": None}
        if a["actual_id"] in seen:  # 같은 실적을 두 번째로 청구한 행(먼저 들어온 청구서가 원본)
            r.update(verdict="held", reason="duplicate_billing")
        elif (b["direction"], b["service"]) != (a["direction"], a["service"]):  # 청구서가 실적과 다른 종류로 청구됨
            r.update(verdict="held", reason="attribute_mismatch")
        elif rate is None:  # 금액을 추정하지 않는다
            r.update(verdict="held", reason="no_contract_price")
        elif b["unit"] != rate["unit"] or a["unit"] != rate["unit"]:
            r.update(verdict="held", reason="unit_mismatch")
        else:
            exp = a["qty"] * rate["unit_price_krw"]
            diff = b["billed_amount_krw"] - exp
            r.update(expected_krw=exp, diff_krw=diff,
                     verdict="matched" if diff == 0 else "mismatch",
                     reason=None if diff == 0 else ("under_billed" if diff < 0 else "over_billed"))
        seen.add(a["actual_id"])
        results.append(r)
    results = [r for _, r in sorted(zip(((b["invoice_id"], b["line_no"]) for b in lines), results), key=lambda x: x[0])]  # 표시는 청구서·행 번호순(원본 판단은 위에서 끝남)
    billed = {r["actual_id"] for r in results}  # 청구 누락: 실적은 있는데 청구행이 없다
    for a in acts:
        if a["actual_id"] not in billed:
            results.append({"line_id": f"(청구없음)#{a['actual_id']}", "invoice_id": None, "actual_id": a["actual_id"],
                            "direction": a["direction"], "contract_id": a["contract_id"], "service": a["service"],
                            "currency": CURRENCY, "service_date": a["service_date"], "confirmed_qty": a["qty"],
                            "billed_amount_krw": None, "contract_unit_price": None, "expected_krw": None,
                            "diff_krw": None, "verdict": "held", "reason": "no_billing"})

    groups = defaultdict(lambda: {"matched": 0, "mismatch": 0, "held": 0, "expected_krw": 0, "billed_krw": 0, "diff_krw": 0})
    for r in results:  # 월·방향(매출/매입)·거래처(계약)·서비스·통화별. 합계는 판정 가능한 행만(보류 제외)
        g = groups[(month, r["direction"], r["contract_id"], r["service"], r["currency"])]
        g[r["verdict"]] += 1
        if r["diff_krw"] is not None:
            g["expected_krw"] += r["expected_krw"]; g["billed_krw"] += r["billed_amount_krw"]; g["diff_krw"] += r["diff_krw"]

    mism = [r for r in results if r["verdict"] == "mismatch"]
    held = [r for r in results if r["verdict"] == "held"]
    return _ok({
        "matched": sum(r["verdict"] == "matched" for r in results),
        "mismatches": [{"line_id": r["line_id"], "diff_krw": r["diff_krw"], "kind": r["reason"], "direction": r["direction"],
                        "expected_krw": r["expected_krw"], "contract_unit_price": r["contract_unit_price"],
                        "service_date": r["service_date"], "evidence_id": r["actual_id"]} for r in mism],
        "held": [{"line_id": r["line_id"], "reason": r["reason"], "service_date": r["service_date"],
                  "evidence_id": r["actual_id"]} for r in held],
        "lines": results,
        "groups": [dict(zip(("month", "direction", "contract_id", "service", "currency"), k), **v)
                   for k, v in sorted(groups.items())],
        "detection": planted_detection(held, results)})


def planted_detection(held, lines):
    """심어둔 오류(seed.PLANTED_ERRORS) 대비 탐지율. 오탐 = 정답표에 없는데 보류된 행(심은 종류로 분류되는 사유만).

    정답표는 11월 가상 데이터에만 맞다. 정답표의 모든 행이 이 월 청구행에 있을 때만 answer_key_applies=True 이고,
    아니면 planted·detected·rate 는 None(0/7 로 보이지 않게) 이며 false_positives 는 빈 목록이다.
    """
    truth = {f"{inv}#{ln}": kind for inv, ln, kind in PLANTED_ERRORS}
    if not truth.keys() <= {r["line_id"] for r in lines}:
        return {"answer_key_applies": False, "planted": None, "detected": None, "rate": None, "false_positives": []}
    found = {h["line_id"]: _PLANTED_KIND[h["reason"]] for h in held if h["reason"] in _PLANTED_KIND}
    hit = sum(found.get(k) == v for k, v in truth.items())
    return {"answer_key_applies": True, "planted": len(truth), "detected": hit, "rate": hit / len(truth),
            "false_positives": sorted(k for k in found if k not in truth)}
