"""숫자 가드(이슈 #30): 문장 속 숫자가 '근거 수치 집합'에 없으면 차단한다. LLM·외부 호출 없음.

규칙(정규식) 우선: 숫자 추출은 정규식으로 결정적으로 한다. LLM 은 나중에 문장만 다듬고, 숫자 검증은 이 가드가 맡는다.
- 표기 변형은 같은 값으로 본다: 482 = 482.0, 96.3% = 96.3, 6,305 = 6305, +8.2% = 8.2, −10.0% = -10.0
- 부호는 구분한다(-10.0 과 10.0 은 다른 값). 날짜(2026-11)는 문자열로 따로 대조한다.
- 한계: '값'만 대조한다. 허용된 숫자를 엉뚱한 항목에 붙여 쓴 문장(예: 운영비를 482라고 씀)은 통과한다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

DATE = re.compile(r"\d{4}-\d{2}(?:-\d{2})?")
# 영문자·밑줄·숫자·점·쉼표 바로 뒤의 숫자(식별자 일부)와 영문자가 바로 붙는 숫자(3PL)는 건너뛴다. 한글 단위(615건)는 허용.
NUM = re.compile(r"(?<![A-Za-z_\d.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)(?![A-Za-z\d])")
MINUS = "-−–"  # 하이픈·유니코드 마이너스·en dash
EPS = 1e-9


@dataclass(frozen=True)
class Violation:
    token: str
    reason: str


@dataclass(frozen=True)
class GuardResult:
    ok: bool
    checked: int  # 검사한 숫자·날짜 개수
    violations: tuple[Violation, ...]

    @property
    def reason(self) -> str:
        return "" if self.ok else "; ".join(f"'{v.token}': {v.reason}" for v in self.violations)


def _split_allowed(allowed: Iterable) -> tuple[list[float], set[str]]:
    nums, strs = [], set()
    for a in allowed:
        (strs.add(a) if isinstance(a, str) else nums.append(float(a)))
    return nums, strs


def extract_numbers(text: str) -> list[tuple[str, float]]:
    """(원문 토큰, 부호 포함 값). 날짜는 제외한다."""
    text = DATE.sub(" ", text)
    out = []
    for m in NUM.finditer(text):
        val = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        before = text[m.start() - 1] if m.start() else " "
        neg = before in MINUS and (m.start() < 2 or text[m.start() - 2] in " (\n\t:,/|~")  # 'A-1' 의 하이픈은 부호가 아니다
        sign = "-" if neg else ""
        out.append((sign + m.group(0), -val if neg else val))
    return out


def check(text: str, allowed: Iterable) -> GuardResult:
    nums, strs = _split_allowed(allowed)
    bad, n = [], 0
    for d in DATE.findall(text):
        n += 1
        if d not in strs:
            bad.append(Violation(d, "허용된 기간이 아님"))
    for tok, val in extract_numbers(text):
        n += 1
        if not any(abs(val - a) < EPS for a in nums):
            bad.append(Violation(tok, "근거 수치(계산 결과)에 없는 숫자"))
    return GuardResult(not bad, n, tuple(bad))


def polish(text: str, allowed: Iterable, polisher: Callable[[str], str] | None = None) -> str:
    """LLM 문장화 연결 지점. 기본(polisher 없음)은 원문 그대로. 이 모듈은 어떤 외부 호출도 하지 않는다.

    polisher 가 주어져도 결과가 가드를 통과하지 못하면 원문을 돌려준다(차단).
    """
    allowed = list(allowed)
    if polisher is None:
        return text
    out = polisher(text)
    return out if check(out, allowed).ok else text
