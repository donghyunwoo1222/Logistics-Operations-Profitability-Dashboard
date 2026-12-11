"""고객·센터 분석: 센터별 정시 출고율과 고객 수익성 표, 상세 보기."""
import pandas as pd
import streamlit as st

from app import calc
from app import ui_common as U

conn = U.get_conn()


def inventory_section(sc) -> None:
    """고객사 재고·수요 계획. 데이터와 기준값이 모두 가정이라 맨 위에 그렇게 밝힌다. 값은 calc.get_inventory_plan 결과.
    손익 자료가 없는 달·범위에도 재고 가정 자료는 있을 수 있어 손익과 따로 그린다."""
    inv = calc.get_inventory_plan(conn, sc.month, sc.center, sc.customer)
    if inv["status"] != "ok":
        st.info(f"{U.NO_DATA}: {inv['reason']}")
    else:
        a = inv["data"]["assumptions"]
        st.markdown(f'<span class="badge">가정 데이터</span> 재고·출고 수량은 전부 가정값(단위 {a["unit"]})이며 주문 건수와 단위가 다릅니다. '
                    "판정은 검토 제안이고 보충·감축 결정은 고객사가 합니다.", unsafe_allow_html=True)
        qty = lambda v: U.NO_DATA if v is None else f"{v:,.0f}"
        rows = [{"고객": x["customer"], "센터": U.CENTER_NAMES[x["center"]], "판정": x["status"] or U.NO_DATA, "기초": qty(x["opening"]), "입고": qty(x["inbound"]),
                 "출고": qty(x["outbound"]), "기말": qty(x["ending"]),
                 "회전율(월)": U.NO_DATA if x["turnover"] is None else f"{x['turnover']:.2f}회",
                 "평균 재고 일수(실적)": U.NO_DATA if x["days_of_supply"] is None else f"{x['days_of_supply']:.1f}일",
                 "다음 달 예측": qty(x["forecast_next"]),
                 "현재고 커버 일수": U.NO_DATA if x["coverage_days"] is None else f"{x['coverage_days']:.1f}일",
                 "과거 예측 오차": U.NO_DATA if x["mape"] is None else f"{U.pct(x['mape'])} ({x['mape_months']}개월)",
                 "안전재고": qty(x["safety_stock"]), "재주문점": qty(x["reorder_point"])}
                for x in inv["data"]["customers"]]
        st.dataframe(pd.DataFrame(rows).style.map(
            lambda v: "color:#b42318;font-weight:700" if v == "보충 검토" else ("color:#92400e;font-weight:700" if str(v).endswith("재고 검토") else ""),
            subset=["판정"]), hide_index=True, width="stretch")
        U.csv_button([{"월": sc.month, "고객": x["customer"], "기초(박스)": x["opening"], "입고": x["inbound"], "출고": x["outbound"],
                       "기말": x["ending"], "회전율(월)": x["turnover"], "평균 재고 일수(실적)": x["days_of_supply"], "다음 달 예측": x["forecast_next"], "현재고 커버 일수": x["coverage_days"],
                       "과거 예측 오차(MAPE)": x["mape"], "예측 오차 RMSE": x["forecast_rmse"], "안전재고": x["safety_stock"], "재주문점": x["reorder_point"],
                       "판정": x["status"], "데이터": "가정"} for x in inv["data"]["customers"]], f"재고수요_가정_{sc.month}.csv", "dl_inv")
        st.caption(f"회전율 = 출고 ÷ 평균재고((기초+기말)÷2). 평균 재고 일수(실적) = 평균재고 ÷ 이번 달 하루 출고(월 {a['days_per_month']}일 가정). "
                   f"다음 달 예측 = 최근 {a['ma_window']}개월 출고 이동평균, 현재고 커버 일수 = 기말 ÷ 예측 하루 출고. "
                   "과거 예측 오차 = 같은 방법으로 지난달들을 예측했을 때의 평균 절대 오차율(MAPE)과 RMSE. "
                   f"안전재고 = z {a['z']}(서비스 수준 {U.pct(a['service_level'])}) × 예측 오차 RMSE × √(리드타임 {a['lead_time_days']}일 ÷ {a['days_per_month']}일), "
                   "재주문점 = 최근 3개월 평균 출고 × 리드타임 비율(올림) + 안전재고. 달이 빠지면 그 앞 자료는 쓰지 않습니다.")
        st.caption(f"판정(앞의 것 우선): 이번 달 출고 0인데 재고가 있으면 '무출고 재고 검토', 기말 재고 < 재주문점이면 '보충 검토', "
                   f"현재고 커버 일수 > {a['overstock_days']}일이면 '과잉 재고 검토'. 고객 단위 박스 합계로 보는 선별 지표라 SKU별 결품은 가려질 수 있고, "
                   "입고 예정(발주 잔량) 자료가 없어 현재고만 재주문점과 비교합니다. 이 탭은 손익·지연 자료와 연결하지 않았습니다.")


