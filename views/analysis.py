"""고객·센터 분석: 센터별 정시 출고율과 고객 수익성 표, 상세 보기."""
import pandas as pd
import streamlit as st

from app import calc
from app import ui_common as U

conn = U.get_conn()
st.title("고객·센터 분석")
st.caption("어느 센터가 정시 출고 목표에 못 미치고, 어느 고객이 적자인지 표로 좁혀 봅니다.")
U.scope_caption()
ctx = U.load_summary(conn)
if ctx is None:
    st.stop()
d, sc = ctx["d"], ctx["scope"]
U.howto("이 화면이 답하는 것: 어느 센터가 정시 출고 목표에 못 미치고, 어느 고객이 적자인지.",
        "먼저 볼 것: 센터 표에서 '▼ 미달' 행, 고객 표에서 '▼ 적자' 행. 고객 표는 이익률이 낮은 순이라 맨 위가 가장 급합니다.",
        "'상세 보기'는 그 센터(지연 페이지로 이동)나 고객만 골라 보는 버튼입니다. 월은 그대로입니다.")
st.markdown("> " + U.conclusion_line(d, sc))
U.kpi_cards(d, ctx["prev"], only=("profit", "margin", "ontime"))

if st.session_state.pop("go_delay", False):  # 센터 상세 보기를 눌렀으면 지연 페이지로 옮겨 간다(필터는 콜백이 이미 바꿨다)
    st.switch_page("views/delay.py")
t_center, t_cust = st.tabs(["센터별 정시 출고율", "고객 수익성"])

with t_center:
    crow = []
    for c in U.CENTERS:
        r = calc.get_month_summary(conn, sc.month, c, sc.customer)
        o = r["data"]["on_time"] if r["status"] == "ok" else None
        if o and o["total"]:
            miss = not o["meets_target"]  # calc 의 반올림 전 판정
            crow.append({"센터": U.CENTER_NAMES[c], "정시/전체": f"{o['on_time']:,}/{o['total']:,}",
                         "정시 출고율": U.pct(o["rate"]), "판정": "▼ 미달" if miss else "✔ 충족"})
        else:
            crow.append({"센터": U.CENTER_NAMES[c], "정시/전체": U.NO_DATA, "정시 출고율": U.NO_DATA, "판정": "—"})
    st.dataframe(pd.DataFrame(crow).style.map(
        lambda v: "color:#b42318;font-weight:700" if "미달" in str(v) else
        ("color:#0f766e;font-weight:700" if "충족" in str(v) else ""), subset=["판정"]),
        hide_index=True, width="stretch")
    st.caption(f"목표 {U.pct(d['on_time']['target_rate'])} 이상이면 충족. 판정은 반올림 전 값 기준. 상세 보기를 누르면 '센터 지연·개선안' 페이지가 같은 센터로 열립니다.")
    for col, c in zip(st.columns(len(U.CENTERS)), U.CENTERS):
        col.button(f"{U.CENTER_NAMES[c]} 상세 보기", key=f"drill_c_{c}", on_click=U.drill, args=("center", c, True), width="stretch")

with t_cust:
    prow = []
    for cu in d["customers"]:
        r = calc.get_month_summary(conn, sc.month, sc.center, cu["customer"])  # 이익률은 calc 가 계산
        mg = r["data"]["margin"] if r["status"] == "ok" else None
        prow.append({"고객": cu["customer"], "매출": U.fm(cu["revenue"]), "운영비": U.fm(cu["opex"]),
                     "이익": U.fm(cu["profit"]), "이익률": U.pct(mg), "_m": mg if mg is not None else 9,
                     "상태": "▼ 적자" if cu["customer"] in d["loss_customers"] else "정상"})  # 적자 판정은 calc
    if prow:
        pdf = pd.DataFrame(prow).sort_values("_m").drop(columns="_m")
        st.dataframe(pdf.style.map(lambda v: "color:#b42318;font-weight:700" if "적자" in str(v) else "", subset=["상태"]),
                     hide_index=True, width="stretch")
        st.caption("이익률 낮은 순. 상세 보기는 공통 필터의 고객만 바꿉니다.")
        for col, cu in zip(st.columns(len(pdf)), pdf["고객"]):
            col.button(f"고객 {cu} 상세 보기", key=f"drill_u_{cu}", on_click=U.drill, args=("customer", cu), width="stretch")
    else:
        st.info(f"{U.NO_DATA}: 이 달은 회사 전체 합계만 있어 고객별 자료가 없습니다.")
