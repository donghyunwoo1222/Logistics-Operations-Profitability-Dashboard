"""재고·수요 계획(가정 데이터). 기대값은 seed.INVENTORY_ASSUMED 로 손계산한 값.

가정: 월 30일, 보충 리드타임 15일, 서비스 수준 95%(z=1.65), 이동평균 3개월, 과잉 재고 기준 45일.
확정 표(monthly_ledger·monthly_ops·orders)는 읽지도 바꾸지도 않는다.
"""
import pytest

from app import calc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _by(r):
    return {x["customer"]: x for x in r["data"]["customers"]}


def test_seed_inventory_flow_reconciles_every_month(conn):
    """수불 대사: 기초 + 입고 − 출고 = 기말, 이번 달 기초 = 지난달 기말. 6~11월 × 고객 4."""
    rows = conn.execute("SELECT * FROM inventory_assumption ORDER BY customer_id, service_month").fetchall()
    assert len(rows) == 24
    prev = {}
    for r in rows:
        assert r["opening_qty"] + r["inbound_qty"] - r["outbound_qty"] == r["ending_qty"]
        if r["customer_id"] in prev:
            assert r["opening_qty"] == prev[r["customer_id"]]
        prev[r["customer_id"]] = r["ending_qty"]


def test_steady_customer_metrics(conn):
    a = _by(calc.get_inventory_plan(conn, "2026-11"))["A"]
    assert (a["outbound"], a["ending"], a["avg_inventory"]) == (30500, 26000, 25750)
    assert a["turnover"] == pytest.approx(30500 / 25750)
    assert a["days_of_supply"] == pytest.approx(25750 / (30500 / 30))  # 약 25.3일
    assert a["forecast_next"] == 30000  # (29,500 + 30,000 + 30,500) / 3
    # 9·10·11월을 같은 방법으로 예측하면 매번 1,000박스 모자람(추세) → 예측 오차 RMSE 1,000
    assert a["forecast_rmse"] == pytest.approx(1000)
    assert a["safety_stock"] == 1167  # ceil(1.65 × 1,000 × √(15/30)) = ceil(1,166.7)
    assert a["reorder_point"] == 16167  # 30,000 × 15/30 + 1,167
    assert a["coverage_days"] == pytest.approx(26000 / (30000 / 30))  # 현재고 기준 26일
    assert a["status"] == "정상"


