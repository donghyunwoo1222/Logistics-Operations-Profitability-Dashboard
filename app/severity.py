"""지연 심각도·에스컬레이션·통지문 초안(이슈 #23, AX-AC-3). 기준표는 docs/DELAY_RULES.md.

ECC logistics-exception-management 의 3축(재무·고객·시간) 중 최고값 규칙을 이 가상 규모(원, 분)로 옮겼다.
임계값은 아래 상수가 전부이며 같은 입력은 항상 같은 결과다(난수·현재시각 없음). 읽기 전용.
"""
from __future__ import annotations

import sqlite3
import time

from app.calc import invalid, ok
from app.delay import CAUSE_LABEL_KO, CAUSES, delayed_orders, get_center_delay

# 각 값은 "이 값 이상이면 해당 레벨". 레벨 1 은 기본값.
FINANCIAL_KRW_MIN = {2: 50_000, 3: 150_000, 4: 500_000, 5: 2_000_000}   # 영향 금액(원)
TIME_MINUTES_MIN = {2: 60, 3: 180, 4: 360, 5: 1440}                      # 마감 후 지연(분), 1440 = 하루
CUSTOMER_LEVEL = {"standard": 1, "sla": 2, "penalty": 3}                 # ECC: SLA 위험 +1, 위약 조항 +2
CUSTOMER_SLA = {"A": "standard", "B": "standard", "C": "sla", "D": "sla"}  # 가정값: C·D 는 SLA 고객(특정 고객을 더 무겁게 보지 않음)
LABEL = {1: "low", 2: "moderate", 3: "significant", 4: "major", 5: "critical"}
LABEL_KO = {1: "경미", 2: "보통", 3: "주의", 4: "중대", 5: "치명"}
ESCALATION = {1: ["담당자"], 2: ["담당자"], 3: ["담당자", "센터장"], 4: ["담당자", "센터장", "영업"], 5: ["담당자", "센터장", "영업"]}


def _level(value: int, mins: dict) -> int:
    return max([1] + [lv for lv, m in mins.items() if value >= m])


def severity(delay: dict) -> dict:
    """delay={cause, delay_minutes, customer_sla, financial_krw} → data {axes, level, label, label_ko, drivers, escalation_to}.

    level = max(axes). drivers = 최고값에 해당한 축들. 입력 위반은 invalid(보정하지 않음).
    """
    d = delay if isinstance(delay, dict) else {}
    for k in ("delay_minutes", "financial_krw"):
        v = d.get(k)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            return invalid(f"{k} 는 0 이상의 정수여야 한다")
    if d.get("customer_sla") not in CUSTOMER_LEVEL:
        return invalid(f"customer_sla 는 {sorted(CUSTOMER_LEVEL)} 중 하나여야 한다")
    if d.get("cause") not in CAUSES:
        return invalid(f"cause 는 {list(CAUSES)} 중 하나여야 한다")
    axes = {"financial": _level(d["financial_krw"], FINANCIAL_KRW_MIN),
            "customer": CUSTOMER_LEVEL[d["customer_sla"]],
            "time": _level(d["delay_minutes"], TIME_MINUTES_MIN)}
    lv = max(axes.values())
    return ok({"axes": axes, "level": lv, "label": LABEL[lv], "label_ko": LABEL_KO[lv],
               "drivers": [a for a, v in axes.items() if v == lv], "escalation_to": list(ESCALATION[lv])})


def notice_draft(delay: dict, sev: dict, polisher=None) -> str:
    """고객 통지문 초안. 확인된 사실(시각·분·기록상 공정)만 쓴다. 원인 미확인은 '확인 중', 보상·재발방지 등 약속과 손익 언급은 쓰지 않는다.

    polisher 가 있으면 문장만 다듬는다(app.wording). 숫자·금지 표현 검사에 실패하면 원문 초안을 그대로 돌려준다. 기본(None)은 기존과 같다."""
    if delay["cause"] == "unknown":
        cause = "지연 원인은 현재 확인 중입니다."
    else:
        cause = f"운영 기록상 지연이 확인된 단계는 '{CAUSE_LABEL_KO[delay['cause']]}'입니다."
    text = (f"[지연 안내] 주문 {delay['order_id']} (고객 {delay['customer_id']})\n"
            f"- 출고 마감: {delay['cutoff_ts']}\n"
            f"- 실제 출고: {delay['actual_ship_ts']} (마감 후 {delay['delay_minutes']}분)\n"
            f"- {cause}\n"
            f"- 내부 분류: 심각도 {sev['level']}단계({sev['label_ko']}), 근거 축: {', '.join(sev['drivers'])}\n"
            "확인되는 내용은 추가로 안내드리겠습니다.")
    if polisher is None:
        return text
    from app import wording  # 지연 import: 기본 경로는 wording 을 쓰지 않는다
    return wording.polish_with_report(text, wording.allowed_from_text(text), polisher)[0]


def process_center_delays(conn: sqlite3.Connection, month: str, center: str) -> dict:
    """센터의 지연 주문마다 심각도·에스컬레이션·통지문 초안을 만든다. data {items, summary, metrics}.

    영향 금액(financial_krw) = 그 고객의 월 매출 ÷ 월 주문 수(주문 1건 평균 매출, 가상). 매출 자료가 없으면 0.
    metrics(처리 건수·소요 초): AX-5 입력용으로 반환만 하고 DB 에는 쓰지 않는다.
    """
    t0 = time.perf_counter()
    base = get_center_delay(conn, month, center)
    if base["status"] != "ok":
        return base
    revenue = {r["scope"]: r["amount_krw"] for r in conn.execute(
        "SELECT scope, amount_krw FROM monthly_ledger WHERE service_month=? AND item='revenue'", (month,))}
    cnt = {r["customer_id"]: r["n"] for r in conn.execute(
        "SELECT customer_id, COUNT(*) n FROM orders WHERE substr(planned_ship_date,1,7)=? AND center_id=? AND cancelled=0 "
        "GROUP BY customer_id", (month, center))}
    items = []
    for o in delayed_orders(conn, month, center):
        if o["delay_minutes"] is None:  # 미출고 건은 지연 분을 알 수 없어 자동 산정하지 않고 사람 확인으로 넘긴다
            items.append({**o, "severity": None, "escalation_to": ["담당자"], "notice": None,
                          "needs_review": "미출고: 지연 시간 미상, 수동 확인 필요"})
            continue
        fin = revenue.get(o["customer_id"], 0) // cnt[o["customer_id"]]
        s = severity({"cause": o["cause"], "delay_minutes": o["delay_minutes"],
                      "customer_sla": CUSTOMER_SLA.get(o["customer_id"], "standard"), "financial_krw": fin})["data"]
        items.append({**o, "financial_krw": fin, "severity": s, "escalation_to": s["escalation_to"],
                      "notice": notice_draft(o, s), "needs_review": "원인 미확인: 운영 기록 확인 필요" if o["cause"] == "unknown" else None})
    by_level = {lv: sum(1 for i in items if i["severity"] and i["severity"]["level"] == lv) for lv in LABEL}
    return ok({"items": items, "summary": {"delay_count": base["data"]["delay_count"], "by_level": by_level},
               "metrics": {"processed": len(items), "elapsed_seconds": time.perf_counter() - t0}})
