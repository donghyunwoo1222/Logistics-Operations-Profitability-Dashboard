"""자동화 효과: 수작업 가정과 자동 처리 실측을 구분해 보여 준다."""
import streamlit as st

from app import ui_common as U
from app import ui_effect

st.title("자동화 효과")
st.caption("수작업 시간(가정)과 자동 처리 시간(실측)을 섞지 않고 따로 보여 줍니다.")
U.howto("이 화면이 답하는 것: 이 자동화가 사람이 하던 일을 얼마나 줄일 것으로 보이는지.",
        "먼저 볼 숫자: '월 절감 시간'과 '월 순절감 비용'. 둘 다 사람이 정한 가정(✎ 가정)에 기대므로 실제 절감 실적이 아닙니다.",
        "'Before 수작업'은 사람이 정한 가정, 'After 자동'은 코드를 실제로 돌려 잰 시간(⏱ 실측)입니다. 가정 칸의 숫자를 바꾸면 결과가 바로 바뀝니다.")
ui_effect.render_effect(None)
