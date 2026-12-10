"""화면 조각: 월간 리포트(#18), 센터 지연 상세(#20), 개선안 비교(#22). streamlit_app.py 가 호출한다.

계산은 calc 창구(get_center_delay·compare_scenarios)와 report.py 만 쓴다. 이 파일은 표시·단위 환산만 한다.
예외 1곳: 지연 주문 목록·통지문은 calc 에 창구가 없어 app.severity.process_center_delays 를 직접 부른다(최종 보고에 창구 추가 제안).
모든 데이터는 가상이다.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from app import ai_gate, calc, report, wording
from app import ui_common
from app.delay import CAUSE_LABEL_KO
from app.severity import process_center_delays

NO_DATA = "자료 없음"
CENTER_NAMES = report.CENTER_NAMES
PAGE_SIZE = 50
PROCESS_KO = {"picking": "피킹", "packing": "포장", "dispatch": "배차"}


def delay_conclusion(name: str, d: dict, month: str) -> str:
    """센터 지연 결론 한 줄. 값은 calc.get_center_delay 결과(d)에서만 가져온다. 모르는 원인 이름도 죽지 않고 그대로 보여 준다."""
    s = (f"**결론:** {month} {name}의 정시 출고율은 {ui_common.pct(d['on_time_rate'])}로 목표 {ui_common.tgt(d['target_rate'])} "
         + ("충족" if d["meets_target"] else "미달"))
    if not d["meets_target"]:
        s += f", 목표까지 정시 {d['gap_to_target']:,}건 부족"
    top, unk = d["top_cause"], d["unknown_count"]  # 순위·동률·미확인 합계는 calc 가 정한다
    lab = lambda c: f"'{CAUSE_LABEL_KO.get(c, c)}'"
    if d["delay_count"] and top:
        if d["tied"]:
            s += f". 지연 {d['delay_count']:,}건 가운데 확인된 최다 원인은 {'·'.join(lab(c) for c in d['tied'])}(각 {top['count']:,}건, 동률)"
        else:
            s += f". 지연 {d['delay_count']:,}건 가운데 확인된 최다 원인은 {lab(top['cause'])}({top['count']:,}건)"
        s += f", 원인 미확인 {unk:,}건" if unk else ""
    elif d["delay_count"]:
        s += f". 지연 {d['delay_count']:,}건 중 원인 미확인 {unk:,}건"
    return s + "입니다. 원인과 고객 적자의 관계는 단정하지 않습니다."
SHIFT_KO = {"day": "주간", "evening": "저녁", "night": "야간"}
STATUS_KO = {"confirmed": "확인됨", "unconfirmed": "미확인"}
# 예시 입력값(이슈 #21·#22): 센터별 {안: (개선 건수, 월 추가비용(원))}. 개선 건수는 그 센터의 지연 건수(A 240, B 136, C 615)를 넘으면 거절되므로 센터마다 따로 둔다.
DEFAULTS_BY_CENTER = {
    "A": {"A": (180, 1_440_000), "B": (120, 500_000)},
    "B": {"A": (100, 800_000), "B": (60, 300_000)},
    "C": {"A": (450, 3_600_000), "B": (350, 1_500_000)},
}
BAR_COLORS = {"기준": "#6b7587", "안 A": "#3b78c2", "안 B": "#0f9d8f"}  # 색은 안(entity)을 따르고, 값은 막대 위 숫자로도 표시


def pct(x) -> str:
    return NO_DATA if x is None else f"{x * 100:.1f}%"


def mil(krw: int) -> str:
    return f"{krw / 1e6:,.1f}".removesuffix(".0")


def kpi(label, value, sub, bad=False, flag="") -> str:
    f = f' <span class="flag">{flag}</span>' if flag else ""
    return f'<div class="kpi{" bad" if bad else ""}"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}{f}</div></div>'


# --- #18 월간 리포트 -----------------------------------------------------------------

def render_report(conn, month, center, customer) -> None:
    rep = report.build_report(conn, month, center, customer)
    if rep["status"] != "ok":
        st.info(f"{NO_DATA}: {rep['reason']}" if rep["status"] == "no_data" else f"입력 오류: {rep['reason']}")
        return
    d = rep["data"]
    st.caption(f"범위: {d['scope']}")
    for title, key in (("관측", "observations"), ("가설 (확인 전)", "hypotheses"), ("확인할 자료", "checks")):
        st.markdown(f"**{title}**")
        if not d[key]:
            st.markdown(f"- {NO_DATA}: 이 범위에서 해당 항목이 없습니다.")
        for i in d[key]:
            st.markdown(f"- {i['text']}<small class=\"ev\">근거: {i['evidence']}</small>", unsafe_allow_html=True)
    st.caption("규칙 기반 문장입니다. 숫자는 위 카드·표와 같은 집계 결과이며, 가설은 확인되기 전의 추정입니다.")


# --- #20 센터 지연 상세 -----------------------------------------------------------------

@st.cache_data(show_spinner=False)
def _delay_items(_conn, month: str, center: str, _version: int = 0):
    return process_center_delays(_conn, month, center)


def render_center_cards(conn, month: str, center: str) -> bool:
    """센터 지연 KPI 카드. 자료가 없으면 안내만 보이고 False(페이지가 아래 내용을 그리지 않게)."""
    name = CENTER_NAMES[center]
    r = calc.get_center_delay(conn, month, center)
    if r["status"] != "ok":
        st.info(f"{NO_DATA}: {r['reason']}")
        return False
    d = r["data"]
    miss = not d["meets_target"]
    tg = ui_common.tgt(d["target_rate"])
    st.markdown('<div class="kpis">' + "".join([
        kpi(f"{name} 정시 출고율", pct(d["on_time_rate"]), f"정시 {d['on_time']:,}/{d['total']:,}",
            miss, "▼ 목표 미달" if miss else "✔ 목표 충족"),
        kpi("지연 출고", f"{d['delay_count']:,}건", f"전체 {d['total']:,}건 중"),
        kpi(f"목표 {tg}까지 필요한 정시", f"{d['gap_to_target']:,}건",
            f"목표 정시 {d['target_on_time']:,}건 − 현재 {d['on_time']:,}건"),
    ]) + "</div>", unsafe_allow_html=True)
    return True


def render_center_detail(conn, month: str, center: str) -> None:
    r = calc.get_center_delay(conn, month, center)
    if r["status"] != "ok":
        st.info(f"{NO_DATA}: {r['reason']}")
        return
    d = r["data"]

    st.markdown("**지연 원인 구성**")
    total = sum(c["count"] for c in d["causes"])
    rows = [{"원인": CAUSE_LABEL_KO[c["cause"]], "건수": f"{c['count']:,}",
             "비중": f"{c['count'] / total * 100:.1f}%" if total else NO_DATA} for c in d["causes"]]
    rows.append({"원인": "합계", "건수": f"{total:,}", "비중": "100.0%" if total else NO_DATA})
    st.table(pd.DataFrame(rows).set_index("원인"))
    st.caption(f"대사: 원인 합계 {total:,} = 지연 출고 {d['delay_count']:,} "
               + ("✔ 일치" if total == d["delay_count"] else "▼ 불일치(확인 필요)")
               + " · 원인 미확인은 다른 원인에 넣지 않고 따로 셉니다.")

    p = _delay_items(conn, month, center)
    if p["status"] != "ok":
        st.info(f"{NO_DATA}: {p['reason']}")
        return
    items = p["data"]["items"]
    st.markdown("**지연 심각도** (재무·고객·시간 3축 중 최고값)")
    lv = p["data"]["summary"]["by_level"]
    labels = {1: "1 경미", 2: "2 보통", 3: "3 주의", 4: "4 중대", 5: "5 치명"}
    st.table(pd.DataFrame([{"단계": labels[k], "건수": f"{v:,}"} for k, v in lv.items()]).set_index("단계"))

    st.markdown("**지연 주문 목록**")
    opts = ["전체"] + [CAUSE_LABEL_KO[c["cause"]] for c in d["causes"]]
    k = f"cause_{month}_{center}"
    c1, c2 = st.columns([2, 1])
    pick = c1.selectbox("원인으로 좁히기", opts, key=k)
    shown = [i for i in items if pick == "전체" or CAUSE_LABEL_KO[i["cause"]] == pick]
    pages = max(1, -(-len(shown) // PAGE_SIZE))
    page = c2.number_input(f"쪽 (1~{pages})", 1, pages, 1, key=f"{k}_page")
    chunk = shown[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    st.dataframe(pd.DataFrame([{
        "주문 ID": i["order_id"], "고객": i["customer_id"], "마감": i["cutoff_ts"].replace("T", " ")[:16],
        "실제 출고": (i["actual_ship_ts"] or "미출고").replace("T", " ")[:16],
        "공정": PROCESS_KO[i["process"]] if i["cause_status"] == "confirmed" else "— (미확인)",
        "교대조": SHIFT_KO.get(i["shift"], i["shift"]),
        "원인": CAUSE_LABEL_KO[i["cause"]], "원인 확인 상태": STATUS_KO.get(i["cause_status"], i["cause_status"]),
        "심각도": labels[i["severity"]["level"]] if i["severity"] else "수동 확인"} for i in chunk]),
        hide_index=True, width="stretch")
    st.caption(f"{len(shown):,}건 중 {(page - 1) * PAGE_SIZE + 1 if chunk else 0}~{(page - 1) * PAGE_SIZE + len(chunk)}번째 "
               f"(한 쪽 {PAGE_SIZE}건). 원인이 미확인인 주문의 공정 기록은 근거가 없어 표시하지 않습니다.")

    with st.expander("통지문 초안 보기 (고객에게 보내기 전 사람이 확인)"):
        notable = [i for i in chunk if i["notice"]]
        if not notable:
            st.write(f"{NO_DATA}: 이 쪽에는 통지문을 만들 수 있는 주문이 없습니다.")
        else:
            oid = st.selectbox("주문", [i["order_id"] for i in notable], key=f"{k}_notice")
            it = next(i for i in notable if i["order_id"] == oid)
            st.code(it["notice"], language=None, wrap_lines=True)
            polisher = ai_gate.wording_toggle("notice", key=f"{k}_ai_notice")
            if polisher:
                text, rep = wording.polish_with_report(it["notice"], wording.allowed_from_text(it["notice"]), polisher)
                st.code(text, language=None, wrap_lines=True)
                ai_gate.wording_caption(rep)
            if it["needs_review"]:
                st.caption(f"확인 필요: {it['needs_review']}")
            st.caption("초안입니다. 자동 발송은 하지 않으며 보상·재발방지 약속과 고객 손익 언급은 넣지 않습니다.")


# --- #22 개선안 비교 -----------------------------------------------------------------

def _bar(df: pd.DataFrame, col: str, title: str) -> alt.Chart:
    base = alt.Chart(df).encode(
        x=alt.X("안:N", sort=None, axis=alt.Axis(title=None, labelAngle=0, labelFontSize=12)),
        y=alt.Y(f"{col}:Q", axis=alt.Axis(title=None, grid=True, gridOpacity=0.25)))
    bars = base.mark_bar(cornerRadiusEnd=4, size=48).encode(
        color=alt.Color("안:N", scale=alt.Scale(domain=list(BAR_COLORS), range=list(BAR_COLORS.values())), legend=None),
        tooltip=["안", col])
    labels = base.mark_text(dy=-8, fontSize=13, fontWeight="bold", color="#596579").encode(text=alt.Text(f"{col}:Q", format=",.1f" if col.startswith("월") else ",d"))
    return (bars + labels).properties(height=220, title=alt.TitleParams(title, anchor="start", fontSize=13))


def render_scenarios(conn, month: str, center: str) -> None:
    base = calc.get_center_delay(conn, month, center)
    if base["status"] != "ok":
        st.info(f"{NO_DATA}: {base['reason']}")
        return
    b = base["data"]
    st.markdown('<span class="badge">가상 시나리오</span> 물량은 기준월 건수로 고정, 개선 건수·비용은 예시 입력값입니다. '
                '각 안은 기준에서 따로 계산하며(합산하지 않음) 원본 실적은 바뀌지 않습니다.', unsafe_allow_html=True)

    defaults = DEFAULTS_BY_CENTER[center]
    vals = {n: list(v) for n, v in defaults.items()}
    with st.expander("내 값으로 바꿔 보기 (선택)"):
        for n in defaults:
            a, c = st.columns(2)
            vals[n][0] = a.number_input(f"안 {n} 개선 건수(건)", 0, 100_000, defaults[n][0], step=10, key=f"sc_{n}_n_{month}_{center}")
            vals[n][1] = c.number_input(f"안 {n} 월 추가비용(원)", 0, 1_000_000_000, defaults[n][1], step=100_000, key=f"sc_{n}_c_{month}_{center}")

    def run(v):
        return calc.compare_scenarios(conn, month, center, [
            {"name": n, "extra_on_time": int(x[0]), "monthly_cost_krw": int(x[1])} for n, x in v.items()])

    res = run(vals)
    if res["status"] != "ok":  # 거절 사유를 보여주고, 표는 그 센터의 예시 입력값으로 계속 보여 준다
        st.error(f"입력을 확인해 주세요: {res['reason']}")
        res = run({n: list(v) for n, v in defaults.items()})
    if res["status"] != "ok":  # 예시 값마저 거절되면(자료가 바뀐 경우) 결과를 그리지 않는다
        st.info(f"{NO_DATA}: 이 센터는 예시 값으로 개선안을 계산할 수 없습니다. 입력을 바꿔 보세요.")
        return
    out, base_ = res["data"]["results"], res["data"]["baseline"]
    tg = ui_common.tgt(res["data"]["target_rate"])
    goal = f"목표 {tg} 달성"

    rows = [{"안": "기준", "추가 정시(건)": "0", "예상 정시율": pct(base_["rate"]), "월 추가비용(백만원)": "0",
             "건당 비용(원)": "—", goal: "✔ 달성" if base_["meets_target"] else "▼ 미달", "부족 건수": f"{base_['shortfall']:,}"}]
    for o in out:
        rows.append({"안": f"안 {o['name']}", "추가 정시(건)": f"{o['extra_on_time']:,}",
                     "예상 정시율": pct(o["projected_rate"]), "월 추가비용(백만원)": mil(o["monthly_cost_krw"]),
                     "건당 비용(원)": f"{o['cost_per_order_krw']:,}",
                     goal: "✔ 달성" if o["meets_target"] else "▼ 미달", "부족 건수": f"{o['shortfall']:,}"})
    st.table(pd.DataFrame(rows).set_index("안"))

    chart = pd.DataFrame({"안": [r["안"] for r in rows],
                          "목표까지 부족 건수": [base_["shortfall"]] + [o["shortfall"] for o in out],
                          "월 추가비용(백만원)": [0.0] + [o["monthly_cost_krw"] / 1e6 for o in out]})
    c1, c2 = st.columns(2)
    c1.altair_chart(_bar(chart, "목표까지 부족 건수", f"목표 {tg}까지 부족한 건수 (적을수록 좋음)"), width="stretch")
    c2.altair_chart(_bar(chart, "월 추가비용(백만원)", "월 추가비용 (백만원)"), width="stretch")
    st.caption("막대 값은 위 표와 같은 숫자입니다. 막대 길이는 0에서 시작합니다.")
    st.markdown("**다음 단계 제안** 비슷한 물량의 교대조 하나에서 안을 시험해 정시율·추가 근무시간·주문당 비용을 실제로 비교해 보는 것을 제안합니다. "
                "이 표의 효과는 입력 가정에 따른 계산이며 실제 효과는 시험 후 확인이 필요합니다.")
