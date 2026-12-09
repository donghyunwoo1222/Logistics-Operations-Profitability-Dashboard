"""월간 운영 보고서(이슈 #29, AX-4): 규칙으로 Markdown 한 편을 만든다. LLM·난수·외부 호출 없음 → 같은 입력은 같은 문서.

- 관측 → 가설 → 확인할 자료 순서. 가설은 '가능성'과 '추가 확인 필요'로 끝낸다(인과 단정 금지, report.py 규칙 재사용).
- 문장 수치는 calc/review_queue 반환값에서만 온다. 문장을 만든 뒤 allowed(근거 수치 집합)를 calc 결과에서 따로 모아
  number_guard 로 대조한다: 문장 쪽 숫자와 계산 결과가 어긋나면 build() 가 guard 실패를 돌려준다.
- 자료 없는 월·범위는 0 이 아니라 '자료 없음'으로 쓴다.
- 운영비 증감률·목표 정시율·충족 여부는 calc 반환값(mom.opex_change, on_time.target_rate·meets_target)이다.
"""
from __future__ import annotations

from app import calc, number_guard, report, review_queue
from app.delay import CAUSE_LABEL_KO

NO_DATA = report.NO_DATA
CENTERS, NAMES = report.CENTERS, report.CENTER_NAMES
SEE_UI = "아래 '센터 지연 상세'에서 주문 단위로 확인"  # report.py 문구는 화면 기준이라 문서용으로 바꿔 쓴다
SEE_DOC = "아래 '영남권 C 센터 지연 분류'와 주문 단위 자료에서 확인"
DISCLAIMER = "가상 데이터입니다. 모든 거래·고객·센터·비용·실적은 가상이며 실제 회사 데이터와 무관합니다."


def _mm(krw) -> float:
    return float(f"{krw / 1e6:.1f}")


def _pct(x) -> float:
    return float(f"{x * 100:.1f}")


def _flatten(obj, out: set) -> None:
    """calc 결과의 모든 숫자를 표시 단위(원·백만원·%)로 모은다. 보고서 문장이 쓸 수 있는 값의 상한이다."""
    if isinstance(obj, dict):
        for v in obj.values():
            _flatten(v, out)
    elif isinstance(obj, (list, tuple)):
        out.add(len(obj))
        for v in obj:
            _flatten(v, out)
    elif isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return
    elif isinstance(obj, int):
        out.update((obj, _mm(obj)))
    elif isinstance(obj, float):
        out.update((obj, _pct(obj)))


def _bound(d, opex_ch) -> set:
    """핵심 4지표의 (항목명, 값, 단위). 문장에서 항목명 뒤에 나온 숫자는 같은 항목의 값·단위여야 통과한다(number_guard R7)."""
    mom, out = d["mom"], set()
    for c in d["customers"]:  # '고객 D 매출 70 − 운영비 85' 같은 고객별 값도 같은 항목명으로 쓰인다
        out |= {("매출", _mm(c["revenue"]), ""), ("운영비", _mm(c["opex"]), "")}
    for label, mm, pct in (("매출", d["revenue"], mom["revenue_change"]), ("운영비", d["opex"], opex_ch),
                           ("영업이익", d["operating_profit"], mom["profit_change"]), ("이익률", None, d["margin"])):
        if mm is not None:
            out.add((label, _mm(mm), ""))
        if pct is not None:
            out.add((label, _pct(pct), "%"))
    return out


def _p(x) -> str:
    return NO_DATA if x is None else f"{x * 100:.1f}%"


def _sp(x) -> str:
    return NO_DATA if x is None else f"{x * 100:+.1f}%"


def _m(krw) -> str:
    return f"{krw / 1e6:,.1f}".removesuffix(".0")


def _section(title: str, lines: list[str]) -> list[str]:
    return ["", f"## {title}", "", *lines]


