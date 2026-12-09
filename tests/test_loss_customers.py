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
