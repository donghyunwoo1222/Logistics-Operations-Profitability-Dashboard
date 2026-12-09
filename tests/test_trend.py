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


def test_confirmed_data_wins_over_assumed_rows_on_overlap(conn):
    """가정 표에 확정 데이터가 있는 달의 행이 섞여도 확정이 이긴다(가정이 확정을 덮지 않는다)."""
    conn.execute("INSERT INTO trend_assumption VALUES ('2026-11','C','D',100,50,1000000,2000000)")
    nov = {m["month"]: m for m in calc.get_trend(conn)["data"]["months"]}["2026-11"]
    assert nov["assumed"] is False and nov["centers"]["C"]["target"] == 6500 and nov["customers"]["D"]["profit"] == -15 * M


def test_trend_frames_skip_months_without_detail_and_fill_gaps():
    import pandas as pd
    from app import ui_common as U
    months = [
        {"month": "2026-06", "assumed": False, "centers": None, "customers": None},
        {"month": "2026-08", "assumed": True, "centers": {"A": {"rate": 0.98}}, "customers": {"A": {"profit": 1 * M}}},
        {"month": "2026-09", "assumed": True, "centers": {"A": {"rate": None}, "B": {"rate": 0.9}},
         "customers": {"A": {"profit": 2 * M}, "B": {"profit": -1 * M}}},
    ]
    f = U.trend_frames(months)
    assert list(f["rate"].columns) == ["A센터", "B센터"] and list(f["profit"].columns) == ["고객 A", "고객 B"]
    assert list(f["rate"].index) == ["2026-08 (가정)", "2026-09 (가정)"] and f["assumed"] == ["2026-08 (가정)", "2026-09 (가정)"]
    assert f["rate"].loc["2026-08 (가정)", "A센터"] == pytest.approx(98.0)
    assert pd.isna(f["rate"].loc["2026-08 (가정)", "B센터"]) and pd.isna(f["rate"].loc["2026-09 (가정)", "A센터"])  # 없음/None 은 빈칸
    assert f["profit"].loc["2026-09 (가정)", "고객 B"] == pytest.approx(-1.0)


def test_trend_frames_none_when_no_detail_month():
    from app import ui_common as U
    assert U.trend_frames([{"month": "2026-06", "assumed": False, "centers": None, "customers": None}]) is None
    assert U.trend_frames([]) is None


def test_trend_chart_builds_with_gaps():
    from app import ui_common as U
    f = U.trend_frames(calc.get_trend(seed_conn())["data"]["months"])
    for df, title in ((f["rate"], "%"), (f["profit"], "백만원")):
        assert U.trend_chart(df, title, f["assumed"]).to_dict()["layer"]


def seed_conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def test_assumption_caption_has_no_markdown_strikethrough():
    """회귀: '8~10월 … 6~7월'처럼 ~ 가 둘 이상이면 마크다운이 취소선으로 바꿔 '가정' 문구를 지워 버린다."""
    at = app_at("overview")
    cap = [c.value for c in at.caption if "가정값" in c.value]
    assert cap and all("~" not in c for c in cap)


def test_overview_filter_no_data_behaviour_unchanged():
    at = app_at("overview", month="2026-10", center="C")
    assert "자료 없음" in " ".join(w.value for w in at.warning)


# --- 리뷰 1회차 반영 ------------------------------------------------------------------

def test_assumed_months_lists_only_months_shown_as_assumed(conn):
    """확정 운영 자료가 있는 달은 가정 행이 있어도 assumed_months 에 넣지 않는다."""
    conn.execute("INSERT INTO trend_assumption VALUES ('2026-11','C','D',100,50,1000000,2000000)")
    d = calc.get_trend(conn)["data"]
    assert "2026-11" not in d["assumed_months"] and d["assumed_months"] == list(ASSUMED)


def _fail_sep(monkeypatch):
    real = calc.get_month_summary

    def fake(c, month, *a, **k):
        return {"status": "no_data", "reason": "운영비 누락"} if month == "2026-09" else real(c, month, *a, **k)
    monkeypatch.setattr(calc, "get_month_summary", fake)


