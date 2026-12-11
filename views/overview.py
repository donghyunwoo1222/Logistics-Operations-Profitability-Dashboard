"""개요: 선택한 월의 핵심 지표와 추이, 규칙 기반 리포트."""
import pandas as pd
import streamlit as st

from app import calc, ui_center
from app import ui_common as U

conn = U.get_conn()
st.title("개요")
st.caption("선택한 월의 매출·운영비·영업이익·정시 출고율과 월간 리포트를 한 화면에서 봅니다.")
U.scope_caption()
ctx = U.load_summary(conn)
ok = ctx is not None  # 범위에 자료가 없으면(경고는 load_summary 가 띄움) 범위 의존 블록만 숨기고 시연 흐름·전체 추세는 유지
if ok:
    d, sc = ctx["d"], ctx["scope"]
    ot, tg = d["on_time"]["rate"], d["on_time"]["target_rate"]
    U.howto("이 화면이 답하는 것: 이번 달 장사가 남았는지, 약속한 정시 출고를 지켰는지.",
            f"먼저 볼 숫자: 영업이익 {U.fm(d['operating_profit'])}백만원(= 매출 {U.fm(d['revenue'])} − 운영비 {U.fm(d['opex'])})과 "
            f"정시 출고율 {U.pct(ot)}(목표 {U.pct(tg)}).",
            f"좋음: 영업이익이 양수이고 전월보다 줄지 않음, 정시 출고율이 {U.pct(tg)} 이상. 나쁨: 붉은 '▼' 표시(적자·목표 미달).")
    st.markdown("> " + U.conclusion_line(d, sc))
U.action_items(conn, U.scope().month)  # 회사 전체 기준이라 필터 범위에 손익 자료가 없어도 보인다
with st.expander("시연 흐름 5단계 — 이 순서로 화면을 보여 줍니다", expanded=False):
    st.markdown("**시연 흐름 5단계**")
    for i, (title, note, page) in enumerate(U.DEMO_STEPS, 1):
        c1, c2, c3 = st.columns([2, 5, 3], vertical_alignment="center")
        c1.markdown(f"**{i}. {title}**")
        c2.caption(note)
        if page:
            c3.page_link(page[0], label=page[1])
if ok:
    U.kpi_cards(d, ctx["prev"])

    st.subheader("월별 매출·운영비")
    window = U.MONTHS[: U.MONTHS.index(sc.month) + 1][-6:]
    rows = []
    failed = []
    for m in window:
        r = calc.get_month_summary(conn, m, sc.center, sc.customer)
        if r["status"] == "ok":
            rows.append({"월": m, "매출": r["data"]["revenue"] / 1e6, "운영비": r["data"]["opex"] / 1e6})
        else:
            failed.append((m, r.get("reason")))
    trend = pd.DataFrame(rows)
    if len(trend) < len(window):
        # 필터 때문에 빠진 달(필터 없이는 요약이 되는 달)과 그 달 자료 자체의 문제를 구분한다
        own = [(m, why) for m, why in failed
               if not (sc.center or sc.customer) or calc.get_month_summary(conn, m)["status"] != "ok"]
        if len(own) < len(failed):
            st.caption("센터·고객 필터를 건 범위에 자료가 없는 달은 차트에서 뺍니다(원장에 회사 전체 합계만 있는 달 등).")
        if own:
            st.caption("; ".join(f"{m}: 월 요약을 만들지 못해 이 차트에서 뺐습니다({why})" for m, why in own))
    if trend.empty:
        st.info(U.NO_DATA)
    else:
        st.bar_chart(trend.set_index("월"), color=["#14284b", "#0f9d8f"], stack=False)
        with st.expander("차트 원값 표 (백만원)"):
            st.dataframe(trend, hide_index=True, width="stretch")

st.subheader("월별 추세: 센터 정시율·고객 이익")
tr = calc.get_trend(conn)
fr = U.trend_frames(tr["data"]["months"]) if tr["status"] == "ok" else None
if tr["status"] != "ok":
    st.info(f"{U.NO_DATA}: {tr['reason']}")
for sk in (tr["data"].get("skipped", []) if tr["status"] == "ok" else []):
    st.caption(f"{sk['month']}: 월 요약을 만들지 못해 값을 빈칸으로 두었습니다({sk['reason']}).")
if fr is None:
    if tr["status"] == "ok":
        st.info(U.NO_DATA)
else:
    am = ", ".join(tr["data"]["assumed_months"]) or "없음"
    nd = [int(m["month"][5:]) for m in tr["data"]["months"] if not m.get("failed") and not m["centers"] and not m["customers"]]
    nd_txt = f"{'·'.join(map(str, nd))}월은 회사 합계만 있어 분해가 없고, " if nd else ""
    st.caption(f"센터·고객 분해 중 **가정값**인 달: {am}(회사 합계는 확정 원장 값입니다). 차트의 ◆ 점과 '(가정)' 라벨이 가정이고 ● 점이 확정입니다. "
               "정시율과 고객 이익이 서로의 원인이라는 뜻이 아니며 인과를 가정하지 않았습니다. "
               f"{nd_txt}센터·고객 필터와 월 선택과 무관한 전체 추세입니다.")
    left, right = st.columns(2)
    left.markdown("**센터별 정시 출고율(%)**")
    right.markdown("**고객별 영업이익(백만원)**")
    for box, key, ytitle in ((left, "rate", "정시 출고율(%)"), (right, "profit", "영업이익(백만원)")):
        if fr[key].isna().all(axis=None):  # 빈 표·전부 빈칸이면 빈 차트 대신 안내
            box.info(U.NO_DATA)
        else:
            box.altair_chart(U.trend_chart(fr[key], ytitle, fr[key + "_assumed"]), width="stretch")
    with st.expander("추세 원값 표"):
        st.dataframe(fr["rate"].round(1), width="stretch")
        st.dataframe(fr["profit"].round(1), width="stretch")

if ok:
    st.subheader("월간 리포트")
    with st.container(border=True):
        ui_center.render_report(conn, sc.month, sc.center, sc.customer)
