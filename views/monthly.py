"""월간 보고서: 보고서 미리보기, 숫자 가드, Markdown 내려받기."""
import streamlit as st

from app import ui_common as U
from app import ui_monthly

st.title("월간 보고서")
st.caption("월을 고르면 보고서를 만들고, 문장 속 숫자가 계산 결과와 같은지 검사해 내려받게 합니다.")
ui_monthly.render_monthly(U.get_conn())
