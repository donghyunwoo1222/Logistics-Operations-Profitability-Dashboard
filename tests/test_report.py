"""규칙 기반 리포트(#18): 수치가 calc 결과와 같고, 필터를 따라가며, 자료 없으면 분석을 만들지 않고, 인과 단정이 없다."""
import pytest

from app import calc, db, report, seed


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def text(rep):
    return "\n".join(report.report_lines(rep))


def test_nov_all_numbers_match_calc(conn):
    rep = report.build_report(conn, "2026-11")
    assert rep["status"] == "ok"
    t = text(rep)
    s = calc.get_month_summary(conn, "2026-11")["data"]
    assert s["revenue"] == 482_000_000 and s["operating_profit"] == 54_000_000
    for v in ("매출은 482으로 전월 대비 +8.2%", "운영비는 428으로 전월 대비 +11.0%", "영업이익은 54입니다 (전월 대비 -10.0%)",
              "정시 출고율은 96.3%로 목표(97.0%) 미달", "영남권 C 센터 정시 출고율이 90.5%로 목표 미달",
              "고객 D의 배부 손익은 -15로 적자"):
        assert v in t
    assert "수도권 A 센터" not in t  # 98.0% 는 충족이라 미달 문장이 없다
    assert "고객 D의 계약 단가, 청구, 배부 내역 대조" in t and "영남권 C 센터의 마감시간, 피킹·포장·출고 기록" in t
    assert "2026-11" in rep["data"]["scope"] and all(i["evidence"] for k in ("observations", "hypotheses", "checks") for i in rep["data"][k])


def test_no_causal_assertions_and_flags_follow_up(conn):
    for m, c, u in [("2026-11", None, None), ("2026-11", "C", None), ("2026-11", None, "D"), ("2026-10", None, None)]:
        rep = report.build_report(conn, m, c, u)
        assert rep["status"] == "ok"
        assert not [w for w in report.CAUSAL_BANNED if w in text(rep)]
        assert all("추가 확인 필요" in h["text"] for h in rep["data"]["hypotheses"])


def test_filter_changes_content_and_evidence(conn):
    c = text(report.build_report(conn, "2026-11", "C"))
    assert "90.5%" in c and "96.3%" not in c and "고객 D" in c
    a = text(report.build_report(conn, "2026-11", "A"))
    assert "미달" not in a and "고객 D" not in a
    d = report.build_report(conn, "2026-11", None, "D")["data"]["observations"]
    assert any("적자" in o["text"] for o in d)


def test_no_data_has_no_analysis(conn):
    rep = report.build_report(conn, "2026-10", "C")
    assert rep["status"] == "no_data" and rep["data"] is None
    assert report.build_report(conn, "2026-13", None)["status"] in ("no_data", "invalid")


def test_loss_rule_is_profit_below_zero(conn):
    # 적자 문장은 이익 < 0 일 때만 나온다: 11월 전체 이익은 +54 이므로 영업이익 적자 문장이 없다.
    t = text(report.build_report(conn, "2026-11"))
    assert "영업이익은 54입니다" in t and "영업이익은 -" not in t