def build(conn, month: str, polisher=None) -> dict:
    """{status, reason, markdown, allowed}. status: ok | no_data | invalid. allowed 는 number_guard.check 의 두 번째 인자.

    polisher 가 있고 status ok 이면 문장을 다듬고(app.wording) 결과 dict 에 wording 키({used_ai, blocked, reason})를 더한다. 기본(None)은 기존 출력과 같다."""
    s = calc.get_month_summary(conn, month)
    if s["status"] != "ok":
        label = NO_DATA if s["status"] == "no_data" else "입력 오류"
        md = f"# 월간 운영 보고서 {month}\n\n> {DISCLAIMER}\n\n{label}: {s['reason']}\n"
        return {"status": s["status"], "reason": s["reason"], "markdown": md, "allowed": _base_allowed(month, {})}
    d = s["data"]
    mom = d["mom"]
    opex_ch = mom["opex_change"]
    target = d["on_time"]["target_rate"]
    nums: set = set()
    _flatten(s["data"], nums)
    if opex_ch is not None:
        nums.add(_pct(opex_ch))
    nums |= _bound(d, opex_ch)

    L = [f"# 월간 운영 보고서 {month}", "", f"> {DISCLAIMER}", "",
         f"범위: 기간 {month} · 센터 전체 · 고객 전체 · 금액 단위 백만원. 수치는 calc 집계 결과이며 이 문서에서 다시 계산하지 않습니다."]

    # 1. KPI
    L += _section("핵심 지표", [
        "| 지표 | 값 | 전월 대비 | 근거 지표 |", "|---|---|---|---|",
        f"| 매출 | {_m(d['revenue'])} | {_sp(mom['revenue_change'])} | 월 매출 합계 |",
        f"| 운영비 | {_m(d['opex'])} | {_sp(opex_ch)} | 인건비·운송비·기타 합계 |",
        f"| 영업이익 | {_m(d['operating_profit'])} | {_sp(mom['profit_change'])} | 매출 − 운영비 |",
        f"| 이익률 | {_p(d['margin'])} | 전월 비교값 미제공 | 영업이익 ÷ 매출 |",
    ])

    # 2. 관측·가설·확인 (report v1 문장 재사용)
    rep = report.build_report(conn, month)
    sec = []
    if rep["status"] == "ok":
        for title, key in (("관측", "observations"), ("가설 (확인 전)", "hypotheses"), ("확인할 자료", "checks")):
            sec += [f"**{title}**", ""]
            items = rep["data"][key]
            sec += [f"- {i['text']} (근거: {i['evidence'].replace(SEE_UI, SEE_DOC)})" for i in items] or [f"- {NO_DATA}: 이 범위에서 해당 항목이 없습니다."]
            sec.append("")
        nums.update((_pct(target), 0))
    else:
        sec = [f"{NO_DATA}: {rep['reason']}"]
    L += _section("관측 · 가설 · 확인할 자료", sec)

    # 3. 센터 정시율
    rows, any_c = [f"| 센터 | 정시 / 대상 | 정시율 | 목표 {_p(target)} |", "|---|---|---|---|"], False
    for c in CENTERS:
        r = calc.get_month_summary(conn, month, c)
        o = r["data"]["on_time"] if r["status"] == "ok" else None
        if not o or not o["total"]:
            rows.append(f"| {NAMES[c]} | {NO_DATA} | {NO_DATA} | {NO_DATA} |")
            continue
        any_c = True
        _flatten(o, nums)
        rows.append(f"| {NAMES[c]} | {o['on_time']:,} / {o['total']:,} | {_p(o['rate'])} | {'충족' if o['meets_target'] else '미달'} |")
    L += _section("센터별 정시 출고율", rows if any_c else [f"{NO_DATA}: {month} 은 센터별 자료가 없습니다."])

    # 4. C센터 지연 원인 분류
    cd = calc.get_center_delay(conn, month, "C")
    if cd["status"] == "ok":
        x = cd["data"]
        _flatten(x, nums)
        cl = [f"- 영남권 C 지연 {x['delay_count']:,}건 (대상 {x['total']:,}건, 정시 {x['on_time']:,}건). 목표 정시 {x['target_on_time']:,}건에 {x['gap_to_target']:,}건 부족.",
              "- 원인 분류는 주문별 규칙 분류의 건수이며, 미확인은 다른 원인에 넣지 않았습니다.", "",
              "| 분류 | 건수 |", "|---|---|"]
        cl += [f"| {CAUSE_LABEL_KO[k['cause']]} | {k['count']:,} |" for k in x["causes"]]
        cl.append("")
        cl.append("가설: 건수가 큰 분류의 공정 기록을 보면 개선 대상을 좁힐 수 있을 가능성이 있습니다. 어느 공정이 실제로 늦는지는 추가 확인 필요.")
    else:
        cl = [f"{NO_DATA}: {cd['reason']}"]
    L += _section("영남권 C 센터 지연 분류", cl)

    # 5. 정산 불일치 + 6. 검토 큐
    rec, q = calc.reconcile_settlement(conn, month), review_queue.build_queue(conn, month)
    if rec["status"] == "ok" and q["status"] == "ok":
        r, qs = rec["data"], q["data"]["summary"]
        _flatten(r, nums)
        _flatten(qs, nums)
        st = [f"- 대조 {qs['total']:,}행 중 일치 {r['matched']:,}행, 금액 불일치 {len(r['mismatches']):,}행, 보류 {len(r['held']):,}행.",
              ] + ([f"- 보류는 {_hold_why(r['held'])}로 자동 판정하지 않은 행입니다. 확인할 자료: 계약 단가표, 실적 확정 수량."] if r["held"] else [])
        qd = [f"- 검토 대상 {qs['queued']:,}행 (전체의 {_p(qs['review_ratio'])}): 미결 {qs['pending']:,}, 승인 {qs['approved']:,}, 보류 {qs['on_hold']:,}, 거절 {qs['rejected']:,}."]
    else:
        st = qd = [f"{NO_DATA}: {rec['reason'] or q['reason']}"]
    L += _section("정산 불일치", st) + _section("검토 큐 현황", qd)

    L += ["", "---", "규칙 기반으로 생성한 문서입니다(LLM 문장화 미적용). 가설은 확인되기 전의 추정이며 원인을 단정하지 않습니다.", ""]
    md, allowed = "\n".join(L), _base_allowed(month, nums)
    if polisher is None:
        return {"status": "ok", "reason": None, "markdown": md, "allowed": allowed}
    from app import wording
    md, w = wording.polish_with_report(md, allowed, polisher)
    if w["used_ai"]:
        md = md.replace("(LLM 문장화 미적용)", "(일부 문장은 AI가 다듬음)") + "\n> 문장은 AI가 다듬었고 숫자는 계산 결과와 대조했습니다. 사람이 확인한 뒤 사용하세요.\n"
    return {"status": "ok", "reason": None, "markdown": md, "allowed": allowed, "wording": w}


