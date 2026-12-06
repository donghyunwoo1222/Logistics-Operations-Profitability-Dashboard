"""계산 계층. 화면은 이 모듈의 반환값만 렌더한다(docs/CONTRACT.md).

모든 함수는 envelope dict 를 반환한다: {"status": "ok"|"no_data"|"invalid", "data": ..., "reason": ...}
- ok: data 에 결과. no_data: 필터 범위에 자료가 없음(reason 에 사유). invalid: 입력이 규칙 위반.
금액은 정수 KRW, 건수는 정수, 비율은 0~1 float(화면에서 % 로 변환).
conn 은 sqlite3.Connection. 테이블명은 이 모듈 안에서만 안다.
"""
from __future__ import annotations

import math
import re
import sqlite3

from app import alloc

RATE_MIN, RATE_MAX = 0, 20  # 절감률 허용 범위(%), AC-004


_MONTH = re.compile(r"\d{4}-(0[1-9]|1[0-2])")


def month_error(month) -> str | None:
    """월 형식 검증의 단일 기준(YYYY-MM, 월 01~12). 정상이면 None, 아니면 사유. 모든 계산 함수가 이것을 쓴다."""
    return None if isinstance(month, str) and _MONTH.fullmatch(month) else "month 는 YYYY-MM 형식(월 01~12)이어야 한다"


