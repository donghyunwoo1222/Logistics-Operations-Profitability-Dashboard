"""화면 조각: 정산 대조(AC-003)와 검토 큐·감사 로그(AX-AC-2). streamlit_app.py 가 render_settlement(conn) 를 호출한다.

계산·판정·상태 전이는 app.settlement 와 app.review_queue 의 함수만 부른다. 이 파일은 표시와 입력 확인만 한다.
처리 결과는 세션에 보관하는 '데모용 로컬 메모리 DB'(복사본)에만 쓴다. 앱이 실행마다 새 연결을 주기 때문에
복사본을 bytes 로 세션에 두고 매번 되살린다. 확정 정산·마감 손익 테이블은 건드리지 않는다. 모든 데이터는 가상이다.
"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from app import db, review_queue, seed, settlement

KEY = "stl_db"  # 데모용 DB 복사본(bytes)
MONTHS = [f"2026-{m:02d}" for m in range(6, 12)]
DIR_KO = {"sales": "매출", "purchase": "매입"}
SVC_KO = {"outbound": "출고", "storage": "보관", "transport": "운송"}
REASON_KO = {"no_contract_price": "계약 단가 없음", "unit_mismatch": "단위 불일치",
             "duplicate_billing": "중복 청구", "no_billing": "청구 없음",
             "attribute_mismatch": "방향·서비스가 실적과 다름"}
STATE_KO = {"pending": "대기", "approved": "승인", "on_hold": "보류", "rejected": "반려"}
ACTION_KO = {"approve": "승인", "hold": "보류", "reject": "반려"}
NO_DATA = "—"

CSS = """<style>
.st-note{border:1px solid #92400e;background:#fff7ed;color:#1d2939;padding:.5rem .8rem;border-radius:6px;font-size:.9rem;margin:.2rem 0 .8rem}
.st-ok{color:#0f766e;font-weight:700}.st-bad{color:#b42318;font-weight:700}.st-hold{color:#92400e;font-weight:700}
.kpi.st-k-ok{border-color:#0f766e}.kpi.st-k-bad{border-color:#b42318;background:#fef3f2}.kpi.st-k-hold{border:1px dashed #92400e;background:#fffaf0}
.st-kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:.6rem;margin:.4rem 0 1rem}
@media(max-width:480px){.st-kpis{grid-template-columns:1fr}}
</style>"""


def _won(x, sign=False) -> str:
    return NO_DATA if x is None else (f"{x:+,}원" if sign else f"{x:,}원")


def verdict_text(r: dict) -> str:
    """판정은 기호+글자. 색은 보조."""
    v, why = r["verdict"], r.get("reason") or r.get("kind")  # 큐 항목은 사유를 kind 로 가진다
    if v == "matched":
        return "✔ 일치"
    if v == "mismatch":
        return "▼ 불일치(과소 청구)" if why == "under_billed" else "▲ 불일치(초과 청구)"
    return f"⏸ 보류({REASON_KO.get(why, why)})"


def _color(v) -> str:
    s = str(v)
    return ("color:#0f766e;font-weight:700" if s.startswith("✔") else
            "color:#b42318;font-weight:700" if s.startswith(("▼", "▲")) else
            "color:#92400e;font-weight:700" if s.startswith("⏸") else "")


def _tile(label, value, sub, cls) -> str:
    return f'<div class="kpi {cls}"><div class="l">{label}</div><div class="v">{value}</div><div class="s">{sub}</div></div>'


def work_conn(conn):
    """세션의 데모 DB 를 새 연결로 되살린다. 처음에는 넘겨받은 연결의 복사본."""
    c = db.connect()
    if KEY not in st.session_state:  # 콜백은 다른 스레드에서 돌 수 있어 연결 대신 bytes 만 쓴다
        st.session_state[KEY] = conn.serialize()
    c.deserialize(st.session_state[KEY])
    return c


def _submit(month: str) -> None:
    """폼 제출 콜백. 사유가 비면 거절하고 DB 는 건드리지 않는다. 처리는 review_queue.decide 가 한다."""
    s = st.session_state
    line, action = s.get("stl_line"), s.get("stl_action")
    reason = (s.get("stl_reason") or "").strip()
    if not line:
        s["stl_msg"] = ("error", "처리할 건을 고르세요.")
        return
    if not reason:
        s["stl_msg"] = ("error", "사유를 입력해야 처리할 수 있습니다. 처리하지 않았습니다.")
        return
    c = work_conn(None)
    r = review_queue.decide(c, month, line, action, s.get("stl_actor", ""), reason)
    if r["status"] == "ok":
        s[KEY] = c.serialize()
        s["stl_msg"] = ("success", f"{line}: {STATE_KO[r['data']['before']]} → {STATE_KO[r['data']['after']]}. 처리 이력에 한 줄을 추가했습니다.")
    else:
        s["stl_msg"] = ("error", r["reason"])


def _lines_table(lines: list[dict]) -> None:
    rows = [{"거래처(계약)": f"{r['contract_id']} ({DIR_KO[r['direction']]})", "서비스": SVC_KO.get(r["service"], r["service"]),
             "계약 단가": _won(r["contract_unit_price"]), "제공일": r["service_date"], "수량": f"{r['confirmed_qty']:,}",
             "기대액": _won(r["expected_krw"]), "청구액": _won(r["billed_amount_krw"]), "차액": _won(r["diff_krw"], True),
             "판정": verdict_text(r), "증빙 ID": r["actual_id"]} for r in lines]
    st.dataframe(pd.DataFrame(rows).style.map(_color, subset=["판정"]), hide_index=True, width="stretch")
    st.caption("차액 = 청구액 − (수량 × 계약 단가). 기대액·차액이 비어 있는 보류 건은 금액을 추정하지 않은 것입니다. 표는 좌우로 밀어 볼 수 있습니다.")


def settlement_conclusion(month: str, d: dict) -> str:
    """정산 결론 한 줄. lines 에는 청구 누락(청구없음) 보류 행도 들어 있어 '청구 행'이 아니라 '대조 행'이라 부른다."""
    return (f"**결론:** {month} 대조 {len(d['lines'])}행 중 일치 {d['matched']}건, 불일치 {len(d['mismatches'])}건, 보류 {len(d['held'])}건입니다. "
            "보류는 금액을 추정하지 않고 사람이 확인합니다.")


def render_settlement(conn=None) -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown('<div class="st-note"><b>이 화면의 처리는 데모용 로컬 메모리 DB에만 반영되며 확정 정산·마감 손익에는 영향을 주지 않습니다.</b> '
                '가상 데이터입니다.</div>', unsafe_allow_html=True)
    month = st.selectbox("정산 월", MONTHS, index=len(MONTHS) - 1, key="stl_month")
    c = work_conn(conn)
    rec = settlement.reconcile_settlement(c, month)
    if rec["status"] != "ok":
        st.info(f"{month}: {rec['reason']}. 가상 데이터는 2026-06~11만 있고, 청구 행은 2026-11에만 있습니다.")
        return
    d = rec["data"]
    lines = d["lines"]
    nm, nh = len(d["mismatches"]), len(d["held"])
    st.markdown(settlement_conclusion(month, d))

    st.markdown('<div class="st-kpis">' + "".join([
        _tile("✔ 일치", f"{d['matched']}건", f"대조 {len(lines)}행 중", "st-k-ok"),
        _tile("▼▲ 불일치", f"{nm}건", "단가×수량과 청구액이 다름", "st-k-bad"),
        _tile("⏸ 보류", f"{nh}건", "금액을 추정하지 않고 사람 확인", "st-k-hold")]) + "</div>", unsafe_allow_html=True)

    t_diff, t_queue, t_log = st.tabs(["대조 행별 보기", "검토 큐·처리", "처리 이력"])

    with t_diff:
        st.markdown("**검증 예제 (매출·매입 불일치 1건씩)**")
        ex = {m["line_id"]: m for m in d["mismatches"]}
        col_s, col_p = st.columns(2)
        for col, lid, name in ((col_s, "INV-S-202611#1", "매출"), (col_p, "INV-P-202611#1", "매입")):
            m = ex.get(lid)
            if m is None:
                col.info(f"{name} 예제 행({lid})이 없습니다.")
                continue
            r = next(x for x in lines if x["line_id"] == lid)
            col.markdown(
                f'<div class="kpi st-k-bad"><div class="l">{name} · {verdict_text(r)}</div>'
                f'<div class="v">{_won(m["diff_krw"], True)}</div>'
                f'<div class="s">{r["confirmed_qty"]:,}건 × {r["contract_unit_price"]:,}원 = {r["expected_krw"]:,}원 · 청구 {r["billed_amount_krw"]:,}원</div></div>',
                unsafe_allow_html=True)
        st.markdown("**대조 행별 보기**")
        _lines_table(lines)
        dup = sum(r["reason"] == "duplicate_billing" for r in lines if r["verdict"] == "held")
        st.markdown(f"**재입력 안내** 같은 실적을 다시 청구한 행 {dup}건을 중복 청구로 보류해 합계에서 뺐습니다. "
                    "그래서 같은 청구를 다시 넣어도 금액이 두 번 잡히지 않습니다(위 계산 결과 기준).")

    with t_queue:
        q = review_queue.build_queue(c, month)["data"]
        s, det = q["summary"], q["detection"]
        # 정답표(seed.PLANTED_ERRORS)는 시드 데이터에만 있다. 그 행이 모두 이 데이터에 있을 때만 탐지율을 보여 준다.
        truth = {f"{inv}#{ln}" for inv, ln, _ in seed.PLANTED_ERRORS}
        det_txt = (f"**데모 시드의 심어둔 오류 탐지 {det['detected']}/{det['planted']}건** · 오탐 {len(det['false_positives'])}건 · "
                   if det.get("answer_key_applies", True) and truth <= {r["line_id"] for r in lines} else "")
        st.markdown(f"{det_txt}검토 대상 {s['queued']}건(일치 {s['matched']}건 제외) — 대기 {s['pending']} · 승인 {s['approved']} · "
                    f"보류 {s['on_hold']} · 반려 {s['rejected']}")
        items = q["items"]
        if not items:
            st.info("검토할 건이 없습니다. 이 달 청구는 모두 계약 단가와 일치합니다.")
        else:
            st.dataframe(pd.DataFrame([{"건": i["line_id"], "유형": verdict_text(i), "차액": _won(i["diff_krw"], True),
                                        "처리 상태": STATE_KO[i["state"]] + (" (판정 바뀜, 재검토)" if i["stale"] else ""),
                                        "처리자": i["decided_by"] or NO_DATA, "증빙 ID": i["evidence_id"]} for i in items]
                                      ).style.map(_color, subset=["유형"]), hide_index=True, width="stretch")
            by_id = {i["line_id"]: i for i in items}
            with st.form("stl_form", clear_on_submit=True):
                st.selectbox("처리할 건", list(by_id), key="stl_line",
                             format_func=lambda k: f"{k} · {verdict_text(by_id[k])} · {STATE_KO[by_id[k]['state']]}")
                st.radio("처리", list(ACTION_KO), format_func=ACTION_KO.get, horizontal=True, key="stl_action")
                st.text_input("처리자", value="데모 검토자", key="stl_actor")
                st.text_input("사유 (필수)", key="stl_reason", placeholder="예: 계약 변경 합의서 확인")
                st.form_submit_button("처리 기록", type="primary", on_click=_submit, args=(month,))
        kind, text = st.session_state.pop("stl_msg", (None, None))
        if kind:
            getattr(st, kind)(text)

    # --- 처리 이력(감사 로그): 보기만 가능. 검토 큐가 비어도 이력은 보여 준다 ---
    with t_log:
        log = [e for e in review_queue.audit_entries(c) if (e["action"] or "").startswith("review.")]
        if not log:
            st.info("아직 처리 이력이 없습니다. 검토 큐에서 한 건을 처리하면 여기에 한 줄이 추가됩니다.")
        else:
            st.dataframe(pd.DataFrame([{"시각": e["ts"].replace("T", " "), "처리자": e["actor"], "처리": ACTION_KO[e["action"].split(".")[1]],
                                        "대상": e["target"], "이전 → 이후": f"{STATE_KO[e['before_state']]} → {STATE_KO[e['after_state']]}",
                                        "사유": e["reason"]} for e in reversed(log)]), hide_index=True, width="stretch")
        st.caption("이력은 추가만 되고 수정·삭제할 수 없습니다(DB 트리거로도 막혀 있음). 최근 처리가 위에 보입니다.")
