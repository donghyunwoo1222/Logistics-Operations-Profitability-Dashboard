"""서류 텍스트 추출(app/doc_extract.py). 네트워크 없음. 모든 서류는 가상 합성 텍스트."""
import importlib.util
import json
import re

import pytest

from app import doc_corpus, doc_extract, doccheck

CORPUS = doc_corpus.build_corpus()
ORACLE = doc_corpus.make_oracle(CORPUS)
CLEAN = [s for s in CORPUS if not s["planted"]]
PLANTED = [s for s in CORPUS if s["planted"]]
EASY_INV = ("Commercial Invoice\nQty: 120\nUnit Price: USD 12.50\nTotal Amount: USD 1,500.00\nIncoterms: FOB\n"
            "HS Code: 8471.30.10\nCountry of Origin: KR\nItem: 가상 부품 X-100\n")
PROSE_SH = "Shipment Record 03 Nov 2026\nBooked 120 pcs, 482.0 kg, settled in USD.\n"


def _fake(fields):
    return lambda system, user, max_tokens=0, json_mode=True: json.dumps({"fields": fields})


def test_corpus_is_deterministic_and_has_no_real_world_identifiers():
    assert doc_corpus.build_corpus() == CORPUS
    blob = json.dumps(CORPUS, ensure_ascii=False)
    assert not re.search(r"@|https?://|\b\d{2,3}-\d{3,4}-\d{4}\b|\(주\)|Co\.|Ltd|Inc\b", blob)
    assert len(CLEAN) == 30 and len(PLANTED) == 30


def test_ground_truth_itself_matches_doccheck_5_of_5_and_0_false_positive():
    def verdict(s):
        t = s["truth"]
        return doccheck.check_documents(t["invoice"], t["packing"], t["shipment"])["data"]
    assert all(verdict(s)["verdict"] == "통과" for s in CLEAN)
    assert all(any(s["expect_item"] in f["item"] for f in verdict(s)["findings"]) for s in PLANTED)
    assert {s["planted"] for s in PLANTED} == {p[0] for p in doc_corpus.PLANTED}


def test_regex_only_never_calls_llm_and_never_wrong_when_it_answers():
    r = doc_extract.evaluate(CORPUS)
    bm = r["by_method"]
    assert r["llm_calls"] == 0 and bm["llm"]["n"] == 0
    assert bm["regex"]["correct"] == bm["regex"]["n"] > 0  # 읽었다면 맞게 읽는다
    assert bm["missing"]["n"] > 0 and r["field_accuracy"] < 1  # 문장형 서류는 정규식이 못 읽는다


def test_regex_only_missing_fields_hold_instead_of_pass():
    n_missing = 0
    for s in CLEAN:
        out = doc_extract.run_check(s["texts"])
        if any(m == "missing" for e in out["extraction"].values() for m in e["method"].values()):
            n_missing += 1
            assert out["verdict"] == "보류"
    assert n_missing > 0


def test_fake_llm_fills_hard_layouts_and_end_to_end_5_of_5_0_false_positive():
    r = doc_extract.evaluate(CORPUS, complete=ORACLE)
    assert r["field_accuracy"] == 1.0 and r["by_method"]["llm"]["n"] > 0
    assert (r["detected"], r["planted"], r["false_positives"], r["verdict_agreement"]) == (30, 30, 0, 1.0)
    for name, expect in doc_corpus.PLANTED:  # 5종 모두 잡힌다
        s = next(x for x in PLANTED if x["planted"] == name)
        out = doc_extract.run_check(s["texts"], complete=ORACLE)
        assert out["verdict"] == "보류" and any(expect in f["item"] for f in out["check"]["data"]["findings"])


def test_llm_called_once_per_document_and_only_when_needed():
    calls = []
    doc_extract.extract_document("invoice", EASY_INV, complete=lambda *a, **k: calls.append(1))
    assert calls == []  # 정규식이 다 읽으면 호출 없음
    ex = doc_extract.extract_document("shipment", PROSE_SH, complete=lambda *a, **k: calls.append(1) or "{}")
    assert len(calls) == 1 and ex["llm_calls"] == 1


def test_good_llm_answer_is_accepted_with_quote_as_evidence():
    ex = doc_extract.extract_document("shipment", PROSE_SH, complete=_fake({
        "qty": {"value": 120, "quote": "Booked 120 pcs"}, "weight_kg": {"value": "482.0", "quote": "482.0 kg"},
        "currency": {"value": "USD", "quote": "settled in USD"}}))
    assert ex["fields"] == {"qty": 120, "weight_kg": "482.0", "currency": "USD"}
    assert set(ex["method"].values()) == {"llm"} and ex["evidence"]["qty"] == "Booked 120 pcs"


