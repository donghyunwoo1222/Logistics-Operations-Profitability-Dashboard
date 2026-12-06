"""정산 대조 화면(D1 해결): AppTest 로 −100,000/+100,000, 탐지 7/7, 승인 처리 후 감사 로그 증가, 사유 없으면 거절을 확인한다."""
from streamlit.testing.v1 import AppTest

from tests._ui import app_at


def _app():
    from app import db, seed, ui_settlement
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    ui_settlement.render_settlement(c)


def _run():
    at = AppTest.from_function(_app, default_timeout=60).run()
    assert not at.exception
    return at


def _text(at):
    return " ".join(m.value for m in at.markdown)


def _submit(at, reason, action="approve"):
    at.radio(key="stl_action").set_value(action)
    at.text_input(key="stl_reason").set_value(reason)
    return at.button[0].click().run()


def test_shows_diffs_and_counts():
    at = _run()
    t = _text(at)
    assert "-100,000원" in t.replace("−", "-") or "−100,000원" in t
    assert "+100,000원" in t
    assert "10,000건 × 1,200원 = 12,000,000원" in t and "청구 11,900,000원" in t
    assert "1,000건 × 2,500원 = 2,500,000원" in t and "청구 2,600,000원" in t
    assert "5건" in t and "2건" in t and "7건" in t  # 일치 5·불일치 2·보류 7
    lines = at.dataframe[0].value
    assert len(lines) == 14
    verdicts = list(lines["판정"])
    assert "▼ 불일치(과소 청구)" in verdicts and "▲ 불일치(초과 청구)" in verdicts
    assert sum(v.startswith("⏸") for v in verdicts) == 7
    assert "중복 청구로 보류" in t and "3건" in t
    assert "데모용 로컬 메모리 DB에만 반영" in t


def test_queue_excludes_matched_and_shows_7_of_7():
    at = _run()
    t = _text(at)
    assert "탐지 7/7건" in t and "오탐 0건" in t
    q = at.dataframe[1].value
    assert len(q) == 9 and not any(v.startswith("✔") for v in q["유형"])
    assert "처리 이력" in [t.label for t in at.tabs]
    assert "데모 시드의 심어둔 오류 탐지 7/7건" in t


def test_approve_adds_audit_row_and_changes_state():
    at = _run()
    assert not [d for d in at.dataframe if "이전 → 이후" in d.value.columns]  # 처음엔 이력 없음
    at = _submit(at, "계약 변경 합의 확인")
    assert not at.exception and at.success
    log = next(d.value for d in at.dataframe if "이전 → 이후" in d.value.columns)
    assert len(log) == 1
    row = log.iloc[0]
    assert (row["처리자"], row["처리"], row["이전 → 이후"], row["사유"]) == ("데모 검토자", "승인", "대기 → 승인", "계약 변경 합의 확인")
    assert list(at.dataframe[1].value["처리 상태"]).count("승인") == 1
    # 한 건 더 처리하면 이력이 늘고, 이전 행은 그대로(추가만)
    at.selectbox(key="stl_line").select_index(1)
    at = _submit(at, "단위 확인 필요", "hold")
    log = next(d.value for d in at.dataframe if "이전 → 이후" in d.value.columns)
    assert len(log) == 2 and set(log["처리"]) == {"승인", "보류"}


def test_missing_reason_is_rejected_and_log_not_written():
    at = _run()
    at = _submit(at, "   ", "reject")
    assert at.error and "사유" in at.error[0].value
    assert not [d for d in at.dataframe if "이전 → 이후" in d.value.columns]  # 이력 없음
    assert list(at.dataframe[1].value["처리 상태"]).count("대기") == 9


def test_settlement_page_in_full_app():
    at = app_at("settlement")
    assert at.title[0].value == "정산 대조·검토 큐"
    assert "+100,000원" in " ".join(m.value for m in at.markdown)


def _empty_queue_app():
    """한 청구서가 계약과 정확히 일치하는 데이터: 일치 행만 남기고 불일치·보류 행과 청구 없는 실적을 지운다."""
    from app import db, seed, settlement, ui_settlement
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    c.execute("PRAGMA foreign_keys=OFF")
    lines = settlement.reconcile_settlement(c, "2026-11")["data"]["lines"]
    keep = {x["actual_id"] for x in lines if x["verdict"] == "matched"}
    for x in lines:
        if x["verdict"] != "matched" and x["invoice_id"]:
            c.execute("DELETE FROM billing_line WHERE invoice_id=? AND line_no=?", (x["invoice_id"], int(x["line_id"].rsplit("#", 1)[1])))
    c.execute(f"DELETE FROM service_actual WHERE actual_id NOT IN ({','.join('?' * len(keep))})", list(keep))
    c.commit()
    ui_settlement.render_settlement(c)


def test_empty_review_queue_shows_notice_not_error():
    """회귀: 큐가 0행이면 빈 표에 '유형' 열 스타일을 입혀 KeyError 가 났다. 이제 안내만 보이고 처리 폼은 숨기며 이력 탭은 남는다."""
    at = AppTest.from_function(_empty_queue_app, default_timeout=60).run()
    assert not at.exception
    assert any("검토할 건이 없습니다" in i.value for i in at.info)
    assert not at.button and "처리 이력" in [t.label for t in at.tabs]
    assert any("아직 처리 이력이 없습니다" in i.value for i in at.info)
    assert "심어둔 오류 탐지" not in " ".join(m.value for m in at.markdown)  # 정답표가 이 데이터에 없으면 탐지율을 보이지 않는다


def _no_key_app():
    """백엔드가 answer_key_applies=False 를 주는 경우(정답표 해당 없음)를 흉내 낸다."""
    from app import db, review_queue, seed, ui_settlement
    real = review_queue.build_queue

    def patched(conn, month):
        r = real(conn, month)
        r["data"]["detection"] = {"planted": None, "detected": None, "rate": None, "false_positives": [], "answer_key_applies": False}
        return r
    review_queue.build_queue = patched
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    try:
        ui_settlement.render_settlement(c)
    finally:
        review_queue.build_queue = real  # 다른 테스트에 새지 않게 되돌린다


def test_detection_hidden_when_answer_key_does_not_apply():
    at = AppTest.from_function(_no_key_app, default_timeout=60).run()
    assert not at.exception
    t = " ".join(m.value for m in at.markdown)
    assert "심어둔 오류 탐지" not in t and "None" not in t and "검토 대상 9건" in t


def test_new_and_unknown_hold_reasons_do_not_crash():
    from app import ui_settlement as u
    assert "방향·서비스가 실적과 다름" in u.verdict_text({"verdict": "held", "reason": "attribute_mismatch"})
    assert "brand_new" in u.verdict_text({"verdict": "held", "reason": "brand_new"})
