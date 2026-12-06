"""절감 시뮬레이터: 항목별 절감률을 넣으면 월·연 절감액과 개선 후 영업이익을 보여 준다(가정 기반)."""
import streamlit as st

from app import calc
from app import ui_common as U

conn = U.get_conn()
st.title("절감 시뮬레이터")
st.caption("비용 항목별 절감률을 넣어 보면 월 절감액과 개선 후 영업이익이 나옵니다. 확정 실적은 바뀌지 않습니다.")
U.scope_caption()
ctx = U.load_summary(conn)
if ctx is None:
    st.stop()
d, sc = ctx["d"], ctx["scope"]
U.kpi_cards(d, ctx["prev"], only=("revenue", "profit", "margin"))

cost = d["cost"]
if cost is None:
    st.info(f"{U.NO_DATA}: 이 달·필터는 비용 항목(인건비·운송비·기타) 자료가 없습니다.")
    st.stop()


def sync(src, dst):
    st.session_state[dst] = st.session_state[src]


left, right = st.columns([3, 2])
rates = {}
with left:
    st.subheader("절감률 입력")
    for k, label in U.COST_LABELS.items():
        n, s = f"rn_{k}_{sc.sig}", f"rs_{k}_{sc.sig}"
        st.session_state.setdefault(n, 0)
        st.session_state.setdefault(s, 0)
        a, b = st.columns([1, 2])
        a.number_input(f"{label} 절감률(%)", 0, 20, step=1, key=n, on_change=sync, args=(n, s),
                       help="0~20 사이 정수만 입력할 수 있습니다. 범위를 벗어나면 이전 값이 유지됩니다.")
        b.slider(f"{label} {U.fm(cost[k])}백만원", 0, 20, key=s, on_change=sync, args=(s, n))
        rates[k] = st.session_state[n]

with right:
    st.subheader("결과")
    base = {"revenue": d["revenue"], "operating_profit": d["operating_profit"], **cost}
    sv = calc.simulate_savings(rates, base)
    if sv["status"] != "ok":
        st.error(sv["reason"])
    else:
        s = sv["data"]
        m1, m2 = st.columns(2)
        m1.metric("월 절감액(백만원)", U.fm(s["monthly_saving"]))
        m2.metric("연 환산(백만원)", U.fm(s["annual_saving"]))
        m3, m4 = st.columns(2)
        m3.metric("개선 후 영업이익(백만원)", U.fm(s["profit_after"]))
        m4.metric("영업이익률", f"{U.pct(d['margin'])} → {U.pct(s['margin_after'])}")
    st.caption("가정: 품질·물량·매출은 그대로 두고 비용만 줄어든다고 본 시뮬레이션이며 확정 실적은 바뀌지 않습니다.")
