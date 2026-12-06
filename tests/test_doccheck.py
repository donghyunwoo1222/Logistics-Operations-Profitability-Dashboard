"""이슈 #28 서류 정합성 점검. 모든 입력은 가상 값이다."""
import copy

import pytest

from app import doccheck

CLEAN_INV = {"item": "가상 부품 X-100", "qty": 120, "unit_price": "12.50", "currency": "USD", "total": "1500.00",
             "incoterms": "FOB", "hs_code": "8471.30.10", "origin": "KR"}
CLEAN_PK = {"item": "가상 부품 X-100", "qty": 120, "weight_kg": "480.0", "packages": 10}
CLEAN_SH = {"qty": 120, "weight_kg": "482.0", "currency": "USD"}


def docs(inv=None, pk=None, sh=None):
    """기본 정상 서류에 덮어쓸 값만 얹는다."""
    return (copy.deepcopy({**CLEAN_INV, **(inv or {})}), copy.deepcopy({**CLEAN_PK, **(pk or {})}),
            copy.deepcopy({**CLEAN_SH, **(sh or {})}))


def check(inv=None, pk=None, sh=None):
    r = doccheck.check_documents(*docs(inv, pk, sh))
    assert r["status"] == "ok"
    return r["data"]


# 심은 오류 5건: 각 건이 기대한 항목으로 잡히는지 본다
SEEDED = [
    ("수량", dict(pk={"qty": 102}), "수량 (상업송장 vs 포장명세)"),
    ("단가×수량≠총액", dict(inv={"total": "1400.00"}), "총액"),
    ("통화", dict(sh={"currency": "EUR"}), "통화"),
    ("중량", dict(pk={"weight_kg": "512.0"}), "중량"),
    ("인코텀즈 무효", dict(inv={"incoterms": "FOBB"}), "인코텀즈"),
]


def test_clean_documents_pass_without_false_positive():
    d = check()
    assert d["verdict"] == "통과" and d["findings"] == []


@pytest.mark.parametrize("name,mut,expect", SEEDED, ids=[s[0] for s in SEEDED])
def test_each_seeded_error_is_detected(name, mut, expect):
    d = check(**mut)
    assert d["verdict"] == "보류"
    assert any(expect in f["item"] for f in d["findings"]), d["findings"]


def test_seeded_detection_score_is_5_of_5_and_clean_has_0_false_positive():
    detected = sum(any(expect in f["item"] for f in check(**mut)["findings"]) for _, mut, expect in SEEDED)
    assert (detected, len(SEEDED), len(check()["findings"])) == (5, 5, 0)


def test_finding_has_required_fields_and_severity():
    f = check(pk={"qty": 102})["findings"][0]
    assert set(f) == {"item", "doc_a", "doc_b", "severity", "action"}
    assert (f["doc_a"], f["doc_b"], f["severity"]) == ("120", "102", "높음")


def test_weight_tolerance_boundary():
    # 허용 오차 1.0%: 정확히 1.0%는 통과, 1.2%는 불일치
    assert check(pk={"weight_kg": "495.0"}, sh={"weight_kg": "500.0"})["verdict"] == "통과"
    assert "중량" in check(pk={"weight_kg": "494.0"}, sh={"weight_kg": "500.0"})["findings"][0]["item"]


def test_required_fields_missing_hold():
    d = check(inv={"incoterms": "", "hs_code": None, "origin": "   "})
    items = {f["item"] for f in d["findings"]}
    assert d["verdict"] == "보류"
    assert {"인코텀즈 누락 (상업송장)", "HS 코드 누락 (상업송장)", "원산지 누락 (상업송장)"} <= items


def test_incoterm_case_insensitive_and_all_2020_terms_accepted():
    assert check(inv={"incoterms": "fob"})["verdict"] == "통과"
    for term in doccheck.INCOTERMS_2020:
        assert check(inv={"incoterms": term})["findings"] == []


def test_hs_code_format_only():
    assert check(inv={"hs_code": "847130"})["findings"] == []  # 6자리 형식 OK
    bad = check(inv={"hs_code": "84-71"})["findings"]
    assert [f["item"] for f in bad] == ["HS 코드 형식"]


def test_invalid_inputs_return_invalid_not_crash():
    inv, pk, sh = docs()
    assert doccheck.check_documents(inv, pk, "x")["status"] == "invalid"
    assert doccheck.check_documents(*docs(inv={"qty": "abc"}))["status"] == "invalid"
    assert doccheck.check_documents(*docs(sh={"weight_kg": 0}))["status"] == "invalid"
