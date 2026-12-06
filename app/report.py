"""규칙 기반 월간 리포트 v1(이슈 #18). 관측·가설·확인할 자료를 if 규칙으로 만든다(난수·LLM 없음 → 같은 입력은 같은 문장).

- 수치는 전부 calc.get_month_summary 반환값이다. 여기서 이익·정시율을 다시 계산하지 않는다.
  예외: 운영비 증감률은 calc 가 주지 않아 calc._change 로 전월 값과 비교한다(제안: calc 가 mom.opex_change 를 주면 이 줄 삭제).
- 인과 단정 금지: 가설 문장은 항상 '가능성'과 '추가 확인 필요'로 끝낸다(tests/test_report.py 가 금지어 검사).
"""
from __future__ import annotations

from app import calc

TARGET = 0.97  # 정시 출고율 미달 기준
CENTER_NAMES = {"A": "수도권 A", "B": "중부권 B", "C": "영남권 C"}
CENTERS = ("A", "B", "C")
NO_DATA = "자료 없음"
CAUSAL_BANNED = ("때문에", "로 인해", "으로 인해", "탓", "덕분", "초래", "원인은", "야기", "결과로")  # 인과 단정 표현


def _m(krw) -> str:  # 백만원 표시(계산 아님)
    return f"{krw / 1e6:,.1f}".removesuffix(".0")


def _p(x) -> str:
    return f"{x * 100:.1f}%"


def _sp(x) -> str:
    return f"{x * 100:+.1f}%"


def build_report(conn, month: str, center: str | None = None, customer: str | None = None) -> dict:
    """data: {scope, observations, hypotheses, checks} 각 항목은 {text, evidence}. 자료 없으면 no_data."""
    res = calc.get_month_summary(conn, month, center, customer)
    if res["status"] != "ok":
        return res  # no_data·invalid 는 분석을 만들지 않고 사유만 넘긴다
    d = res["data"]
    scope = (f"{month} · 센터 {CENTER_NAMES.get(center, '전체')} · "
             f"고객 {customer or '전체'} · 금액 단위 백만원")
    prev = calc.get_month_summary(conn, calc._prev_month(month), center, customer)
    pd_ = prev["data"] if prev["status"] == "ok" else None
    mom = d["mom"]
    obs, hyp, chk = [], [], []

    # 관측: 매출·운영비·이익
    rev_ch = mom["revenue_change"]
    opex_ch = calc._change(d["opex"], pd_["opex"]) if pd_ else None
    if rev_ch is not None:
        obs.append({"text": f"매출은 {_m(d['revenue'])}으로 전월 대비 {_sp(rev_ch)}입니다.",
                    "evidence": f"매출 {_m(d['revenue'])}, 전월 대비 {_sp(rev_ch)}"})
    else:
        obs.append({"text": f"매출은 {_m(d['revenue'])}이며 전월 비교 자료는 {NO_DATA}입니다.", "evidence": f"매출 {_m(d['revenue'])}"})
    if opex_ch is not None:
        obs.append({"text": f"운영비는 {_m(d['opex'])}으로 전월 대비 {_sp(opex_ch)}입니다.",
                    "evidence": f"운영비 {_m(d['opex'])}, 전월 대비 {_sp(opex_ch)}"})
    profit = d["operating_profit"]
    pch = mom["profit_change"]
    tail = f" (전월 대비 {_sp(pch)})" if pch is not None else ""
    if profit < 0:
        obs.append({"text": f"영업이익은 {_m(profit)}로 적자입니다{tail}.", "evidence": f"영업이익 {_m(profit)} < 0"})
    else:
        mg = _p(d["margin"]) if d["margin"] is not None else NO_DATA
        obs.append({"text": f"영업이익은 {_m(profit)}입니다{tail}.", "evidence": f"영업이익 {_m(profit)}, 이익률 {mg}"})
    profit_down = pch is not None and pch < 0
    if profit_down and rev_ch is not None and opex_ch is not None and opex_ch > rev_ch:
        hyp.append({"text": f"운영비 증가율({_sp(opex_ch)})이 매출 증가율({_sp(rev_ch)})보다 큰 것과 이익 감소가 함께 나타납니다. "
                            "어느 비용 항목이 늘었는지는 이 화면만으로 알 수 없어 추가 확인 필요.",
                    "evidence": f"운영비 {_sp(opex_ch)} vs 매출 {_sp(rev_ch)}, 이익 {_sp(pch)}"})

    # 관측: 정시 출고율(미달 기준 97.0%). 센터 필터가 없으면 센터별로도 본다.
    ot = d["on_time"]
    if ot["rate"] is not None:
        state = "목표(97.0%) 미달" if ot["rate"] < TARGET else "목표(97.0%) 충족"
        obs.append({"text": f"정시 출고율은 {_p(ot['rate'])}로 {state}입니다.",
                    "evidence": f"정시 {ot['on_time']:,}/{ot['total']:,} = {_p(ot['rate'])}, 기준 97.0%"})
    for c in ((center,) if center else CENTERS):
        r = calc.get_month_summary(conn, month, c, customer)
        o = r["data"]["on_time"] if r["status"] == "ok" else None
        if not (o and o["total"] and o["rate"] < TARGET):  # 반올림 전 값으로 판정
            continue
        n = CENTER_NAMES[c]
        if center is None:  # 센터 필터가 있으면 위 전체 문장과 같은 값이라 중복 생략
            obs.append({"text": f"{n} 센터 정시 출고율이 {_p(o['rate'])}로 목표 미달입니다.",
                        "evidence": f"{n} 정시 {o['on_time']:,}/{o['total']:,} = {_p(o['rate'])} < 97.0%"})
        hyp.append({"text": f"{n} 센터의 미달은 마감시간·공정(피킹·포장·출고) 운영 기록과 관련 있을 가능성이 있습니다. "
                            "어느 공정인지는 추가 확인 필요.",
                    "evidence": f"{n} {_p(o['rate'])}"})
        chk.append({"text": f"{n} 센터의 마감시간, 피킹·포장·출고 기록", "evidence": "아래 '센터 지연 상세'에서 주문 단위로 확인"})

    # 관측: 적자 고객(이익 < 0)
    for cu in d["customers"]:
        if cu["profit"] < 0:
            u = cu["customer"]
            obs.append({"text": f"고객 {u}의 배부 손익은 {_m(cu['profit'])}로 적자입니다.",
                        "evidence": f"고객 {u} 매출 {_m(cu['revenue'])} − 운영비 {_m(cu['opex'])} = {_m(cu['profit'])} < 0"})
            hyp.append({"text": f"고객 {u}의 적자는 계약 단가·청구·비용 배부 방식과 관련 있을 가능성이 있습니다. "
                                "센터 지연과의 관계는 알 수 없어 추가 확인 필요.",
                        "evidence": f"고객 {u} 이익 {_m(cu['profit'])}"})
            chk.append({"text": f"고객 {u}의 계약 단가, 청구, 배부 내역 대조", "evidence": "계약·정산 자료에서 별도 확인"})
    if profit_down:
        chk.append({"text": "전월 이익 감소와 위 항목들의 관계(추가 확인 필요)", "evidence": f"이익 전월 대비 {_sp(pch)}"})
    return calc.ok({"scope": scope, "observations": obs, "hypotheses": hyp, "checks": chk})


def report_lines(rep: dict) -> list[str]:
    """테스트용: 리포트 전체 문장."""
    d = rep["data"]
    return [i["text"] for k in ("observations", "hypotheses", "checks") for i in d[k]]
