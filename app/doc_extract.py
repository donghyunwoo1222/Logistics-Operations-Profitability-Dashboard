"""서류 '텍스트' → doccheck 입력 dict 추출. 규칙이 판정하고, LLM은 읽기만 한다. 설명은 docs/DOC_EXTRACT.md.

- 정규식 먼저: 모든 필드를 정규식으로 찾고, 못 찾았거나 값이 2개 이상으로 갈리는(모호한) 필드만 LLM에 묻는다.
- LLM은 주입받은 `complete(system, user, max_tokens=..., json_mode=True)` 로만 부른다(이 파일은 app.llm 을 import 하지 않는다).
  `complete` 가 None 이면 아무것도 호출하지 않는다. 예외·비JSON·검증 실패는 모두 '누락'으로 둔다.
- 값을 지어내지 않는다: LLM 값은 원문에 글자 그대로 있는 인용(quote)이 있고 값이 인용 안에 있어야만 받는다.
  누락 필드는 None 으로 남아 doccheck 가 '누락' 또는 보류로 처리한다. 통과로 넘어가는 길은 없다.
- 모든 서류는 가상 샘플이다. 서류 본문 외에는 LLM에 보내지 않는다.
"""
from __future__ import annotations

import json
import re
import sys
from decimal import Decimal, InvalidOperation

from app import doccheck

FIELDS = {
    "invoice": ("item", "qty", "unit_price", "currency", "total", "incoterms", "hs_code", "origin"),
    "packing": ("item", "qty", "weight_kg", "packages"),
    "shipment": ("qty", "weight_kg", "currency"),
}
TYPES = {"item": "str", "qty": "int", "packages": "int", "unit_price": "dec", "total": "dec", "weight_kg": "dec",
         "currency": "cur", "incoterms": "term", "hs_code": "hs", "origin": "org"}
TYPE_HELP = {"str": "text copied from the document", "int": "integer", "dec": "number as written (no unit)",
             "cur": "3-letter uppercase currency code", "term": "trade term code as written",
             "hs": "digits, dots or hyphens as written", "org": "2-letter uppercase country code"}
VALUE_RE = {"cur": r"[A-Z]{3}", "term": r"[A-Za-z]{2,6}", "hs": r"\d[\d. -]{3,14}\d", "org": r"[A-Z]{2}"}
CONF = {"regex": 1.0, "llm": 0.8, "missing": 0.0}
MAX_TOKENS = 400

SYSTEM = ("You read shipment documents. The document is VIRTUAL SAMPLE DATA (synthetic, no real company or person). "
          "Extract only the requested fields. Reply with strict JSON only: "
          '{"fields": {"<name>": {"value": <value>, "quote": "<exact text copied from the document>"} or null}}. '
          "The quote must be copied character for character from the document and must contain the value. "
          "If a field is absent or you are not sure, use null. Never guess, calculate or infer, and never correct "
          "the document: copy values as written even if they look inconsistent.")

NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
INT = r"(?P<v>\d{1,3}(?:,\d{3})+|\d+)(?!\.?\d)"
MONEY = rf"(?:(?P<c1>[A-Z]{{3}})[ \t]*)?(?P<v>{NUM})(?:[ \t]*(?P<c2>[A-Z]{{3}})\b)?"
# 필드별 (라벨, 값). 라벨은 영문(대소문자 무시)·한글 혼용
_SPEC = {
    "qty": (r"(?i:Qty|Quantity)|수량", INT),
    "packages": (r"(?i:Packages|Pkgs)|포장 ?수", INT),
    "unit_price": (r"(?i:Unit Price)|단가", MONEY),
    "total": (r"(?i:Total Amount|Total)|합계|총액", MONEY),
    "weight_kg": (r"(?<!Net )(?<!순)(?:(?i:Gross Weight|Weight)|총중량|중량)", rf"(?P<v>{NUM})[ \t]*(?i:kg|㎏)"),
    "incoterms": (r"(?i:Incoterms)|인코텀즈", r"(?P<v>[A-Za-z]{2,6})\b"),
    "hs_code": (r"(?i:HS[ -]?Code)|HS ?코드", rf"(?P<v>{VALUE_RE['hs']})"),
    "origin": (r"(?i:Country of Origin|Origin)|원산지", r"(?P<v>[A-Z]{2})\b"),
    "item": (r"(?i:Item|Description)|품목", r"(?P<v>[^\n]+)"),
    "currency": (r"(?i:Currency)|통화", r"(?P<v>[A-Z]{3})\b"),
}
_PAT = {f: re.compile(rf"(?<![A-Za-z])(?:{lab})[ \t]*[:：=]?[ \t]*{val}") for f, (lab, val) in _SPEC.items()}


def _canon(f: str, s: str):
    s = s.strip()
    t = TYPES[f]
    if t == "int":
        return int(s.replace(",", ""))
    return s.replace(",", "") if t == "dec" else s


def _key(f: str, v):
    return Decimal(str(v)) if TYPES[f] in ("int", "dec") else str(v).upper()


