"""가상 서류 '텍스트' 생성기(시드 고정). 모든 데이터는 가상이며 실제 회사·사람·주소·연락처가 없다.

서류 3종(상업송장·포장명세·선적 기록)을 레이아웃 3가지씩(영문 라벨 / 한영 혼용 / 문장형)으로 만들고,
각 세트에 정답 dict(doccheck 입력 모양)와 필드별 원문 조각(surface)을 함께 둔다.
심은 오류 5건은 tests/test_doccheck.py 의 SEEDED 와 같은 종류다. 이 숫자는 '우리 생성기'의 난이도를 잴 뿐이다.
"""
from __future__ import annotations

import json
import random
import re
from decimal import Decimal

ITEMS = ("가상 부품 X-100", "Virtual Part B-220", "가상 모듈 M-7 (sample)", "Sample Widget W-5")
HS = ("8471.30.10", "847130", "8542310000", "8501.10")
ORIGINS = ("KR", "VN", "DE", "JP")
CURRENCIES = ("USD", "EUR", "JPY")
KINDS = ("invoice", "packing", "shipment")
# 심은 오류: (이름, doccheck 가 잡아야 할 항목 문구)
PLANTED = (("수량", "수량 (상업송장 vs 포장명세)"), ("총액", "총액"), ("통화", "통화"),
           ("중량", "중량"), ("인코텀즈", "인코텀즈"))


def _num(d: Decimal | int, rng: random.Random, sep: bool = True) -> str:
    """사람이 쓰는 숫자 표기: 천 단위 쉼표를 켜거나 끈다(정답 값은 쉼표 없음)."""
    s = f"{d:,}" if sep and rng.random() < 0.7 else str(d)
    return s


def _money(cur: str, n: str, rng: random.Random) -> str:
    return f"{cur} {n}" if rng.random() < 0.5 else f"{n} {cur}"


def _date(rng: random.Random) -> str:
    d = 1 + rng.randrange(28)
    return f"2026-11-{d:02d}" if rng.random() < 0.5 else f"{d:02d} Nov 2026"


def _lines(rng: random.Random, rows: list[tuple[str, str]], head: str) -> str:
    rows = rows[:]
    rng.shuffle(rows)  # 필드 순서를 섞는다
    return head + "\n" + "\n".join(f"{k}: {v}" for k, v in rows) + "\n"