def test_overstock_and_replenish_flags(conn):
    c = _by(calc.get_inventory_plan(conn, "2026-11"))
    assert c["B"]["coverage_days"] == pytest.approx(42000 / (60700 / 3 / 30))  # 현재고 ÷ 예측 일출고 = 62일 > 기준 45일
    assert c["B"]["status"] == "과잉 재고 검토"
    assert c["C"]["forecast_next"] == 12167  # (11,000 + 12,000 + 13,500) / 3 = 12,166.7
    rmse = ((1500 ** 2 + (12000 - 30500 / 3) ** 2 + 2500 ** 2) / 3) ** 0.5  # 9월 9,500→11,000 · 10월 10,166.7→12,000 · 11월 11,000→13,500
    assert c["C"]["forecast_rmse"] == pytest.approx(rmse)
    assert c["C"]["reorder_point"] == 6084 + -(-int(1.65 * rmse * 0.5 ** 0.5 * 1e6) // 1_000_000)  # 12,167 × 15/30 = 6,083.5 → 6,084
    assert c["C"]["ending"] < c["C"]["reorder_point"] and c["C"]["status"] == "보충 검토"


def test_backtest_mape_on_volatile_customer(conn):
    d = _by(calc.get_inventory_plan(conn, "2026-11"))["D"]
    # 9월 예측 7,666.7 vs 10,500 · 10월 8,833.3 vs 6,800 · 11월 7,833.3 vs 9,900 → 평균 절대 오차율 25.9%
    assert d["mape_months"] == 3
    assert d["mape"] == pytest.approx((2833.33 / 10500 + 2033.33 / 6800 + 2066.67 / 9900) / 3, abs=1e-4)


def test_short_history_gives_none_not_zero(conn):
    a = _by(calc.get_inventory_plan(conn, "2026-07"))["A"]  # 6·7월 2개월뿐
    assert a["forecast_next"] is None and a["reorder_point"] is None and a["status"] is None
    assert a["mape"] is None and a["mape_months"] == 0
    assert a["turnover"] is not None  # 회전율·재고 일수는 그 달 자료만으로 계산
    aug = _by(calc.get_inventory_plan(conn, "2026-08"))["A"]  # 3개월: 예측은 되지만 지난 예측 오차가 없어 안전재고는 없음
    assert aug["forecast_next"] == 28500 and aug["safety_stock"] is None and aug["reorder_point"] is None
    assert aug["status"] == "정상"  # 커버 일수(25,000 ÷ 950 = 26.3일)로만 판정


def test_calendar_gap_is_not_bridged(conn):
    """10월이 빠지면 11월은 앞달과 이어지지 않으므로 9월 이전 자료로 예측하지 않는다."""
    sep_end = conn.execute("SELECT ending_qty FROM inventory_assumption WHERE service_month='2026-09' AND customer_id='A'").fetchone()[0]
    conn.execute("DELETE FROM inventory_assumption WHERE service_month='2026-10' AND customer_id='A'")
    conn.execute("UPDATE inventory_assumption SET opening_qty=?, inbound_qty=? - ? + outbound_qty "
                 "WHERE service_month='2026-11' AND customer_id='A'", (sep_end, 26000, sep_end))
    a = _by(calc.get_inventory_plan(conn, "2026-11"))["A"]
    assert a["months_used"] == 1 and a["forecast_next"] is None and a["status"] is None


def test_intermittent_demand_keeps_coverage(conn):
    """최근 3개월 출고 0·0·1 이면 예측은 0박스로 반올림되지만 커버 일수는 None 으로 사라지지 않는다."""
    for m, out in (("2026-09", 0), ("2026-10", 0), ("2026-11", 1)):
        conn.execute("UPDATE inventory_assumption SET outbound_qty=?, inbound_qty=0, opening_qty=?, ending_qty=? "
                     "WHERE service_month=? AND customer_id='A'", (out, 5000, 5000 - out, m))
    conn.execute("UPDATE inventory_assumption SET ending_qty=5000, inbound_qty=ending_qty-opening_qty+outbound_qty+5000-ending_qty "
                 "WHERE service_month='2026-08' AND customer_id='A'")
    a = _by(calc.get_inventory_plan(conn, "2026-11"))["A"]
    assert a["forecast_next"] == 0 and a["coverage_days"] == pytest.approx(4999 / (1 / 3 / 30))  # 약 45만 일분


def test_dead_stock_is_flagged(conn):
    """출고가 없는데 재고가 남아 있으면 가장 먼저 검토할 과잉 재고다(정상으로 보이면 안 된다)."""
    conn.execute("UPDATE inventory_assumption SET outbound_qty=0, ending_qty=opening_qty+inbound_qty "
                 "WHERE service_month='2026-11' AND customer_id='A'")
    a = _by(calc.get_inventory_plan(conn, "2026-11"))["A"]
    assert a["status"] == "무출고 재고 검토" and a["days_of_supply"] is None and a["turnover"] == 0


def test_filters_and_missing_month(conn):
    r = calc.get_inventory_plan(conn, "2026-11", center="C")
    assert [x["customer"] for x in r["data"]["customers"]] == ["C", "D"]
    assert calc.get_inventory_plan(conn, "2026-05")["status"] == "no_data"
    assert calc.get_inventory_plan(conn, "2026-11", customer="Z")["status"] == "no_data"
    assert calc.get_inventory_plan(conn, "2026-13")["status"] == "invalid"


def test_broken_flow_is_reported_not_hidden(conn):
    conn.execute("UPDATE inventory_assumption SET ending_qty = ending_qty + 1 WHERE service_month='2026-10' AND customer_id='A'")
    r = calc.get_inventory_plan(conn, "2026-11")
    assert r["status"] == "invalid" and "수불" in r["reason"]


def test_result_is_marked_assumed_with_its_parameters(conn):
    d = calc.get_inventory_plan(conn, "2026-11")["data"]
    assert d["assumed"] is True
    assert d["assumptions"] == {"days_per_month": 30, "lead_time_days": 15, "service_level": 0.95, "z": 1.65,
                                "ma_window": 3, "overstock_days": 45, "unit": "박스"}


def test_confirmed_tables_untouched(conn):
    snap = lambda: [conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in ("monthly_ledger", "monthly_ops", "orders")]
    before = [[tuple(r) for r in rows] for rows in snap()]
    for f in (lambda: calc.get_inventory_plan(conn, "2026-11"), lambda: calc.get_action_items(conn, "2026-11"),
              lambda: calc.get_repricing(conn, "2026-11", "D", 10)):
        f()
    assert [[tuple(r) for r in rows] for rows in snap()] == before  # 행 수뿐 아니라 내용까지 그대로


def test_analysis_page_shows_inventory_tab_marked_assumed():
    from tests._ui import app_at, md
    at = app_at("analysis")
    assert any(t.label == "재고·수요(가정)" for t in at.tabs)
    text = " ".join(df.value.to_string() for df in at.dataframe)
    assert "과잉 재고 검토" in text and "보충 검토" in text
    assert "가정 데이터" in md(at)


def test_inventory_tab_still_shows_when_scope_has_no_profit_data():
    """10월 + 센터 C 는 손익 자료가 없지만(AC-002) 재고 가정 자료는 있으므로 재고 탭은 보여야 한다."""
    from tests._ui import app_at
    at = app_at("analysis", month="2026-10", center="C")
    assert any(w.value.startswith("자료 없음") for w in at.warning)
    assert len(at.dataframe) == 1 and list(at.dataframe[0].value["고객"]) == ["C", "D"]


def test_analysis_downloads_are_raw_numbers_for_excel():
    """내려받기는 보기용 문자열('24,138')이 아니라 원값이라 엑셀에서 다시 더할 수 있다."""
    import io

    import pandas as pd
    from app import ui_common as U
    from tests._ui import app_at
    assert len(app_at("analysis").get("download_button")) == 3  # 고객 수익성·주문당 원가·재고 탭마다 하나
    b = U.csv_bytes([{"고객": "D", "주문당 매출(원)": 24138, "예측": None}, {"고객": "A", "주문당 매출(원)": 14167, "예측": 30000}])
    assert b"30000.0" not in b and b",30000" in b  # 빈칸이 섞인 정수 열도 소수점 없이
    assert b.startswith(b"\xef\xbb\xbf")  # BOM: 엑셀이 UTF-8 로 연다
    df = pd.read_csv(io.BytesIO(b), encoding="utf-8-sig")
    assert df["주문당 매출(원)"].sum() == 38305 and pd.isna(df.loc[0, "예측"])  # 숫자로 더해지고, 빈 값은 0이 아니라 빈칸
