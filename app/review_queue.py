"""정산 검토 큐와 감사 로그(이슈 #17). 큐는 저장하지 않고 정산 대조 결과에서 매번 계산한다.

- 큐 = reconcile_settlement 결과 중 불일치(mismatch)·보류(held)만. 일치(matched) 건은 올리지 않는다.
- 처리 상태(대기/승인/보류/반려)는 감사 로그(audit_log, 추가 전용)의 가장 최근 처리 행에서 읽는다.
  그래서 승인해도 청구·기대액 테이블은 건드리지 않고(이 모듈은 audit_log 에만 INSERT), 이력은 지워지지 않는다.
- 처리 뒤에 같은 건의 판정(사유·차액·근거 실적·확정 수량·계약 단가·기대액·청구액 중 하나라도)이 바뀌면 옛 승인은 효력이 없고
  다시 '대기'가 된다(stale). 목록과 승인 기록이 같은 지문 함수(_fp)를 쓴다.
상태 이름: 대조 판정의 'held'(보류 사유)와 헷갈리지 않게 큐 처리 상태의 보류는 on_hold 로 쓴다.
반환은 CONTRACT 의 envelope({"status","data","reason"}).
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from app.calc import invalid, ok
from app.settlement import reconcile_settlement

ACTIONS = {"approve": "approved", "hold": "on_hold", "reject": "rejected"}  # 처리 → 이후 상태
NEED_REASON = ("hold", "reject")  # 승인은 사유 생략 가능, 보류·반려는 사유 필수


def _fp(r) -> str:
    """판정 지문. 목록 계산과 승인 기록이 같은 함수를 쓴다. 근거(실적 id·확정 수량·계약 단가)와 금액까지 넣어,
    사유·차액이 같아도 근거가 바뀌면 옛 승인이 효력을 잃게 한다. r 은 reconcile_settlement 의 lines 항목."""
    keys = ("reason", "diff_krw", "actual_id", "confirmed_qty", "contract_unit_price", "expected_krw", "billed_amount_krw")
    return "|".join(str(r[k]) for k in keys)


def _decisions(conn) -> dict:
    """대상(line_id)별 가장 최근 처리 행."""
    return {r["target"]: r for r in conn.execute(
        "SELECT * FROM audit_log WHERE action LIKE 'review.%' ORDER BY log_id")}


def build_queue(conn: sqlite3.Connection, month: str) -> dict:
    """data: {summary: {total, matched, queued, pending, approved, on_hold, rejected, review_ratio}, items: [...], detection}"""
    return _build(conn, month)[0]


def _build(conn, month):
    """(envelope, {line_id: 판정 지문}). 승인 기록(decide)이 목록과 같은 지문을 쓰도록 함께 돌려준다."""
    rec = reconcile_settlement(conn, month)
    if rec["status"] != "ok":
        return rec, {}
    lines, last = rec["data"]["lines"], _decisions(conn)
    items, fps = [], {}
    for r in lines:
        if r["verdict"] == "matched":
            continue
        d, state, stale = last.get(r["line_id"]), "pending", False
        fps[r["line_id"]] = _fp(r)
        if d is not None:
            if json.loads(d["detail"] or "{}").get("fp") == fps[r["line_id"]]:
                state = d["after_state"]
            else:
                stale = True
        items.append({k: r[k] for k in ("line_id", "direction", "contract_id", "service", "service_date", "diff_krw",
                                        "expected_krw", "billed_amount_krw", "contract_unit_price")}
                     | {"kind": r["reason"], "verdict": r["verdict"], "evidence_id": r["actual_id"], "state": state,
                        "decided_by": d["actor"] if state != "pending" else None,
                        "decided_at": d["ts"] if state != "pending" else None, "stale": stale})
    cnt = {s: sum(i["state"] == s for i in items) for s in ("pending", *ACTIONS.values())}
    return ok({"summary": {"total": len(lines), "matched": len(lines) - len(items), "queued": len(items), **cnt,
                           "review_ratio": len(items) / len(lines)},
               "items": items, "detection": rec["data"]["detection"]}), fps


def decide(conn: sqlite3.Connection, month: str, line_id: str, action: str, actor: str, reason: str = "") -> dict:
    """큐의 한 건을 승인(approve)·보류(hold)·반려(reject). 감사 로그 한 행을 추가하는 것이 유일한 쓰기."""
    actor, reason = (actor or "").strip(), (reason or "").strip()
    if action not in ACTIONS:
        return invalid(f"action 은 {'/'.join(ACTIONS)} 중 하나")
    if not actor:
        return invalid("처리자(actor)가 필요하다")
    if action in NEED_REASON and not reason:
        return invalid("보류·반려는 사유가 필요하다")
    q, fps = _build(conn, month)
    if q["status"] != "ok":
        return q
    item = next((i for i in q["data"]["items"] if i["line_id"] == line_id), None)
    if item is None:
        return invalid(f"{line_id}: 검토 큐에 없는 건(일치 건이거나 존재하지 않음)")
    before, after = item["state"], ACTIONS[action]
    if before == after:
        return invalid(f"{line_id}: 이미 {after} 상태")
    with conn:
        cur = conn.execute(
            "INSERT INTO audit_log (ts,actor,action,detail,target,before_state,after_state,reason) VALUES (?,?,?,?,?,?,?,?)",
            (datetime.now().isoformat(timespec="seconds"), actor, f"review.{action}",
             json.dumps({"month": month, "fp": fps[line_id]}), line_id, before, after, reason))
    return ok({"line_id": line_id, "before": before, "after": after, "log_id": cur.lastrowid})


def audit_entries(conn: sqlite3.Connection, target: str | None = None) -> list[dict]:
    """감사 로그 조회(오래된 순). target 이 있으면 그 건의 이력만."""
    q, args = "SELECT * FROM audit_log" + (" WHERE target=?" if target else "") + " ORDER BY log_id", ([target] if target else [])
    return [dict(r) for r in conn.execute(q, args)]