st.title("고객·센터 분석")
st.caption("어느 센터가 정시 출고 목표에 못 미치고, 어느 고객이 적자인지 표로 좁혀 봅니다.")
U.scope_caption()
ctx = U.load_summary(conn)
if ctx is None:  # 손익 자료가 없어도 재고(가정) 표는 따로 보인다
    st.subheader("재고·수요(가정)")
    inventory_section(U.scope())
    st.stop()
d, sc = ctx["d"], ctx["scope"]
U.howto("이 화면이 답하는 것: 어느 센터가 정시 출고 목표에 못 미치고, 어느 고객이 적자인지.",
        "먼저 볼 것: 센터 표에서 '▼ 미달' 행, 고객 표에서 '▼ 적자' 행. 고객 표는 이익률이 낮은 순이라 맨 위가 가장 급합니다.",
        "'상세 보기'는 그 센터(지연 페이지로 이동)나 고객만 골라 보는 버튼입니다. 월은 그대로입니다.")
st.markdown("> " + U.conclusion_line(d, sc))
U.kpi_cards(d, ctx["prev"], only=("profit", "margin", "ontime"))

if st.session_state.pop("go_delay", False):  # 센터 상세 보기를 눌렀으면 지연 페이지로 옮겨 간다(필터는 콜백이 이미 바꿨다)
    st.switch_page("views/delay.py")
t_center, t_cust, t_cts, t_inv = st.tabs(["센터별 정시 출고율", "고객 수익성", "주문당 원가", "재고·수요(가정)"])

with t_center:
    crow = []
    for c in U.CENTERS:
        r = calc.get_month_summary(conn, sc.month, c, sc.customer)
        o = r["data"]["on_time"] if r["status"] == "ok" else None
        if o and o["total"]:
            miss = not o["meets_target"]  # calc 의 반올림 전 판정
            crow.append({"센터": U.CENTER_NAMES[c], "정시/전체": f"{o['on_time']:,}/{o['total']:,}",
                         "정시 출고율": U.pct(o["rate"]), "판정": "▼ 미달" if miss else "✔ 충족"})
        else:
            crow.append({"센터": U.CENTER_NAMES[c], "정시/전체": U.NO_DATA, "정시 출고율": U.NO_DATA, "판정": "—"})
    st.dataframe(pd.DataFrame(crow).style.map(
        lambda v: "color:#b42318;font-weight:700" if "미달" in str(v) else
        ("color:#0f766e;font-weight:700" if "충족" in str(v) else ""), subset=["판정"]),
        hide_index=True, width="stretch")
    st.caption(f"목표 {U.pct(d['on_time']['target_rate'])} 이상이면 충족. 판정은 반올림 전 값 기준. 상세 보기를 누르면 '센터 지연·개선안' 페이지가 같은 센터로 열립니다.")
    for col, c in zip(st.columns(len(U.CENTERS)), U.CENTERS):
        col.button(f"{U.CENTER_NAMES[c]} 상세 보기", key=f"drill_c_{c}", on_click=U.drill, args=("center", c, True), width="stretch")

with t_cust:
    prow = []
    for cu in d["customers"]:
        r = calc.get_month_summary(conn, sc.month, sc.center, cu["customer"])  # 이익률은 calc 가 계산
        mg = r["data"]["margin"] if r["status"] == "ok" else None
        prow.append({"고객": cu["customer"], "매출": U.fm(cu["revenue"]), "운영비": U.fm(cu["opex"]),
                     "이익": U.fm(cu["profit"]), "이익률": U.pct(mg), "_m": mg if mg is not None else 9,
                     "상태": "▼ 적자" if cu["customer"] in d["loss_customers"] else "정상"})  # 적자 판정은 calc
    if prow:
        pdf = pd.DataFrame(prow).sort_values("_m").drop(columns="_m")
        st.dataframe(pdf.style.map(lambda v: "color:#b42318;font-weight:700" if "적자" in str(v) else "", subset=["상태"]),
                     hide_index=True, width="stretch")
        st.caption("이익률 낮은 순. 상세 보기는 공통 필터의 고객만 바꿉니다.")
        U.csv_button([{"월": sc.month, "고객": c["customer"], "매출(원)": c["revenue"], "운영비(원)": c["opex"], "영업이익(원)": c["profit"]}
                      for c in d["customers"]], f"고객수익성_{sc.month}.csv", "dl_cust")
        for col, cu in zip(st.columns(len(pdf)), pdf["고객"]):
            col.button(f"고객 {cu} 상세 보기", key=f"drill_u_{cu}", on_click=U.drill, args=("customer", cu), width="stretch")
    else:
        st.info(f"{U.NO_DATA}: 이 달은 회사 전체 합계만 있어 고객별 자료가 없습니다.")

