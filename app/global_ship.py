"""글로벌 가상 운송 1건 계산(이슈 #24·#25). 읽기 전용: DB 를 바꾸지 않고, 환율 계산은 calc.fx_effect 를 재사용한다."""
from datetime import date, timedelta

from app import calc


def _d(s):
    return date.fromisoformat(s)


def _ship(conn, shipment_id):
    return conn.execute("SELECT * FROM shipment WHERE shipment_id=?", (shipment_id,)).fetchone()


def get_shipment(conn, shipment_id):
    """운송 상세(일정·운송편·추가 운임·통지·가정값). 화면용 조회 묶음."""
    s = _ship(conn, shipment_id)
    if s is None:
        return calc.no_data(f"운송 {shipment_id} 없음")

    def q(sql):
        return [dict(r) for r in conn.execute(sql, (shipment_id,))]

    return calc.ok({
        "shipment": dict(s),
        "legs": q("SELECT * FROM shipment_leg WHERE shipment_id=? ORDER BY leg_id"),
        "extra_freight": q("SELECT * FROM extra_freight WHERE shipment_id=? ORDER BY extra_id"),
        "notifications": q("SELECT * FROM notification WHERE shipment_id=? ORDER BY sent_ts"),
        "assumptions": [dict(r) for r in conn.execute("SELECT * FROM global_assumption ORDER BY item")],
    })


def delay_status(conn, shipment_id):
    """출발 지연 일수(예정·실제 날짜 차이), 원 운송편 예상 도착, 납기 초과 여부. 지연 판정 = 예상 도착 > 납기."""
    s = _ship(conn, shipment_id)
    if s is None:
        return calc.no_data(f"운송 {shipment_id} 없음")
    orig = conn.execute("SELECT * FROM shipment_leg WHERE shipment_id=? AND role='original'", (shipment_id,)).fetchone()
    if orig is None:
        return calc.no_data("원 운송편 없음")
    dep_delay = (_d(s["actual_dep"]) - _d(s["planned_dep"])).days
    # shortcut: 운송 일수는 그대로(출발 지연만큼 밀림)라고 가정. 실제 도착 추정치가 생기면 교체
    expected = _d(orig["arr_date"]) + timedelta(days=dep_delay)
    late = (expected - _d(s["due_date"])).days
    return calc.ok({"dep_delay_days": dep_delay, "expected_arr": expected.isoformat(), "due_date": s["due_date"],
                    "late_days": max(late, 0), "is_late": late > 0})


def compare_alternatives(conn, shipment_id):
    """원 운송편 대 대체편: 추가 운임(KRW), 도착 단축 일수, 납기 충족 여부."""
    st = delay_status(conn, shipment_id)
    if st["status"] != "ok":
        return st
    d = st["data"]
    expected, due = _d(d["expected_arr"]), _d(d["due_date"])
    alts = []
    for leg in conn.execute("SELECT * FROM shipment_leg WHERE shipment_id=? AND role='alternate' ORDER BY leg_id", (shipment_id,)):
        extra = conn.execute("SELECT COALESCE(SUM(amount_krw),0) FROM extra_freight WHERE leg_id=?", (leg["leg_id"],)).fetchone()[0]
        arr = _d(leg["arr_date"])
        alts.append({"leg_id": leg["leg_id"], "arr_date": leg["arr_date"], "extra_freight_krw": extra,
                     "days_saved": (expected - arr).days, "meets_due": arr <= due, "chosen": bool(leg["chosen"])})
    return calc.ok({"is_late": d["is_late"], "original": {"expected_arr": d["expected_arr"], "meets_due": not d["is_late"]},
                    "alternates": alts,
                    "chosen_extra_freight_krw": sum(a["extra_freight_krw"] for a in alts if a["chosen"])})


def fx_split(conn, shipment_id, scenario_rate, amount_kind="revenue", base_rate=None):
    """환율 효과와 운송편 변경 비용을 서로 다른 항목으로 반환(두 항목의 합은 net 에 따로).

    amount_kind: 'revenue'(EUR 매출, 비용은 KRW 고정 -> 환율 오르면 +) 또는 'cost'(EUR 비용 -> 부호 반대).
    확정 환율은 revenue_fx_id 의 fx_snapshot(반올림 없이 그대로). base_rate 를 주면 그 값을 가정 기준으로 쓴다.
    환율 누락·0 이하는 calc.fx_effect 가 invalid 로 막는다.
    """
    if amount_kind not in ("revenue", "cost"):
        return calc.invalid("amount_kind 는 revenue 또는 cost")
    s = _ship(conn, shipment_id)
    if s is None:
        return calc.no_data(f"운송 {shipment_id} 없음")
    snap = conn.execute("SELECT * FROM fx_snapshot WHERE fx_id=?", (s["revenue_fx_id"],)).fetchone()
    confirmed = snap["rate_krw"] if snap else None
    fx = calc.fx_effect(s["revenue_eur"], confirmed if base_rate is None else base_rate, scenario_rate)
    if fx["status"] != "ok":
        return fx
    f = fx["data"]
    effect = f["effect_krw"] if amount_kind == "revenue" else -f["effect_krw"]
    freight = conn.execute("SELECT COALESCE(SUM(e.amount_krw),0) FROM extra_freight e JOIN shipment_leg l USING(leg_id) "
                           "WHERE e.shipment_id=? AND l.chosen=1", (shipment_id,)).fetchone()[0]
    return calc.ok({"currency": "EUR", "eur_amount": s["revenue_eur"], "base_date": snap["snapshot_date"],
                    "confirmed_rate": confirmed, "confirmed_krw": round(s["revenue_eur"] * confirmed), "base_is_assumption": base_rate is not None,
                    "base_rate": confirmed if base_rate is None else base_rate, "scenario_rate": scenario_rate,
                    "base_krw": f["base_krw"], "scenario_krw": f["scenario_krw"], "amount_kind": amount_kind,
                    "fx_effect_krw": effect, "freight_change_cost_krw": freight,
                    "net_profit_impact_krw": effect - freight})  # 두 항목의 단순 합계(항목은 위에서 따로 본다)


def quote_estimate(ship_n, ship_price, store_n, store_price, fixed_krw, margin_pct):
    """신규 고객 견적 1건(저장 안 함). 원가·이익 계산을 화면이 하지 않도록 여기서 한다."""
    vals = (ship_n, ship_price, store_n, store_price, fixed_krw)
    if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in vals):
        return calc.invalid("수량·단가·고정비는 0 이상의 정수여야 한다")
    cost = ship_n * ship_price + store_n * store_price + fixed_krw
    r = calc.quote_price(cost, margin_pct)
    if r["status"] != "ok":
        return r
    price = r["data"]["price_krw"]
    return calc.ok({"cost_krw": cost, "price_krw": price, "profit_krw": price - cost})
