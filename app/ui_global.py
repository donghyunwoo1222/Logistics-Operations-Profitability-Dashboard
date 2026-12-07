"""화면 조각: 국제운송 타임라인(#26), 신규 고객 견적(#27), 서류 점검 결과(#28). 탭 연결은 streamlit_app.py 쪽에서 한다.

계산은 global_ship·calc(shipment_fx, quote_estimate)·doccheck 만 부른다. 이 파일은 입력 파싱·표시·단위 환산만 한다.
확정 환율·선택한 대체편 운임·견적 원가/이익은 모두 calc 반환값이다. 직접 입력한 기준 환율은 '가정'으로 따로 표시한다.
모든 데이터는 가상이다.
"""
from __future__ import annotations

from html import escape

import pandas as pd
import streamlit as st

from app import ai_gate, calc, doc_corpus, doc_extract, doccheck, global_ship, llm, seed
from app.ui_center import kpi

SID = seed.GLOBAL_SHIPMENT_ID
CHANNEL_KO = {"email": "이메일", "phone": "전화", "portal": "포털"}
MODE_KO = {"air": "항공", "express": "특송", "sea": "해상"}
VIRTUAL_NOTE = "가상 시나리오이며 확정 정산 환율·마감 손익은 변경되지 않습니다."

# 샘플 서류(가상). 오류 예제는 심은 오류 5건: 수량·총액·통화·중량·인코텀즈
SAMPLES = {
    "정상 예제": ({"item": "가상 부품 X-100", "qty": 120, "unit_price": "12.50", "currency": "USD", "total": "1500.00",
                  "incoterms": "FOB", "hs_code": "8471.30.10", "origin": "KR"},
                 {"item": "가상 부품 X-100", "qty": 120, "weight_kg": "480.0", "packages": 10},
                 {"qty": 120, "weight_kg": "482.0", "currency": "USD"}),
    "오류 예제": ({"item": "가상 부품 X-100", "qty": 120, "unit_price": "12.50", "currency": "USD", "total": "1400.00",
                  "incoterms": "FOBX", "hs_code": "8471.30.10", "origin": "KR"},
                 {"item": "가상 부품 X-100", "qty": 102, "weight_kg": "480.0", "packages": 10},
                 {"qty": 120, "weight_kg": "490.0", "currency": "EUR"}),
}

CSS = """<style>
.gl-tl{list-style:none;margin:.2rem 0 1rem;padding:0;border-left:3px solid var(--line,#d0d9e4)}
.gl-tl li{position:relative;padding:.35rem 0 .35rem .9rem}
.gl-tl li::before{content:"";position:absolute;left:-8px;top:.75rem;width:11px;height:11px;border-radius:50%;
  background:var(--soft,#eef4f7);border:2px solid var(--navy,#14284b)}
.gl-tl li.warn::before{background:var(--bad,#b42318);border-color:var(--bad,#b42318)}
.gl-tl .d{font-weight:700;margin-right:.5rem}
.gl-tl .t{font-weight:700;color:#b42318;background:#fdecea;border-radius:4px;padding:0 .4rem}
.gl-tl .t.okk{color:#0b5e57;background:#e1f3f0}
.gl-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:.6rem;margin:.4rem 0 1rem}
@media (max-width:480px){.gl-kpis{grid-template-columns:1fr}}
.gl-virtual{border:1.5px dashed var(--navy,#14284b);border-radius:6px;padding:.5rem .8rem;margin:.4rem 0 1rem;
  background:#fff;color:var(--ink,#1d2939)}
</style>"""


def man(krw: int) -> str:
    """원 -> 만원 표시(표시 전용 환산). 12,500,000 -> '1,250만원'."""
    return f"{krw / 1e4:,.1f}".removesuffix(".0") + "만원"


def won(krw: int, sign=False) -> str:
    return f"{krw:+,}원" if sign else f"{krw:,}원"


