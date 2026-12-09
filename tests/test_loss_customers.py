"""적자 고객 판정은 calc.get_month_summary 의 loss_customers 가 하고, conclusion_line 은 그 필드만 읽는다."""
import pytest

from app import calc, db, seed
from app import ui_common as U


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _d(conn, month, center=None, customer=None):
    return calc.get_month_summary(conn, month, center, customer)["data"]


def test_nov_all_is_d(conn):
    assert _d(conn, "2026-11")["loss_customers"] == ["D"]


def test_filter_excluding_d_is_empty(conn):
    assert _d(conn, "2026-11", center="A")["loss_customers"] == []


@pytest.mark.parametrize("m", ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10"])
def test_company_only_months_are_empty(conn, m):
    assert _d(conn, m)["loss_customers"] == []


def test_conclusion_line_reads_only_the_field(conn):
    d = _d(conn, "2026-11")
    sc = U.Scope("2026-11", None, None)
    assert "적자 고객 D" in U.conclusion_line(d, sc)
    assert "적자" not in U.conclusion_line({**d, "loss_customers": []}, sc)  # profit<0 행이 있어도 필드가 비면 말하지 않는다
    assert "적자 고객 X" in U.conclusion_line({**d, "loss_customers": ["X"]}, sc)


def test_report_and_analysis_follow_calc_loss_customers(conn, monkeypatch):
    """보고서·분석 화면도 profit<0 을 직접 판정하지 않고 calc 의 loss_customers 를 따른다."""
    from app import report
    from tests._ui import app_at, md
    real = calc.get_month_summary

    def fake(c, m, *a, **k):
        r = real(c, m, *a, **k)
        if r["status"] == "ok":
            r["data"] = {**r["data"], "loss_customers": []}  # D 의 이익은 음수 그대로지만 calc 가 적자라고 안 함
        return r
    monkeypatch.setattr(calc, "get_month_summary", fake)
    obs = " ".join(o["text"] for o in report.build_report(conn, "2026-11")["data"]["observations"])
    assert "적자" not in obs
    at = app_at("analysis")
    assert "▼ 적자" not in " ".join(str(df.value.to_string()) for df in at.dataframe)
