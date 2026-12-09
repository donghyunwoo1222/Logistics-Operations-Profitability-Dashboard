"""최종 리뷰 반영: 분해 출처는 센터·고객 각각 따로, 실패한 끝 달 유지, 보류 없는 보고 문장, 재명명된 탭 이름."""
import pathlib

import pytest

from app import calc, db, seed
from app import ui_common as U
from tests._ui import app_at

M = 1_000_000
ROOT = pathlib.Path(__file__).resolve().parent.parent


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def test_customer_provenance_is_independent_of_center_ops(conn):
    """운영(monthly_ops) 자료만 없고 원장 고객 분해는 있는 달: 고객 이익은 확정값, 가정 행으로 덮이지 않는다."""
    conn.execute("DELETE FROM monthly_ops WHERE service_month='2026-11'")
    conn.execute("INSERT INTO trend_assumption VALUES ('2026-11','C','D',100,50,1000000,2000000)")
    d = calc.get_trend(conn)["data"]
    nov = {m["month"]: m for m in d["months"]}["2026-11"]
    assert nov["customers"]["D"]["profit"] == -15 * M  # 확정 원장 배부
    assert "2026-11" in d["assumed_months"]  # 센터 분해는 가정에서 왔으므로 가정으로 표시
    assert nov["centers_assumed"] is True and nov["customers_assumed"] is False  # 출처는 분해별로 따로 알려 준다


def test_trend_frames_keep_failed_edge_months():
    months = [
        {"month": "2026-08", "assumed": True, "failed": False, "centers": {"A": {"rate": 0.98}}, "customers": {"A": {"profit": M}}},
        {"month": "2026-09", "assumed": False, "failed": True, "centers": None, "customers": None},
    ]
    f = U.trend_frames(months)
    assert list(f["rate"].index) == ["2026-08 (가정)", "2026-09"] and f["rate"].loc["2026-09"].isna().all()


def test_overview_explains_failed_month_in_financial_chart(monkeypatch):
    real = calc.get_month_summary

    def fake(c, m, *a, **k):
        return {"status": "no_data", "reason": "운영비 누락"} if m == "2026-09" else real(c, m, *a, **k)
    monkeypatch.setattr(calc, "get_month_summary", fake)
    caps = " ".join(c.value for c in app_at("overview").caption)
    assert "2026-09" in caps and "운영비 누락" in caps and "값을 빈칸으로" in caps and "이 차트에서 뺐습니다" in caps and "추세에서 뺐습니다" not in caps


def test_report_has_no_empty_hold_sentence_when_nothing_held(monkeypatch):
    from app import monthly_report
    real = calc.reconcile_settlement

    def fake(c, m):
        r = real(c, m)
        r["data"] = {**r["data"], "held": []}
        return r
    monkeypatch.setattr(calc, "reconcile_settlement", fake)
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    md = monthly_report.build(c, "2026-11")["markdown"]
    assert "사유 없음" not in md and "보류는" not in md


def test_no_doc_or_code_mentions_old_settlement_tab_name():
    for rel in ("docs/DEMO_SCRIPT_A.md", "views/settlement.py", "app/ui_settlement.py"):
        text = (ROOT / rel).read_text(encoding="utf8")
        assert "청구 행별 대조" not in text and "청구 행별 차액" not in text, rel


def test_labels_follow_each_breakdowns_provenance(conn):
    """센터만 가정으로 채운 달: 센터 차트만 '(가정)', 고객 이익(확정)은 확정 라벨."""
    conn.execute("DELETE FROM monthly_ops WHERE service_month='2026-11'")
    conn.execute("INSERT INTO trend_assumption VALUES ('2026-11','C','D',100,50,1000000,2000000)")
    f = U.trend_frames(calc.get_trend(conn)["data"]["months"])
    assert "2026-11 (가정)" in f["rate"].index and "2026-11" in f["profit"].index
    assert "2026-11 (가정)" in f["rate_assumed"] and "2026-11 (가정)" not in f["profit_assumed"]


def test_month_missing_from_ledger_but_in_assumption_is_reported(conn):
    conn.execute("DELETE FROM monthly_ledger WHERE service_month='2026-09'")
    d = calc.get_trend(conn)["data"]
    sep = {m["month"]: m for m in d["months"]}["2026-09"]
    assert sep["failed"] is True and sep["revenue"] is None
    assert any(s["month"] == "2026-09" for s in d["skipped"])


def test_report_calls_amount_discrepancy_not_unit_price_mismatch():
    from app import monthly_report
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    md = monthly_report.build(c, "2026-11")["markdown"]
    assert "금액 불일치 2행" in md and "단가 불일치" not in md  # 청구 단가는 계약과 같고 청구 금액만 다르다


def test_filtered_overview_still_reports_failures_not_caused_by_the_filter(monkeypatch):
    real = calc.get_month_summary

    def fake(c, m, center=None, customer=None):
        if m == "2026-09":
            return {"status": "no_data", "reason": "운영비 누락"}  # 필터와 무관하게 실패
        return real(c, m, center, customer)
    monkeypatch.setattr(calc, "get_month_summary", fake)
    caps = " ".join(c.value for c in app_at("overview", center="A").caption)
    assert "2026-09" in caps and "운영비 누락" in caps and "이 차트에서 뺐습니다" in caps


def test_all_totals_month_with_customer_ledger_rows_keeps_customers_assumed(conn):
    """합계(ALL) 행이 있는 달에 고객 원장 행이 섞여 있어도 합계와 대조되지 않았으므로 고객 이익은 가정 표 값이고 가정으로 표시한다."""
    conn.execute("INSERT INTO monthly_ledger VALUES ('2026-10','D','revenue',1000)")
    conn.execute("INSERT INTO monthly_ledger VALUES ('2026-10','D','transport',10)")
    octo = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}["2026-10"]
    assert octo["customers_assumed"] is True
    assert octo["customers"]["D"]["revenue"] != 1000


def test_all_totals_month_with_reconciling_customer_rows_uses_them_as_confirmed(conn):
    """고객 원장 행의 매출·운영비가 합계(ALL)와 원 단위로 맞으면 그 배부가 확정이다(가정 표 값이 아니다)."""
    rev, opex = [conn.execute("SELECT amount_krw FROM monthly_ledger WHERE service_month='2026-10' AND scope='ALL' AND item=?", (i,)).fetchone()[0]
                 for i in ("revenue", "opex")]
    conn.execute("INSERT INTO monthly_ledger VALUES ('2026-10','D','revenue',?)", (rev,))
    conn.execute("INSERT INTO monthly_ledger VALUES ('2026-10','D','transport',?)", (opex,))
    octo = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}["2026-10"]
    assert octo["customers_assumed"] is False
    assert octo["customers"] == {"D": {"revenue": rev, "opex": opex, "profit": rev - opex}}


def test_month_missing_from_both_sources_stays_on_the_axis_as_blank(conn):
    conn.execute("DELETE FROM monthly_ledger WHERE service_month='2026-09'")
    conn.execute("DELETE FROM trend_assumption WHERE service_month='2026-09'")
    d = calc.get_trend(conn)["data"]
    sep = {m["month"]: m for m in d["months"]}["2026-09"]
    assert sep["failed"] is True and sep["revenue"] is None
    assert any(s["month"] == "2026-09" for s in d["skipped"])
