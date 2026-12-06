"""Streamlit 화면. calc 함수 반환값만 렌더한다(계산식 복제 금지, docs/CONTRACT.md).

읽는 순서: 필터 → KPI → 추이·센터 → 고객 → 리포트·시뮬레이터 (1440px·390px 동일).
모든 데이터는 가상이다.
"""
import sqlite3

import pandas as pd
import streamlit as st

from app import calc, db, seed, ui_center, ui_effect, ui_global, ui_monthly, ui_settlement

MONTHS = [f"2026-{m:02d}" for m in range(6, 12)]
DEFAULT_MONTH, ALL = "2026-11", "전체"
CENTERS, CUSTOMERS = ["A", "B", "C"], ["A", "B", "C", "D"]
CENTER_NAMES = {"A": "수도권 A", "B": "중부권 B", "C": "영남권 C"}
TARGET = 0.97  # 정시 출고율 목표(기획서). 비교만 하고 비율은 calc 가 준다.
COST_LABELS = {"labor": "인건비", "transport": "운송비", "other": "기타"}
NO_DATA = "자료 없음"

st.set_page_config(page_title="물류 운영·손익 대시보드", layout="wide")
st.markdown("""<style>
:root{--navy:#14284b;--teal:#0f766e;--bad:#b42318;--ink:#1d2939;--line:#d0d9e4;--soft:#eef4f7}
.block-container{padding-top:1.2rem;max-width:1200px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.6rem;margin:.4rem 0 1rem}
.kpi{border:1px solid var(--line);border-top:3px solid var(--teal);border-radius:6px;padding:.6rem .8rem;background:var(--soft)}
.kpi.bad{border-top-color:var(--bad)}
.kpi .l{font-size:.8rem;color:#475467}.kpi .v{font-size:1.6rem;font-weight:700;color:var(--navy)}
.kpi .s{font-size:.8rem;color:var(--ink)} .kpi .flag{color:var(--bad);font-weight:700}
.badge{display:inline-block;background:#eef4f7;border:1.5px solid var(--navy);color:var(--navy);border-radius:4px;padding:0 .45rem;font-size:.8rem;font-weight:700;margin-right:.4rem}
:focus-visible{outline:3px solid #1d4ed8!important;outline-offset:2px}
</style>""", unsafe_allow_html=True)


@st.cache_resource
def _seed_bytes() -> bytes:
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c.serialize()


def get_conn() -> sqlite3.Connection:
    """실행마다 독립된 연결(공유 연결은 sqlite 스레드 제한에 걸린다)."""
    c = db.connect()
    c.deserialize(_seed_bytes())
    return c


# --- 표시 전용 formatter (계산 아님: 단위 환산·자리수) -----------------------------

def fm(krw) -> str:
    return NO_DATA if krw is None else f"{krw / 1e6:,.1f}".removesuffix(".0")


def pct(x) -> str:
    return NO_DATA if x is None else f"{x * 100:.1f}%"


def signed_pct(x) -> str:
    return "전월 대비 —" if x is None else f"전월 대비 {x * 100:+.1f}%"


# --- 필터 상태: session_state 가 재실행에도 값을 유지한다 ---------------------------

st.session_state.setdefault("month", DEFAULT_MONTH)
st.session_state.setdefault("center", ALL)
st.session_state.setdefault("customer", ALL)
st.session_state.setdefault("delay_center", ALL)


def reset_filters():
    st.session_state.update(month=DEFAULT_MONTH, center=ALL, customer=ALL, delay_center=ALL)


def drill(key, value):
    """행의 '상세 보기'는 해당 센터·고객만 바꾸고 나머지 필터(월 등)는 그대로 둔다."""
    st.session_state[key] = value
    if key == "center":  # 센터 행 → 아래 지연 상세도 같은 센터로 열린다
        st.session_state.delay_center = value


conn = get_conn()
st.title("물류 운영·손익 대시보드")
st.caption("가상 3PL 데이터 · 금액 단위 백만원 · 모든 거래·고객·센터는 가상입니다.")

f1, f2, f3, f4 = st.columns([2, 2, 2, 1.4])
f1.selectbox("월", MONTHS, key="month")
f2.selectbox("센터", [ALL] + CENTERS, key="center", format_func=lambda c: CENTER_NAMES.get(c, c))
f3.selectbox("고객", [ALL] + CUSTOMERS, key="customer", format_func=lambda c: c if c == ALL else f"고객 {c}")
f4.button("필터 초기화", on_click=reset_filters, key="reset_top", width="stretch")