HOLD_WHY_KO = {"no_contract_price": "계약 단가 없음", "unit_mismatch": "단위 불일치", "duplicate_billing": "중복 청구 의심",
               "no_billing": "청구 누락", "attribute_mismatch": "방향·서비스가 실적과 다름"}  # 표시 순서 = 이 표의 순서


def _hold_why(held: list) -> str:
    """보류 행에 실제로 나온 사유만 나열한다(없으면 '자료 없음' 대신 빈 목록이 되지 않게 표에 없는 코드도 그대로)."""
    got = {h["reason"] for h in held}
    t = "·".join([v for k, v in HOLD_WHY_KO.items() if k in got] + sorted(got - HOLD_WHY_KO.keys())) or "사유 없음"
    b = (ord(t[-1]) - 0xAC00) % 28 if "가" <= t[-1] <= "힣" else 0  # 받침 있고 ㄹ(8)이 아니면 '으로'
    return t + ("으" if b not in (0, 8) else "")  # 뒤에 '로'가 붙는다


def _base_allowed(month: str, nums: set) -> set:
    return {*nums, month}  # 월은 날짜 문자열로만 허용한다(연·월 숫자를 따로 열면 아무 11이나 통과)


def build_monthly_report(conn, month: str, polisher=None) -> str:
    return build(conn, month, polisher)["markdown"]
