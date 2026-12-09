"""화면 조각: 자동화 효과 측정(이슈 #31, AX-5). streamlit_app.py 가 render_effect(conn) 를 호출한다.

계산은 app.effect 만 쓴다(compute_effect / measure_automation). 이 파일은 입력·표시·단위 환산만 한다.
'가정'(사람이 정한 값)과 '실측'(코드를 실제로 돌려 잰 값)은 라벨·아이콘·테두리 모양·색을 함께 써서 구분한다.
모든 데이터는 가상이다. 효과 수치는 가정 기반 시뮬레이션이다.
"""
from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

from app import effect

KEY = "effect_measured"  # 실측 결과를 세션에 보관(가정을 바꿔도 다시 재지 않는다)
A_TAG = '<span class="fx-tag fx-a">✎ 가정</span>'
M_TAG = '<span class="fx-tag fx-m">⏱ 실측</span>'
COLORS = {"Before 수작업(가정)": "#b45309", "After 자동(실측)": "#0d9488"}  # 값은 막대 위 글자·아래 표에도 있다
CSS = """<style>
.fx-tag{display:inline-block;border-radius:4px;padding:0 .45rem;font-size:.78rem;font-weight:700;margin-right:.35rem;white-space:nowrap}
.fx-a{background:#fff7ed;color:#92400e;border:1.5px dashed #92400e}
.fx-m{background:#0f766e;color:#fff;border:1.5px solid #0f766e}
.kpi.fx-ka{border-top:3px dashed #92400e}
.kpi.fx-km{border-top:3px solid #0f766e}
.fx-note{border-left:4px solid #92400e;background:#fff7ed;color:#1d2939;padding:.5rem .8rem;border-radius:0 6px 6px 0;font-size:.9rem;margin:.2rem 0 .8rem}
@media(max-width:480px){.fx-kpis{grid-template-columns:1fr}}
</style>"""


_KO = {"wage_krw_per_hour": "시급", "automation_cost_krw_month": "자동화 운영비", "ax1.minutes_per_unit": "AX-1 분",
       "ax2.minutes_per_unit": "AX-2 분", "ax3.minutes_per_unit": "AX-3 분"}


def _ko(reason: str) -> str:
    for k, v in _KO.items():
        reason = reason.replace(k, v)
    return reason


def _tile(tag, label, value, sub, cls) -> str:
    return (f'<div class="kpi {cls}"><div class="l">{tag}{label}</div><div class="v">{value}</div>'
            f'<div class="s">{sub}</div></div>')


def _won(x: float) -> str:
    return f"{x:,.0f}원"


def _bar(title: str, manual_min: float, auto_sec: float) -> alt.Chart:
    """한 모듈의 Before(분)·After(분) 막대. 모듈마다 눈금이 달라 따로 그린다(0에서 시작)."""
    df = pd.DataFrame({"구분": list(COLORS), "분": [manual_min, auto_sec / 60],
                       "값": [f"{manual_min:,.1f}분", f"{auto_sec:,.2f}초"]})
    base = alt.Chart(df).encode(x=alt.X("구분:N", sort=None, axis=alt.Axis(title=None, labels=False, ticks=False)),
                                y=alt.Y("분:Q", axis=alt.Axis(title="분", grid=True, gridOpacity=0.25)))
    bars = base.mark_bar(cornerRadiusEnd=4, size=40).encode(
        color=alt.Color("구분:N", scale=alt.Scale(domain=list(COLORS), range=list(COLORS.values())),
                        legend=alt.Legend(title=None, orient="bottom", labelLimit=240)),
        tooltip=["구분", "값"])
    text = base.mark_text(dy=-8, fontSize=12, fontWeight="bold", color="#8b94a3").encode(text="값:N")
    return (bars + text).properties(height=200, title=alt.TitleParams(title, anchor="start", fontSize=13))


