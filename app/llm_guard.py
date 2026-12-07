"""LLM으로 나가는 텍스트의 방어선: mask(가림)와 check(차단).

한계(솔직히): 정규식은 형식이 있는 것(이메일/전화/번호)만 잡는다.
자유 형식 이름·주소·회사명은 못 잡는다 → LLM_BLOCKLIST에 직접 등록한 단어만 막는다.
report에는 종류별 '개수'만 담고 매칭된 값은 절대 담지 않는다.
"""
import os
import re

from app.llm import LLMBlocked

# 순서가 중요: 긴/구체적인 패턴을 먼저 (RRN > 사업자번호 > 카드 > 전화)
_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("RRN", re.compile(r"(?<!\d)\d{6}-\d{7}(?!\d)")),
    ("BRN", re.compile(r"(?<!\d)\d{3}-\d{2}-\d{5}(?!\d)")),
    ("CARD", re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")),
    ("PHONE", re.compile(
        r"(?<!\d)(?:\+\d{1,3}[ -]?\d{1,4}(?:[ -]?\d{2,4}){2,3}"
        r"|0\d{1,2}[-. ]\d{3,4}[-. ]\d{4}|01\d{8,9})(?!\d)")),
]
_RRN = _PATTERNS[1][1]


def _blocklist() -> list[str]:
    return [t.strip() for t in os.environ.get("LLM_BLOCKLIST", "").split(",") if t.strip()]


def mask(text: str) -> tuple[str, dict]:
    report: dict[str, int] = {}
    for kind, rx in _PATTERNS:
        text, n = rx.subn(f"[{kind}]", text)
        if n:
            report[kind] = n
    for term in _blocklist():  # 정상 흐름에선 check()가 먼저 막지만, 단독 사용 대비
        text, n = re.subn(re.escape(term), "[BLOCKED]", text, flags=re.IGNORECASE)
        if n:
            report["BLOCKLIST"] = report.get("BLOCKLIST", 0) + n
    return text, report


def check(text: str) -> None:
    """차단 대상이면 LLMBlocked. 메시지에 매칭 값을 넣지 않는다."""
    low = text.lower()
    if any(t.lower() in low for t in _blocklist()):
        raise LLMBlocked("차단 단어(LLM_BLOCKLIST)가 포함되어 전송하지 않았습니다")
    if _RRN.search(text):
        raise LLMBlocked("주민등록번호 형식이 포함되어 전송하지 않았습니다")