@pytest.mark.parametrize("bad", [
    {"value": 999, "quote": "Booked 120 pcs"},                # 값이 인용 안에 없다
    {"value": 120, "quote": "Booked 120 pieces"},             # 인용이 원문에 없다
    {"value": "abc", "quote": "Booked 120 pcs"},              # 숫자가 아니다
    {"value": 120.5, "quote": "Booked 120 pcs"},              # 정수가 아니다
    {"value": True, "quote": "Booked 120 pcs"}, "120", None, {"value": 120},
])
def test_hallucinated_or_malformed_llm_values_are_discarded(bad):
    ex = doc_extract.extract_document("shipment", PROSE_SH, complete=_fake({"qty": bad}))
    assert ex["fields"]["qty"] is None and ex["method"]["qty"] == "missing" and "qty" in ex["reason"]


def test_hallucinated_text_fields_are_discarded():
    t = "Commercial Invoice\nQty: 120\nUnit Price: USD 12.50\nTotal Amount: USD 1,500.00\nRemarks: delivered FOB\n"
    ex = doc_extract.extract_document("invoice", t, complete=_fake({
        "incoterms": {"value": "CIF", "quote": "delivered FOB"},   # 값이 인용에 없다
        "origin": {"value": "KR", "quote": "made in Korea"},       # 인용이 원문에 없다
        "hs_code": {"value": "8471.30.10", "quote": "HS 8471.30.10"}, "unexpected": {"value": 1, "quote": "x"}}))
    assert ex["fields"]["incoterms"] is None and ex["fields"]["origin"] is None and ex["fields"]["hs_code"] is None
    assert "unexpected" not in ex["fields"] and "ignored" in ex["reason"]["_llm"]


@pytest.mark.parametrize("complete", [
    lambda *a, **k: (_ for _ in ()).throw(RuntimeError("network down")),
    lambda *a, **k: "not json at all", lambda *a, **k: "[1, 2]", lambda *a, **k: '{"fields": 3}',
    lambda *a, **k: None])
def test_llm_failure_or_non_json_means_missing_never_a_crash(complete):
    ex = doc_extract.extract_document("shipment", PROSE_SH, complete=complete)
    assert ex["fields"] == {"qty": None, "weight_kg": None, "currency": None}
    assert set(ex["method"].values()) == {"missing"} and ex["llm_calls"] == 1 and ex["reason"]["qty"]


def test_prompt_has_only_missing_field_names_and_the_text_and_says_virtual():
    seen = {}

    def spy(system, user, max_tokens=0, json_mode=False):
        seen.update(system=system, user=user, max_tokens=max_tokens, json_mode=json_mode)
        return "{}"
    text = EASY_INV.replace("Incoterms: FOB\n", "delivered FOB\n")  # 인코텀즈 라벨만 없앤다
    doc_extract.extract_document("invoice", text, complete=spy)
    assert re.findall(r"^- (\w+) \(", seen["user"], re.M) == ["incoterms"]  # 정규식이 읽은 필드는 보내지 않는다
    assert seen["user"].split("---DOCUMENT---\n")[1].split("\n---END---")[0] == text
    assert seen["user"].split("---DOCUMENT---")[0] == "Document kind: invoice\nRequested fields:\n- incoterms (trade term code as written)\n"
    assert "VIRTUAL SAMPLE DATA" in seen["system"] and "null" in seen["system"] and "Never guess" in seen["system"]
    assert seen["json_mode"] is True and seen["max_tokens"] == doc_extract.MAX_TOKENS


def test_ambiguous_regex_stays_missing_without_llm():
    t = "Shipment Record\nQty: 120\nQty: 102\nWeight: 482.0 kg\nCurrency: USD\n"
    ex = doc_extract.extract_document("shipment", t)
    assert ex["fields"]["qty"] is None and "ambiguous" in ex["reason"]["qty"] and ex["fields"]["currency"] == "USD"


def test_korean_labels_thousands_separator_and_currency_styles_are_read():
    t = ("상업송장\n수량: 1,200 pcs\n단가: 12.50 EUR\n합계: 15000 EUR\n인코텀즈: cif\nHS 코드: 8542.31.00\n"
         "원산지: DE\n품목: 가상 모듈 M-7 (sample)\nDate: 05 Nov 2026\n")
    ex = doc_extract.extract_document("invoice", t)
    assert ex["fields"] == {"item": "가상 모듈 M-7 (sample)", "qty": 1200, "unit_price": "12.50", "currency": "EUR",
                            "total": "15000", "incoterms": "cif", "hs_code": "8542.31.00", "origin": "DE"}
    assert set(ex["method"].values()) == {"regex"} and ex["llm_calls"] == 0


def test_net_weight_is_not_mistaken_for_gross_weight():
    t = "Packing List\nItem: x\nQuantity: 5\nNet Weight: 10.0 kg\nGross Weight: 12.0 kg\nPackages: 1\n"
    assert doc_extract.extract_document("packing", t)["fields"]["weight_kg"] == "12.0"