def _inputs() -> dict:
    """가정 입력. 범위는 위젯이 아니라 effect 가 검증한다(범위 밖 값은 거절 메시지로 보여 주려고 min/max 를 두지 않음)."""
    d = effect.DEFAULT_ASSUMPTIONS
    st.markdown(f'{A_TAG}<b>수작업 가정 입력</b> 숫자를 바꾸면 아래 결과가 바로 다시 계산됩니다.', unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    wage = c1.number_input("시급(원)", value=float(d["wage_krw_per_hour"]), step=1000.0, format="%g", key="fx_wage",
                           help="가정값. 실제 인건비가 아닙니다.")
    cost = c2.number_input("자동화 운영비(원/월)", value=float(d["automation_cost_krw_month"]), step=10000.0,
                           format="%g", key="fx_cost", help="가정값. 점검 2시간 × 시급.")
    mods = {}
    for col, (k, m) in zip(st.columns(3), d["modules"].items()):
        mods[k] = {"minutes_per_unit": col.number_input(f"{m['label']} — {m['unit']}당 분", value=float(m["minutes_per_unit"]),
                                                        step=0.5, format="%g", key=f"fx_min_{k}")}
    return {"wage_krw_per_hour": wage, "automation_cost_krw_month": cost, "modules": mods}


def render_effect(conn=None) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="fx-note"><b>가상 데이터 기준 추정이며 실제 현업 효과가 아닙니다.</b> '
                f'{A_TAG}은 사람이 정한 가정이고 {M_TAG}은 이 코드를 실제로 돌려 잰 값입니다. 둘을 섞어 계산하지 않고 따로 표시합니다.</div>',
                unsafe_allow_html=True)
    user = _inputs()

    st.markdown(f"{M_TAG}<b>자동 처리 시간 실측</b>", unsafe_allow_html=True)
    st.markdown("아래 버튼은 이 앱의 월마감·정산 대조·지연 분류 코드를, 가상 데이터를 넣은 임시 메모리 DB에서 실제로 돌려 걸린 시간을 잽니다. "
                "초 단위이고 실행할 때마다 조금씩 다릅니다.")
    st.markdown("**이 실측에는 AI가 쓰이지 않습니다.** 월마감·정산 대조·지연 분류는 모두 규칙 코드입니다. "
                "AI는 선택 기능으로, 서류 텍스트 읽기와 문장 다듬기에만 쓰이며 기본은 꺼져 있습니다. "
                "Before(수작업) 시간은 사람이 정한 가정이고, After 시간은 코드를 돌려 잰 실행 시간입니다.")
    if st.button("실측 실행 (월마감·정산 대조·지연 분류를 실제로 돌립니다)", key="fx_run", type="primary"):
        with st.spinner("실측 중입니다. 임시 DB에 가상 데이터를 넣고 월마감을 실행합니다(수 초 걸립니다)."):
            try:
                st.session_state[KEY] = effect.measure_automation()
            except Exception as e:  # 실측 실패는 숨기지 않고 사유를 보여 준다
                st.error(f"실측에 실패했습니다: {e}")
    measured = st.session_state.get(KEY)
    if measured is None:
        st.info("아직 실측하지 않았습니다. 위 버튼을 누르면 자동 처리 시간과 오류 탐지 건수가 나옵니다. "
                "그전에는 자동 처리 시간을 지어내지 않고 비워 둡니다.")
        return

    res = effect.compute_effect(measured, user)
    if res["status"] != "ok":  # 거절 사유를 보여 주고 결과는 기본 가정으로 계속 보여 준다
        st.error(f"입력을 확인해 주세요: {_ko(res['reason'])} 기본 가정값으로 계산한 결과를 아래에 표시합니다.")
        res = effect.compute_effect(measured, None)
    d = res["data"]
    t, det = d["totals"], d["detection"]

    st.markdown('<div class="kpis fx-kpis">' + "".join([
        _tile(A_TAG, "월 절감 시간", f"{t['saved_hours_month']:,.1f}시간",
              f"수작업 {t['manual_hours']:,.1f}시간 − 자동 {t['auto_hours'] * 3600:,.1f}초", "fx-ka"),
        _tile(A_TAG, "월 순절감 비용", _won(t["net_saving_krw_month"]),
              f"절감 {_won(t['gross_saving_krw_month'])} − 운영비 {_won(t['automation_cost_krw_month'])}", "fx-ka"),
        _tile(A_TAG, "연 환산 비용", _won(t["net_saving_krw_year"]),
              f"{t['saved_hours_year']:,.0f}시간 · 월 × 12(증감 없음 가정)", "fx-ka"),
        _tile(M_TAG, "자동 탐지한 심어둔 오류",
              f"{det['detected']}/{det['planted']}건" if det.get("answer_key_applies", True) else "정답표 해당 없음",
              (f"오탐 {len(det['false_positives'])}건 · " if det.get("answer_key_applies", True) else "")
              + f"검토 큐 {det['queued']}건 / 대조 {det['total_lines']}행", "fx-km"),
        _tile(M_TAG, "처리한 지연 건수", f"{d['delays_processed']:,}건", "C센터 지연 전수 분류·통지문 초안", "fx-km"),
    ]) + "</div>", unsafe_allow_html=True)

    st.markdown(f"<b>모듈별 비교</b> {A_TAG}Before 수작업 · {M_TAG}After 자동 처리", unsafe_allow_html=True)
    for col, r in zip(st.columns(3), d["modules"]):
        col.altair_chart(_bar(r["label"], r["manual_minutes"], r["auto_seconds"]), width="stretch")
    st.caption("막대 길이는 0에서 시작하고, 모듈마다 눈금이 다릅니다. 자동 처리가 너무 짧아 막대가 거의 안 보이면 막대 위 숫자와 아래 표를 보세요.")

    rows = [{"모듈": r["label"], "건수": f"{r['units']:,.1f} {r['unit']} ({r['units_source']})".replace(".0 ", " "),
             "건당 분 (가정)": f"{r['minutes_per_unit']:g}", "Before 수작업 (가정)": f"{r['manual_minutes']:,.1f}분",
             "After 자동 처리 (실측)": f"{r['auto_seconds']:,.3f}초" + (" (추정)" if str(r.get("auto_seconds_basis", "실측")).startswith("추정") else ""), "절감 시간": f"{r['saved_hours']:,.2f}시간",
             "절감 비용(가정 시급)": _won(r["saved_krw"])} for r in d["modules"]]
    rows.append({"모듈": "합계", "건수": "", "건당 분 (가정)": "", "Before 수작업 (가정)": f"{t['manual_hours'] * 60:,.1f}분",
                 "After 자동 처리 (실측)": f"{t['auto_hours'] * 3600:,.3f}초", "절감 시간": f"{t['saved_hours_month']:,.2f}시간",
                 "절감 비용(가정 시급)": _won(t["gross_saving_krw_month"])})
    st.table(pd.DataFrame(rows).set_index("모듈"))
    if t.get("auto_time_has_estimate"):
        st.caption("'(추정)'으로 표시한 자동 처리 시간은 직접 잰 값이 아니라 추정값입니다.")

    with st.expander("측정 방식·환경", expanded=True):
        m, env = measured["method"], measured["environment"]
        st.markdown(f"{M_TAG}" + " · ".join(f"{k.upper()}: {m[k]}" for k in ("ax1", "ax2", "ax3")), unsafe_allow_html=True)
        st.caption(f"시계 {m['clock']} · 데이터 {m['data']} · 반복 {m['repeats']}회 · Python {env['python']} · "
                   f"{env['os']} · {env['machine']} · SQLite {env['sqlite']}")
        st.caption("실행·기계마다 값이 달라집니다. 사람의 CSV 정정·재실행 시간, 개발·학습 비용, 검토 큐 확인 시간은 넣지 않았습니다"
                   "(자세한 한계: docs/EFFECT_ASSUMPTIONS.md).")
