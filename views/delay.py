"""센터 지연·개선안: 지연 원인 대사, 심각도, 지연 주문, 통지문 초안과 개선안 A/B 비교."""
import streamlit as st

from app import calc, ui_center
from app import ui_common as U

conn = U.get_conn()
st.title("센터 지연·개선안")
st.caption("센터를 고르면 정시 출고가 늦어진 원인과 주문을 보고, 개선안 두 가지를 가상으로 비교합니다.")
T = U.tgt(calc.on_time_target()["data"]["target_rate"])
U.howto(f"이 화면이 답하는 것: 센터의 정시 출고가 왜 늦어졌는지, 어떤 개선안이 목표 {T}에 닿는지.",
        f"먼저 볼 숫자: 맨 위 '목표 {T}까지 필요한 정시' 건수. 원인 표의 합계는 지연 출고 건수와 같아야 하고, 원인 미확인은 따로 셉니다.",
        f"개선안은 '목표 {T} 달성'이 ✔이면 목표에 닿는 안, ▼이면 부족한 건수만큼 모자란 안입니다(입력값에 따른 가상 계산).")
month = st.session_state.month
st.caption(f"기준 월: {month} (왼쪽 메뉴의 공통 필터에서 바꿉니다)")
st.selectbox("지연을 볼 센터", [U.ALL] + U.CENTERS, key="delay_center",
             format_func=lambda c: "센터를 선택하세요" if c == U.ALL else U.CENTER_NAMES[c])
dc = st.session_state.delay_center
if dc == U.ALL:
    st.info("센터를 고르면 지연 원인과 주문 목록을 보여 줍니다. '고객·센터 분석'의 상세 보기로도 열립니다.")
    st.stop()
res = calc.get_center_delay(conn, month, dc)
if res["status"] == "ok":
    st.markdown("> " + ui_center.delay_conclusion(U.CENTER_NAMES[dc], res["data"], month))
if not ui_center.render_center_cards(conn, month, dc):
    st.stop()
t_cause, t_plan = st.tabs(["지연 원인·주문", "개선안 A/B 비교"])
with t_cause:
    ui_center.render_center_detail(conn, month, dc)
with t_plan:
    ui_center.render_scenarios(conn, month, dc)