def md(d: str) -> str:
    return d[5:]  # 2026-11-20 -> 11-20


def _rate(text: str):
    """환율 입력 문자열 -> 정수 또는 None(빈 값). 숫자가 아니면 ValueError."""
    t = text.strip().replace(",", "")
    return int(t) if t else None


def _timeline(info: dict, delay: dict) -> None:
    s, d = info["shipment"], delay
    late = d["is_late"]
    rows = [
        (f'<span class="d">{md(s["planned_dep"])}</span>출발 예정', ""),
        (f'<span class="d">{md(s["actual_dep"])}</span>실제 출발 <span class="t">▲ {d["dep_delay_days"]}일 지연</span> '
         f'(사유: {escape(s["delay_reason"] or "자료 없음")})', "warn" if d["dep_delay_days"] else ""),
        (f'<span class="d">{md(s["planned_arr"])}</span>원 운송편 도착 예정', ""),
        (f'<span class="d">{md(d["expected_arr"])}</span>출발 지연을 반영한 예상 도착 '
         + (f'<span class="t">▲ 납기 {md(d["due_date"])} 초과 {d["late_days"]}일 (지연)</span>' if late
            else f'<span class="t okk">✔ 납기 {md(d["due_date"])} 이내</span>'), "warn" if late else ""),
        (f'<span class="d">{md(s["actual_arr"])}</span>실제 도착(대체편) '
         + ('<span class="t okk">✔ 납기 충족</span>' if s["actual_arr"] <= d["due_date"]
            else '<span class="t">▲ 납기 초과</span>') if s["actual_arr"] else "실제 도착 자료 없음", ""),
    ]
    st.markdown('<ol class="gl-tl">' + "".join(f'<li class="{c}">{h}</li>' for h, c in rows) + "</ol>",
                unsafe_allow_html=True)


def _alternatives(cmp_: dict) -> None:
    rows = [{"운송편": "원 운송편(비교 기준)", "도착": md(cmp_["original"]["expected_arr"]), "추가 운임": "—",
             "단축 일수": "—", "납기": "✔ 충족" if cmp_["original"]["meets_due"] else "▲ 초과", "선택": ""}]
    for a in cmp_["alternates"]:
        rows.append({"운송편": f"대체편 {a['leg_id']}", "도착": md(a["arr_date"]), "추가 운임": won(a["extra_freight_krw"]),
                     "단축 일수": f"{a['days_saved']}일", "납기": "✔ 충족" if a["meets_due"] else "▲ 초과",
                     "선택": "선택함" if a["chosen"] else "후보"})
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def _fx_block(conn) -> None:
    st.markdown(f'<div class="gl-virtual"><span class="badge">가상 시나리오</span>{VIRTUAL_NOTE}</div>',
                unsafe_allow_html=True)
    c1, c2 = st.columns(2)
    scen_txt = c1.text_input("시나리오 환율 (원/EUR, 가정 · 별도 입력)", "1575", key="gl_scen")
    base_txt = c2.text_input("기준 환율 가정 (원/EUR, 비우면 확정 환율 사용)", "", key="gl_base")
    try:
        base, scen = _rate(base_txt), _rate(scen_txt)
    except ValueError:
        st.error("환율은 정수 숫자로 입력하세요. 계산하지 않았습니다.")
        return
    r = calc.shipment_fx(conn, SID, scen, base_rate=base)
    if r["status"] != "ok":
        st.error(f"계산하지 않았습니다: 기준·시나리오 환율은 비어 있지 않고 0보다 커야 합니다. ({r['reason']})")
        return
    f = r["data"]
    eur, conf = f["eur_amount"], f["confirmed_rate"]
    cards = [kpi(f"확정 환율 {conf:,.10g}원/EUR 환산", won(f["confirmed_krw"]), f"EUR {eur:,} 매출 · 확정값 기준일 {f['base_date']}")]
    if f["base_is_assumption"]:
        cards.append(kpi(f"가정 기준 환율 {base:,}원/EUR 환산", won(f["base_krw"]), f"EUR {eur:,} 매출 · 가정"))
    cards.append(kpi(f"시나리오 환율 {scen:,}원/EUR 환산 (가정)", won(f["scenario_krw"]), f"EUR {eur:,} 매출"))
    st.markdown('<div class="gl-kpis">' + "".join(cards) + "</div>", unsafe_allow_html=True)
    basis = "가정 기준 환율" if f["base_is_assumption"] else "확정 환율"
    st.table(pd.DataFrame([
        {"항목": "① 환율 효과 (환산 차이, 매출 EUR 기준)", "금액": won(f["fx_effect_krw"], sign=True),
         "성격": f"환율이 바뀌어서 생긴 차이 (기준: {basis})"},
        {"항목": "② 대체편 추가 운임 (운송편 변경 비용)", "금액": won(f["freight_change_cost_krw"]), "성격": "운송편을 바꿔서 쓴 비용"},
    ]).set_index("항목"))
    st.caption("①과 ②는 원인이 달라 합치지 않고 따로 봅니다. 확정 환율과 마감 손익은 이 입력으로 바뀌지 않습니다.")