def _regex_candidates(f: str, text: str) -> list[tuple]:
    """[(값, 원문 조각)]. 통화는 라벨 줄과 금액 옆 통화 표기를 모두 모은다."""
    out = [(_canon(f, m.group("v")), m.group(0).strip()) for m in _PAT[f].finditer(text)]
    if f == "currency":
        for g in ("unit_price", "total"):
            for m in _PAT[g].finditer(text):
                out += [(c, m.group(0).strip()) for c in (m.group("c1"), m.group("c2")) if c]
    return out


def _validate(f: str, item, text: str):
    """LLM 한 필드를 엄격 검증해 (값, 인용)을 돌려준다. 어긋나면 ValueError(사유)."""
    if not isinstance(item, dict):
        raise ValueError("not an object")
    val, quote = item.get("value"), item.get("quote")
    if not isinstance(quote, str) or not quote or quote not in text:
        raise ValueError("quote is not in the document")
    if isinstance(val, bool) or not isinstance(val, (str, int, float)):
        raise ValueError("bad value type")
    t = TYPES[f]
    if t in ("int", "dec"):
        try:
            d = Decimal(str(val).replace(",", "").strip())
        except InvalidOperation:
            raise ValueError("not a number") from None
        if not d.is_finite() or d < 0:
            raise ValueError("not a plain non-negative number")
        hit = [n for n in re.findall(NUM, quote) if Decimal(n.replace(",", "")) == d]
        if not hit:
            raise ValueError("number is not in the quote")
        if t == "int":
            if d != d.to_integral_value():
                raise ValueError("not an integer")
            return int(d), quote
        return hit[0].replace(",", ""), quote
    s = str(val).strip()
    if not s or len(s) > 80 or (t in VALUE_RE and not re.fullmatch(VALUE_RE[t], s)):
        raise ValueError("value format")
    if s.lower() not in quote.lower():
        raise ValueError("value is not in the quote")
    return s, quote


# 필드 이름만으로는 어느 값인지 모호한 것만 설명한다(doccheck 가 비교하는 값과 같은 뜻). 실제 LLM 측정에서 이 둘이 null 로 돌아왔다.
FIELD_HELP = {"weight_kg": "GROSS weight, not net weight; abbreviations such as G.W. mean gross",
              "qty": "number of pieces or units (booked, packed or shipped all count); only if an ordered quantity "
                     "and a shipped quantity both appear, use the shipped one"}


def _prompt(kind: str, need: list[str], text: str) -> str:
    rows = "\n".join(f"- {f} ({TYPE_HELP[TYPES[f]]}{'; ' + FIELD_HELP[f] if f in FIELD_HELP else ''})" for f in need)
    return f"Document kind: {kind}\nRequested fields:\n{rows}\n---DOCUMENT---\n{text}\n---END---"


def _ask(complete, kind: str, need: list[str], text: str) -> dict:
    """LLM 호출 + JSON 해석. 성공하면 {필드: ...}, 실패하면 예외."""
    raw = complete(SYSTEM, _prompt(kind, need, text), max_tokens=MAX_TOKENS, json_mode=True)
    data = json.loads(raw) if isinstance(raw, str) else raw
    if not isinstance(data, dict) or not isinstance(data.get("fields"), dict):
        raise ValueError('response is not {"fields": {...}}')
    return data["fields"]


def extract_document(kind: str, text: str, *, complete=None) -> dict:
    """서류 한 장 텍스트에서 필드를 읽는다. 반환 fields 는 doccheck 입력 모양(못 읽은 필드는 None)."""
    if kind not in FIELDS:
        raise ValueError(f"unknown kind: {kind}")
    if not isinstance(text, str):
        raise TypeError("text must be str")
    res = {"fields": {}, "evidence": {}, "method": {}, "confidence": {}, "reason": {}, "llm_calls": 0}

    def put(f, value, ev, method):
        res["fields"][f], res["evidence"][f], res["method"][f], res["confidence"][f] = value, ev, method, CONF[method]

    need = []
    for f in FIELDS[kind]:
        cands = _regex_candidates(f, text)
        if len({_key(f, v) for v, _ in cands}) == 1:
            put(f, *cands[0], "regex")
        else:
            need.append(f)
            res["reason"][f] = "regex found different values (ambiguous)" if cands else "regex found nothing"
    if need and complete is not None:
        res["llm_calls"] = 1
        try:
            got = _ask(complete, kind, need, text)
        except Exception as e:  # 네트워크·파싱·키 오류 전부: 값을 만들지 않고 누락으로 둔다
            got = {}
            res["reason"].update({f: f"llm failed: {type(e).__name__}" for f in need})
        extra = sorted(set(got) - set(need))
        if extra:
            res["reason"]["_llm"] = f"ignored fields not requested: {extra}"
        for f in need:
            if f not in got:
                continue  # 실패 사유가 이미 적혀 있다
            try:
                if got[f] is None:
                    raise ValueError("llm returned null")
                put(f, *_validate(f, got[f], text), "llm")
                res["reason"].pop(f, None)
            except ValueError as e:
                res["reason"][f] = f"discarded: {e}"
    for f in FIELDS[kind]:
        if f not in res["method"]:
            put(f, None, None, "missing")
    return res


