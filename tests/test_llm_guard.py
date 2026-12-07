import pytest

from app import llm_guard
from app.llm import LLMBlocked


@pytest.mark.parametrize("text,kind", [
    ("문의 a.b+c@example.co.kr 로", "EMAIL"),
    ("연락 010-1234-5678 입니다", "PHONE"),
    ("연락 01012345678 입니다", "PHONE"),
    ("대표번호 02-123-4567", "PHONE"),
    ("intl +82 10 1234 5678", "PHONE"),
    ("사업자 123-45-67890 등록", "BRN"),
    ("카드 4111 1111 1111 1111 결제", "CARD"),
    ("주민 900101-1234567 입니다", "RRN"),
])
def test_mask_kinds(text, kind):
    out, rep = llm_guard.mask(text)
    assert f"[{kind}]" in out
    assert rep[kind] == 1
    # 리포트에는 개수만, 원문 값은 없다
    assert all(isinstance(v, int) for v in rep.values())


def test_mask_leaves_plain_numbers_and_text():
    s = "운송비 1,234,567원, 건수 42, 2026-12-07"
    assert llm_guard.mask(s) == (s, {})


def test_blocklist_blocks_and_masks(monkeypatch):
    monkeypatch.setenv("LLM_BLOCKLIST", "가나다물류, Hong")
    with pytest.raises(LLMBlocked) as e:
        llm_guard.check("가나다물류 정산")
    assert "가나다" not in str(e.value)
    with pytest.raises(LLMBlocked):
        llm_guard.check("mr HONG said")  # 대소문자 무시
    out, rep = llm_guard.mask("가나다물류 정산")
    assert "가나다" not in out and rep["BLOCKLIST"] == 1


def test_rrn_blocked_not_masked():
    with pytest.raises(LLMBlocked):
        llm_guard.check("번호 900101-1234567")
    llm_guard.check("사업자 123-45-67890")  # 사업자번호는 마스킹만, 차단 아님


def test_empty_blocklist_ignored(monkeypatch):
    monkeypatch.setenv("LLM_BLOCKLIST", " , ,")
    llm_guard.check("아무 문장")