def _quote_block() -> None:
    st.markdown('<div class="gl-virtual"><span class="badge">가상 견적</span>입력한 값으로만 계산하며 저장하지 않습니다.</div>',
                unsafe_allow_html=True)
    a, b = st.columns(2)
    ship_n = a.number_input("월 출고 건수", 0, 10_000_000, 10_000, 100, key="q_n")
    ship_p = b.number_input("출고 단가 (원/건)", 0, 10_000_000, 900, 10, key="q_np")
    c, d = st.columns(2)
    store_n = c.number_input("보관량 (팔레트·월)", 0, 10_000_000, 500, 10, key="q_s")
    store_p = d.number_input("보관 단가 (원/팔레트)", 0, 10_000_000, 5000, 100, key="q_sp")
    e, f = st.columns(2)
    fixed = e.number_input("월 고정비 (원)", 0, 10_000_000_000, 1_000_000, 100_000, key="q_f")
    margin = f.number_input("목표 이익률 (%, 0 이상 100 미만 정수)", -100, 300, 20, 1, key="q_m")
    r = calc.quote_estimate(int(ship_n), int(ship_p), int(store_n), int(store_p), int(fixed), int(margin))
    if r["status"] != "ok":
        st.error("계산하지 않았습니다: 목표 이익률은 0% 이상 100% 미만, 예상 원가는 0원보다 커야 합니다. "
                 "입력을 고치면 다시 계산합니다.")
        return
    q = r["data"]
    st.markdown('<div class="gl-kpis">' + "".join([
        kpi("예상 원가", man(q["cost_krw"]), won(q["cost_krw"])),
        kpi("제안가", man(q["price_krw"]), won(q["price_krw"])),
        kpi("예상 이익", man(q["profit_krw"]), won(q["profit_krw"])),
    ]) + "</div>", unsafe_allow_html=True)
    st.caption("제안가 = 원 단위 올림[예상 원가 ÷ (1 − 목표 이익률)]. 목표 이익률은 제안가 대비 이익 비율입니다.")


def _doc_block() -> None:
    st.markdown('<div class="gl-virtual"><span class="badge">가상 점검</span>실제 통관 판단이 아니라 가상 서류의 형식·숫자 대조입니다. '
                'HS 코드 분류와 관세 판단은 하지 않습니다.</div>', unsafe_allow_html=True)
    results = {k: doccheck.check_documents(*v) for k, v in SAMPLES.items()}
    if any(r["status"] != "ok" for r in results.values()):
        st.error("서류 입력 오류로 점검하지 못했습니다.")
        return
    st.table(pd.DataFrame([
        {"샘플": k, "판정": ("✔ 통과" if r["data"]["verdict"] == "통과" else "▲ 보류"),
         "불일치·누락": f"{len(r['data']['findings'])}건"} for k, r in results.items()]).set_index("샘플"))
    pick = st.selectbox("불일치 항목을 볼 샘플", list(SAMPLES), index=1, key="doc_pick")
    _findings(results[pick]["data"]["findings"])
    st.caption("보류는 사람이 서류를 확인하기 전에는 넘기지 않는다는 뜻입니다.")


