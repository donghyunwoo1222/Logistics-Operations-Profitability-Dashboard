"""센터 지연·개선안: 지연 원인 대사, 심각도, 지연 주문, 통지문 초안과 개선안 A/B 비교."""
import streamlit as st

from app import ui_center
from app import ui_common as U

conn = U.get_conn()
st.title("센터 지연·개선안")
st.caption("센터를 고르면 정시 출고가 늦어진 원인과 주문을 보고, 개선안 두 가지를 가상으로 비교합니다.")
month = st.session_state.month
st.caption(f"기준 월: {month} (왼쪽 메뉴의 공통 필터에서 바꿉니다)")
st.selectbox("지연을 볼 센터", [U.ALL] + U.CENTERS, key="delay_center",
             format_func=lambda c: "센터를 선택하세요" if c == U.ALL else U.CENTER_NAMES[c])
dc = st.session_state.delay_center
if dc == U.ALL:
    st.info("센터를 고르면 지연 원인과 주문 목록을 보여 줍니다. '고객·센터 분석'의 상세 보기로도 열립니다.")
    st.stop()
if not ui_center.render_center_cards(conn, month, dc):
    st.stop()
t_cause, t_plan = st.tabs(["지연 원인·주문", "개선안 A/B 비교"])
with t_cause:
    ui_center.render_center_detail(conn, month, dc)
with t_plan:
    ui_center.render_scenarios(conn, month, dc)