def extract_set(invoice_text: str, packing_text: str, shipment_text: str, *, complete=None) -> dict:
    return {k: extract_document(k, t, complete=complete)
            for k, t in (("invoice", invoice_text), ("packing", packing_text), ("shipment", shipment_text))}


def run_check(texts: dict, *, complete=None) -> dict:
    """텍스트 3종 → 추출 → doccheck. verdict 는 doccheck 판정이며, 숫자를 못 읽어 doccheck 가 invalid 면 '보류'."""
    ex = extract_set(texts["invoice"], texts["packing"], texts["shipment"], complete=complete)
    r = doccheck.check_documents(*(ex[k]["fields"] for k in ("invoice", "packing", "shipment")))
    return {"check": r, "verdict": r["data"]["verdict"] if r["status"] == "ok" else "보류", "extraction": ex,
            "llm_calls": sum(e["llm_calls"] for e in ex.values())}


def _same(f: str, got, want) -> bool:
    return got is not None and _key(f, got) == _key(f, want)


def evaluate(corpus: list[dict], *, complete=None, detail: list | None = None) -> dict:
    """필드 단위 정확도(정확 일치), 방법별 건수, doccheck 판정 일치, 심은 오류 탐지, LLM 호출 수.
    detail 리스트를 주면 틀리거나 못 읽은 필드를 한 줄씩 담는다(가상 서류라 값을 그대로 적는다)."""
    m = {k: {"n": 0, "correct": 0} for k in ("regex", "llm", "missing")}
    agree = detected = planted = false_pos = calls = 0
    for s in corpus:
        r = run_check(s["texts"], complete=complete)
        calls += r["llm_calls"]
        for kind, ex in r["extraction"].items():
            for f, method in ex["method"].items():
                m[method]["n"] += 1
                ok = _same(f, ex["fields"][f], s["truth"][kind][f])
                m[method]["correct"] += ok
                if detail is not None and not ok:
                    detail.append(f"{s['id']} {kind}.{f} [{method}] 읽은 값={ex['fields'][f]!r} 정답={s['truth'][kind][f]!r}"
                                  f" 사유={ex['reason'].get(f, '-')}")
        agree += r["verdict"] == s["expected_verdict"]
        items = [x["item"] for x in r["check"]["data"]["findings"]] if r["check"]["status"] == "ok" else []
        if s["planted"]:
            planted += 1
            detected += any(s["expect_item"] in i for i in items)
        else:
            false_pos += r["verdict"] != "통과"
    n = sum(v["n"] for v in m.values())
    correct = sum(v["correct"] for v in m.values())
    return {"sets": len(corpus), "fields": n, "correct": correct, "field_accuracy": correct / n, "by_method": m,
            "verdict_agreement": agree / len(corpus), "planted": planted, "detected": detected,
            "clean_sets": len(corpus) - planted, "false_positives": false_pos, "llm_calls": calls}


def _show(title: str, r: dict) -> None:
    bm = r["by_method"]
    print(f"[{title}] 필드 정확도 {r['correct']}/{r['fields']} = {r['field_accuracy']:.1%} | "
          f"regex {bm['regex']['correct']}/{bm['regex']['n']}, llm {bm['llm']['correct']}/{bm['llm']['n']}, "
          f"누락 {bm['missing']['n']} | 판정 일치 {r['verdict_agreement']:.1%} | "
          f"심은 오류 {r['detected']}/{r['planted']}, 정상 세트 오탐 {r['false_positives']}/{r['clean_sets']} | "
          f"LLM 호출 {r['llm_calls']}회")


def main(argv: list[str] | None = None) -> int:
    from app import doc_corpus
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] != "eval":
        print("사용법: python -m app.doc_extract eval [--messy] [--live [--detail]]")
        return 2
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    messy = "--messy" in argv  # 규칙이 모르는 라벨·한글 문장·주문/선적 수량 혼재(20세트, 서류 60장, LLM 최대 60회)
    corpus = doc_corpus.build_messy_corpus() if messy else doc_corpus.build_corpus()
    print("가상 합성 서류로 잰 값이다. 우리 생성기의 난이도를 재는 것이지 실제 송장 정확도가 아니다."
          + (" (엉망 샘플: 규칙이 모르는 표기를 일부러 넣었다)" if messy else ""))
    if "--live" in argv:
        try:
            from app import llm  # 소유자 전용. 없으면 안내만 하고 끝낸다
        except ImportError:
            print("app.llm 이 아직 없어 --live 를 실행할 수 없다. 다른 세션의 PR 병합 뒤에 다시 실행하라.")
            return 1
        rows: list = [] if "--detail" in argv else None
        _show("실제 LLM", evaluate(corpus, complete=llm.complete, detail=rows))
        print("\n".join(rows or []))
        return 0
    _show("정규식만", evaluate(corpus))
    _show("가짜 LLM(정답표 오라클)", evaluate(corpus, complete=doc_corpus.make_oracle(corpus)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