with t_cts:  # cost-to-serve: 총액 대신 주문 한 건 기준으로 본다. 값은 모두 calc.get_cost_to_serve 결과
    cts = calc.get_cost_to_serve(conn, sc.month, sc.center, sc.customer)
    if cts["status"] != "ok":
        st.info(f"{U.NO_DATA}: {cts['reason']}")
    else:
        won = lambda v: U.NO_DATA if v is None else f"{v:,}"
        sgn = lambda v: U.NO_DATA if v is None else (f"{v:+,}" if v else "0")
        rows = [{"고객": x["customer"], "센터": U.CENTER_NAMES[x["center"]], "출고 건수": won(x["orders"]),
                 "주문당 매출": won(x["revenue_per_order"]), "주문당 비용": won(x["opex_per_order"]),
                 "인건비": won((x["cost_per_order"] or {}).get("labor")), "운송비": won((x["cost_per_order"] or {}).get("transport")),
                 "기타": won((x["cost_per_order"] or {}).get("other")), "주문당 이익": won(x["profit_per_order"]),
                 "매출 차이(센터 평균 대비)": sgn(x["gap_revenue"]), "비용 차이(센터 평균 대비)": sgn(x["gap_opex"])}
                for x in cts["data"]["customers"]]
        st.dataframe(pd.DataFrame(rows).style.map(
            lambda v: "color:#b42318;font-weight:700" if str(v).startswith("-") else "", subset=["주문당 이익"]),
            hide_index=True, width="stretch")
        U.csv_button([{"월": sc.month, "고객": x["customer"], "센터": x["center"], "출고 건수": x["orders"],
                       "주문당 매출(원)": x["revenue_per_order"], "주문당 비용(원)": x["opex_per_order"],
                       "인건비(원/건)": (x["cost_per_order"] or {}).get("labor"), "운송비(원/건)": (x["cost_per_order"] or {}).get("transport"),
                       "기타(원/건)": (x["cost_per_order"] or {}).get("other"), "주문당 이익(원)": x["profit_per_order"],
                       "센터 평균 대비 매출(원/건)": x["gap_revenue"], "센터 평균 대비 비용(원/건)": x["gap_opex"]}
                      for x in cts["data"]["customers"]], f"주문당원가_{sc.month}.csv", "dl_cts")
        co = cts["data"]["company"]
        if co:
            st.caption(f"표 안 고객 합계: {co['orders']:,}건, 주문당 매출 {co['revenue_per_order']:,}원 · 비용 {co['opex_per_order']:,}원 · 이익 {co['profit_per_order']:,}원.")
        st.caption("단위 원/건. 주문당 값 = 공통비 배부 후 고객 손익 ÷ 대상 출고 건수(원 단위 반올림). 주문당 이익 낮은 순. "
                   "센터 평균 대비 열은 그 센터 전체 고객 기준이며, 매출 쪽(단가·물량 구성)과 비용 쪽(작업·운송) 중 어디서 차이가 나는지 나눠 볼 뿐 원인은 아닙니다. "
                   "원인은 계약 단가와 센터 작업 기록으로 확인해야 합니다.")
        st.markdown("**재협상 기준: 목표 이익률을 내려면**")
        c1, c2 = st.columns([1, 1])
        who = c1.selectbox("고객", [x["customer"] for x in cts["data"]["customers"]], key=f"rp_cust_{sc.month}")  # 기본 = 주문당 이익 가장 낮은 고객
        m = c2.number_input("목표 이익률(%)", min_value=0, max_value=50, value=10, step=1, key="rp_margin")
        rp = calc.get_repricing(conn, sc.month, who, int(m))
        if rp["status"] != "ok":
            st.info(f"{U.NO_DATA}: {rp['reason']}")
        else:
            p = rp["data"]
            from app.ui_center import kpi
            st.markdown('<div class="kpis">' + "".join([
                kpi("손익분기 단가(원/건)", f"{p['breakeven_price']:,}", f"현재 {p['revenue_per_order']:,}"),
                kpi(f"목표 {p['margin_pct']}% 단가(원/건)", f"{p['target_price']:,}", f"현재보다 +{p['price_gap']:,}", bad=p["price_gap"] > 0),
                kpi("단가로 메우면(월)", f"{p['monthly_revenue_gap']:,}원", f"{p['orders']:,}건 기준"),
                kpi("비용으로 메우면(원/건)", f"−{p['cost_gap']:,}" if p["cost_gap"] else "0", f"주문당 비용 상한 {p['max_cost_at_current_price']:,}"),
            ]) + "</div>", unsafe_allow_html=True)
            st.caption("두 길은 둘 중 하나를 고르는 기준이며 더하지 않습니다. 출고 건수는 이번 달 그대로라는 가정이고, "
                       "단가를 바꿨을 때 물량이 달라질 수 있는 부분은 반영하지 않았습니다. 목표 이익률은 입력값입니다.")

with t_inv:
    inventory_section(sc)
