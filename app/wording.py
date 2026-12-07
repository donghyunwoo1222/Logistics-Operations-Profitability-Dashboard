"""LLM 문장 다듬기 연결부(AI-wording). 이 모듈은 LLM 을 직접 부르지 않는다: complete(system, user, max_tokens=) 함수를 주입받는다.

원칙: 숫자·사실은 항상 calc 에서 온 원문에 있고, LLM 은 말투만 바꾼다. 결과가 검사를 통과하지 못하면 원문을 돌려준다(fail-closed).
검사는 모두 결정적 규칙이다(숫자 가드 + 금지 표현 + 길이). 한계: 어휘·숫자 검사일 뿐 어조나 뜻의 왜곡은 판단하지 못한다(docs/WORDING.md).
"""
from __future__ import annotations

from typing import Callable

from app import number_guard
from app.delay import CAUSE_LABEL_KO

STAGES = tuple(v.split()[0] for k, v in CAUSE_LABEL_KO.items() if k != "unknown")  # 피킹·포장·배차

# 통지문(notice)에 새로 생기면 안 되는 말(원문에 없던 것만 본다). 약속·보상·책임·손익.
FORBIDDEN_NOTICE = ("보상", "환불", "배상", "재발 방지", "재발방지", "책임지", "책임을", "약속", "보장", "반드시", "사과",
                    "영업이익", "손익", "원가", "적자", "손실")
MAX_RATIO = 1.5
UNCONFIRMED = "확인 중"
REASONS = ("숫자 변경", "금지 표현", "길이", "오류", "해당 없음")
_MAX_TOKENS = {"notice": 400, "report": 4000}

_COMMON = ("당신은 한국어 문장 편집자입니다. 주어진 글의 '말투와 문장'만 읽는 사람에게 더 명확하고 공손하게 고쳐 쓰세요.\n"
           "규칙: 1) 모든 숫자·단위·날짜·ID·고유명사는 한 글자도 바꾸지 말고 그대로 두세요. "
           "2) 원문에 없는 사실, 원인, 약속, 보상, 추가 사과, 손익·이익 언급을 넣지 마세요. "
           "3) 구조와 줄 수는 거의 그대로 유지하세요(표·제목·목록 표기 포함). "
           "4) 이 글의 내용은 모두 가상 데모 데이터입니다. 5) 고친 글만 출력하고 설명은 붙이지 마세요.\n")
SYSTEM = {
    "notice": _COMMON + "이 글은 고객에게 보내는 지연 안내문 초안입니다. 원인이 '확인 중'이라면 그 표현을 유지하고 원인을 추측하지 마세요.",
    "report": _COMMON + "이 글은 월간 운영 보고서 Markdown 입니다. 가설은 '가능성'·'추가 확인 필요' 어조를 유지하고 인과를 단정하지 마세요.",
}


def _reject(text: str, out: str, kind: str | None) -> str | None:
    """거절 사유(REASONS 중 하나) 또는 None. 숫자 대조는 하지 않는다(number_guard.check 가 한다)."""
    if not isinstance(out, str) or not out.strip() or len(out) > MAX_RATIO * len(text):
        return "길이"
    if kind == "notice":
        if any(w in out and w not in text for w in FORBIDDEN_NOTICE):
            return "금지 표현"
        if UNCONFIRMED in text and UNCONFIRMED not in out:
            return "금지 표현"  # 원인 미확인 표시를 지우면 원인을 단정한 문장이 된다
        if any(c in out and c not in text for c in STAGES):
            return "금지 표현"  # 원문에 없던 공정(원인)을 새로 언급
    return None


def make_polisher(complete: Callable[..., str], *, kind: str) -> Callable[[str], str]:
    """number_guard.polish 에 넘길 polisher(text)->str. 실패·거절이면 원문을 돌려주고 절대 예외를 내지 않는다.

    마지막 거절 사유는 polisher.last_reason 에 남는다(AI 가 낸 거절된 글은 어디에도 저장하지 않는다).
    """
    if kind not in SYSTEM:
        raise ValueError(f"kind 는 {sorted(SYSTEM)} 중 하나여야 한다")

    def polisher(text: str) -> str:
        polisher.last_reason = None
        try:
            out = complete(SYSTEM[kind], text, max_tokens=_MAX_TOKENS[kind])
        except Exception:  # noqa: BLE001 - 어떤 실패든 원문으로 되돌린다
            polisher.last_reason = "오류"
            return text
        polisher.last_reason = _reject(text, out, kind)
        return text if polisher.last_reason else out

    polisher.kind, polisher.last_reason = kind, None
    return polisher


def allowed_from_text(text: str) -> set:
    """원문 속 숫자·날짜를 허용 집합으로. 통지문처럼 문장 전체가 이미 calc 결과로 만들어진 글용."""
    return {v for _, v in number_guard.extract_numbers(text)} | set(number_guard.DATE.findall(text))


def polish_with_report(text: str, allowed, polisher: Callable[[str], str] | None) -> tuple[str, dict]:
    """(최종 문장, {used_ai, blocked, reason}). 거절된 AI 글은 반환하지 않는다. reason: 빈 문자열(통과) 또는 REASONS."""
    if polisher is None:
        return text, {"used_ai": False, "blocked": False, "reason": "해당 없음"}
    kind = getattr(polisher, "kind", None)
    try:
        out = polisher(text)
        reason = getattr(polisher, "last_reason", None) or _reject(text, out, kind)
    except Exception:  # noqa: BLE001
        return text, {"used_ai": False, "blocked": True, "reason": "오류"}
    if not reason and not number_guard.check(out, list(allowed)).ok:
        reason = "숫자 변경"
    if reason:
        return text, {"used_ai": False, "blocked": True, "reason": reason}
    return out, {"used_ai": out != text, "blocked": False, "reason": ""}