month = st.session_state.month
center = None if st.session_state.center == ALL else st.session_state.center
customer = None if st.session_state.customer == ALL else st.session_state.customer
sig = f"{month}|{center}|{customer}"  # 시뮬레이터 위젯 key 에 넣어 필터가 바뀌면 0 으로 돌아가게 한다

res = calc.get_month_summary(conn, month, center, customer)
if res["status"] != "ok":
    st.warning(f"{NO_DATA}: {res['reason']}" if res["status"] == "no_data" else f"입력 오류: {res['reason']}")
    st.button("필터 초기화", on_click=reset_filters, key="reset_empty")
    st.stop()
d = res["data"]
prev = calc.get_month_summary(conn, calc._prev_month(month), center, customer)  # 전월 원값 표시용
pd_ = prev["data"] if prev["status"] == "ok" else None

# --- 1. KPI -------------------------------------------------------------------------
ot = d["on_time"]["rate"]
ot_miss = ot is not None and ot < TARGET
profit_neg = d["operating_profit"] < 0
mom = d["mom"]


def card(label, value, sub, bad=False, flag=""):
    f = f' <span class="flag">{flag}</span>' if flag else ""
    return f'<div class="kpi{" bad" if bad else ""}"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}{f}</div></div>'


def prev_val(fn):
    return f"전월 {fn(pd_)}" if pd_ else "전월 자료 없음"


st.markdown('<div class="kpis">' + "".join([
    card("매출", fm(d["revenue"]), signed_pct(mom["revenue_change"])),
    card("운영비", fm(d["opex"]), prev_val(lambda p: fm(p["opex"]))),
    card("영업이익", fm(d["operating_profit"]), signed_pct(mom["profit_change"]),
         profit_neg, "▼ 적자" if profit_neg else ""),
    card("영업이익률", pct(d["margin"]), prev_val(lambda p: pct(p["margin"]))),
    card("정시 출고율", pct(ot),
         f"{d['on_time']['on_time']:,}/{d['on_time']['total']:,} · 목표 97.0%" if ot is not None else "정시 자료 없음",
         ot_miss, "▼ 목표 미달" if ot_miss else ("✔ 목표 충족" if ot is not None else "")),
]) + "</div>", unsafe_allow_html=True)

# --- 2. 추이 · 센터 -------------------------------------------------------------------
left, right = st.columns([3, 2])
with left:
    st.subheader("월별 매출·운영비")
    window = MONTHS[: MONTHS.index(month) + 1][-6:]
    rows = []
    for m in window:
        r = calc.get_month_summary(conn, m, center, customer)
        if r["status"] == "ok":
            rows.append({"월": m, "매출": r["data"]["revenue"] / 1e6, "운영비": r["data"]["opex"] / 1e6})
    trend = pd.DataFrame(rows)
    if len(trend) < len(window):
        st.caption("센터·고객 필터는 자료가 있는 달만 표시됩니다(6~10월은 회사 전체 합계만 존재).")
    if trend.empty:
        st.info(NO_DATA)
    else:
        st.bar_chart(trend.set_index("월"), color=["#14284b", "#0f9d8f"], stack=False)
        with st.expander("차트 원값 표 (백만원)"):
            st.dataframe(trend, hide_index=True, width="stretch")
with right:
    st.subheader("센터별 정시 출고율")
    crow = []
    for c in CENTERS:
        r = calc.get_month_summary(conn, month, c, customer)
        o = r["data"]["on_time"] if r["status"] == "ok" else None
        if o and o["total"]:
            miss = o["rate"] < TARGET  # 반올림 전 값으로 판정
            crow.append({"센터": CENTER_NAMES[c], "정시/전체": f"{o['on_time']:,}/{o['total']:,}",
                         "정시 출고율": pct(o["rate"]), "판정": "▼ 미달" if miss else "✔ 충족"})
        else:
            crow.append({"센터": CENTER_NAMES[c], "정시/전체": NO_DATA, "정시 출고율": NO_DATA, "판정": "—"})
    st.dataframe(pd.DataFrame(crow).style.map(
        lambda v: "color:#b42318;font-weight:700" if "미달" in str(v) else
        ("color:#0f766e;font-weight:700" if "충족" in str(v) else ""), subset=["판정"]),
        hide_index=True, width="stretch")
    st.caption("목표 97.0% 이상이면 충족. 판정은 반올림 전 값 기준.")
    for c in CENTERS:
        st.button(f"{CENTER_NAMES[c]} 상세 보기", key=f"drill_c_{c}", on_click=drill, args=("center", c),
                  width="stretch")

