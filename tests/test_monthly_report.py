"""월간 보고서(#29): 11월 핵심 수치가 calc 결과와 같고, 보고서 전체가 숫자 가드를 통과하며, 자료 없는 월은 '자료 없음'."""
import pytest

from app import calc, db, monthly_report as mr, number_guard as g, report, seed


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture(scope="module")
def nov(conn):
    return mr.build(conn, "2026-11")


def test_nov_key_numbers_in_report_and_match_calc(conn, nov):
    md, s = nov["markdown"], calc.get_month_summary(conn, "2026-11")["data"]
    assert (s["revenue"], s["opex"], s["operating_profit"]) == (482_000_000, 428_000_000, 54_000_000)
    for v in ("| 매출 | 482 | +8.2% |", "| 운영비 | 428 | +11.0% |", "| 영업이익 | 54 | -10.0% |", "| 이익률 | 11.2% |",
              "96.3%", "5,885 / 6,500", "지연 615건", "420건 부족"):
        assert v in md
    assert calc.get_center_delay(conn, "2026-11", "C")["data"]["delay_count"] == 615


def test_whole_report_passes_number_guard(nov):
    r = g.check(nov["markdown"], nov["allowed"])
    assert r.ok and r.checked > 40, r.reason


def test_tampered_report_is_blocked(nov):
    md = nov["markdown"]
    for old, new in (("| 매출 | 482 |", "| 매출 | 483 |"), ("96.3%", "96.8%"), ("420건 부족", "402건 부족"), ("2026-11", "2026-12")):
        assert old in md
        assert not g.check(md.replace(old, new, 1), nov["allowed"]).ok


def test_structure_evidence_and_no_causal_words(nov):
    md = nov["markdown"]
    assert md.index("**관측**") < md.index("**가설 (확인 전)**") < md.index("**확인할 자료**")
    assert "기간 2026-11" in md and "센터 전체" in md and "고객 전체" in md and "근거 지표" in md and "가상 데이터" in md
    assert not [w for w in report.CAUSAL_BANNED if w in md]
    assert "고객 D의 배부 손익은 -15로 적자" in md and "추가 확인 필요" in md


def test_deterministic(conn):
    assert mr.build_monthly_report(conn, "2026-11") == mr.build_monthly_report(conn, "2026-11")


def test_no_data_months(conn):
    r = mr.build(conn, "2026-12")
    assert r["status"] == "no_data" and "자료 없음" in r["markdown"] and g.check(r["markdown"], r["allowed"]).ok
    o = mr.build(conn, "2026-10")  # 회사 합계만 있는 달: KPI 는 있고 세부는 '자료 없음'
    assert o["status"] == "ok" and o["markdown"].count("자료 없음") >= 4 and g.check(o["markdown"], o["allowed"]).ok
    assert mr.build(conn, "bad")["status"] == "invalid"
