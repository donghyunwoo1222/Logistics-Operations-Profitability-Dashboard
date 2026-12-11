"""화면 공통: 상수·표시 formatter·공통 필터 상태·KPI 카드·DB 연결. 모든 페이지(views/*.py)가 가져다 쓴다.

여기 있는 함수는 calc 가 준 값을 보기 좋게 바꾸는 일(단위 환산·자리수)과 필터 상태 관리만 한다. 계산식은 없다.
모든 데이터는 가상이다.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

import altair as alt
import pandas as pd
import streamlit as st

from app import calc, db, seed

MONTHS = [f"2026-{m:02d}" for m in range(6, 12)]
DEFAULT_MONTH, ALL = "2026-11", "전체"
CENTERS, CUSTOMERS = ["A", "B", "C"], ["A", "B", "C", "D"]
CENTER_NAMES = {"A": "수도권 A", "B": "중부권 B", "C": "영남권 C"}
COST_LABELS = {"labor": "인건비", "transport": "운송비", "other": "기타"}
NO_DATA = "자료 없음"
PERSIST = ("month", "center", "customer", "delay_center")  # 페이지를 옮겨도 남겨 둘 상태 키

CSS = """<style>
:root{--navy:#14284b;--teal:#0f766e;--bad:#b42318;--hold:#92400e;--ink:#1d2939;--muted:#475467;--line:#d0d9e4;--soft:#f3f6f9}
.block-container{padding-top:2rem;max-width:1200px}
h1{font-size:1.6rem!important;letter-spacing:-.01em;margin-bottom:.2rem}
h2,h3{letter-spacing:-.01em}
h2{margin-top:1.8rem!important;margin-bottom:.4rem!important}
h3{margin-top:1.4rem!important;margin-bottom:.3rem!important}
.stApp,[data-testid="stMarkdownContainer"],[data-testid="stDataFrame"]{font-variant-numeric:tabular-nums;font-feature-settings:"tnum"}
[data-testid="stCaptionContainer"]{color:var(--muted)}
/* 결론 한 줄: 화면에서 가장 먼저 읽는 문장이라 본문과 구분한다(한쪽 막대 대신 전체 테두리·배경). */
[data-testid="stMarkdownContainer"] blockquote{border:1px solid var(--line);border-left:1px solid var(--line);background:var(--soft);
  border-radius:6px;padding:.7rem .95rem;margin:.4rem 0 .9rem;color:var(--ink);font-size:1.02rem;line-height:1.55}
[data-testid="stMarkdownContainer"] blockquote p{margin:0}
/* 이 화면 읽는 법: 접어 두어 첫 화면을 숫자에 쓴다. */
[data-testid="stExpander"] summary{padding:.45rem .7rem;font-size:.92rem;color:var(--muted)}
[data-testid="stExpander"]{border-color:var(--line)!important;background:#fff}
/* 글이 길게 나오는 곳(리포트·결론): 한 줄을 짧게(약 40자), 줄 간격을 넓혀 눈이 줄을 잃지 않게 한다. 표·카드는 폭 제한 없음. */
[data-testid="stMarkdownContainer"] p,[data-testid="stMarkdownContainer"] li{line-height:1.7}
[data-testid="stMarkdownContainer"] ul{max-width:46rem;padding-left:1.3rem}
[data-testid="stMarkdownContainer"] li{margin-bottom:.55rem}
[data-testid="stMarkdownContainer"] li::marker{color:var(--teal)}
[data-testid="stMarkdownContainer"] small.ev{display:block;margin-top:.15rem;font-size:.82rem;color:var(--muted);line-height:1.5}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:.6rem;margin:.4rem 0 1rem}
.kpi{border:1px solid var(--line);border-radius:6px;padding:.65rem .85rem;background:#fff}
.kpi.bad{border-color:var(--bad);background:#fef3f2}
.kpi .l{font-size:.82rem;color:var(--muted);margin-bottom:.15rem}.kpi .v{font-size:1.65rem;font-weight:700;color:var(--navy);line-height:1.15}
.kpi.bad .v{color:var(--bad)}
.kpi .s{font-size:.82rem;color:var(--ink);margin-top:.2rem} .kpi .flag{color:var(--bad);font-weight:700}
.badge{display:inline-block;background:#eef4f7;border:1.5px solid var(--navy);color:var(--navy);border-radius:4px;padding:0 .45rem;font-size:.8rem;font-weight:700;margin-right:.4rem}
:focus-visible{outline:3px solid #1d4ed8!important;outline-offset:2px}
::selection{background:#cfe9e6;color:var(--ink)}
.kpi .v{overflow-wrap:anywhere}
[data-testid="stMetricValue"],[data-testid="stMetricValue"] *,[data-testid="stMetricLabel"],[data-testid="stMetricLabel"] *{
  white-space:normal!important;overflow:visible!important;text-overflow:clip!important;overflow-wrap:anywhere}
[data-testid="stMetricValue"]{font-size:1.5rem}
[data-testid="stSidebar"] [data-testid="stCaptionContainer"]{font-size:.8rem}
@media (prefers-reduced-motion:reduce){*{scroll-behavior:auto!important;transition:none!important}}
</style>"""


@st.cache_resource
def _seed_bytes() -> bytes:
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c.serialize()


def get_conn() -> sqlite3.Connection:
    """실행마다 독립된 연결(공유 연결은 sqlite 스레드 제한에 걸린다). 시드는 한 번만 만든다."""
    c = db.connect()
    c.deserialize(_seed_bytes())
    return c


# --- 표시 전용 formatter (계산 아님: 단위 환산·자리수) -----------------------------

def fm(krw) -> str:
    return NO_DATA if krw is None else f"{krw / 1e6:,.1f}".removesuffix(".0")


def pct(x) -> str:
    return NO_DATA if x is None else f"{x * 100:.1f}%"


def tgt(rate) -> str:
    """목표 비율 표시(0.97 -> '97%', 0.975 -> '97.5%'). 값은 calc 가 준 target_rate."""
    return f"{rate * 100:g}%"


def signed_pct(x) -> str:
    return "전월 대비 —" if x is None else f"전월 대비 {x * 100:+.1f}%"


# 시연 흐름 5단계: (제목, 설명, (페이지 파일, 링크 이름) 또는 None). 개선안 A/B 탭은 센터 지연 화면에 있다.
DEMO_STEPS = [
    ("문제 발견", "이 화면: 이익·정시율이 어디서 틀어졌나", None),
    ("센터·고객 좁히기", "어느 센터가 미달이고 어느 고객이 적자인지", ("views/analysis.py", "고객·센터 분석")),
    ("원인 보기", "지연 원인·주문, 통지문 초안", ("views/delay.py", "센터 지연·개선안")),
    ("개선안 비교", "개선안 A/B를 가상으로 비교(비용 절감은 절감 시뮬레이터)", ("views/delay.py", "센터 지연 화면의 개선안 A/B 탭")),
    ("정산 확인", "청구액이 계약과 맞는지, 보류 건 처리", ("views/settlement.py", "정산 대조·검토 큐")),
]


def trend_frames(months):
    """calc.get_trend 의 months 를 차트용 표로 바꾼다(단위 환산만: 비율→%, 원→백만원). 분해가 있는 첫~끝 달을 쓰고(가운데 빈 달은 빈칸), 없는 값은 빈칸(NaN).

    돌려주는 값: {rate: 센터별 정시율(%), profit: 고객별 영업이익(백만원), assumed: 가정인 달의 행 이름}. 분해가 있는 달이 없으면 None.
    """
    has = [bool(m["centers"] or m["customers"]) or bool(m.get("failed")) for m in months]  # 실패한 달도 축에 남긴다
    if not any(has):
        return None
    # 분해가 있는 첫·끝 달 사이는 빈 달도 가로축에 두어(값은 빈칸) 선이 끊겨 보이게 한다. 맨 앞·뒤의 빈 달만 뺀다.
    det = months[has.index(True): len(has) - has[::-1].index(True)]
    def label(m, key="assumed"):
        return f"{m['month']} (가정)" if m.get(key, m["assumed"]) else m["month"]
    nan = float("nan")
    idx_r = [label(m, "centers_assumed") for m in det]  # 분해마다 출처가 다를 수 있어 라벨을 따로 단다
    idx_p = [label(m, "customers_assumed") for m in det]
    cs = sorted({c for m in det for c in (m["centers"] or {})})
    us = sorted({u for m in det for u in (m["customers"] or {})})

    def rate(m, c):
        r = ((m["centers"] or {}).get(c) or {}).get("rate")
        return nan if r is None else r * 100

    def profit(m, u):
        p = ((m["customers"] or {}).get(u) or {}).get("profit")
        return nan if p is None else p / 1e6

    return {"rate": pd.DataFrame({f"{c}센터": [rate(m, c) for m in det] for c in cs}, index=idx_r),
            "profit": pd.DataFrame({f"고객 {u}": [profit(m, u) for m in det] for u in us}, index=idx_p),
            "assumed": [label(m) for m in det if m["assumed"]],
            "rate_assumed": [label(m, "centers_assumed") for m in det if m.get("centers_assumed", m["assumed"])],
            "profit_assumed": [label(m, "customers_assumed") for m in det if m.get("customers_assumed", m["assumed"])]}


def trend_chart(df, ytitle: str, assumed):
    """월별 추세 선 차트. 가정인 달은 점 모양(◆)과 x 라벨('(가정)')로 확정(●)과 구분한다. 세로축은 0 에 맞추지 않는다(변화가 보이게)."""
    src = df.reset_index(names="월").melt("월", var_name="계열", value_name="값")
    src["구분"] = src["월"].map(lambda m: "가정" if m in assumed else "확정")
    x = alt.X("월:N", sort=None, title=None, axis=alt.Axis(labelAngle=-30, labelLimit=140, labelOverlap=False))
    y = alt.Y("값:Q", title=ytitle, scale=alt.Scale(zero=False, nice=True))
    color = alt.Color("계열:N", title=None)
    line = alt.Chart(src).mark_line().encode(x=x, y=y, color=color)
    pts = alt.Chart(src).mark_point(size=70, filled=True).encode(
        x=x, y=y, color=color, shape=alt.Shape("구분:N", title=None, scale=alt.Scale(domain=["확정", "가정"], range=["circle", "diamond"])))
    return (line + pts).properties(height=260)


def conclusion_line(d, sc) -> str:
    """선택한 월·범위(sc)의 결론 한 줄. 숫자·판정은 전부 calc 결과(d)에서 가져오고 여기서 새로 계산하지 않는다.
    없는 자료(정시율·고객 이익)는 말하지 않는다. 원인은 단정하지 않는다."""
    where = f"{sc.month} {CENTER_NAMES.get(sc.center, '센터 전체')}·{'고객 ' + sc.customer if sc.customer else '고객 전체'} 기준"
    mom, ot = d["mom"], d["on_time"]
    profit = f"영업이익 {fm(d['operating_profit'])}백만원"
    if mom["available"] and mom["profit_change"] is not None:
        profit += f"({signed_pct(mom['profit_change'])})"
    parts = [profit]
    if ot["rate"] is not None:
        parts.append(f"정시 출고율 {pct(ot['rate'])}로 목표 {tgt(ot['target_rate'])} {'충족' if ot['meets_target'] else '미달'}")
    loss = d["loss_customers"]  # 판정은 calc 가 한다
    if loss:
        parts.append("적자 고객 " + ", ".join(loss))
    return f"결론: {where} " + ", ".join(parts) + ". 원인은 단정하지 않고 아래에서 좁혀 봅니다."


_ACTION_PAGE = {"settlement_review": ("views/settlement.py", "정산 →"), "loss_customer": ("views/analysis.py", "원가 →"),
                "ontime_miss": ("views/delay.py", "지연 →"), "inventory": ("views/analysis.py", "재고 →")}


def _action_text(i: dict) -> str:
    """calc.get_action_items 항목 하나를 문장으로. 숫자는 항목 값을 표시 형식만 바꿔 쓴다."""
    k = i["kind"]
    if k == "settlement_review":
        return (f"**정산** · 검토 대상 {i['queued']}행(금액 불일치 {i['mismatch']} · 보류 {i['held']}) 중 미결 {i['count']}행. "
                "승인·보류·반려와 사유 기록이 필요합니다.")
    if k == "loss_customer":
        ppo = f", 주문당 {i['profit_per_order']:,}원" if i["profit_per_order"] is not None else ""
        return f"**고객 손익** · 고객 {i['customer']} 영업이익 {fm(i['profit'])}백만원{ppo}. 계약 단가·배부 기준 확인과 재협상 기준 검토."
    if k == "ontime_miss":
        return (f"**서비스 수준** · {CENTER_NAMES.get(i['center'], i['center'])} 정시 출고율 {pct(i['rate'])}"
                f"({i['on_time']:,}/{i['total']:,}), 목표 {tgt(i['target_rate'])}까지 {i['gap_to_target']:,}건 부족. 지연 원인 확인.")
    rop = f", 재주문점 {i['reorder_point']:,}" if i["reorder_point"] is not None else ""
    days = f", 현재고 {i['coverage_days']:.0f}일분" if i["coverage_days"] is not None else ""
    return f"**재고(가정)** · 고객 {i['customer']} {i['status']}: 기말 {i['ending']:,}박스{rop}{days}. 고객사와 협의."


def action_items(conn, month: str) -> None:
    """개요 상단 '오늘 검토할 일'. 판정과 숫자는 calc.get_action_items 결과만 쓴다. 필터와 무관한 회사 전체 기준."""
    from app import ui_settlement  # 정산 승인·보류·반려는 정산 화면의 세션 DB 에 쌓이므로 같은 DB 를 읽는다
    r = calc.get_action_items(ui_settlement.work_conn(conn), month)
    with st.container(border=True):
        st.markdown(f"**{month} 검토할 일** · 회사 전체")
        if r["status"] != "ok":
            st.caption(f"{NO_DATA}: {r['reason']}")
            return
        items = r["data"]["items"]
        if not items:
            st.caption("규칙에 걸린 항목이 없습니다.")
        for i in items:
            a, b = st.columns([6, 1], vertical_alignment="center")
            a.markdown(_action_text(i))
            page, label = _ACTION_PAGE[i["kind"]]
            b.page_link(page, label=label)
        src = r["data"]["sources"]
        basis = ["손익: " + ("고객별 확정 원장" if src["ledger"] == "customer" else "회사 합계만(고객·센터 판정 없음)"),
                 "운영 실적: " + ("확정" if src["ops"] else NO_DATA), "정산: " + ("대조함" if src["settlement"] else NO_DATA),
                 "재고: " + ("가정 데이터" if src["inventory_assumed"] else NO_DATA)]
        st.caption("자료 기준 — " + " · ".join(basis) + ". " + " ".join(r["data"]["unavailable"]))


def csv_bytes(rows: list[dict]) -> bytes:
    """엑셀에서 한글이 깨지지 않는 CSV(UTF-8 BOM). 빈 값(None)은 빈칸으로 둔다(0으로 채우지 않음)."""
    return pd.DataFrame(rows).convert_dtypes().to_csv(index=False).encode("utf-8-sig")  # 빈칸 있는 정수 열도 소수점 없이


def csv_button(rows: list[dict], name: str, key: str) -> None:
    """엑셀용 CSV 내려받기. rows 는 calc 결과의 원값(원·건·박스 숫자)이어야 엑셀에서 다시 더할 수 있다."""
    if rows:
        st.download_button("엑셀용 CSV 내려받기", csv_bytes(rows), file_name=name, mime="text/csv", key=key)


def howto(*lines: str) -> None:
    """페이지 제목 바로 아래 '읽는 법' 블록. 이 화면이 답하는 것·먼저 볼 숫자·좋음/나쁨을 2~3줄로 적는다."""
    with st.expander("이 화면 읽는 법", expanded=False):
        for ln in lines:
            st.markdown(f"- {ln}")


def card(label, value, sub, bad=False, flag="") -> str:
    f = f' <span class="flag">{flag}</span>' if flag else ""
    return f'<div class="kpi{" bad" if bad else ""}"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}{f}</div></div>'


def card_row(cards: list[str]) -> None:
    st.markdown('<div class="kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)


# --- 필터 상태: session_state 가 재실행·페이지 이동에도 값을 유지한다 ---------------

def init_state() -> None:
    s = st.session_state
    s.setdefault("month", DEFAULT_MONTH)
    s.setdefault("center", ALL)
    s.setdefault("customer", ALL)
    s.setdefault("delay_center", ALL)
    for k in PERSIST:  # 위젯이 그려지지 않는 페이지에서도 값이 지워지지 않게 다시 써 둔다
        s[k] = s[k]


def reset_filters() -> None:
    st.session_state.update(month=DEFAULT_MONTH, center=ALL, customer=ALL, delay_center=ALL)


def drill(key, value, go_delay=False) -> None:
    """행의 '상세 보기'는 해당 센터·고객만 바꾸고 나머지 필터(월 등)는 그대로 둔다."""
    st.session_state[key] = value
    if key == "center":  # 센터 행 → 지연 페이지도 같은 센터로 열린다
        st.session_state.delay_center = value
    if go_delay:
        st.session_state.go_delay = True


def sidebar_filters(active: bool) -> None:
    """공통 필터. 필터를 쓰지 않는 페이지에서는 값을 보여 주되 잠근다(페이지 이동 시 위치가 바뀌지 않게)."""
    with st.sidebar:
        st.markdown("**공통 필터**")
        st.selectbox("월", MONTHS, key="month", disabled=not active)
        st.selectbox("센터", [ALL] + CENTERS, key="center", disabled=not active, format_func=lambda c: CENTER_NAMES.get(c, c))
        st.selectbox("고객", [ALL] + CUSTOMERS, key="customer", disabled=not active,
                     format_func=lambda c: c if c == ALL else f"고객 {c}")
        st.button("필터 초기화", on_click=reset_filters, key="reset_top", width="stretch", disabled=not active)
        st.caption("이 페이지에 적용됩니다." if active else "이 페이지는 필터를 쓰지 않고 자체 선택을 가집니다.")


@dataclass
class Scope:
    month: str
    center: str | None
    customer: str | None

    @property
    def sig(self) -> str:  # 시뮬레이터 위젯 key 에 넣어 필터가 바뀌면 0 으로 돌아가게 한다
        return f"{self.month}|{self.center}|{self.customer}"


def scope() -> Scope:
    s = st.session_state
    return Scope(s.month, None if s.center == ALL else s.center, None if s.customer == ALL else s.customer)


def scope_caption() -> None:
    sc = scope()
    st.caption(f"범위: {sc.month} · {CENTER_NAMES.get(sc.center, '센터 전체')} · {'고객 ' + sc.customer if sc.customer else '고객 전체'} "
               "(바꾸려면 왼쪽 메뉴의 공통 필터)")


def load_summary(conn):
    """선택 범위의 월 요약과 전월 요약. 자료가 없으면 이 페이지에만 빈 상태를 보이고 None 을 돌려준다."""
    sc = scope()
    res = calc.get_month_summary(conn, sc.month, sc.center, sc.customer)
    if res["status"] != "ok":
        st.warning(f"{NO_DATA}: {res['reason']}" if res["status"] == "no_data" else f"입력 오류: {res['reason']}")
        st.button("필터 초기화", on_click=reset_filters, key="reset_empty")
        return None
    prev = calc.get_month_summary(conn, calc._prev_month(sc.month), sc.center, sc.customer)  # 전월 원값 표시용
    return {"d": res["data"], "prev": prev["data"] if prev["status"] == "ok" else None, "scope": sc}


def kpi_cards(d, prev, only=None) -> None:
    ot = d["on_time"]["rate"]
    ot_miss = ot is not None and not d["on_time"]["meets_target"]
    profit_neg = d["operating_profit"] < 0
    mom = d["mom"]

    def pv(fn):
        return f"전월 {fn(prev)}" if prev else "전월 자료 없음"

    cards = {
        "revenue": card("매출", fm(d["revenue"]), signed_pct(mom["revenue_change"])),
        "opex": card("운영비", fm(d["opex"]), pv(lambda p: fm(p["opex"]))),
        "profit": card("영업이익", fm(d["operating_profit"]), signed_pct(mom["profit_change"]),
                       profit_neg, "▼ 적자" if profit_neg else ""),
        "margin": card("영업이익률", pct(d["margin"]), pv(lambda p: pct(p["margin"]))),
        "ontime": card("정시 출고율", pct(ot),
                       f"{d['on_time']['on_time']:,}/{d['on_time']['total']:,} · 목표 {pct(d['on_time']['target_rate'])}" if ot is not None else "정시 자료 없음",
                       ot_miss, "▼ 목표 미달" if ot_miss else ("✔ 목표 충족" if ot is not None else "")),
    }
    card_row([cards[k] for k in (only or cards)])
