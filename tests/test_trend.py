"""8~10월 추세(가정 표) 검증. 확정 표(monthly_ledger·monthly_ops·orders)는 그대로이고, 가정은 trend_assumption 에만 있다."""
import pytest

from app import calc, db, seed
from tests._ui import app_at, md

M = 1_000_000
ASSUMED = ("2026-08", "2026-09", "2026-10")


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


# --- 안전망: 확정값은 바뀌지 않는다 ---------------------------------------------------

def test_confirmed_headline_numbers_unchanged(conn):
    d = calc.get_month_summary(conn, "2026-11", None, None)["data"]
    assert (d["revenue"], d["opex"], d["operating_profit"]) == (482 * M, 428 * M, 54 * M)
    assert (d["on_time"]["on_time"], d["on_time"]["total"]) == (26_009, 27_000)
    assert d["mom"]["prev_profit"] == 60 * M
    assert round(d["mom"]["profit_change"] * 100, 1) == -10.0 and round(d["mom"]["revenue_change"] * 100, 1) == 8.2


def test_old_months_company_totals_unchanged(conn):
    for month, (rev, opex) in seed.OLD_LEDGER.items():
        d = calc.get_month_summary(conn, month, None, None)["data"]
        assert (d["revenue"], d["opex"]) == (int(rev * M), int(opex * M))


def test_confirmed_tables_have_no_assumed_detail(conn):
    # AC-002: 6~10월 센터·고객 세부는 확정 표에 없다. 가정은 별도 표에만 있다.
    assert conn.execute("SELECT COUNT(*) FROM monthly_ledger WHERE service_month<'2026-11' AND scope<>'ALL'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM monthly_ops WHERE service_month<>'2026-11'").fetchone()[0] == 0
    assert calc.get_month_summary(conn, "2026-10", "C", None)["status"] == "no_data"


# --- 가정 표 ------------------------------------------------------------------------

def test_assumption_table_months_and_rows(conn):
    months = [r[0] for r in conn.execute("SELECT DISTINCT service_month FROM trend_assumption ORDER BY 1")]
    assert months == list(ASSUMED)
    assert conn.execute("SELECT COUNT(*) FROM trend_assumption").fetchone()[0] == 12  # 3개월 x (A, B, C, D)


def test_assumption_sums_equal_old_ledger_to_the_won(conn):
    for month in ASSUMED:
        rev, opex = seed.OLD_LEDGER[month]
        s = conn.execute("SELECT SUM(revenue_krw), SUM(opex_krw) FROM trend_assumption WHERE service_month=?", (month,)).fetchone()
        assert (s[0], s[1]) == (int(rev * M), int(opex * M))


def test_assumption_values_are_valid(conn):
    for r in conn.execute("SELECT * FROM trend_assumption"):
        assert 0 < r["ontime_cnt"] <= r["target_cnt"]
        assert all(isinstance(r[c], int) and r[c] >= 0 for c in ("target_cnt", "ontime_cnt", "revenue_krw", "opex_krw"))


def test_seed_is_idempotent_for_assumption_table(conn):
    q = "SELECT COUNT(*), SUM(revenue_krw) FROM trend_assumption"
    before = tuple(conn.execute(q).fetchone())
    seed.seed(conn)
    assert tuple(conn.execute(q).fetchone()) == before


def test_customer_d_profit_is_not_monotone_with_center_c_on_time(conn):
    """D 적자 추세와 C센터 정시율을 같은 방향으로 만들지 않는다(인과로 읽히는 것을 막기 위한 가정)."""
    t = calc.get_trend(conn)["data"]["months"]
    d_profit = [m["customers"]["D"]["profit"] for m in t if m["customers"]]
    c_rate = [m["centers"]["C"]["rate"] for m in t if m["centers"]]
    assert c_rate == sorted(c_rate, reverse=True)           # C 정시율은 완만히 하락(가정)
    assert d_profit != sorted(d_profit, reverse=True) and d_profit != sorted(d_profit)  # D 이익은 단조가 아님


# --- calc.get_trend ----------------------------------------------------------------

def test_get_trend_shape_and_flags(conn):
    r = calc.get_trend(conn)
    assert r["status"] == "ok"
    ms = r["data"]["months"]
    assert [m["month"] for m in ms] == ["2026-06", "2026-07", "2026-08", "2026-09", "2026-10", "2026-11"]
    assert [m["assumed"] for m in ms] == [False, False, True, True, True, False]
    assert r["data"]["assumed_months"] == list(ASSUMED)


def test_get_trend_company_totals_are_confirmed(conn):
    ms = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}
    for month, (rev, opex) in seed.OLD_LEDGER.items():
        assert (ms[month]["revenue"], ms[month]["opex"]) == (int(rev * M), int(opex * M))
        assert ms[month]["profit"] == ms[month]["revenue"] - ms[month]["opex"]
    assert (ms["2026-11"]["revenue"], ms["2026-11"]["opex"]) == (482 * M, 428 * M)


def test_get_trend_detail_only_where_data_exists(conn):
    ms = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}
    for month in ("2026-06", "2026-07"):  # 합계만 있는 달: 분해는 0 이 아니라 None(자료 없음)
        assert ms[month]["centers"] is None and ms[month]["customers"] is None
    for month in (*ASSUMED, "2026-11"):
        assert set(ms[month]["centers"]) == {"A", "B", "C"} and set(ms[month]["customers"]) == {"A", "B", "C", "D"}


def test_get_trend_customer_detail_sums_to_company_total(conn):
    for m in calc.get_trend(conn)["data"]["months"]:
        if m["customers"] and m["month"] != "2026-11":  # 11월은 공통비가 고객 밖에 있어 합이 다를 수 있다
            assert sum(c["revenue"] for c in m["customers"].values()) == m["revenue"]
            assert sum(c["opex"] for c in m["customers"].values()) == m["opex"]


def test_get_trend_nov_uses_confirmed_data(conn):
    nov = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}["2026-11"]
    assert (nov["centers"]["C"]["ontime"], nov["centers"]["C"]["target"]) == (5885, 6500)
    assert nov["customers"]["D"]["profit"] == -15 * M and nov["assumed"] is False


def test_get_trend_center_rates(conn):
    ms = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}
    c = ms["2026-10"]["centers"]["C"]
    assert c["rate"] == c["ontime"] / c["target"] and ms["2026-10"]["assumed"] is True


# --- 화면 ---------------------------------------------------------------------------

def test_overview_shows_trend_with_assumption_label():
    at = app_at("overview")
    t = md(at) + " ".join(c.value for c in at.caption)
    assert not at.exception
    assert "월별 추세" in " ".join(s.value for s in at.subheader)
    assert "가정" in t and "인과" in t


def test_overview_filter_no_data_behaviour_unchanged():
    at = app_at("overview", month="2026-10", center="C")
    assert "자료 없음" in " ".join(w.value for w in at.warning)
