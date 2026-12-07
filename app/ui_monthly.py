"""화면 조각: 월간 운영 보고서(#29)와 숫자 가드(#30). streamlit_app.py 가 render_monthly(conn) 를 부른다.

화면은 표시만 한다. 문서는 monthly_report.build, 숫자 검사는 number_guard.check 가 한다. 모든 데이터는 가상이다.
"""
from __future__ import annotations

import streamlit as st

from app import ai_gate, monthly_report, number_guard, ui_settlement

MONTHS = [f"2026-{m:02d}" for m in range(6, 13)]
DEFAULT_MONTH = "2026-11"


def render_monthly(conn) -> None:
    month = st.selectbox("보고 월", MONTHS, index=MONTHS.index(DEFAULT_MONTH), key="monthly_month")
    polisher = ai_gate.wording_toggle("report", key="monthly_ai")
    # 정산 대조 페이지에서 처리한 승인·보류가 보고서 건수에 반영되도록 같은 세션 복사본을 읽는다(계산은 monthly_report 가 한다)
    rep = monthly_report.build(ui_settlement.work_conn(conn), month, polisher)
    if "wording" in rep:
        ai_gate.wording_caption(rep["wording"])
    guard = number_guard.check(rep["markdown"], rep["allowed"])  # AI 를 썼어도 내려받기는 이 가드가 정한다

    # 상태는 색이 아니라 글자로도 말한다(통과/차단 + 개수)
    if rep["status"] == "no_data":
        st.info(f"자료 없음: {rep['reason']}")
    elif rep["status"] == "invalid":
        st.error(f"입력 오류: {rep['reason']}")
    elif guard.ok:
        bound = getattr(guard, "bound_checked", None)  # 백엔드가 주면 값·단위까지 맞춘 개수를 함께 보여 준다
        st.success(f"숫자 가드 통과: 문장 속 숫자·기간 {guard.checked}개가 모두 계산 결과에 있습니다"
                   + (f" (매출·운영비·영업이익·이익률 뒤의 첫 숫자 {bound}개는 해당 항목의 값·단위와도 일치)." if bound else "."))
    else:
        st.error(f"숫자 가드 차단: 근거 없는 숫자 {len(guard.violations)}개. {guard.reason}")

    blocked = rep["status"] == "ok" and not guard.ok  # 가드에 걸린 문서는 내려받지 못하게 한다
    st.download_button("Markdown 내려받기", rep["markdown"], file_name=f"monthly-report-{month}.md",
                       mime="text/markdown", disabled=blocked)
    with st.container(border=True):
        # 미리보기는 화면 제목(subheader)보다 커지지 않게 제목 단계를 낮춘다(내려받는 문서는 그대로)
        st.markdown(rep["markdown"].replace("\n## ", "\n##### ").replace("# 월간", "#### 월간", 1))

    with st.expander("문장 속 숫자 검사해 보기"):
        st.caption("보고서를 근거로 한 문장을 붙여 넣으면, 근거 수치에 없는 숫자를 찾아 알려줍니다. 외부로 전송하지 않습니다.")
        s = st.text_area("검사할 문장", value="", key="monthly_guard_text", height=80)
        if s.strip():
            r = number_guard.check(s, rep["allowed"])
            (st.success if r.ok else st.error)("통과: 모든 숫자가 근거 수치와 같습니다." if r.ok else f"차단: {r.reason}")
