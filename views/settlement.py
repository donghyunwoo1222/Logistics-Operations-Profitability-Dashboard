"""정산 대조·검토 큐: 청구 행별 차액, 검토 큐 처리, 처리 이력."""
import streamlit as st

from app import ui_common as U
from app import ui_settlement

st.title("정산 대조·검토 큐")
st.caption("청구서를 계약 단가와 한 행씩 대조하고, 사람이 볼 건을 승인·보류·반려로 처리합니다.")
U.howto("이 화면이 답하는 것: 협력사 청구액이 계약 단가 × 수량과 맞는지.",
        "먼저 볼 숫자: '불일치' 건수와 그 차액(청구액 − 기대액). '보류'는 단가 없음·중복 같은 이유로 금액을 추정하지 않고 사람이 보는 건입니다.",
        "좋음: 모두 '✔ 일치'. 나쁨: '▼ 과소 청구'(덜 청구)·'▲ 초과 청구'(더 청구). 처리는 이 데모의 메모리 DB에만 반영됩니다.")
ui_settlement.render_settlement(U.get_conn())
