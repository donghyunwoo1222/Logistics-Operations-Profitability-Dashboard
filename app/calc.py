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
           mom: {prev_profit, profit_change, revenue_change, opex_change},
           on_time: {on_time, total, rate, target_rate, meets_target}, customers: [{customer, revenue, opex, profit}],
           loss_customers: [고객ID, ...]  # customers 중 profit<0 (필터를 따름, 고객 자료 없는 달은 [])}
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
    from app import delay  # 지연 import: 순환 참조 방지. 목표 정시율은 delay 의 상수 하나만 따른다
    return ok({
        "revenue": cur["revenue"], "opex": cur["opex"], "operating_profit": profit,
        "margin": profit / cur["revenue"] if cur["revenue"] > 0 else None,
        "cost": cur["cost"],
        "mom": {"available": prev is not None, "prev_profit": prev_profit,
                "profit_change": _change(profit, prev_profit) if prev else None,
                "revenue_change": _change(cur["revenue"], prev["revenue"]) if prev else None,
                "opex_change": _change(cur["opex"], prev["opex"]) if prev else None},
        "on_time": {"on_time": o["o"], "total": o["t"], "rate": o["o"] / o["t"] if o["t"] else None,
                    "target_rate": delay.target_rate(),
                    "meets_target": delay.meets_target(o["o"], o["t"]) if o["t"] else None},
        "customers": cur["customers"],
        "loss_customers": [c["customer"] for c in cur["customers"] if c["profit"] < 0],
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


def get_trend(conn: sqlite3.Connection) -> dict:
    """월별 추세. 회사 합계(매출·운영비·이익)는 항상 확정 원장에서, 센터·고객 분해는 있는 달만 돌려준다.

    data: {months: [{month, revenue, opex, profit, assumed, centers_assumed, customers_assumed, failed, centers|None, customers|None}], assumed_months: [..], skipped: [{month, reason}]}
    - skipped: 월 요약이 실패한 달과 이유. 그 달도 months 에 failed=True 로 남기고 값은 전부 None(빈칸)이다: 가로축에서 빠져 선이 이어 붙는 것을 막는다.
    - assumed_months: 실제로 가정 분해를 보여 주는 달만.
    - centers: {센터: {target, ontime, rate}}, customers: {고객: {revenue, opex, profit}}. 분해가 없는 달은 None('자료 없음').
    - 센터 정시율(centers)과 고객 이익(customers)은 각각 확정 자료가 있으면 그것을, 없는 쪽만 trend_assumption 표의 **가정값**으로 채운다.
      centers_assumed / customers_assumed 가 분해별 출처이고 assumed 는 둘 중 하나라도 가정일 때 True. 시드에서는 8~10월이 둘 다 가정, 11월은 둘 다 확정.
    - 회사 합계(revenue/opex/profit)는 항상 확정 원장 값이다.
    - 원장에 합계(ALL) 행이 있는 달은 월 요약이 고객 분해를 만들지 않는다. 그 달에 고객 원장 행이 따로 있고 매출·운영비가 합계와 원 단위로 맞으면 그 배부를 확정으로 쓰고, 안 맞으면 쓰지 않고 가정 표로 채운다.
    - 가정 표에만 있고 월별 원장에 없는 달은 failed=True 로 남기고 skipped 에 이유를 적는다. 가정 행이 없으면 customers 는 None(자료 없음).
    """
    assumed = {r[0] for r in conn.execute("SELECT DISTINCT service_month FROM trend_assumption")}
    out, skipped = [], []
    ledger_months = {r[0] for r in conn.execute("SELECT DISTINCT service_month FROM monthly_ledger")}
    span = sorted(ledger_months | assumed)
    if span:  # 첫~끝 달 사이에 두 자료 모두에 없는 달이 있어도 가로축에서 사라지지 않게 빈칸으로 둔다
        y, m, ey, em = int(span[0][:4]), int(span[0][5:]), int(span[-1][:4]), int(span[-1][5:])
        span = [f"{y + (m - 1 + i) // 12}-{(m - 1 + i) % 12 + 1:02d}" for i in range((ey - y) * 12 + em - m + 1)]
    for month in span:  # 가정 표에만 있는 달도 조용히 사라지지 않게 함께 훑는다
        s = get_month_summary(conn, month) if month in ledger_months else {"status": "no_data", "reason": "월별 원장에 이 달 자료가 없습니다"}
        if s["status"] != "ok":
            skipped.append({"month": month, "reason": s.get("reason")})  # 조용히 빼지 않고 이유를 남긴다
            out.append({"month": month, "revenue": None, "opex": None, "profit": None, "assumed": False,
                        "centers_assumed": False, "customers_assumed": False,
                        "failed": True, "centers": None, "customers": None})  # 0 이 아니라 빈칸
            continue
        d = s["data"]
        centers = customers = None
        ops = conn.execute("SELECT center_id, SUM(target_cnt) t, SUM(ontime_cnt) o FROM monthly_ops "
                           "WHERE service_month=? GROUP BY center_id", (month,)).fetchall()
        # 센터 정시율과 고객 이익의 출처를 따로 고른다: 확정 자료가 있으면 항상 확정이 이기고, 없는 쪽만 가정 표에서 채운다.
        if ops:
            centers = {r["center_id"]: {"target": r["t"], "ontime": r["o"]} for r in ops}
        if d["customers"]:
            customers = {c["customer"]: {"revenue": c["revenue"], "opex": c["opex"], "profit": c["profit"]}
                         for c in d["customers"]}
        else:  # 합계(ALL)가 있어 월 요약이 고객 분해를 건너뛴 달: 고객 배부가 합계와 원 단위로 맞을 때만 확정으로 쓴다
            al = alloc.allocate_month(conn, month)
            if al["status"] == "ok" and al["data"]["customers"]:
                cs, un = al["data"]["customers"], al["data"]["unallocated"]
                if (sum(v["revenue"] for v in cs.values()) == d["revenue"]
                        and sum(v["opex"] for v in cs.values()) + sum(u["labor"] + u["other"] for u in un.values()) == d["opex"]):
                    customers = {k: {"revenue": v["revenue"], "opex": v["opex"], "profit": v["profit"]} for k, v in cs.items()}
        centers_assumed = customers_assumed = False
        if month in assumed and (centers is None or customers is None):
            rows = conn.execute("SELECT center_id, customer_id, target_cnt, ontime_cnt, revenue_krw, opex_krw "
                                "FROM trend_assumption WHERE service_month=?", (month,)).fetchall()
            a_centers, a_customers = {}, {}
            for r in rows:
                c = a_centers.setdefault(r["center_id"], {"target": 0, "ontime": 0})
                c["target"] += r["target_cnt"]
                c["ontime"] += r["ontime_cnt"]
                a_customers[r["customer_id"]] = {"revenue": r["revenue_krw"], "opex": r["opex_krw"],  # 기본키(월, 고객)라 고객당 한 행
                                                 "profit": r["revenue_krw"] - r["opex_krw"]}
            if rows:
                if centers is None:
                    centers, centers_assumed = a_centers, True
                if customers is None:
                    customers, customers_assumed = a_customers, True
        for c in (centers or {}).values():
            c["rate"] = c["ontime"] / c["target"] if c["target"] else None
        out.append({"month": month, "revenue": d["revenue"], "opex": d["opex"], "profit": d["operating_profit"],
                    "assumed": centers_assumed or customers_assumed, "centers_assumed": centers_assumed,
                    "customers_assumed": customers_assumed, "failed": False, "centers": centers, "customers": customers})
    if all(m["failed"] for m in out):
        why = "; ".join(f"{s['month']}: {s['reason']}" for s in skipped)
        return no_data("월별 원장 자료 없음" + (f" ({why})" if why else ""))
    return ok({"months": out, "assumed_months": [m["month"] for m in out if m["assumed"]], "skipped": skipped})


def _per(amount: int, n: int) -> int:
    """정수 원 ÷ 건수, 원 단위 반올림(0.5 는 0 에서 먼 쪽). 음수(적자)도 대칭으로 반올림한다."""
    s = -1 if amount < 0 else 1
    return s * ((2 * abs(amount) + n) // (2 * n))


def get_cost_to_serve(conn: sqlite3.Connection, month: str,
                      center: str | None = None, customer: str | None = None) -> dict:
    """고객별 주문당 매출·비용·이익(cost-to-serve). 분자는 공통비 배부 후 고객 손익(alloc), 분모는 대상 출고 건수(monthly_ops.target_cnt).

    data: {customers: [{customer, center, orders, revenue_per_order, opex_per_order, profit_per_order,
                        cost_per_order: {labor, transport, other},
                        center_avg: {revenue_per_order, opex_per_order} | None,  # 그 센터 전체 고객 기준(필터 무관)
                        gap_revenue, gap_opex}],  # 고객 주문당 값 − 센터 평균. 차이를 보여 줄 뿐 원인은 아니다. 주문당 이익 낮은 순
           company: {orders, revenue_per_order, opex_per_order, profit_per_order} | None}  # 필터 고객 합계(미배부 공통비 제외)
    주문당 값은 원 단위 반올림이라 항목 합이 총액 ÷ 건수와 1원 다를 수 있다. 출고 건수가 0인 고객은 주문당 값이 None.
    회사 전체 합계만 있는 달(6~10월)은 고객별 원장이 없어 no_data.
    """
    if err := month_error(month):
        return invalid(err)
    r = alloc.allocate_month(conn, month)
    if r["status"] != "ok":
        return r if r["status"] == "invalid" else no_data(f"{month} 은 고객별 원장이 없어 주문당 원가를 계산할 수 없음")
    cnt = {row["customer_id"]: row["n"] for row in conn.execute(  # 배부(alloc)와 같은 키: 고객 소속 센터의 출고 건수만 센다
        "SELECT o.customer_id, SUM(o.target_cnt) n FROM monthly_ops o JOIN customer c "
        "ON c.customer_id=o.customer_id AND c.center_id=o.center_id WHERE o.service_month=? GROUP BY o.customer_id", (month,))}
    pick = {c: v for c, v in r["data"]["customers"].items()
            if (not center or v["center"] == center) and (not customer or c == customer)}
    if not pick:
        return no_data(f"{month} 센터 {center or '전체'}·고객 {customer or '전체'} 자료 없음")
    allc = r["data"]["customers"]
    cavg = {}  # 센터 평균(그 센터에서 출고 건수가 있는 고객 합계 ÷ 건수, 필터와 무관). 건수 없는 고객 금액은 분모 없이 분자만 키우므로 뺀다
    for ctr in {v["center"] for v in pick.values()}:
        mem = [c for c, v in allc.items() if v["center"] == ctr and cnt.get(c)]
        n = sum(cnt[c] for c in mem)
        cavg[ctr] = {"revenue_per_order": _per(sum(allc[c]["revenue"] for c in mem), n),
                     "opex_per_order": _per(sum(allc[c]["opex"] for c in mem), n)} if n else None
    rows = []
    for c, v in sorted(pick.items()):
        n, avg = cnt.get(c), cavg[v["center"]]  # 운영 실적 행이 없으면 None(자료 없음), 0 건과 구분한다
        rpo, opo = (_per(v["revenue"], n), _per(v["opex"], n)) if n else (None, None)
        rows.append({"customer": c, "center": v["center"], "orders": n, "revenue": v["revenue"], "opex": v["opex"],
                     "revenue_per_order": rpo, "opex_per_order": opo,
                     "profit_per_order": _per(v["profit"], n) if n else None,
                     "cost_per_order": {k: _per(v[k], n) for k in alloc.COSTS} if n else None,
                     "center_avg": avg,
                     "gap_revenue": rpo - avg["revenue_per_order"] if n and avg else None,
                     "gap_opex": opo - avg["opex_per_order"] if n and avg else None})
    rows.sort(key=lambda x: (x["profit_per_order"] is None, x["profit_per_order"] or 0, x["customer"]))
    tot_n = sum(x["orders"] or 0 for x in rows)
    counted = [pick[x["customer"]] for x in rows if x["orders"]]  # 건수 없는 고객 금액은 분모 없이 분자만 키우므로 뺀다
    rev, opex = sum(v["revenue"] for v in counted), sum(v["opex"] for v in counted)
    company = {"orders": tot_n, "revenue_per_order": _per(rev, tot_n), "opex_per_order": _per(opex, tot_n),
               "profit_per_order": _per(rev - opex, tot_n)} if tot_n else None
    return ok({"customers": rows, "company": company})


def get_repricing(conn: sqlite3.Connection, month: str, customer: str, margin_pct: int) -> dict:
    """적자·저마진 고객의 재협상 기준(CONTRACT 4.12). 단가로 메우는 길과 비용으로 메우는 길을 따로 계산한다(섞지 않음).

    data: {customer, orders, margin_pct, revenue_per_order, opex_per_order,
           breakeven_price,            # 손익분기 주문당 단가 = 운영비 총액 ÷ 건수, 원 단위 올림
           target_price,               # 목표 이익률 단가 = 운영비 총액 ÷ (1 − 이익률) ÷ 건수, 원 단위 올림
           price_gap, monthly_revenue_gap,                 # max(목표 단가 − 현재 주문당 매출, 0) / max(목표 단가 × 건수 − 매출 총액, 0)
           max_cost_at_current_price, cost_gap, monthly_cost_gap}  # 주문당 비용 상한(내림)과 초과분 / max(운영비 총액 − 상한 총액, 0)
    물량은 그 달 출고 건수 그대로라는 가정이다. 단가 인상이 물량에 주는 영향은 계산하지 않는다.
    """
    if isinstance(margin_pct, bool) or not isinstance(margin_pct, int) or not 0 <= margin_pct < 100:  # 입력 오류가 먼저
        return invalid("목표 이익률은 0 이상 100 미만 정수(%)여야 한다")
    r = get_cost_to_serve(conn, month, customer=customer)
    if r["status"] != "ok":
        return r
    x = r["data"]["customers"][0]
    if not x["orders"]:
        return no_data(f"{month} 고객 {customer} 출고 건수 자료 없음")
    if x["opex"] <= 0:
        return no_data(f"{month} 고객 {customer} 운영비가 0 이하라 단가 기준을 계산할 수 없음")
    n, rev_t, opex_t = x["orders"], x["revenue"], x["opex"]
    # 반올림은 마지막에 한 번만: 단가 기준은 총액에서 올림(그 단가면 확실히 목표 달성), 비용 상한은 내림
    be = -(-opex_t // n)
    tp = -(-opex_t * 100 // ((100 - margin_pct) * n))
    cap_t = rev_t * (100 - margin_pct) // 100  # 현재 매출로 목표를 낼 수 있는 운영비 총액 상한
    return ok({"customer": customer, "orders": n, "margin_pct": margin_pct, "revenue_per_order": x["revenue_per_order"],
               "opex_per_order": x["opex_per_order"], "breakeven_price": be, "target_price": tp,
               "price_gap": max(tp - x["revenue_per_order"], 0), "monthly_revenue_gap": max(tp * n - rev_t, 0),
               "max_cost_at_current_price": cap_t // n, "cost_gap": max(x["opex_per_order"] - cap_t // n, 0),
               "monthly_cost_gap": max(opex_t - cap_t, 0)})


def get_action_items(conn: sqlite3.Connection, month: str) -> dict:
    """그 달 회사 전체에서 사람이 검토할 일을 모은다(CONTRACT 4.14). 판정은 각 calc 함수 결과를 그대로 쓰고 새로 판정하지 않는다.

    순서: 정산 검토(돈) → 적자 고객 → 정시율 미달 센터 → 재고 판정(가정). 필터와 무관한 회사 전체 기준.
    data: {items: [{kind, ...}], sources: {ledger: 'customer'|'total_only', ops, settlement, inventory_assumed},
           unavailable: [사유]}  # 자료가 없어 만들지 못한 판정은 빼고 사유를 남긴다(0건으로 보이지 않게)
    """
    if err := month_error(month):
        return invalid(err)
    s = get_month_summary(conn, month)
    if s["status"] != "ok":
        return s
    items, unavailable = [], []
    has_ledger_detail = s["data"]["cost"] is not None
    has_ops = s["data"]["on_time"]["total"] > 0
    st = reconcile_settlement(conn, month)
    if st["status"] == "ok":
        from app import review_queue  # 사람이 이미 승인·보류·반려한 행은 '검토할 일'에서 뺀다
        q = review_queue.build_queue(conn, month)["data"]["summary"]
        mm, hd = len(st["data"]["mismatches"]), len(st["data"]["held"])
        if q["pending"]:
            items.append({"kind": "settlement_review", "count": q["pending"], "queued": q["queued"], "mismatch": mm, "held": hd})
    else:
        unavailable.append(f"정산: {st['reason']}")
    if has_ledger_detail:
        cts = get_cost_to_serve(conn, month)
        ppo = {x["customer"]: x["profit_per_order"] for x in cts["data"]["customers"]} if cts["status"] == "ok" else {}
        if cts["status"] != "ok":
            unavailable.append(f"주문당 이익: {cts['reason']}")
        for c in sorted(s["data"]["customers"], key=lambda c: c["profit"]):
            if c["customer"] in s["data"]["loss_customers"]:
                items.append({"kind": "loss_customer", "customer": c["customer"], "profit": c["profit"],
                              "profit_per_order": ppo.get(c["customer"])})
    if has_ops:
        for (ctr,) in conn.execute("SELECT center_id FROM center ORDER BY center_id").fetchall():
            dl = get_center_delay(conn, month, ctr)
            if dl["status"] == "ok" and dl["data"]["meets_target"] is False:
                items.append({"kind": "ontime_miss", "center": ctr, "on_time": dl["data"]["on_time"], "total": dl["data"]["total"],
                              "rate": dl["data"]["on_time_rate"], "target_rate": dl["data"]["target_rate"],
                              "gap_to_target": dl["data"]["gap_to_target"]})
    if not (has_ledger_detail and has_ops):
        unavailable.append(f"고객·센터 판정: {month} 은 고객별 원장 또는 센터 운영 실적이 없음")
    inv = get_inventory_plan(conn, month)
    if inv["status"] == "ok":
        order = {"보충 검토": 0, "무출고 재고 검토": 1, "과잉 재고 검토": 2}
        for x in sorted((x for x in inv["data"]["customers"] if x["status"] in order), key=lambda x: (order[x["status"]], x["customer"])):
            items.append({"kind": "inventory", "customer": x["customer"], "status": x["status"], "ending": x["ending"],
                          "reorder_point": x["reorder_point"], "coverage_days": x["coverage_days"], "assumed": True})
    else:
        unavailable.append(f"재고: {inv['reason']}")
    return ok({"items": items, "unavailable": unavailable,
               "sources": {"ledger": "customer" if has_ledger_detail else "total_only", "ops": has_ops,
                           "settlement": st["status"] == "ok", "inventory_assumed": inv["status"] == "ok"}})


def get_inventory_plan(conn: sqlite3.Connection, month: str,
                       center: str | None = None, customer: str | None = None) -> dict:
    """고객사 재고·수요 계획(**가정 데이터**, CONTRACT 4.13).

    data: {assumed: True, assumptions: {days_per_month, lead_time_days, service_level, z, ma_window, overstock_days, unit},
           customers: [{customer, center, months_used, opening, inbound, outbound, ending, avg_inventory, turnover,
                        days_of_supply, forecast_next, coverage_days, mape, mape_months, forecast_rmse,
                        safety_stock, reorder_point, status}]}
    이어진 달이 이동평균 기간보다 짧으면 예측은 None, 지난 예측 오차가 없으면 안전재고·재주문점은 None. 수불이 안 맞으면 invalid.
    """
    from app import inventory  # 지연 import: 순환 참조 방지(구현은 inventory.py)
    return inventory.get_inventory_plan(conn, month, center, customer)


def get_center_delay(conn: sqlite3.Connection, month: str, center: str) -> dict:
    """센터 지연 현황.

    data: {total, on_time, delay_count, on_time_rate, target_rate, target_on_time, gap_to_target, meets_target,
           causes: [{cause, count}],  # causes 합계 == delay_count
           top_cause: {cause, count}|None, tied: [cause], unknown_count}  # 최다 확인 원인·동률·미확인 건수(CONTRACT 4.2)
    """
    from app import delay  # 지연 import: 순환 참조 방지(구현은 delay.py)
    return delay.get_center_delay(conn, month, center)


def compare_scenarios(conn: sqlite3.Connection, month: str, center: str,
                      scenarios: list[dict]) -> dict:
    """개선안 비교. scenarios=[{name, extra_on_time, monthly_cost_krw}]. DB 는 변경하지 않는다.

    data: {target_rate, baseline: {on_time, rate, meets_target, shortfall},
           results: [{name, extra_on_time, projected_on_time, projected_rate, meets_target,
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


# --- 글로벌 운송·견적 창구: 구현은 global_ship.py, 화면은 여기 반환값만 렌더한다 ---------------

def on_time_target() -> dict:
    """목표 정시 출고율의 단일 기준(delay.TARGET_RATE_PCT). data: {target_rate}."""
    from app import delay
    return ok({"target_rate": delay.target_rate()})


def shipment_fx(conn: sqlite3.Connection, shipment_id: str, scenario_rate, base_rate=None,
                amount_kind: str = "revenue") -> dict:
    """글로벌 운송의 환율 효과와 선택한 대체편 추가 운임(별도 항목). base_rate=None 이면 확정 환율(fx_snapshot) 그대로,
    값을 주면 그 값을 '가정'으로 보고 base_is_assumption=True. data 는 global_ship.fx_split 참고."""
    from app import global_ship
    return global_ship.fx_split(conn, shipment_id, scenario_rate, amount_kind, base_rate)


def shipment_alternatives(conn: sqlite3.Connection, shipment_id: str) -> dict:
    """원 운송편 대 대체편. data.chosen_extra_freight_krw = 선택한 대체편 추가 운임."""
    from app import global_ship
    return global_ship.compare_alternatives(conn, shipment_id)


def quote_estimate(ship_n: int, ship_price: int, store_n: int, store_price: int, fixed_krw: int, margin_pct: int) -> dict:
    """견적: 원가 = 출고수×단가 + 보관량×단가 + 고정비, 제안가는 quote_price, 이익 = 제안가 − 원가. data: {cost_krw, price_krw, profit_krw}."""
    from app import global_ship
    return global_ship.quote_estimate(ship_n, ship_price, store_n, store_price, fixed_krw, margin_pct)
