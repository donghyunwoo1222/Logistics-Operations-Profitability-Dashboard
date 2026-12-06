"""독립 리뷰(R1~R10)가 지적한 결함의 재현 테스트. 인메모리 SQLite·tmp CSV 만 쓴다.
각 테스트는 '정답'을 코드가 아니라 업무 규칙에서 가져온다(수정 전에는 실패해야 한다)."""
import csv
import math

import pytest

from app import batch, calc, db, effect, number_guard as g, review_queue as rq, seed
from app import monthly_report, settlement

NOV, DEC = "2026-11", "2026-12"


def _seeded():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture(scope="module")
def csvs(tmp_path_factory):
    return seed.export_sample_csv(_seeded(), tmp_path_factory.mktemp("imp"))


@pytest.fixture()
def loaded(csvs):
    """11월 CSV 를 전부 인입한 DB."""
    c = _seeded()
    with c:
        for t in ("billing_line", "monthly_ops", "orders"):
            c.execute(f"DELETE FROM {t}")
    r = batch.run_batch(c, NOV, orders=str(csvs / "orders.csv"), ops=str(csvs / "ops.csv"), billing=str(csvs / "billing.csv"))
    assert r["quarantine"] == []
    return c


def _write(path, head, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([head, *rows])
    return str(path)


def _order_row(oid, center, cust, date):
    return [oid, center, cust, date, f"{date}T12:00:00", f"{date}T10:00:00", "0", "", "picking", "day", "not_delayed"]


# ---- R1 -----------------------------------------------------------------------------------------
def test_r1_orders_held_with_their_bundle_when_ops_row_is_quarantined(loaded, tmp_path):
    n0 = loaded.execute("SELECT COUNT(*) FROM orders WHERE cancelled=0").fetchone()[0]
    o = _write(tmp_path / "o.csv", list(batch.ORDER_COLS), [_order_row("ORD-NEW-1", "C", "C", "2026-11-15")])
    ops = [[NOV, r["center_id"], r["customer_id"], r["target_cnt"], r["ontime_cnt"]]
           for r in loaded.execute("SELECT * FROM monthly_ops ORDER BY center_id, customer_id")]
    for r in ops:
        if r[2] == "C":
            r[3] = r[4] = 0  # 월 실적 행이 0/0 으로 들어옴 → 주문 집계(+1)와 달라 격리된다
    p = _write(tmp_path / "p.csv", list(batch.OPS_COLS), ops)
    res = batch.run_batch(loaded, NOV, orders=o, ops=p)
    kpi = loaded.execute("SELECT SUM(target_cnt) FROM monthly_ops WHERE service_month=?", (NOV,)).fetchone()[0]
    orders = loaded.execute("SELECT COUNT(*) FROM orders WHERE cancelled=0 AND planned_ship_date LIKE '2026-11%'").fetchone()[0]
    assert kpi == orders == n0, "KPI 대상 건수와 주문 건수가 갈라지면 안 된다"
    assert any(b["file"] == "orders.csv" and b["rule"] == "bundle_held" for b in res["quarantine"])
    assert res["files"]["orders"]["inserted"] == 0


def test_r1_bundle_without_any_ops_row_is_held(loaded, tmp_path):
    o = _write(tmp_path / "o.csv", list(batch.ORDER_COLS), [_order_row("ORD-NEW-2", "C", "C", "2026-11-16")])
    res = batch.run_batch(loaded, NOV, orders=o)  # ops 파일 없음
    assert loaded.execute("SELECT COUNT(*) FROM orders WHERE order_id='ORD-NEW-2'").fetchone()[0] == 0
    assert res["rule_counts"] == {"bundle_held": 1}


def test_r1_valid_bundle_still_applies(loaded, tmp_path):
    o = _write(tmp_path / "o.csv", list(batch.ORDER_COLS), [_order_row("ORD-NEW-3", "C", "C", "2026-11-17")])
    ops = [[NOV, r["center_id"], r["customer_id"], r["target_cnt"] + (r["customer_id"] == "C"),
            r["ontime_cnt"] + (r["customer_id"] == "C")] for r in loaded.execute("SELECT * FROM monthly_ops")]
    res = batch.run_batch(loaded, NOV, orders=o, ops=_write(tmp_path / "p.csv", list(batch.OPS_COLS), ops))
    assert res["quarantine"] == [] and res["files"]["orders"]["inserted"] == 1 and res["files"]["ops"]["updated"] == 1


# ---- R2 -----------------------------------------------------------------------------------------
def test_r2_order_id_from_earlier_month_is_quarantined_not_a_crash(loaded, tmp_path):
    before = loaded.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    row = _order_row("ORD-REUSE", "C", "C", "2026-12-03")
    row[0] = loaded.execute("SELECT order_id FROM orders LIMIT 1").fetchone()[0]  # 11월에 이미 있는 id
    o = _write(tmp_path / "o.csv", list(batch.ORDER_COLS), [row, _order_row("ORD-DEC-OK", "C", "C", "2026-12-04")])
    res = batch.run_batch(loaded, DEC, orders=o)
    assert (row[0] in [r[0] for r in loaded.execute("SELECT order_id FROM orders WHERE planned_ship_date LIKE '2026-12%'")]) is False
    assert ("orders.csv", 2, "conflict_existing") in [(b["file"], b["row"], b["rule"]) for b in res["quarantine"]]
    assert loaded.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == before  # 12월 단독 주문은 ops 가 없어 보류


def test_r2_invoice_key_from_earlier_month_is_quarantined_not_a_crash(loaded, tmp_path):
    with loaded:
        loaded.execute("INSERT INTO service_actual VALUES ('ACT-S-DEC','CT-S1','outbound','sales','2026-12-05','EA',10)")
    row = ["INV-S-202611", "1", "ACT-S-DEC", "sales", "outbound", "EA", "10", "1200", "12000", "KRW"]
    b = _write(tmp_path / "b.csv", list(batch.BILLING_COLS), [row])
    n = loaded.execute("SELECT COUNT(*) FROM billing_line").fetchone()[0]
    res = batch.run_batch(loaded, DEC, billing=b)
    assert [(x["rule"]) for x in res["quarantine"]] == ["conflict_existing"]
    assert loaded.execute("SELECT COUNT(*) FROM billing_line").fetchone()[0] == n


# ---- R3 -----------------------------------------------------------------------------------------
def _rebill(c, inv, actual="ACT-S-BASE", amount=12_000_000):
    with c:
        c.execute("INSERT INTO billing_line VALUES (?,?,?,?,?,?,?,?,?)",
                  (inv, 1, actual, "sales", "outbound", "EA", 10000, 1200, amount))


def test_r3_original_is_first_inserted_even_if_rebill_number_sorts_first():
    c = _seeded()
    _rebill(c, "000-NEW")  # 나중에 들어온 재청구, 번호는 사전순으로 맨 앞
    lines = {r["line_id"]: r for r in settlement.reconcile_settlement(c, NOV)["data"]["lines"]}
    assert (lines["INV-S-202611#1"]["verdict"], lines["INV-S-202611#1"]["diff_krw"]) == ("mismatch", -100_000)
    assert (lines["000-NEW#1"]["verdict"], lines["000-NEW#1"]["reason"]) == ("held", "duplicate_billing")


# ---- R4 -----------------------------------------------------------------------------------------
def test_r4_changed_direction_or_service_is_held_not_matched():
    c = _seeded()
    with c:  # ACT-S-N1 은 sales/outbound 실적. 청구서는 purchase/storage 로 바꿔 올림(금액은 맞춰 둠)
        c.execute("UPDATE billing_line SET direction='purchase', service='storage' WHERE invoice_id='INV-S-202611' AND line_no=2")
    ln = next(r for r in settlement.reconcile_settlement(c, NOV)["data"]["lines"] if r["line_id"] == "INV-S-202611#2")
    assert ln["verdict"] == "held" and ln["reason"] == "attribute_mismatch"


# ---- R5 -----------------------------------------------------------------------------------------
def test_r5_approval_goes_stale_when_evidence_changes_but_diff_and_reason_do_not():
    c = _seeded()
    assert rq.decide(c, NOV, "INV-S-202611#1", "approve", "검토자")["status"] == "ok"
    with c:  # 확정 수량 10,000→10,100, 청구액 맞춰 올려 차액 -100,000·사유 under_billed 는 그대로
        c.execute("UPDATE service_actual SET qty=10100 WHERE actual_id='ACT-S-BASE'")
        c.execute("UPDATE billing_line SET billed_amount_krw=12_020_000, billed_qty=10100 WHERE invoice_id='INV-S-202611' AND line_no=1")
    it = next(i for i in rq.build_queue(c, NOV)["data"]["items"] if i["line_id"] == "INV-S-202611#1")
    assert it["diff_krw"] == -100_000 and it["kind"] == "under_billed"
    assert (it["state"], it["stale"]) == ("pending", True)


def test_r5_unchanged_evidence_keeps_approval():
    c = _seeded()
    rq.decide(c, NOV, "INV-S-202611#1", "approve", "검토자")
    it = next(i for i in rq.build_queue(c, NOV)["data"]["items"] if i["line_id"] == "INV-S-202611#1")
    assert (it["state"], it["stale"]) == ("approved", False)


# ---- R6 / R9 ------------------------------------------------------------------------------------
def test_r6_partial_ledger_returns_status_not_keyerror():
    c = _seeded()
    with c:
        c.execute("INSERT INTO monthly_ledger VALUES ('2026-12','ALL','revenue',100)")
    r = calc.get_month_summary(c, DEC)
    assert r["status"] != "ok" and "opex" in r["reason"]


def test_r6_simulate_savings_zero_revenue():
    r = calc.simulate_savings({"labor": 10, "transport": 0, "other": 0},
                              {"revenue": 0, "labor": 100, "transport": 0, "other": 0, "operating_profit": -100})
    assert r["status"] == "ok" and r["data"]["monthly_saving"] == 10
    assert r["data"]["profit_after"] == -90 and r["data"]["margin_after"] is None


def test_r9_month_range_is_validated_the_same_everywhere():
    c = _seeded()
    for fn in (calc.get_month_summary, settlement.reconcile_settlement, rq.build_queue):
        assert fn(c, "2026-13")["status"] == "invalid", fn
    assert calc.get_center_delay(c, "2026-13", "C")["status"] == "invalid"


@pytest.mark.parametrize("args", [(2000, "1500", 1575), (2000, 1500, float("nan")), (2000, float("inf"), 1500),
                                  (True, 1500, 1575), (None, 1500, 1575)])
def test_r9_fx_effect_validates_types(args):
    assert calc.fx_effect(*args)["status"] == "invalid"


@pytest.mark.parametrize("args", [(8000, 20.5), (8000.5, 20), (True, 20), (8000, True), ("8000", 20)])
def test_r9_quote_price_requires_integer_conditions(args):
    assert calc.quote_price(*args)["status"] == "invalid"


def test_r9_existing_fx_and_quote_results_unchanged():
    assert calc.fx_effect(2000, 1500, 1575)["data"]["effect_krw"] == 150_000
    assert calc.fx_effect(2000, 1500.0, 1575)["status"] == "ok"  # fx_snapshot.rate_krw 는 REAL
    assert calc.quote_price(12_500_000, 20)["data"]["price_krw"] == 15_625_000


# ---- R7 -----------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def nov_report():
    return monthly_report.build(_seeded(), NOV)


@pytest.mark.parametrize("sentence", [
    "운영비는 482입니다.",            # 482 는 매출 값
    "이익률은 482%입니다.",           # 482 를 %로
    "매출은 428입니다.",              # 428 은 운영비 값
    "영업이익은 11.2%입니다.",        # 11.2% 는 이익률 값
    "이익률은 54입니다.",             # 54 는 영업이익, 단위도 다름
])
def test_r7_value_must_belong_to_the_named_metric_and_unit(nov_report, sentence):
    assert not g.check(sentence, nov_report["allowed"]).ok, sentence


@pytest.mark.parametrize("sentence", ["매출은 482, 운영비는 428, 영업이익은 54입니다.", "이익률은 11.2%입니다.",
                                      "운영비는 전월 대비 +11.0%입니다.", "매출은 전월 대비 +8.2%입니다."])
def test_r7_correct_metric_value_passes(nov_report, sentence):
    assert g.check(sentence, nov_report["allowed"]).ok, g.check(sentence, nov_report["allowed"]).reason


@pytest.mark.parametrize("m", [f"2026-{n:02d}" for n in range(6, 13)])
def test_r7_real_reports_still_pass_for_every_month(m):
    rep = monthly_report.build(_seeded(), m)
    assert g.check(rep["markdown"], rep["allowed"]).ok


# ---- R8 -----------------------------------------------------------------------------------------
M8 = {"workload": {"ax1": 27.0, "ax2": 14, "ax3": 615}, "auto_seconds": {"ax1": 60.0, "ax2": 2.0, "ax3": 3.0},
      "detection": {"planted": 7, "detected": 7, "rate": 1.0, "false_positives": []}, "delays_processed": 615}


def test_r8_changed_volume_scales_measured_time_and_is_labelled_estimate():
    d = effect.compute_effect(M8, {"modules": {"ax1": {"units_per_month": 1000}}})["data"]
    r = next(x for x in d["modules"] if x["module"] == "ax1")
    assert r["auto_seconds_measured"] == 60.0
    assert r["auto_seconds"] == pytest.approx(60.0 * 1000 / 27)
    assert "추정" in r["auto_seconds_basis"]
    base = next(x for x in effect.compute_effect(M8)["data"]["modules"] if x["module"] == "ax1")
    assert base["auto_seconds"] == 60.0 and "실측" in base["auto_seconds_basis"]


def test_r8_measured_volume_zero_cannot_be_scaled():
    m = {**M8, "workload": {**M8["workload"], "ax3": 0}}
    assert effect.compute_effect(m, {"modules": {"ax3": {"units_per_month": 5}}})["status"] == "invalid"


def test_r8_ax1_excludes_the_settlement_queue_time(monkeypatch):
    """close.main 이 알려 주는 queue 시간(AX-2 와 겹치는 단계)은 AX-1 에서 빠진다."""
    from app import close
    real = close.main

    def fake(argv, timing=None):
        code = real(argv, timing=timing)
        assert timing and "queue" in timing and timing["queue"] > 0
        timing["queue"] = 10_000.0  # 10 s 짜리 큐 단계라고 가정
        return code

    monkeypatch.setattr(close, "main", fake)
    m = effect.measure_automation(1)
    assert m["auto_seconds"]["ax1"] < 5, "AX-1 은 큐 생성 시간(10 s)을 빼야 한다"
    assert "큐" in m["method"]["ax1"]


# ---- R10 ----------------------------------------------------------------------------------------
def test_r10_detection_rate_only_where_answer_key_applies():
    c = _seeded()
    nov = settlement.reconcile_settlement(c, NOV)["data"]["detection"]
    assert nov["answer_key_applies"] is True and (nov["detected"], nov["planted"]) == (7, 7)
    assert nov["false_positives"] == []
    with c:  # 12월: 정상 청구서만
        c.execute("INSERT INTO service_actual VALUES ('ACT-D1','CT-S1','outbound','sales','2026-12-05','EA',10)")
        c.execute("INSERT INTO billing_line VALUES ('INV-D',1,'ACT-D1','sales','outbound','EA',10,1200,12000)")
    dec = settlement.reconcile_settlement(c, DEC)["data"]["detection"]
    assert dec["answer_key_applies"] is False
    assert dec["detected"] is None and dec["planted"] is None and dec["rate"] is None


def test_r10_close_reports_mismatch_count_from_mismatches(csvs, tmp_path, capsys):
    from app import close
    c = tmp_path / "t.db"
    with db.connect(str(c)) as x:
        db.init_schema(x)
        seed.seed(x)
        for t in ("billing_line", "monthly_ops", "orders"):
            x.execute(f"DELETE FROM {t}")
    x.close()
    # 청구서에서 INV-S-202611#6 을 빼면 실적 ACT-S-N5 는 '청구 없음' 보류가 된다(심은 오류도 차액 불일치도 아님)
    rows = list(csv.reader(open(csvs / "billing.csv", newline="", encoding="utf-8")))
    body = [r for r in rows[1:] if not (r[0] == "INV-S-202611" and r[1] == "6")]
    _write(tmp_path / "billing.csv", rows[0], body)
    for n in ("orders", "ops"):
        (tmp_path / f"{n}.csv").write_bytes((csvs / f"{n}.csv").read_bytes())
    assert close.main(["--month", NOV, "--db", str(c), "--in-dir", str(tmp_path), "--out-dir", str(tmp_path / "o")]) == 0
    out = capsys.readouterr().out
    assert "차액 불일치 2건" in out and "차액 불일치 3건" not in out, out
    assert "7/7" in out


def test_r7_documented_limit_second_number_after_label_is_value_only(nov_report):
    """한계(문서화): 항목명 뒤 둘째 이후 숫자는 값만 대조한다. 바뀌면 README·number_guard 문서도 고친다."""
    assert g.check("운영비는 428, 전월 대비 +8.2%입니다.", nov_report["allowed"]).ok