def test_rules_still_judge_a_wrong_quantity_read_from_text_means_hold():
    t = {"invoice": EASY_INV, "packing": "Packing List\nItem: x\nQty: 7\nGross Weight: 480.0 kg\nPackages: 10\n",
         "shipment": "Shipment Record\nQty: 120\nWeight: 482.0 kg\nCurrency: USD\n"}
    out = doc_extract.run_check(t)
    assert out["verdict"] == "보류"
    assert any("수량 (상업송장 vs 포장명세)" in f["item"] for f in out["check"]["data"]["findings"])


def test_rules_still_judge_a_quoted_but_wrong_llm_quantity():
    t = {"invoice": EASY_INV, "packing": "Packing List\nItem: x\nContents: 102 units in 10 cartons, gross 480.0 kg.\n",
         "shipment": "Shipment Record\nQty: 120\nWeight: 482.0 kg\nCurrency: USD\n"}
    lie = _fake({"qty": {"value": 102, "quote": "102 units"}, "packages": {"value": 10, "quote": "10 cartons"},
                 "weight_kg": {"value": 480.0, "quote": "480.0 kg"}})
    out = doc_extract.run_check(t, complete=lie)
    assert out["verdict"] == "보류" and out["llm_calls"] == 1
    assert any("수량 (상업송장 vs 포장명세)" in f["item"] for f in out["check"]["data"]["findings"])


def test_unreadable_number_gives_invalid_check_but_verdict_is_hold():
    out = doc_extract.run_check({"invoice": EASY_INV, "packing": "nothing here", "shipment": "nothing here"})
    assert out["check"]["status"] == "invalid" and out["verdict"] == "보류"


def test_extract_document_input_validation():
    with pytest.raises(ValueError):
        doc_extract.extract_document("receipt", "x")
    with pytest.raises(TypeError):
        doc_extract.extract_document("invoice", None)


def test_cli_default_eval_runs_offline(capsys):
    assert doc_extract.main(["eval"]) == 0
    out = capsys.readouterr().out
    assert "정규식만" in out and "가짜 LLM" in out and "30/30" in out


@pytest.mark.skipif(importlib.util.find_spec("app.llm") is not None, reason="app.llm 이 있으면 실제 호출 경로라 시험하지 않는다")
def test_cli_live_without_app_llm_prints_clear_message(capsys):
    assert doc_extract.main(["eval", "--live"]) == 1
    assert "app.llm" in capsys.readouterr().out


# --- 엉망 샘플(규칙이 모르는 표기를 일부러 넣은 20세트) ---
def test_messy_corpus_is_deterministic_and_surfaces_are_in_the_text():
    a, b = doc_corpus.build_messy_corpus(), doc_corpus.build_messy_corpus()
    assert a == b and len(a) == 20
    for s in a:
        for k in doc_corpus.KINDS:
            assert all(q in s["texts"][k] for q in s["surface"][k].values())


def test_messy_regex_is_never_wrong_but_misses_most_and_fake_llm_fills_all():
    corpus = doc_corpus.build_messy_corpus()
    rx = doc_extract.evaluate(corpus)
    assert rx["by_method"]["regex"]["correct"] == rx["by_method"]["regex"]["n"]  # 읽은 건 모두 정답(틀린 통과 없음)
    assert rx["field_accuracy"] < 0.5 and rx["detected"] == 0 and rx["false_positives"] == rx["clean_sets"]
    ai = doc_extract.evaluate(corpus, complete=doc_corpus.make_oracle(corpus))
    assert ai["field_accuracy"] == 1 and ai["detected"] == ai["planted"] and ai["false_positives"] == 0
    assert ai["llm_calls"] <= 60


def test_cli_messy_eval_runs_offline(capsys):
    assert doc_extract.main(["eval", "--messy"]) == 0
    assert "엉망 샘플" in capsys.readouterr().out


def test_evaluate_detail_lists_missed_fields():
    rows = []
    r = doc_extract.evaluate(doc_corpus.build_messy_corpus(), detail=rows)
    assert len(rows) == r["fields"] - r["correct"] > 0 and "[missing]" in rows[0]


def test_prompt_explains_gross_weight_and_shipped_qty_only_for_those_fields():
    seen = []
    doc_extract.extract_document("packing", "Goods: x\nG.W.: 10 kg\nN.W.: 9 kg\n",
                                 complete=lambda s, u, max_tokens=0, json_mode=False: seen.append(u) or "{}")
    assert "weight_kg (number as written (no unit); GROSS weight" in seen[0]
    assert re.findall(r"^- (\w+) \(", seen[0], re.M) == ["item", "qty", "weight_kg", "packages"]