def test_failed_month_summary_stays_on_axis_with_empty_values(conn, monkeypatch):
    _fail_sep(monkeypatch)
    d = calc.get_trend(conn)["data"]
    sep = {m["month"]: m for m in d["months"]}["2026-09"]
    assert sep["failed"] is True and sep["assumed"] is False
    assert all(sep[k] is None for k in ("revenue", "opex", "profit", "centers", "customers"))
    assert [m["month"] for m in d["months"]] == sorted(m["month"] for m in d["months"])  # 시간 순서 유지
    assert d["skipped"] == [{"month": "2026-09", "reason": "운영비 누락"}] and "2026-09" not in d["assumed_months"]
    assert not any(m["failed"] for m in d["months"] if m["month"] != "2026-09")


def test_trend_frames_keep_failed_month_as_nan_row(conn, monkeypatch):
    from app import ui_common as U
    _fail_sep(monkeypatch)
    f = U.trend_frames(calc.get_trend(conn)["data"]["months"])
    assert "2026-09" in f["rate"].index and "2026-09" in f["profit"].index
    assert f["rate"].loc["2026-09"].isna().all() and f["profit"].loc["2026-09"].isna().all()


def test_trend_frames_keep_month_whose_opex_ledger_row_is_really_missing(conn):
    from app import ui_common as U
    conn.execute("DELETE FROM monthly_ledger WHERE service_month='2026-09' AND item='opex'")
    d = calc.get_trend(conn)["data"]
    assert [s["month"] for s in d["skipped"]] == ["2026-09"]
    f = U.trend_frames(d["months"])
    assert list(f["rate"].index) == ["2026-08 (가정)", "2026-09", "2026-10 (가정)", "2026-11"]
    assert f["rate"].loc["2026-09"].isna().all() and f["profit"].loc["2026-09"].isna().all()


def test_overview_renders_failed_month_with_reason_caption(monkeypatch):
    _fail_sep(monkeypatch)
    at = app_at("overview")
    assert not at.exception
    assert any("2026-09" in c.value and "운영비 누락" in c.value for c in at.caption)
    assert not any("9월은 회사 합계만" in c.value for c in at.caption)  # 실패한 달을 '분해 없음'으로 잘못 설명하지 않는다


def test_trend_frames_keep_each_chart_when_other_breakdown_missing():
    from app import ui_common as U
    only_centers = [{"month": "2026-11", "assumed": False, "centers": {"A": {"rate": 0.98}}, "customers": None}]
    f = U.trend_frames(only_centers)
    assert f is not None and f["rate"].loc["2026-11", "A센터"] == pytest.approx(98.0) and f["profit"].empty
    only_cust = [{"month": "2026-11", "assumed": False, "centers": None, "customers": {"A": {"profit": M}}}]
    f = U.trend_frames(only_cust)
    assert f is not None and f["rate"].empty and f["profit"].loc["2026-11", "고객 A"] == pytest.approx(1.0)


def test_overview_caption_says_trend_ignores_month_selection():
    at = app_at("overview", month="2026-07")
    assert any("월 선택과 무관" in c.value for c in at.caption)  # 캡션은 markdown 요소가 아니다


def test_all_months_failed_keeps_reasons(conn, monkeypatch):
    monkeypatch.setattr(calc, "get_month_summary", lambda c, m, *a, **k: {"status": "no_data", "reason": f"{m} 누락"})
    r = calc.get_trend(conn)
    assert r["status"] == "no_data" and "2026-09 누락" in r["reason"]


def test_overview_shows_skipped_reason_even_without_any_chart(monkeypatch):
    monkeypatch.setattr(calc, "get_trend", lambda c: {"status": "ok", "data": {
        "months": [], "assumed_months": [], "skipped": [{"month": "2026-09", "reason": "운영비 누락"}]}})
    at = app_at("overview")
    assert any("2026-09" in c.value and "운영비 누락" in c.value for c in at.caption)


