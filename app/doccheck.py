"""서류 정합성 점검(이슈 #28, P3 선택). 규칙은 docs/DOCCHECK_RULES.md.

- 입력은 일반 dict 3종(상업송장·포장명세·선적 기록). DB를 읽지 않는 순수 함수. 모든 데이터는 가상이다.
- 하는 일: 수량·단가×수량=총액·통화·중량 대조, 필수값(인코텀즈·HS 코드·원산지) 누락,
  인코텀즈 값이 Incoterms 2020 11종에 있는지, HS 코드가 6~10자리 숫자 '형식'인지.
- 하지 않는 일: HS 코드의 실제 관세 분류 판단, 관세율·관세액 계산, 수출입 허가·제재 판정.
  이것은 실제 통관 판단이 아니라 서류 간 '형식과 숫자' 대조다. 관세 분류는 관세사·세관 기준이 필요하다.
- 판정: 불일치나 누락이 하나도 없으면 '통과', 하나라도 있으면 '보류'(사람이 서류를 확인할 때까지 넘기지 않음).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from app.calc import invalid, ok

WEIGHT_TOLERANCE_PCT = Decimal("1.0")  # 중량 허용 오차(%). 이 값 '이하' 차이는 불일치로 보지 않는다
INCOTERMS_2020 = ("EXW", "FCA", "CPT", "CIP", "DAP", "DPU", "DDP", "FAS", "FOB", "CFR", "CIF")
HS_PATTERN = re.compile(r"^\d{6,10}$")  # 형식만 본다(점·공백은 먼저 뗀다). 6~10자리 숫자
REQUIRED = {"incoterms": "인코텀즈", "hs_code": "HS 코드", "origin": "원산지"}
SEVERITY = {"qty": "높음", "total": "높음", "currency": "높음", "weight": "중간",
            "incoterms": "높음", "hs_format": "중간", "missing": "높음"}


def _dec(v) -> Decimal | None:
    """숫자로 읽히면 Decimal, 아니면 None. float 오차를 피하려고 str 경유."""
    try:
        d = Decimal(str(v))
    except (InvalidOperation, ValueError):
        return None
    return d if d.is_finite() else None


def _norm(v) -> str:
    return str(v).strip().upper() if v is not None else ""


def _f(item: str, a, b, key: str, action: str) -> dict:
    return {"item": item, "doc_a": str(a), "doc_b": str(b), "severity": SEVERITY[key], "action": action}


def check_documents(invoice: dict, packing: dict, shipment: dict) -> dict:
    """서류 3종을 점검한다. 반환: ok({verdict, findings, scope}). 형식이 깨진 입력만 invalid."""
    if not all(isinstance(d, dict) for d in (invoice, packing, shipment)):
        return invalid("상업송장·포장명세·선적 기록은 모두 dict 여야 한다")
    inv_qty, inv_price, inv_total = _dec(invoice.get("qty")), _dec(invoice.get("unit_price")), _dec(invoice.get("total"))
    pk_qty, pk_w = _dec(packing.get("qty")), _dec(packing.get("weight_kg"))
    sh_qty, sh_w = _dec(shipment.get("qty")), _dec(shipment.get("weight_kg"))
    if None in (inv_qty, inv_price, inv_total, pk_qty, pk_w, sh_qty, sh_w):
        return invalid("수량·단가·총액·중량은 숫자여야 한다")
    if sh_w <= 0:
        return invalid("선적 중량은 0보다 커야 한다(비율 계산 기준)")

    f = []
    if inv_qty != pk_qty:
        f.append(_f("수량 (상업송장 vs 포장명세)", inv_qty, pk_qty, "qty", "송장과 포장명세 수량을 실물 개수로 맞춰 재발행"))
    if inv_qty != sh_qty:
        f.append(_f("수량 (상업송장 vs 선적 기록)", inv_qty, sh_qty, "qty", "선적 기록과 송장 수량 차이 원인 확인"))
    if inv_price * inv_qty != inv_total:
        f.append(_f("총액 (단가×수량 vs 송장 총액)", inv_price * inv_qty, inv_total, "total", "단가 또는 총액을 정정해 재발행"))
    inv_cur, sh_cur = _norm(invoice.get("currency")), _norm(shipment.get("currency"))
    if inv_cur != sh_cur:
        f.append(_f("통화 (상업송장 vs 선적 기록)", inv_cur or "없음", sh_cur or "없음", "currency", "결제 통화를 확인하고 송장 또는 선적 기록 정정"))
    diff_pct = abs(pk_w - sh_w) / sh_w * 100
    if diff_pct > WEIGHT_TOLERANCE_PCT:
        f.append(_f("중량 (포장명세 vs 선적 기록)", pk_w, sh_w, "weight",
                    f"차이 {diff_pct:.2f}%(허용 {WEIGHT_TOLERANCE_PCT}%). 계량 기록 재확인"))

    for key, label in REQUIRED.items():
        if not str(invoice.get(key) or "").strip():
            f.append(_f(f"{label} 누락 (상업송장)", "없음", "-", "missing", f"송장에 {label} 기재 요청"))
    if not inv_cur:
        f.append(_f("통화 누락 (상업송장)", "없음", "-", "missing", "송장에 통화 기재 요청"))

    term = _norm(invoice.get("incoterms"))
    if term and term not in INCOTERMS_2020:
        f.append(_f("인코텀즈 (유효 목록 대조)", term, "Incoterms 2020 11종", "incoterms", "인코텀즈 오기 확인(예: FOB, CIF)"))
    hs = re.sub(r"[.\s]", "", str(invoice.get("hs_code") or ""))
    if hs and not HS_PATTERN.match(hs):
        f.append(_f("HS 코드 형식", invoice.get("hs_code"), "6~10자리 숫자 기대", "hs_format", "HS 코드 자릿수·문자 확인. 분류 자체는 관세사 확인"))

    return ok({"verdict": "보류" if f else "통과", "findings": f,
               "scope": "가상 서류 형식·숫자 점검. 관세 분류·관세액 판단이 아님"})
