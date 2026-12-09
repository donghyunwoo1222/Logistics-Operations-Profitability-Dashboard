"""개요: 선택한 월의 핵심 지표와 추이, 규칙 기반 리포트."""
import pandas as pd
import streamlit as st

from app import calc, ui_center
from app import ui_common as U

conn = U.get_conn()
st.title("개요")
st.caption("선택한 월의 매출·운영비·영업이익·정시 출고율과 월간 리포트를 한 화면에서 봅니다.")
U.scope_caption()
ctx = U.load_summary(conn)
if ctx is None:
    st.stop()
d, sc = ctx["d"], ctx["scope"]
ot, tg = d["on_time"]["rate"], d["on_time"]["target_rate"]
U.howto("이 화면이 답하는 것: 이번 달 장사가 남았는지, 약속한 정시 출고를 지켰는지.",
        f"먼저 볼 숫자: 영업이익 {U.fm(d['operating_profit'])}백만원(= 매출 {U.fm(d['revenue'])} − 운영비 {U.fm(d['opex'])})과 "
        f"정시 출고율 {U.pct(ot)}(목표 {U.pct(tg)}).",
        f"좋음: 영업이익이 양수이고 전월보다 줄지 않음, 정시 출고율이 {U.pct(tg)} 이상. 나쁨: 붉은 '▼' 표시(적자·목표 미달).")
U.kpi_cards(d, ctx["prev"])

st.subheader("월별 매출·운영비")
window = U.MONTHS[: U.MONTHS.index(sc.month) + 1][-6:]
rows = []
for m in window:
    r = calc.get_month_summary(conn, m, sc.center, sc.customer)
    if r["status"] == "ok":
        rows.append({"월": m, "매출": r["data"]["revenue"] / 1e6, "운영비": r["data"]["opex"] / 1e6})
trend = pd.DataFrame(rows)
if len(trend) < len(window):
    st.caption("센터·고객 필터는 자료가 있는 달만 표시됩니다(6~10월은 회사 전체 합계만 존재).")
if trend.empty:
    st.info(U.NO_DATA)
else:
    st.bar_chart(trend.set_index("월"), color=["#14284b", "#0f9d8f"], stack=False)
    with st.expander("차트 원값 표 (백만원)"):
        st.dataframe(trend, hide_index=True, width="stretch")

st.subheader("월별 추세: 센터 정시율·고객 이익")
tr = calc.get_trend(conn)
if tr["status"] != "ok":
    st.info(U.NO_DATA)
else:
    st.caption("8~10월 센터·고객 분해는 **가정값**입니다(회사 합계는 확정값과 같습니다). 정시율과 고객 이익이 서로의 원인이라는 뜻이 아니며 "
               "인과를 가정하지 않았습니다. 6~7월은 회사 합계만 있어 분해가 없고, 센터·고객 필터와 무관한 전체 추세입니다.")
    det = [m for m in tr["data"]["months"] if m["centers"] and m["customers"]]
    label = lambda m: f"{m['month']} (가정)" if m["assumed"] else m["month"]
    rate = pd.DataFrame({f"{c}센터": [m["centers"][c]["rate"] * 100 for m in det] for c in sorted(det[0]["centers"])},
                        index=[label(m) for m in det])
    profit = pd.DataFrame({f"고객 {c}": [m["customers"][c]["profit"] / 1e6 for m in det] for c in sorted(det[0]["customers"])},
                          index=[label(m) for m in det])
    left, right = st.columns(2)
    left.markdown("**센터별 정시 출고율(%)**")
    left.line_chart(rate)
    right.markdown("**고객별 영업이익(백만원)**")
    right.line_chart(profit)
    with st.expander("추세 원값 표"):
        st.dataframe(rate.round(1).join(profit.round(1)), width="stretch")

st.subheader("월간 리포트")
with st.container(border=True):
    ui_center.render_report(conn, sc.month, sc.center, sc.customer)