# --- 3. 고객 수익성 -------------------------------------------------------------------
st.subheader("고객 수익성")
prow = []
for cu in d["customers"]:
    r = calc.get_month_summary(conn, month, center, cu["customer"])  # 이익률은 calc 가 계산
    mg = r["data"]["margin"] if r["status"] == "ok" else None
    prow.append({"고객": cu["customer"], "매출": fm(cu["revenue"]), "운영비": fm(cu["opex"]),
                 "이익": fm(cu["profit"]), "이익률": pct(mg), "_m": mg if mg is not None else 9,
                 "상태": "▼ 적자" if cu["profit"] < 0 else "정상"})
if prow:
    pdf = pd.DataFrame(prow).sort_values("_m").drop(columns="_m")
    st.dataframe(pdf.style.map(lambda v: "color:#b42318;font-weight:700" if "적자" in str(v) else "", subset=["상태"]),
                 hide_index=True, width="stretch")
    for col, cu in zip(st.columns(len(pdf)), pdf["고객"]):
        col.button(f"고객 {cu} 상세 보기", key=f"drill_u_{cu}", on_click=drill, args=("customer", cu),
                   width="stretch")
else:
    st.info(f"{NO_DATA}: 이 달은 회사 전체 합계만 있어 고객별 자료가 없습니다.")

# --- 4. 리포트(#18)·시뮬레이터 ---------------------------------------------------------
rep, sim = st.columns(2)
with rep:
    st.subheader("월간 리포트")
    ui_center.render_report(conn, month, center, customer)
with sim:
    st.subheader("비용 절감 시뮬레이터")
    cost = d["cost"]
    if cost is None:
        st.info(f"{NO_DATA}: 이 달·필터는 비용 항목(인건비·운송비·기타) 자료가 없습니다.")
    else:
        def sync(src, dst):
            st.session_state[dst] = st.session_state[src]

        rates = {}
        for k, label in COST_LABELS.items():
            n, s = f"rn_{k}_{sig}", f"rs_{k}_{sig}"
            st.session_state.setdefault(n, 0)
            st.session_state.setdefault(s, 0)
            a, b = st.columns([1, 2])
            a.number_input(f"{label} 절감률(%)", 0, 20, step=1, key=n, on_change=sync, args=(n, s),
                           help="0~20 사이 정수만 입력할 수 있습니다. 범위를 벗어나면 이전 값이 유지됩니다.")
            b.slider(f"{label} {fm(cost[k])}백만원", 0, 20, key=s, on_change=sync, args=(s, n))
            rates[k] = st.session_state[n]
        base = {"revenue": d["revenue"], "operating_profit": d["operating_profit"], **cost}
        sv = calc.simulate_savings(rates, base)
        if sv["status"] != "ok":
            st.error(sv["reason"])
        else:
            s = sv["data"]
            m1, m2 = st.columns(2)
            m1.metric("월 절감액(백만원)", fm(s["monthly_saving"]))
            m2.metric("연 환산(백만원)", fm(s["annual_saving"]))
            m3, m4 = st.columns(2)
            m3.metric("개선 후 영업이익(백만원)", fm(s["profit_after"]))
            m4.metric("영업이익률", f"{pct(d['margin'])} → {pct(s['margin_after'])}")
        st.caption("가정: 품질·물량·매출은 그대로 두고 비용만 줄어든다고 본 시뮬레이션이며 확정 실적은 바뀌지 않습니다.")

# --- 5. 센터 지연 상세(#20) → 6. 개선안 비교(#22): 센터 → 지연 원인 → 개선안 순서 ---------------
st.subheader("센터 지연 상세")
st.selectbox("지연을 볼 센터", [ALL] + CENTERS, key="delay_center",
             format_func=lambda c: "센터를 선택하세요" if c == ALL else CENTER_NAMES[c])
dc = st.session_state.delay_center
if dc == ALL:
    st.info("센터를 고르면 지연 원인과 주문 목록을 보여 줍니다. 위 센터 표의 '상세 보기'로도 열립니다.")
else:
    ui_center.render_center_detail(conn, month, dc)
    st.subheader("개선안 비교")
    ui_center.render_scenarios(conn, month, dc)

# --- 7. 확장 화면: 글로벌 운송(#26~28) · 자동화 효과(#31) · 월간 보고서(#29) -------------------
st.divider()
st.subheader("확장 화면")
t_global, t_effect, t_monthly, t_settle = st.tabs(["글로벌 운송", "자동화 효과", "월간 보고서", "정산 대조"])
with t_global:
    ui_global.render_global(conn)
with t_effect:
    ui_effect.render_effect(conn)
with t_monthly:
    ui_monthly.render_monthly(conn)
with t_settle:
    ui_settlement.render_settlement(conn)