def _num(v) -> bool:
    """bool 이 아닌 유한한 int·float."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def ok(data: dict) -> dict:
    return {"status": "ok", "data": data, "reason": None}


def no_data(reason: str) -> dict:
    return {"status": "no_data", "data": None, "reason": reason}


def invalid(reason: str) -> dict:
    return {"status": "invalid", "data": None, "reason": reason}


# --- DB 의존 함수: 구현은 이슈 #10 이후 (스텁) -------------------------------------

def get_month_summary(conn: sqlite3.Connection, month: str,
                      center: str | None = None, customer: str | None = None) -> dict:
    """월 요약. month="YYYY-MM", center/customer=None 이면 전체.

    data: {revenue, opex, operating_profit, margin, cost: {labor, transport, other},
           mom: {prev_profit, profit_change, revenue_change},
           on_time: {on_time, total, rate}, customers: [{customer, revenue, opex, profit}]}
    필터 범위에 자료가 없으면 no_data (예: 10월 + 센터 C).
    값을 못 구하는 항목(분모 0 등)은 0 이 아니라 None 이다(화면이 '자료 없음'으로 표시).
    """
    if err := month_error(month):
        return invalid(err)
    cur = _slice(conn, month, center, customer)
    if isinstance(cur, dict) and "status" in cur:
        return cur
    if isinstance(cur, str):
        return no_data(cur)
    profit = cur["revenue"] - cur["opex"]
    prev = _slice(conn, _prev_month(month), center, customer)
    prev = prev if isinstance(prev, dict) and "revenue" in prev else None
    prev_profit = prev["revenue"] - prev["opex"] if prev else None
    q, args = ("SELECT COALESCE(SUM(ontime_cnt),0) o, COALESCE(SUM(target_cnt),0) t "
               "FROM monthly_ops WHERE service_month=?"), [month]
    for col, val in (("center_id", center), ("customer_id", customer)):
        if val:
            q, args = q + f" AND {col}=?", args + [val]
    o = conn.execute(q, args).fetchone()
    return ok({
        "revenue": cur["revenue"], "opex": cur["opex"], "operating_profit": profit,
        "margin": profit / cur["revenue"] if cur["revenue"] > 0 else None,
        "cost": cur["cost"],
        "mom": {"available": prev is not None, "prev_profit": prev_profit,
                "profit_change": _change(profit, prev_profit) if prev else None,
                "revenue_change": _change(cur["revenue"], prev["revenue"]) if prev else None},
        "on_time": {"on_time": o["o"], "total": o["t"], "rate": o["o"] / o["t"] if o["t"] else None},
        "customers": cur["customers"],
    })


def _slice(conn, month, center, customer):
    """필터 범위의 {revenue, opex, cost|None, customers}, no_data 사유(str), 또는 invalid envelope."""
    allx = {r["item"]: r["amount_krw"] for r in conn.execute(
        "SELECT item, amount_krw FROM monthly_ledger WHERE service_month=? AND scope='ALL'", (month,))}
    if allx and not {"revenue", "opex"} <= allx.keys():  # 부분 원장: 없는 항목을 0 으로 추정하지 않고 사유를 돌려준다
        return f"{month} 원장 항목 누락: " + ", ".join(k for k in ("revenue", "opex") if k not in allx)
    if allx:  # 6~10월: 회사 전체 합계만 있어 세부(센터·고객·비용 항목)는 자료 없음
        if center or customer:
            return f"{month} 은 회사 전체 합계만 있어 센터·고객별 자료 없음"
        return {"revenue": allx["revenue"], "opex": allx["opex"], "cost": None, "customers": []}
    r = alloc.allocate_month(conn, month)
    if r["status"] != "ok":
        return r if r["status"] == "invalid" else f"{month} 자료 없음"
    cs, un = r["data"]["customers"], r["data"]["unallocated"]
    pick = {c: v for c, v in cs.items() if (not center or v["center"] == center) and (not customer or c == customer)}
    if not pick:
        return f"{month} 센터 {center or '전체'}·고객 {customer or '전체'} 자료 없음"
    cost = {k: sum(v[k] for v in pick.values()) for k in alloc.COSTS}
    if not customer:  # 미배부 공통비는 센터·전체 비용으로 잡아 원장 합계를 유지한다
        for c, u in un.items():
            if not center or c == center:
                cost["labor"] += u["labor"]
                cost["other"] += u["other"]
    rows = [{"customer": c, "revenue": v["revenue"], "opex": v["opex"], "profit": v["profit"]}
            for c, v in sorted(pick.items())]
    return {"revenue": sum(v["revenue"] for v in pick.values()), "opex": sum(cost.values()),
            "cost": cost, "customers": rows}


def _prev_month(month):
    y, m = int(month[:4]), int(month[5:])
    return f"{y - (m == 1)}-{(m - 2) % 12 + 1:02d}"


def _change(cur, prev):
    return (cur - prev) / prev if prev is not None and prev > 0 else None  # 전월 0 이하·누락이면 증감률 없음


def get_center_delay(conn: sqlite3.Connection, month: str, center: str) -> dict:
    """센터 지연 현황.

    data: {total, on_time, delay_count, on_time_rate, target_rate, target_on_time, gap_to_target,
           causes: [{cause, count}]}  # causes 합계 == delay_count
    """
    from app import delay  # 지연 import: 순환 참조 방지(구현은 delay.py)
    return delay.get_center_delay(conn, month, center)


def compare_scenarios(conn: sqlite3.Connection, month: str, center: str,
                      scenarios: list[dict]) -> dict:
    """개선안 비교. scenarios=[{name, extra_on_time, monthly_cost_krw}]. DB 는 변경하지 않는다.

    data: {target_rate, results: [{name, projected_on_time, projected_rate, meets_target,
           shortfall, monthly_cost_krw, cost_per_order_krw}]}
    """
    from app import scenarios as _scenarios  # 지연 import: 순환 참조 방지, 인자명 scenarios 와 충돌 방지
    return _scenarios.compare_scenarios(conn, month, center, scenarios)


def reconcile_settlement(conn: sqlite3.Connection, month: str) -> dict:
    """청구행을 유효 계약 단가와 대조. 단가 없는 행은 held(보류), 차액 있는 행은 mismatch.

    data: {matched, mismatches: [{line_id, diff_krw, kind}], held: [{line_id, reason}]}
    """
    from app import settlement  # 지연 import: 순환 참조 방지(구현은 settlement.py)
    return settlement.reconcile_settlement(conn, month)


def classify_delay(order: dict) -> dict:
    """지연 주문 1건의 원인 분류. data: {cause} (cause 는 CONTRACT 의 원인 코드, 불명은 'unknown')."""
    from app import delay  # 지연 import: 순환 참조 방지(구현은 delay.py)
    return delay.classify_delay(order)


def severity(delay: dict) -> dict:
    """심각도. 재무·고객 SLA·시간 3축 수준 중 최고값. data: {axes: {...}, level}."""
    from app import severity  # 지연 import: 순환 참조 방지(구현은 severity.py)
    return severity.severity(delay)


# --- 순수 계산: DB 없이 동작 (AC-004, AC-006) -----------------------------------

def simulate_savings(rates: dict, base: dict) -> dict:
    """비용 절감 시뮬레이션. rates={labor, transport, other} 정수 %(0~20), base 는 KRW 정수 dict
    {revenue, labor, transport, other, operating_profit}. base 는 바꾸지 않는다.

    data: {monthly_saving, annual_saving, profit_after, margin_after}
    """
    for k in ("labor", "transport", "other"):
        r = rates.get(k)
        if not isinstance(r, (int, float)) or not RATE_MIN <= r <= RATE_MAX:
            return invalid(f"{k} 절감률은 {RATE_MIN}~{RATE_MAX}% 범위여야 한다")
    saving = sum(round(base[k] * rates[k] / 100) for k in ("labor", "transport", "other"))
    profit = base["operating_profit"] + saving
    return ok({"monthly_saving": saving, "annual_saving": saving * 12,
               "profit_after": profit, "margin_after": profit / base["revenue"] if base["revenue"] > 0 else None})  # 매출 0 이면 이익률 없음


def fx_effect(eur: int, base: int, scenario: int) -> dict:
    """환율 효과. eur=EUR 금액, base/scenario=원/EUR. data: {base_krw, scenario_krw, effect_krw}."""
    for name, rate in (("base", base), ("scenario", scenario)):
        if rate is None or not _num(rate) or rate <= 0:
            return invalid(f"{name} 환율이 없거나 숫자가 아니거나 0 이하")
    if not _num(eur):
        return invalid("EUR 금액은 유한한 숫자여야 한다")
    b, s = round(eur * base), round(eur * scenario)
    return ok({"base_krw": b, "scenario_krw": s, "effect_krw": s - b})


def quote_price(cost_krw: int, margin_pct: int) -> dict:
    """견적 = 원가 ÷ (1 − 마진율), 원 단위 올림. margin_pct 는 정수 %, 0 이상 100 미만."""
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (cost_krw, margin_pct)):  # 원 단위 정수·정수 % 조건
        return invalid("원가(원)와 목표 마진(%)은 정수여야 한다")
    if cost_krw <= 0 or not 0 <= margin_pct < 100:
        return invalid("원가는 양수, 목표 마진은 0 이상 100 미만이어야 한다")
    return ok({"price_krw": -(-cost_krw * 100 // (100 - margin_pct))})  # 정수 올림나눗셈
