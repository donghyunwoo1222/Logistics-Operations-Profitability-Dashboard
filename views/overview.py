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

st.subheader("월간 리포트")
with st.container(border=True):
    ui_center.render_report(conn, sc.month, sc.center, sc.customer)
