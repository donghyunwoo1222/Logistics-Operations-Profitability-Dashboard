"""AI 문장 다듬기(wording): 네트워크 없이 가짜 complete 로 검증. 통과·차단·기본 동작 불변."""
import hashlib

import pytest

from app import db, monthly_report as mr, number_guard as g, seed, severity as sv, wording as w

NOTICE = ("[지연 안내] 주문 ORD-000123 (고객 D)\n- 출고 마감: 2026-11-03 14:00\n- 실제 출고: 2026-11-03 16:30 (마감 후 150분)\n"
          "- 지연 원인은 현재 확인 중입니다.\n- 내부 분류: 심각도 2단계(보통), 근거 축: time\n확인되는 내용은 추가로 안내드리겠습니다.")
REPORT = "# 보고서 2026-11\n매출 482, 운영비 428, 영업이익 54, 이익률 11.2%\n"
BOUND = {482.0, 428.0, 54.0, 11.2, "2026-11", ("매출", 482.0, ""), ("운영비", 428.0, ""), ("영업이익", 54.0, ""), ("이익률", 11.2, "%")}


def fake(fn):
    return lambda system, user, max_tokens=0: fn(user)


def run(kind, text, allowed, fn):
    return w.polish_with_report(text, allowed, w.make_polisher(fake(fn), kind=kind))


def test_wording_improved_keeping_numbers_is_accepted():
    out, r = run("notice", NOTICE, w.allowed_from_text(NOTICE), lambda t: t.replace("확인되는 내용은", "새로 확인되는 내용은 정리되는 대로"))
    assert out != NOTICE and "정리되는 대로" in out
    assert r == {"used_ai": True, "blocked": False, "reason": ""}


def test_changed_number_falls_back_and_is_blocked():
    out, r = run("notice", NOTICE, w.allowed_from_text(NOTICE), lambda t: t.replace("150분", "15분"))
    assert out == NOTICE and r == {"used_ai": False, "blocked": True, "reason": "숫자 변경"}
    assert "15분" not in str(r)  # 거절된 AI 글을 되돌려주지 않는다


@pytest.mark.parametrize("word", ["보상", "환불", "배상", "재발 방지", "책임지", "약속", "영업이익", "손익", "원가"])
def test_forbidden_words_blocked_for_notice(word):
    out, r = run("notice", NOTICE, w.allowed_from_text(NOTICE), lambda t: t + f"\n{word}해 드립니다")
    assert out == NOTICE and r["reason"] == "금지 표현"


def test_forbidden_word_already_in_original_is_not_new():
    t = NOTICE + "\n약속"
    assert w._reject(t, t, "notice") is None


def test_forbidden_words_not_applied_to_report():
    out, r = run("report", REPORT, BOUND, lambda t: t.replace("매출", "월 매출") + "")
    assert r["reason"] == "" and "영업이익" in out  # 보고서는 영업이익을 정상적으로 쓴다


def test_dropping_unconfirmed_marker_is_blocked():
    out, r = run("notice", NOTICE, w.allowed_from_text(NOTICE), lambda t: t.replace("현재 확인 중입니다", "아직 알 수 없습니다"))
    assert out == NOTICE and r["reason"] == "금지 표현"


def test_new_cause_stage_is_blocked():
    out, r = run("notice", NOTICE, w.allowed_from_text(NOTICE), lambda t: t.replace("확인 중입니다", "확인 중입니다(포장 단계 문제로 보입니다)"))
    assert out == NOTICE and r["blocked"]


def test_exception_returns_original_and_never_raises():
    def boom(user):
        raise RuntimeError("network")
    out, r = run("notice", NOTICE, set(), boom)
    assert out == NOTICE and r == {"used_ai": False, "blocked": True, "reason": "오류"}
    assert w.make_polisher(fake(boom), kind="report")(REPORT) == REPORT


