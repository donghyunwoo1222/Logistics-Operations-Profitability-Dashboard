"""월간 보고서: 보고서 미리보기, 숫자 가드, Markdown 내려받기."""
import streamlit as st

from app import ui_common as U
from app import ui_monthly

st.title("월간 보고서")
st.caption("월을 고르면 보고서를 만들고, 문장 속 숫자가 계산 결과와 같은지 검사해 내려받게 합니다.")
U.howto("이 화면이 답하는 것: 한 달 운영 결과를 한 장의 문서로 정리하면 어떤 모습인지, 문장 속 숫자가 믿을 만한지.",
        "먼저 볼 것: 위쪽 초록색 '숫자 가드 통과' 상자. 가드는 문장 속 숫자가 계산 결과에 있는지 대조합니다.",
        "좋음: 통과이면 Markdown으로 내려받을 수 있음. 나쁨: '차단'이면 근거 없는 숫자가 있어 내려받기가 막힙니다.")
ui_monthly.render_monthly(U.get_conn())