def render_invoice(t: dict, rng: random.Random, layout: int) -> tuple[str, dict]:
    cur = t["currency"]
    qty, price, total = _num(t["qty"], rng), _num(Decimal(t["unit_price"]), rng, False), _num(Decimal(t["total"]), rng)
    if layout >= 3:  # 엉망 레이아웃: 규칙이 모르는 라벨, 한글 문장, 주문수량/선적수량이 같이 있는 경우
        mp, mt = _money(cur, price, rng), _money(cur, total, rng)
        base = {"item": t["item"], "unit_price": mp, "total": mt, "currency": mp}
        if layout == 4:
            txt = (f"상업송장 / {_date(rng)}\n품명 {t['item']}, 총 {qty}개를 개당 {mp}에 선적했으며 대금 합계는 {mt}입니다.\n"
                   f"인도조건은 {t['incoterms']}, 관세번호 {t['hs_code']}, 원산지 코드 {t['origin']}입니다.\n")
            return txt, {**base, "qty": f"{qty}개", "incoterms": f"인도조건은 {t['incoterms']}",
                         "hs_code": f"관세번호 {t['hs_code']}", "origin": f"원산지 코드 {t['origin']}"}
        ordered = t["qty"] + max(2, t["qty"] // 5)  # 주문 수량: 정답이 아닌 헷갈리는 값
        rows = [("Item", t["item"]), ("Ordered Qty", str(ordered)), ("Shipped Qty", qty),
                ("Unit Price", mp), ("Total Amount", mt), ("Incoterms", t["incoterms"]), ("HS Code", t["hs_code"]),
                ("Country of Origin", t["origin"])] if layout == 5 else [
                ("Item", t["item"]), ("Pieces shipped", qty), ("Price per piece", mp), ("Invoice amount", mt),
                ("Incoterms", t["incoterms"]), ("Tariff No.", t["hs_code"]), ("Made in", t["origin"])]
        txt = _lines(rng, rows, "INVOICE")
        return txt, {**base, "qty": f"{'Shipped Qty' if layout == 5 else 'Pieces shipped'}: {qty}", "incoterms": f"Incoterms: {t['incoterms']}",
                     "hs_code": f"{'HS Code' if layout == 5 else 'Tariff No.'}: {t['hs_code']}",
                     "origin": f"{'Country of Origin' if layout == 5 else 'Made in'}: {t['origin']}"}
    if layout == 2:  # 문장형: 수량·단가·총액·통화는 문장 속, 나머지는 라벨 줄
        txt = (f"Commercial Invoice / Date {_date(rng)}\nWe hereby invoice {qty} pieces at {_money(cur, price, rng)} each, "
               f"for a total of {_money(cur, total, rng)}.\n"
               + _lines(rng, [("Item", t["item"]), ("Incoterms", t["incoterms"]),
                              ("Tariff No.", t["hs_code"]), ("Origin", t["origin"])], "Remarks"))
    else:
        en = layout == 0
        rows = [("Item" if en else "품목", t["item"]), ("Qty" if en else "수량", qty if en else f"{qty} pcs"),
                ("Unit Price" if en else "단가", _money(cur, price, rng)),
                ("Total Amount" if en else "합계", _money(cur, total, rng)),
                ("Incoterms" if en else "인코텀즈", t["incoterms"]),
                ("HS Code" if en else "HS 코드", t["hs_code"]),
                ("Country of Origin" if en else "원산지", t["origin"]), ("Invoice Date", _date(rng))]
        txt = _lines(rng, rows, "Commercial Invoice" if en else "상업송장 (Commercial Invoice)")
    return txt, {"qty": qty, "unit_price": price, "total": total, "currency": cur,
                 "item": t["item"], "incoterms": t["incoterms"], "hs_code": t["hs_code"], "origin": t["origin"]}


def render_packing(t: dict, rng: random.Random, layout: int) -> tuple[str, dict]:
    qty, w = _num(t["qty"], rng), _num(Decimal(t["weight_kg"]), rng)
    if layout >= 3:  # 엉망 레이아웃(5는 3과 같다): 모르는 약어 라벨 / 한글 문장
        if layout == 4:
            txt = f"포장명세 / {_date(rng)}\n{t['item']} {qty}개를 {t['packages']}박스에 포장했습니다. 총중량 {w} kg.\n"
            return txt, {"item": t["item"], "qty": f"{qty}개", "weight_kg": f"총중량 {w} kg", "packages": f"{t['packages']}박스"}
        net = f"{Decimal(t['weight_kg']) - Decimal('12.0')}"
        rows = [("Goods", t["item"]), ("Pcs", qty), ("G.W.", f"{w} kg"), ("N.W.", f"{net} kg"), ("Ctns", str(t["packages"]))]
        return _lines(rng, rows, "PACKING LIST"), {"item": t["item"], "qty": f"Pcs: {qty}", "weight_kg": f"G.W.: {w} kg",
                                                  "packages": f"Ctns: {t['packages']}"}
    if layout == 2:
        txt = (f"Packing List / {_date(rng)}\nItem: {t['item']}\nContents: {qty} units packed in {t['packages']} cartons, "
               f"gross {w} kg.\n")
    else:
        en = layout == 0
        net = f"{Decimal(t['weight_kg']) - Decimal('12.0')}"  # 순중량은 헷갈리게 하는 값(정답 아님)
        rows = [("Item" if en else "품목", t["item"]), ("Quantity" if en else "수량", qty),
                ("Gross Weight" if en else "총중량", f"{w} kg"), ("Net Weight" if en else "순중량", f"{net} kg"),
                ("Packages" if en else "포장 수", str(t["packages"]))]
        txt = _lines(rng, rows, "Packing List" if en else "포장명세서 (Packing List)")
    return txt, {"qty": qty, "weight_kg": w, "packages": str(t["packages"]), "item": t["item"]}


def render_shipment(t: dict, rng: random.Random, layout: int) -> tuple[str, dict]:
    qty, w = _num(t["qty"], rng), _num(Decimal(t["weight_kg"]), rng)
    if layout >= 3:  # 엉망 레이아웃(5는 3과 같다)
        if layout == 4:
            txt = f"선적 기록 {_date(rng)}\n이번 선적은 {qty}개, 총중량 {w} kg이며 정산 통화는 {t['currency']}입니다.\n"
            return txt, {"qty": f"{qty}개", "weight_kg": f"총중량 {w} kg", "currency": f"정산 통화는 {t['currency']}"}
        rows = [("Booked pcs", qty), ("Gross wt", f"{w} kg"), ("Settlement ccy", t["currency"])]
        return _lines(rng, rows, "SHIPMENT"), {"qty": f"Booked pcs: {qty}", "weight_kg": f"Gross wt: {w} kg",
                                               "currency": f"Settlement ccy: {t['currency']}"}
    if layout == 2:
        txt = f"Shipment Record {_date(rng)}\nBooked {qty} pcs, {w} kg, settled in {t['currency']}.\n"
    else:
        en = layout == 0
        rows = [("Qty" if en else "수량", qty), ("Weight" if en else "중량", f"{w} kg"),
                ("Currency" if en else "통화", t["currency"])]
        txt = _lines(rng, rows, "Shipment Record" if en else "선적 기록 (Shipment)")
    return txt, {"qty": qty, "weight_kg": w, "currency": t["currency"]}


RENDER = {"invoice": render_invoice, "packing": render_packing, "shipment": render_shipment}


def _base(rng: random.Random) -> dict:
    qty = rng.choice((24, 96, 120, 480, 1200, 2400))
    price = Decimal(rng.randrange(250, 9000)) / 100  # 2.50~89.99
    cur = rng.choice(CURRENCIES)
    wt = (Decimal(rng.randrange(1000, 50000)) / 10).quantize(Decimal("0.1"))
    return {"item": rng.choice(ITEMS), "qty": qty, "unit_price": f"{price:.2f}", "total": f"{price * qty:.2f}",
            "currency": cur, "incoterms": rng.choice(("FOB", "CIF", "DAP", "EXW")), "hs_code": rng.choice(HS),
            "origin": rng.choice(ORIGINS), "packages": rng.randrange(2, 40),
            "pk_weight": wt, "sh_weight": (wt * Decimal("1.004")).quantize(Decimal("0.1"))}  # 허용 오차 1% 이내


def _truth(b: dict, planted: str | None) -> dict:
    inv = {k: b[k] for k in ("item", "qty", "unit_price", "currency", "total", "incoterms", "hs_code", "origin")}
    pk = {"item": b["item"], "qty": b["qty"], "weight_kg": str(b["pk_weight"]), "packages": b["packages"]}
    sh = {"qty": b["qty"], "weight_kg": str(b["sh_weight"]), "currency": b["currency"]}
    if planted == "수량":
        pk["qty"] = b["qty"] - max(2, b["qty"] // 7)
    elif planted == "총액":
        inv["total"] = f"{Decimal(inv['total']) - 100:.2f}"
    elif planted == "통화":
        sh["currency"] = "EUR" if b["currency"] != "EUR" else "USD"
    elif planted == "중량":
        pk["weight_kg"] = str((b["sh_weight"] * Decimal("1.07")).quantize(Decimal("0.1")))
    elif planted == "인코텀즈":
        inv["incoterms"] = inv["incoterms"] + "X"
    return {"invoice": inv, "packing": pk, "shipment": sh}


def build_messy_corpus(seed: int = 11) -> list[dict]:
    """엉망 서류 20세트(정상 10 + 심은 오류 5종×2). 규칙이 모르는 라벨·한글 문장·주문/선적 수량 혼재. 우리가 만든 샘플이다."""
    return build_corpus(seed, 10, 2, layouts=(3, 4, 5))


def build_corpus(seed: int = 7, n_clean: int = 30, n_planted_each: int = 6, layouts=(0, 1, 2)) -> list[dict]:
    """세트 목록. 한 세트 = {id, planted, expected_verdict, expect_item, truth{3종}, texts{3종}, surface{3종}}."""
    rng = random.Random(seed)
    plan = [(None, "")] * n_clean + [p for p in PLANTED for _ in range(n_planted_each)]
    out = []
    for i, (name, expect) in enumerate(plan):
        truth = _truth(_base(rng), name)
        texts, surf = {}, {}
        for k in KINDS:
            texts[k], surf[k] = RENDER[k](truth[k], rng, rng.choice(layouts))
        out.append({"id": f"S{i:03d}", "planted": name, "expect_item": expect,
                    "expected_verdict": "보류" if name else "통과", "truth": truth, "texts": texts, "surface": surf})
    return out


def make_oracle(corpus: list[dict]):
    """평가용 가짜 LLM. 정답표에서 값을 꺼내 {"fields": {필드: {value, quote}}} JSON 문자열로 답한다(네트워크 없음)."""
    by_text = {(k, s["texts"][k]): s for s in corpus for k in KINDS}

    def complete(system: str, user: str, max_tokens: int = 400, json_mode: bool = True) -> str:
        kind = re.search(r"Document kind: (\w+)", user).group(1)
        text = re.search(r"---DOCUMENT---\n(.*)\n---END---", user, re.S).group(1)
        s = by_text[(kind, text)]
        want = re.findall(r"^- (\w+) \(", user, re.M)
        return json.dumps({"fields": {f: {"value": s["truth"][kind][f], "quote": s["surface"][kind][f]} for f in want}},
                          ensure_ascii=False)

    return complete
