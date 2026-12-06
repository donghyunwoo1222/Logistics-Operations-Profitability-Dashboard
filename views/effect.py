"""자동화 효과: 수작업 가정과 자동 처리 실측을 구분해 보여 준다."""
import streamlit as st

from app import ui_effect

st.title("자동화 효과")
st.caption("수작업 시간(가정)과 자동 처리 시간(실측)을 섞지 않고 따로 보여 줍니다.")
ui_effect.render_effect(None)