@pytest.mark.parametrize("bad", ["", "   ", None, "가" * 5000])
def test_empty_or_too_long_returns_original(bad):
    out, r = run("report", REPORT, BOUND, lambda t: bad)
    assert out == REPORT and r["reason"] == "길이"


def test_unit_swap_blocked_by_bound_check():
    # 값 482·428 은 허용 집합에 있어 값만 대조하면 통과하지만, 항목·단위 결합 대조가 막는다
    swapped = "매출 482, 운영비 482%, 영업이익 54, 이익률 11.2%\n"
    assert g.check(swapped, {v for v in BOUND if not isinstance(v, tuple)}).ok
    out, r = run("report", REPORT, BOUND, lambda t: swapped)
    assert out == REPORT and r["reason"] == "숫자 변경"


def test_no_polisher_is_not_applicable():
    assert w.polish_with_report(NOTICE, set(), None) == (NOTICE, {"used_ai": False, "blocked": False, "reason": "해당 없음"})


def test_system_prompt_requirements_and_call_signature():
    seen = {}

    def complete(system, user, max_tokens):
        seen.update(system=system, user=user, max_tokens=max_tokens)
        return user
    w.make_polisher(complete, kind="notice")(NOTICE)
    assert seen["user"] == NOTICE and seen["max_tokens"] > 0
    for k in ("숫자", "가상", "원문에 없는"):
        assert k in seen["system"]
    with pytest.raises(ValueError):
        w.make_polisher(complete, kind="other")


def test_works_with_number_guard_polish():
    p = w.make_polisher(fake(lambda t: t.replace("150분", "99분")), kind="notice")
    assert g.polish(NOTICE, w.allowed_from_text(NOTICE), p) == NOTICE


# --- 기본 동작 불변: 이 해시는 이 변경 이전(main) 코드의 출력이다 ---
@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def _h(s):
    return hashlib.sha256(s.encode()).hexdigest()


def test_default_monthly_report_unchanged(conn):
    r = mr.build(conn, "2026-11")
    assert _h(r["markdown"]) == "bee5a53fa2e5a36ccb5950e4961710dabda4a9ffaf4822604e91c489c32be4a7"  # 의도한 문구 변경: '청구 14행'→'대조 14행', '단가 불일치'→'금액 불일치'
    assert "wording" not in r and mr.build(conn, "2026-11", None) == r


def test_default_notices_unchanged(conn):
    items = sv.process_center_delays(conn, "2026-11", "C")["data"]["items"]
    assert _h("\n".join(i["notice"] or "" for i in items)) == "aab834b099e183140e4bf27725c4f2bbcffa7da11cac07b6eb6bf65aeefab40a"


def test_notice_draft_and_report_with_polisher(conn):
    i = next(i for i in sv.process_center_delays(conn, "2026-11", "C")["data"]["items"] if i["cause"] == "unknown" and i["notice"])
    good = w.make_polisher(fake(lambda t: t.replace("추가로 안내드리겠습니다", "추가로 안내해 드리겠습니다")), kind="notice")
    assert sv.notice_draft(i, i["severity"], good) != i["notice"]
    bad = w.make_polisher(fake(lambda t: t.replace(str(i["delay_minutes"]), "7777")), kind="notice")
    assert sv.notice_draft(i, i["severity"], bad) == i["notice"]
    base = mr.build(conn, "2026-11")
    ok = mr.build(conn, "2026-11", w.make_polisher(fake(lambda t: t.replace("범위:", "다루는 범위:")), kind="report"))
    assert ok["wording"]["used_ai"] and "다루는 범위:" in ok["markdown"] and g.check(ok["markdown"], ok["allowed"]).ok
    bad = mr.build(conn, "2026-11", w.make_polisher(fake(lambda t: t.replace("| 운영비 | 428 |", "| 운영비 | 482 |")), kind="report"))
    assert bad["markdown"] == base["markdown"] and bad["wording"]["reason"] == "숫자 변경"