def _findings(fnd: list) -> None:
    if not fnd:
        st.write("✔ 불일치·누락 없음. 통과입니다.")
    else:
        st.dataframe(pd.DataFrame([{"항목": x["item"], "송장 쪽 값": x["doc_a"], "대조 값": x["doc_b"],
                                    "심각도": x["severity"], "조치": x["action"]} for x in fnd]),
                     hide_index=True, width="stretch")


KIND_KO = {"invoice": "상업송장", "packing": "포장명세", "shipment": "선적 기록"}
METHOD_KO = {"regex": "규칙", "llm": "AI", "missing": "없음"}


@st.cache_data(show_spinner=False)
def _text_samples() -> dict:
    """doc_corpus 가상 서류 텍스트 중 정상 1세트와 심은 오류 1세트."""
    c = doc_corpus.build_corpus()
    return {"정상 세트": next(s for s in c if not s["planted"])["texts"],
            "심어둔 오류 세트": next(s for s in c if s["planted"])["texts"]}


def _read(texts: dict, use_ai: bool) -> dict:
    """규칙만 또는 규칙+AI 로 읽고 doccheck 로 판정. AI 오류가 하나라도 나면 규칙만 결과로 되돌린다."""
    if not use_ai:
        return {"run": doc_extract.run_check(texts), "ai": False, "error": None}
    errors, comp = [], ai_gate.complete_for_session()

    def spy(*a, **kw):  # doc_extract 는 예외를 삼켜 '누락'으로 두므로, 사용자에게 알릴 사유만 따로 잡는다
        try:
            return comp(*a, **kw)
        except Exception as e:
            errors.append(str(e) if isinstance(e, llm.LLMError) else type(e).__name__)
            raise
    run = doc_extract.run_check(texts, complete=spy)
    if errors:
        return {"run": doc_extract.run_check(texts), "ai": False, "error": errors[0]}
    return {"run": run, "ai": True, "error": None}


def _text_block() -> None:
    st.markdown('<div class="gl-virtual"><span class="badge">가상 서류</span>가상 데이터만 넣으세요. AI로 읽을 때는 보내기 전에 '
                '이메일·전화·사업자번호·카드번호 모양을 자동으로 가립니다(주민등록번호 모양은 보내지 않음).</div>',
                unsafe_allow_html=True)
    samples = _text_samples()
    pick = st.selectbox("서류 세트 (가상 샘플)", list(samples), key="dx_pick")
    with st.expander("서류 텍스트 보기·붙여 넣기 (선택)"):
        texts = {k: st.text_area(KIND_KO[k], samples[pick][k], key=f"dx_{k}_{pick}", height=140) for k in KIND_KO}
    s = ai_gate.state()
    c1, c2 = st.columns(2)
    if c1.button("규칙으로만 읽기", key="dx_rules", width="stretch"):
        st.session_state.dx_result = _read(texts, False)
    if c2.button("AI로 애매한 항목 읽기", key="dx_ai", disabled=s != "ready", width="stretch"):
        st.session_state.dx_result = _read(texts, True)
    if s != "ready":
        st.caption(f"AI 읽기 사용 불가: {ai_gate.REASON[s]} 규칙으로만 읽기는 언제나 쓸 수 있습니다.")
    res = st.session_state.get("dx_result")
    if not res:
        return
    if res["error"]:
        st.warning(f"AI 읽기 실패: {res['error']}. 규칙으로 읽은 결과만 보여 줍니다.")
    run = res["run"]
    st.dataframe(pd.DataFrame([
        {"서류": KIND_KO[k], "항목": f, "읽은 값": "" if ex["fields"][f] is None else str(ex["fields"][f]),
         "방법": METHOD_KO[m], "근거(원문 조각)": ex["evidence"][f] or "—", "확신도": f"{ex['confidence'][f]:.1f}"}
        for k, ex in run["extraction"].items() for f, m in ex["method"].items()]), hide_index=True, width="stretch")
    st.caption(f"읽은 방법: {'규칙 + AI (AI 호출 ' + str(run['llm_calls']) + '회)' if res['ai'] else '규칙만'} · "
               "'없음'은 못 읽은 항목이며 점검에서 누락으로 다룹니다.")
    chk = run["check"]
    n = f"{len(chk['data']['findings'])}건" if chk["status"] == "ok" else "점검 불가(숫자를 읽지 못함)"
    st.table(pd.DataFrame([{"세트": pick, "판정": "✔ 통과" if run["verdict"] == "통과" else "▲ 보류",
                            "불일치·누락": n}]).set_index("세트"))
    if chk["status"] == "ok":
        _findings(chk["data"]["findings"])
    st.caption("AI는 읽기만 하고 통과·보류는 규칙이 판정합니다.")


