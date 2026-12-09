"""지연 주문 판정과 원인 분류(이슈 #19, AC-007, AX-AC-3). 규칙은 docs/DELAY_RULES.md.

- 지연 = 취소가 아니고 (마감시각 이후 출고 OR 미출고). 마감시각과 같은 시각 출고는 정시(<=).
- 원인은 주문당 하나. 공정 기록이 확인된 건(confirmed)만 그 공정의 원인으로, 나머지는 'unknown' 으로 둔다.
  seed 의 delay_cause 컬럼은 정답표로만 테스트에서 대조하고, 분류는 process·cause_status 로 한다.
- 건수는 전부 orders 에서 센다. 읽기 전용.
주의: calc.py 가 이 모듈을 쓸 때는 순환을 피하려고 함수 안에서 import 한다(여기서 app.calc 를 top-level import).
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

from app.calc import invalid, month_error, no_data, ok

TARGET_RATE_PCT = 97  # 목표 정시 출고율 %: 이 상수 하나가 목표의 단일 기준. 정수로 두어 부동소수 올림 오차를 피한다
CAUSES = ("picking_wait", "packing_wait", "dispatch_delay", "unknown")
CAUSE_LABEL_KO = {"picking_wait": "피킹 대기", "packing_wait": "포장 대기",
                  "dispatch_delay": "배차 지연", "unknown": "원인 미확인"}
PROCESS_CAUSE = {"picking": "picking_wait", "packing": "packing_wait", "dispatch": "dispatch_delay"}
STATUSES = ("not_delayed", "confirmed", "unconfirmed")


def is_delayed(cutoff_ts: str, actual_ship_ts: str | None, cancelled: bool = False) -> bool:
    if cancelled:
        return False
    return actual_ship_ts is None or datetime.fromisoformat(actual_ship_ts) > datetime.fromisoformat(cutoff_ts)


def delay_minutes(cutoff_ts: str, actual_ship_ts: str) -> int:
    """마감 이후 지난 분(올림). 1초만 늦어도 1분. 정시면 0."""
    secs = (datetime.fromisoformat(actual_ship_ts) - datetime.fromisoformat(cutoff_ts)).total_seconds()
    return max(0, -int(-secs // 60))


def target_rate() -> float:
    return TARGET_RATE_PCT / 100


def target_on_time(total: int) -> int:
    return -(-total * TARGET_RATE_PCT // 100)  # ceil(total * 목표율), 정수 올림나눗셈


def meets_target(on_time: int, total: int) -> bool:
    return on_time * 100 >= TARGET_RATE_PCT * total  # 반올림 전 정수 비교


def _cause(process: str, cause_status: str) -> str:
    return PROCESS_CAUSE[process] if cause_status == "confirmed" and process in PROCESS_CAUSE else "unknown"


def classify_delay(order: dict) -> dict:
    """지연 주문 1건 → data {cause}. 근거 없는 원인은 붙이지 않고 unknown.

    order: {order_id, process, shift, cause_status}. cause_status 'not_delayed' 는 지연 주문이 아니라 invalid.
    """
    if not isinstance(order, dict) or order.get("process") not in PROCESS_CAUSE or order.get("cause_status") not in STATUSES:
        return invalid("order 에 process(picking/packing/dispatch)와 cause_status 가 필요하다")
    if order["cause_status"] == "not_delayed":
        return invalid("지연 주문이 아니다(cause_status=not_delayed)")
    return ok({"cause": _cause(order["process"], order["cause_status"])})


def _check(month, center):
    if err := month_error(month):
        return invalid(err)
    if not isinstance(center, str) or not center:
        return invalid("center 코드가 필요하다")
    return None


def _orders(conn: sqlite3.Connection, month: str, center: str):
    return conn.execute(
        "SELECT order_id, customer_id, cutoff_ts, actual_ship_ts, shift, process, cause_status FROM orders "
        "WHERE substr(planned_ship_date,1,7)=? AND center_id=? AND cancelled=0 ORDER BY order_id", (month, center)).fetchall()


def delayed_orders(conn: sqlite3.Connection, month: str, center: str) -> list[dict]:
    """지연 주문 목록(주 원인 포함). 미출고는 delay_minutes None. 월 형식은 호출자가 검증."""
    out = []
    for r in _orders(conn, month, center):
        if is_delayed(r["cutoff_ts"], r["actual_ship_ts"]):
            d = dict(r)
            d["cause"] = _cause(r["process"], r["cause_status"])  # not_delayed 로 기록된 지각 건도 근거 없으니 unknown
            d["delay_minutes"] = delay_minutes(r["cutoff_ts"], r["actual_ship_ts"]) if r["actual_ship_ts"] else None
            out.append(d)
    return out


def get_center_delay(conn: sqlite3.Connection, month: str, center: str) -> dict:
    """센터 지연 현황(CONTRACT 4.2). 대상 = 비취소 주문, 정시 = 지연이 아닌 주문. causes 합계 == delay_count 는 구조적으로 보장."""
    bad = _check(month, center)
    if bad:
        return bad
    rows = _orders(conn, month, center)
    if not rows:
        return no_data(f"{month} 센터 {center} 주문 자료 없음")
    late = [r for r in rows if is_delayed(r["cutoff_ts"], r["actual_ship_ts"])]
    total, on_time = len(rows), len(rows) - len(late)
    counts = dict.fromkeys(CAUSES, 0)
    for r in late:
        counts[_cause(r["process"], r["cause_status"])] += 1
    tgt = target_on_time(total)
    known = [(c, counts[c]) for c in CAUSES if c != "unknown" and counts[c] > 0]  # '원인 미확인'은 원인이 아니라 확인 못 한 건수
    top = max((n for _, n in known), default=None)
    tied = [c for c, n in known if n == top] if top is not None else []
    return ok({"top_cause": {"cause": tied[0], "count": top} if tied else None, "tied": tied if len(tied) > 1 else [],
               "unknown_count": counts["unknown"],
               "total": total, "on_time": on_time, "delay_count": len(late), "on_time_rate": on_time / total,
               "target_rate": target_rate(), "target_on_time": tgt, "meets_target": meets_target(on_time, total), "gap_to_target": max(0, tgt - on_time),
               "causes": [{"cause": c, "count": counts[c]} for c in CAUSES]})
