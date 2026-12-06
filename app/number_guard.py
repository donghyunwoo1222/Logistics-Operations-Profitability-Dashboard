"""숫자 가드(이슈 #30): 문장 속 숫자가 '근거 수치 집합'에 없으면 차단한다. LLM·외부 호출 없음.

규칙(정규식) 우선: 숫자 추출은 정규식으로 결정적으로 한다. LLM 은 나중에 문장만 다듬고, 숫자 검증은 이 가드가 맡는다.
- 표기 변형은 같은 값으로 본다: 482 = 482.0, 96.3% = 96.3, 6,305 = 6305, +8.2% = 8.2, −10.0% = -10.0
- 부호는 구분한다(-10.0 과 10.0 은 다른 값). 날짜(2026-11)는 문자열로 따로 대조한다.
- 값 대조: allowed 의 일반 숫자·문자열은 '값'만 대조한다(어느 항목의 값인지는 보지 않는다).
- 항목 결합 대조(R7): allowed 에 (항목명, 값, 단위) 튜플을 넣으면, 문장에서 그 항목명 뒤(같은 줄)에 나온 숫자는 같은 항목의 같은 값·단위여야
  통과한다(단위는 '%' 또는 ''). 항목명 뒤 '첫 번째' 숫자만 대조한다(그 사이에 다른 숫자가 있으면 값만 대조). 예) ("운영비", 428.0, "") 가 있으면 '운영비는 482' 와 '이익률은 482%' 는 482 가 다른 항목의
  값이라 차단된다. 숫자 앞에 가장 가까운 항목명이 기준이다.
- 한계: 항목명을 allowed 에 등록한 지표(보고서는 매출·운영비·영업이익·이익률)만 항목까지 대조한다. 등록하지 않은 항목 뒤의 숫자는
  값만 대조한다. 항목명 뒤 둘째 이후 숫자(예: '운영비는 428, 전월 대비 +482%' 의 482)도 값만 대조한다. 항목명이 문장에 없거나 다른 말로 쓰이면(예: '비용') 항목 대조를 못 한다.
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
    bound_checked: int = 0  # 그중 항목(매출·운영비 등)·단위까지 대조한 숫자 개수

    @property
    def reason(self) -> str:
        return "" if self.ok else "; ".join(f"'{v.token}': {v.reason}" for v in self.violations)


def _split_allowed(allowed: Iterable) -> tuple[list[float], set[str], dict[str, set]]:
    nums, strs, bound = [], set(), {}
    for a in allowed:
        if isinstance(a, tuple):  # (항목명, 값, 단위)
            bound.setdefault(a[0], set()).add((float(a[1]), a[2]))
        else:
            (strs.add(a) if isinstance(a, str) else nums.append(float(a)))
    return nums, strs, bound


def _scan(text: str):
    """(원문 토큰, 부호 포함 값, 단위('%'|''), 같은 줄에서 숫자 앞의 글). 날짜는 제외한다."""
    text = DATE.sub(" ", text)
    for m in NUM.finditer(text):
        val = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        before = text[m.start() - 1] if m.start() else " "
        neg = before in MINUS and (m.start() < 2 or text[m.start() - 2] in " (\n\t:,/|~")  # 'A-1' 의 하이픈은 부호가 아니다
        yield (("-" if neg else "") + m.group(0), -val if neg else val, m.group(3),
               text[text.rfind("\n", 0, m.start()) + 1:m.start()])


def extract_numbers(text: str) -> list[tuple[str, float]]:
    """(원문 토큰, 부호 포함 값). 날짜는 제외한다."""
    return [(tok, val) for tok, val, _, _ in _scan(text)]


def _label(prefix: str, labels) -> str | None:
    """숫자 바로 앞에 가장 가까이 나온 항목명(같은 위치면 긴 이름)."""
    hits = [(prefix.rfind(l), len(l), l) for l in labels if l in prefix]
    if not hits:
        return None
    pos, _, label = max(hits)
    return None if re.search(r"\d", prefix[pos + len(label):]) else label  # 항목명 뒤 첫 숫자만 그 항목의 값으로 본다


def check(text: str, allowed: Iterable) -> GuardResult:
    nums, strs, bound = _split_allowed(allowed)
    bad, n, nb = [], 0, 0
    for d in DATE.findall(text):
        n += 1
        if d not in strs:
            bad.append(Violation(d, "허용된 기간이 아님"))
    for tok, val, unit, prefix in _scan(text):
        n += 1
        if not any(abs(val - a) < EPS for a in nums):
            bad.append(Violation(tok, "근거 수치(계산 결과)에 없는 숫자"))
            continue
        label = _label(prefix, bound)
        if label is not None:
            nb += 1
            if not any(abs(val - v) < EPS and unit == u for v, u in bound[label]):
                bad.append(Violation(tok, f"'{label}' 항목의 값·단위가 아님(다른 항목의 값이거나 단위가 다름)"))
    return GuardResult(not bad, n, tuple(bad), nb)


def polish(text: str, allowed: Iterable, polisher: Callable[[str], str] | None = None) -> str:
    """LLM 문장화 연결 지점. 기본(polisher 없음)은 원문 그대로. 이 모듈은 어떤 외부 호출도 하지 않는다.

    polisher 가 주어져도 결과가 가드를 통과하지 못하면 원문을 돌려준다(차단).
    """
    allowed = list(allowed)
    if polisher is None:
        return text
    out = polisher(text)
    return out if check(out, allowed).ok else text
