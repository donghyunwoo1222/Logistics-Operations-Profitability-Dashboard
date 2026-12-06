"""공통비 배부와 원장 대사(이슈 #11). 금액은 정수 원. 배부 산식은 이 모듈 한 곳에만 둔다.

원장 규칙: scope=고객ID 는 그 고객 직접 귀속, scope='COMMON:<센터ID>' 는 센터·월 공통비(labor/other 만).
공통비는 그 센터 고객들의 대상 출고 건수(monthly_ops.target_cnt) 비중으로 배부한다.
"""
from __future__ import annotations

import sqlite3

from app import calc

COSTS = ("labor", "transport", "other")
POOL_ITEMS = ("labor", "other")


def split(total: int, weights: dict) -> dict | None:
    """total 을 weights 비중으로 정수 배부(최대잔여법). 분모 0 이면 None(미배부).

    원 단위 잔여는 소수 잔여가 큰 순, 동률이면 키(고객 ID) 순. 정수 나눗셈이라 반올림 오차가 없다.
    """
    den = sum(weights.values())
    if den <= 0:
        return None
    out = {k: total * w // den for k, w in weights.items()}
    rem = {k: total * w % den for k, w in weights.items()}
    for k in sorted(weights, key=lambda k: (-rem[k], k))[: total - sum(out.values())]:
        out[k] += 1
    return out


def allocate_month(conn: sqlite3.Connection, month: str) -> dict:
    """고객별 배부 후 손익과 원장 대사. 대사가 어긋나면 invalid(오류로 드러남).

    data: {customers: {id: {center, revenue, labor, transport, other, opex, profit}},
           unallocated: {center: {labor, other}}, ledger_total, allocated_total, unallocated_total}
    """
    cust = {r["customer_id"]: r["center_id"] for r in conn.execute("SELECT customer_id, center_id FROM customer")}
    rows = conn.execute("SELECT scope, item, amount_krw FROM monthly_ledger WHERE service_month=? AND scope<>'ALL'",
                        (month,)).fetchall()
    if not rows:
        return calc.no_data(f"{month} 고객별 원장 자료 없음")
    scopes = {r["scope"] for r in rows}
    cs = {c: {"center": cust[c], "revenue": 0, **dict.fromkeys(COSTS, 0)} for c in cust if c in scopes}
    pools = {}
    for r in rows:
        scope, item, amt = r["scope"], r["item"], r["amount_krw"]
        if scope.startswith("COMMON:"):
            if item not in POOL_ITEMS:
                return calc.invalid(f"공통비는 {'/'.join(POOL_ITEMS)} 만 허용: {scope} {item}")
            key = (scope[7:], item)
            pools[key] = pools.get(key, 0) + amt
        elif scope in cs and item in ("revenue", *COSTS):
            cs[scope][item] += amt
        else:
            return calc.invalid(f"원장 행을 해석할 수 없음: {scope} {item}")
    cnt = {(r["center_id"], r["customer_id"]): r["target_cnt"] for r in conn.execute(
        "SELECT center_id, customer_id, target_cnt FROM monthly_ops WHERE service_month=?", (month,))}
    unalloc = {}
    for (center, item), amt in sorted(pools.items()):
        share = split(amt, {c: cnt.get((center, c), 0) for c in cs if cs[c]["center"] == center})
        if share is None:  # 분모 0: 억지로 나누지 않고 미배부로 남긴다
            unalloc.setdefault(center, {"labor": 0, "other": 0})[item] += amt
        else:
            for c, v in share.items():
                cs[c][item] += v
    for v in cs.values():
        v["opex"] = sum(v[k] for k in COSTS)
        v["profit"] = v["revenue"] - v["opex"]
    # 원장 합계는 별도 SQL 로 다시 구해 배부 결과와 대사한다
    ledger_total = conn.execute("SELECT COALESCE(SUM(amount_krw),0) FROM monthly_ledger WHERE service_month=? "
                                "AND scope<>'ALL' AND item IN ('labor','transport','other')", (month,)).fetchone()[0]
    allocated = sum(v["opex"] for v in cs.values())
    unallocated = sum(sum(u.values()) for u in unalloc.values())
    if ledger_total != allocated + unallocated:
        return calc.invalid(f"원장 대사 불일치: 원장 {ledger_total} ≠ 배부 {allocated} + 미배부 {unallocated}")
    return calc.ok({"customers": cs, "unallocated": unalloc, "ledger_total": ledger_total,
                    "allocated_total": allocated, "unallocated_total": unallocated})
