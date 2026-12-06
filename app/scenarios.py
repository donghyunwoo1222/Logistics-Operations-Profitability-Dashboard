"""개선안 비교(이슈 #21, AC-007). 가상 시나리오이며 DB 를 읽기만 한다(원본 실적 불변).

각 안은 기준(실제 정시 건수)에서 독립으로 계산한다. 안끼리 합산·누적하지 않는다 → 같은 지연 건 중복 적용이 구조적으로 없다.
인과(비용 투입 → 정시 건수 증가)는 입력값 가정이며, 여기서 증명하지 않는다.
"""
from __future__ import annotations

import sqlite3

from app.calc import invalid, ok
from app.delay import get_center_delay


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def compare_scenarios(conn: sqlite3.Connection, month: str, center: str, scenarios: list[dict]) -> dict:
    """scenarios=[{name, extra_on_time, monthly_cost_krw}] → CONTRACT 4.3 data + assumptions.

    extra_on_time 은 1 이상이고 지연 건수 이하(양수·초과는 invalid). 월 비용은 0 이상 정수 KRW.
    """
    base = get_center_delay(conn, month, center)
    if base["status"] != "ok":
        return base
    b = base["data"]
    if not isinstance(scenarios, list) or not scenarios:
        return invalid("scenarios 는 비어 있지 않은 목록이어야 한다")
    names = [s.get("name") if isinstance(s, dict) else None for s in scenarios]
    if any(not isinstance(n, str) or not n for n in names) or len(set(names)) != len(names):
        return invalid("각 안에는 서로 다른 이름이 필요하다")
    results = []
    for s in scenarios:
        extra, cost = s.get("extra_on_time"), s.get("monthly_cost_krw")
        if not _int(extra) or extra <= 0:
            return invalid(f"안 {s['name']}: 개선 건수는 1 이상의 정수여야 한다")
        if extra > b["delay_count"]:
            return invalid(f"안 {s['name']}: 개선 건수 {extra} 가 지연 건수 {b['delay_count']} 를 넘는다")
        if not _int(cost) or cost < 0:
            return invalid(f"안 {s['name']}: 월 비용은 0 이상의 정수 원이어야 한다")
        proj = b["on_time"] + extra
        results.append({"name": s["name"], "extra_on_time": extra, "projected_on_time": proj, "projected_rate": proj / b["total"],
                        "meets_target": proj >= b["target_on_time"], "shortfall": max(0, b["target_on_time"] - proj),
                        "monthly_cost_krw": cost, "cost_per_order_krw": round(cost / extra)})
    return ok({"target_rate": b["target_rate"], "results": results,
               "baseline": {"on_time": b["on_time"], "rate": b["on_time_rate"], "meets_target": b["meets_target"],
                            "shortfall": b["gap_to_target"]},
               "assumptions": {"volume_fixed": b["total"], "base_on_time": b["on_time"], "target_on_time": b["target_on_time"],
                               "inputs_are_examples": True, "independent": True,
                               "note": "물량은 기준월 건수로 고정. 개선 건수·비용은 예시 입력값이며 효과는 가정에 기반한 시뮬레이션이다. "
                                       "각 안은 기준에서 독립 계산하고 합산하지 않는다."}})
