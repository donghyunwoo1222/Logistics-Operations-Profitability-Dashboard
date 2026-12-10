"""Streamlit 진입점. 왼쪽 메뉴(st.navigation)로 8개 페이지를 나누고, 공통 필터는 사이드바에 둔다.

각 페이지는 views/*.py 이며 calc 함수 반환값만 렌더한다(계산식 복제 금지, docs/CONTRACT.md).
메뉴 구성: 매일 보기(개요·고객/센터 분석·센터 지연·정산 대조) · 필요할 때(시뮬레이터·글로벌 운송·자동화 효과·월간 보고서). 모든 데이터는 가상이다.
"""
import streamlit as st

from app import ai_gate
from app import ui_common as U

st.set_page_config(page_title="물류 운영·손익 대시보드", layout="wide")
st.markdown(U.CSS, unsafe_allow_html=True)
U.init_state()

PAGES = {
    "매일 보기": [
        st.Page("views/overview.py", title="개요", url_path="overview", default=True),
        st.Page("views/analysis.py", title="고객·센터 분석", url_path="analysis"),
        st.Page("views/delay.py", title="센터 지연·개선안", url_path="delay"),
        st.Page("views/settlement.py", title="정산 대조·검토 큐", url_path="settlement"),
    ],
    "필요할 때": [
        st.Page("views/simulator.py", title="절감 시뮬레이터", url_path="simulator"),
        st.Page("views/global_ship.py", title="글로벌 운송", url_path="global"),
        st.Page("views/effect.py", title="자동화 효과", url_path="effect"),
        st.Page("views/monthly.py", title="월간 보고서", url_path="monthly"),
    ],
}
FILTERED = {"개요", "고객·센터 분석", "절감 시뮬레이터", "센터 지연·개선안"}  # 공통 필터가 적용되는 페이지

pg = st.navigation(PAGES)
U.sidebar_filters(pg.title in FILTERED)
st.sidebar.caption("가상 3PL 데이터 · 금액 단위 백만원")
ai_gate.sidebar_panel()  # 모든 페이지 공통. 기본은 '꺼짐'
pg.run()