def render_global(conn) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    rs = [global_ship.get_shipment(conn, SID), global_ship.delay_status(conn, SID),
          global_ship.compare_alternatives(conn, SID)]
    bad = next((r for r in rs if r["status"] != "ok"), None)
    t_ship, t_cost, t_other = st.tabs(["일정·대체편·통지", "환율 효과·추가 운임", "견적·서류 점검"])
    if bad:
        for t in (t_ship, t_cost):
            with t:
                st.info(f"자료 없음: {bad['reason']}")
    else:
        info, delay, cmp_ = (r["data"] for r in rs)
        s = info["shipment"]
        late = delay["is_late"]
        st.caption(f"운송 {s['shipment_id']} · 인코텀즈 {s['incoterm']} · 모든 값은 가상입니다.")
        st.markdown('<div class="kpis">' + "".join([
            kpi("출발 지연", f"{delay['dep_delay_days']}일", "계획 대비 실제 출발", bool(delay["dep_delay_days"])),
            kpi("원 운송편 납기", f"{delay['late_days']}일 초과" if late else "이내", "출발 지연을 반영한 예상 도착", late),
            kpi("대체편 추가 운임", won(cmp_["chosen_extra_freight_krw"]) if any(a["chosen"] for a in cmp_["alternates"]) else "—", "선택한 대체편 기준"),
        ]) + "</div>", unsafe_allow_html=True)
        with t_ship:
            st.markdown("**1. 일정과 지연 판정**")
            _timeline(info, delay)
            st.markdown("**2. 대체 운송편 비교**")
            _alternatives(cmp_)
            st.markdown("**3. 고객 통지 이력**")
            st.dataframe(pd.DataFrame([{"시각": n["sent_ts"].replace("T", " ")[:16], "수단": CHANNEL_KO[n["channel"]],
                                        "내용": n["content"]} for n in info["notifications"]]),
                         hide_index=True, width="stretch")
        with t_cost:
            st.markdown("**4. 비용·정산: 환율 효과와 추가 운임**")
            _fx_block(conn)
            with st.expander("5. 가정값 (화면의 날짜·운임·통지 시각은 모두 가정)"):
                st.table(pd.DataFrame([{"항목": a["item"], "가정값": a["value"], "근거": a["basis"]}
                                       for a in info["assumptions"]]).set_index("항목"))
                st.caption("가정값은 확정 전 초안입니다. " + VIRTUAL_NOTE)
    with t_other:
        st.markdown("**6. 신규 고객 견적 (가상)**")
        _quote_block()
        st.markdown("**7. 서류 점검 (가상 샘플)**")
        _doc_block()
        st.markdown("**8. 서류 텍스트에서 읽기**")
        _text_block()
