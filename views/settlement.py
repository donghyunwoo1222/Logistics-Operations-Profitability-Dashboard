"""정산 대조·검토 큐: 청구 행별 차액, 검토 큐 처리, 처리 이력."""
import streamlit as st

from app import ui_common as U
from app import ui_settlement

st.title("정산 대조·검토 큐")
st.caption("청구서를 계약 단가와 한 행씩 대조하고, 사람이 볼 건을 승인·보류·반려로 처리합니다.")
ui_settlement.render_settlement(U.get_conn())