def test_overview_caption_months_follow_calc_provenance(monkeypatch):
    real = calc.get_trend

    def fake(c):
        r = real(c)
        r["data"]["assumed_months"] = ["2026-09"]
        return r
    monkeypatch.setattr(calc, "get_trend", fake)
    cap = " ".join(c.value for c in app_at("overview").caption)
    assert "2026-09" in cap and "8월부터 10월까지" not in cap and "합계는 확정값과 같습니다" not in cap


def test_overview_shows_no_data_note_for_empty_breakdown_chart(monkeypatch):
    nov = {"month": "2026-11", "revenue": 1, "opex": 1, "profit": 0, "assumed": False,
           "centers": {"A": {"target": 1, "ontime": 1, "rate": 1.0}}, "customers": None}
    monkeypatch.setattr(calc, "get_trend", lambda c: {"status": "ok", "data": {"months": [nov], "assumed_months": [], "skipped": []}})
    at = app_at("overview")
    assert any("고객별 영업이익" in m.value for m in at.markdown) and any("자료 없음" in i.value for i in at.info)


# --- 리뷰 2회차 반영(추세·개요 화면) -----------------------------------------------------

def _mo(month, rate=0.98, profit=M, detail=True, assumed=True):
    return {"month": month, "revenue": 1, "opex": 1, "profit": 0, "assumed": assumed,
            "centers": {"A": {"target": 1, "ontime": 1, "rate": rate}} if detail else None,
            "customers": {"A": {"profit": profit}} if detail else None}


def _fake_trend(monkeypatch, months):
    monkeypatch.setattr(calc, "get_trend", lambda c: {"status": "ok", "data": {
        "months": months, "assumed_months": [m["month"] for m in months if m["assumed"]], "skipped": []}})


def test_trend_frames_keep_middle_month_without_detail_as_gap():
    import pandas as pd
    from app import ui_common as U
    f = U.trend_frames([_mo("2026-06", detail=False, assumed=False), _mo("2026-08"), _mo("2026-09", detail=False), _mo("2026-10")])
    assert list(f["rate"].index) == ["2026-08 (가정)", "2026-09 (가정)", "2026-10 (가정)"]  # 맨 앞 6월만 빠진다
    assert pd.isna(f["rate"].loc["2026-09 (가정)", "A센터"]) and pd.isna(f["profit"].loc["2026-09 (가정)", "고객 A"])
    assert f["rate"].loc["2026-10 (가정)", "A센터"] == pytest.approx(98.0)


def test_overview_empty_chart_when_all_values_nan(monkeypatch):
    _fake_trend(monkeypatch, [_mo("2026-08", rate=None, profit=None)])
    at = app_at("overview")
    assert sum("자료 없음" in i.value for i in at.info) >= 2  # 두 차트 모두 빈 차트 대신 안내


def test_overview_caption_lists_months_without_detail_from_data(monkeypatch):
    _fake_trend(monkeypatch, [_mo("2026-06", detail=False, assumed=False), _mo("2026-08"), _mo("2026-09", detail=False), _mo("2026-10")])
    cap = " ".join(c.value for c in app_at("overview").caption)
    assert "6·9월은 회사 합계만 있어 분해가 없고" in cap and "6·7월" not in cap


def test_overview_caption_omits_no_detail_sentence_when_all_months_have_detail(monkeypatch):
    _fake_trend(monkeypatch, [_mo("2026-08"), _mo("2026-09")])
    cap = " ".join(c.value for c in app_at("overview").caption)
    assert "분해가 없" not in cap and "월 선택과 무관" in cap


def test_overview_no_data_scope_keeps_demo_flow_and_trend():
    at = app_at("overview", month="2026-10", center="C")
    assert "자료 없음" in " ".join(w.value for w in at.warning)
    assert "시연 흐름 5단계" in md(at) and "월별 추세" in " ".join(s.value for s in at.subheader)
    assert "월간 리포트" not in " ".join(s.value for s in at.subheader)  # 범위 의존 블록은 숨김
