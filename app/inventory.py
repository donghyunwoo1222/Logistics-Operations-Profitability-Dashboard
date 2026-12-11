"""고객사 재고·수요 계획(가정 데이터). 계산 산식은 이 모듈 한 곳에만 두고 화면은 calc.get_inventory_plan 결과만 쓴다.

데이터는 inventory_assumption(전부 가정, 단위 박스)만 읽는다. 확정 표(monthly_ledger·monthly_ops·orders)는 읽지 않는다.
고객 단위(SKU 아님) 선별 지표다. 입고 예정(발주 잔량)은 자료가 없어 재주문점 비교에 넣지 않는다(현재고만 비교).

- 연속 구간: 선택 월에서 거꾸로 빠짐없이 이어진 달만 쓴다(빠진 달을 건너 이어 붙이지 않는다).
- 재고 수불 대사: 기초 + 입고 − 출고 = 기말, 이어진 달끼리 이번 달 기초 = 지난달 기말. 어긋나면 숨기지 않고 invalid.
- 회전율 = 출고 ÷ 평균재고((기초+기말)/2). 평균 재고 일수 = 평균재고 ÷ (이번 달 출고 ÷ 월 일수)  ← 지난 실적 기준.
- 다음 달 예측 = 최근 3개월 출고 이동평균. 재고 커버 일수 = 기말 ÷ (예측 ÷ 월 일수)  ← 앞으로 기준, 판정에 쓴다.
- 예측 오차: 같은 방법으로 지난달들을 예측했을 때의 오차. MAPE = 평균 |오차|/실제, RMSE = √평균(오차²).
- 안전재고 = ceil(z × 예측 오차 RMSE × √(리드타임 ÷ 월 일수)). 재주문점 = ceil(최근 3개월 합 ÷ 3 × 리드타임 ÷ 월 일수) + 안전재고.
  (수요 자체의 표준편차를 쓰면 추세가 있는 고객에서 변동이 부풀려진다. RMSE 는 이동평균의 늦게 따라가는 치우침도 오차로 넣어
  보수적으로 잡는다.) 예측 오차가 하나도 없으면 안전재고·재주문점은 None.
- 판정(검토 제안일 뿐 결정 아님), 앞의 것이 우선:
  이번 달 출고 0 이고 기말 > 0 → '무출고 재고 검토' / 기말 < 재주문점 → '보충 검토' / 커버 일수 > 기준 → '과잉 재고 검토' /
  판정할 지표가 하나라도 있으면 '정상', 없으면 None.
"""
from __future__ import annotations

import math
import sqlite3

from app import calc

# 기획서에 없어 정한 가정값. 화면에 그대로 보인다.
ASSUMPTIONS = {"days_per_month": 30, "lead_time_days": 15, "service_level": 0.95, "z": 1.65,
               "ma_window": 3, "overstock_days": 45, "unit": "박스"}


def _next_month(m: str) -> str:
    y, mo = int(m[:4]), int(m[5:])
    return f"{y + mo // 12}-{mo % 12 + 1:02d}"


def _trailing_run(hist: list) -> list:
    """끝(선택 월)에서 거꾸로 달이 빠짐없이 이어진 구간."""
    run = [hist[-1]]
    for r in reversed(hist[:-1]):
        if _next_month(r["service_month"]) != run[0]["service_month"]:
            break
        run.insert(0, r)
    return run


def _check_flow(run: list) -> str | None:
    prev = None
    for r in run:
        if r["opening_qty"] + r["inbound_qty"] - r["outbound_qty"] != r["ending_qty"]:
            return f"{r['customer_id']} {r['service_month']} 수불 불일치: 기초+입고−출고 ≠ 기말"
        if prev is not None and r["opening_qty"] != prev["ending_qty"]:
            return f"{r['customer_id']} {r['service_month']} 수불 불일치: 기초 ≠ 지난달 기말"
        prev = r
    return None


def _status(cur, rop, coverage) -> str | None:
    if cur["outbound_qty"] == 0 and cur["ending_qty"] > 0:
        return "무출고 재고 검토"
    if rop is not None and cur["ending_qty"] < rop:
        return "보충 검토"
    if coverage is not None and coverage > ASSUMPTIONS["overstock_days"]:
        return "과잉 재고 검토"
    return "정상" if (rop is not None or coverage is not None) else None


def get_inventory_plan(conn: sqlite3.Connection, month: str, center: str | None = None, customer: str | None = None) -> dict:
    if err := calc.month_error(month):
        return calc.invalid(err)
    a, dpm, w = ASSUMPTIONS, ASSUMPTIONS["days_per_month"], ASSUMPTIONS["ma_window"]
    custs = conn.execute("SELECT customer_id, center_id FROM customer WHERE (? IS NULL OR center_id=?) AND (? IS NULL OR customer_id=?) "
                         "ORDER BY customer_id", (center, center, customer, customer)).fetchall()
    out = []
    for c in custs:
        hist = conn.execute("SELECT * FROM inventory_assumption WHERE customer_id=? AND service_month<=? ORDER BY service_month",
                            (c["customer_id"], month)).fetchall()
        if not hist or hist[-1]["service_month"] != month:
            continue
        run = _trailing_run(hist)
        if why := _check_flow(run):
            return calc.invalid(why)
        cur, outs = run[-1], [r["outbound_qty"] for r in run]
        avg = (cur["opening_qty"] + cur["ending_qty"]) / 2
        forecast = calc._per(sum(outs[-w:]), w) if len(outs) >= w else None
        errs = [outs[i] - sum(outs[i - w:i]) / w for i in range(w, len(outs))]
        apes = [abs(e) / outs[i] for i, e in zip(range(w, len(outs)), errs) if outs[i]]
        rmse = math.sqrt(sum(e * e for e in errs) / len(errs)) if errs else None
        ss = math.ceil(a["z"] * rmse * math.sqrt(a["lead_time_days"] / dpm)) if rmse is not None and forecast is not None else None
        # 리드타임 수요는 반올림한 예측이 아니라 원래 합계에서 올림(재주문점을 낮게 잡지 않게)
        rop = -(-sum(outs[-w:]) * a["lead_time_days"] // (w * dpm)) + ss if ss is not None else None
        recent = sum(outs[-w:]) if forecast is not None else 0  # 커버 일수는 반올림 전 예측으로(간헐 수요에서 0으로 뭉개지지 않게)
        coverage = cur["ending_qty"] / (recent / w / dpm) if recent else None
        out.append({"customer": c["customer_id"], "center": c["center_id"], "months_used": len(run),
                    "opening": cur["opening_qty"], "inbound": cur["inbound_qty"], "outbound": cur["outbound_qty"], "ending": cur["ending_qty"],
                    "avg_inventory": avg, "turnover": cur["outbound_qty"] / avg if avg else None,
                    "days_of_supply": avg / (cur["outbound_qty"] / dpm) if cur["outbound_qty"] else None,
                    "forecast_next": forecast, "coverage_days": coverage,
                    "mape": sum(apes) / len(apes) if apes else None, "mape_months": len(apes), "forecast_rmse": rmse,
                    "safety_stock": ss, "reorder_point": rop, "status": _status(cur, rop, coverage)})
    if not out:
        return calc.no_data(f"{month} 센터 {center or '전체'}·고객 {customer or '전체'} 재고 가정 자료 없음")
    return calc.ok({"customers": out, "assumed": True, "assumptions": dict(a)})
