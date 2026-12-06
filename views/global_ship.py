"""글로벌 운송: 한국–독일 가상 1건의 지연·대체편·통지, 환율 효과와 추가 운임, 견적·서류 점검."""
import streamlit as st

from app import ui_common as U
from app import ui_global

st.title("글로벌 운송")
st.caption("한국에서 독일로 가는 가상 운송 1건의 지연 판정과 비용을 환율 효과와 추가 운임으로 나눠 봅니다. 모든 값은 가정입니다.")
ui_global.render_global(U.get_conn())
