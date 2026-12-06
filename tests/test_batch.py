"""이슈 #15: 월마감 배치 — 정상 인입, 멱등, 불량 행 격리, 기존 데이터 보호, CLI."""
import csv
import json

import pytest

from app import alloc, batch, calc, close, db, seed

MONTH = "2026-11"
_TX = ["billing_line", "monthly_ops", "orders"]  # 배치가 채우는 테이블. 마스터(센터·고객·계약·실적·원장)는 남긴다


def _empty_db(path=":memory:"):
    c = db.connect(path)
    db.init_schema(c)
    seed.seed(c)
    with c:
        for t in _TX:
            c.execute(f"DELETE FROM {t}")
    return c


@pytest.fixture(scope="module")
def csvs(tmp_path_factory):
    """seed 가 만든 샘플 CSV(정상 입력)."""
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return seed.export_sample_csv(c, tmp_path_factory.mktemp("import"))


@pytest.fixture()
def conn():
    return _empty_db()


def _paths(d):
    return {n: str(d / f"{n}.csv") for n in ("orders", "ops", "billing")}


def _snap(c):
    return {t: [tuple(r) for r in c.execute(f"SELECT * FROM {t} ORDER BY 1,2")] for t in _TX}


def _edit(src, dst, fn):
    """CSV 를 읽어 body(헤더 제외 list)를 fn 이 고치게 하고 dst 로 쓴다. 파일 행 번호 = body index + 2."""
    with open(src, newline="", encoding="utf-8") as f:
        rows = list(csv.reader(f))
    head, body = rows[0], rows[1:]
    fn(head, body)
    with open(dst, "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([head] + body)
    return str(dst)


def test_normal_input_reproduces_nov_totals(conn, csvs):
    res = batch.run_batch(conn, MONTH, **_paths(csvs))
    assert res["quarantine"] == []
    assert {k: v["inserted"] for k, v in res["files"].items()} == {"orders": 27000, "ops": 4, "billing": 14}
    d = calc.get_month_summary(conn, MONTH)["data"]
    assert (d["revenue"], d["opex"], d["operating_profit"]) == (482_000_000, 428_000_000, 54_000_000)
    assert (d["on_time"]["on_time"], d["on_time"]["total"]) == (26009, 27000)


def test_rerun_is_idempotent(conn, csvs):
    p = _paths(csvs)
    first = batch.run_batch(conn, MONTH, **p)
    after1 = _snap(conn)
    second = batch.run_batch(conn, MONTH, **p)
    assert _snap(conn) == after1  # 건수·값 전부 같다
    assert {k: (v["inserted"], v["unchanged"]) for k, v in second["files"].items()} == \
           {"orders": (0, 27000), "ops": (0, 4), "billing": (0, 14)}
    assert first["files"]["orders"]["inserted"] == second["files"]["orders"]["unchanged"]
    assert [len(v) for v in after1.values()] == [14, 4, 27000]
    assert calc.get_month_summary(conn, MONTH)["data"]["operating_profit"] == 54_000_000


def test_broken_csv_is_quarantined_with_row_numbers_and_not_loaded(conn, csvs, tmp_path):
    def bad_orders(h, rows):
        rows[0][1] = ""                       # 2행: 센터 누락
        rows[2][0] = rows[1][0]               # 4행: 3행과 같은 order_id (먼저 나온 3행이 원본)
        rows[4][5] = "2026-11-31T10:00:00"    # 6행: 없는 날짜
        rows[5][3] = "2026-12-02"             # 7행: 마감월 밖
        rows[6][8] = "sorting"                # 8행: 코드값 오류

    def bad_ops(h, rows):
        rows[0][4] = "99999"                  # 2행: 정시 > 대상

    def bad_billing(h, rows):
        rows[0][5] = "개"                     # 2행: 단위 코드 오류
        rows[1][9] = "USD"                    # 3행: 통화 불일치
        rows[2][6] = ""                       # 4행: 수량 누락
        rows[4][0], rows[4][1] = rows[3][0], rows[3][1]  # 6행: 5행과 같은 (invoice,line) 키

    p = {"orders": _edit(csvs / "orders.csv", tmp_path / "o.csv", bad_orders),
         "ops": _edit(csvs / "ops.csv", tmp_path / "p.csv", bad_ops),
         "billing": _edit(csvs / "billing.csv", tmp_path / "b.csv", bad_billing)}
    res = batch.run_batch(conn, MONTH, **p)
    held = [b for b in res["quarantine"] if b["rule"] == "bundle_held"]
    got = {(b["file"], b["row"]): b["rule"] for b in res["quarantine"] if b["rule"] != "bundle_held"}
    assert got == {("orders.csv", 2): "missing_required", ("orders.csv", 4): "duplicate_in_file",
                   ("orders.csv", 6): "invalid_format", ("orders.csv", 7): "out_of_month",
                   ("orders.csv", 8): "invalid_code", ("ops.csv", 2): "range_violation",
                   ("billing.csv", 2): "unit_invalid", ("billing.csv", 3): "currency_mismatch",
                   ("billing.csv", 4): "missing_required", ("billing.csv", 6): "duplicate_in_file"}
    for f in res["files"].values():  # 파일마다 행 수 = 신규 + 변화없음 + 격리
        assert f["rows"] == f["inserted"] + f["unchanged"] + f.get("updated", 0) + f["quarantined"]
    # 월 실적 행(ops 2행)이 격리된 (센터·고객) 묶음의 나머지 신규 주문은 월 실적과 함께 보류된다(R1): KPI 와 주문이 갈라지지 않는다
    with open(csvs / "ops.csv", newline="", encoding="utf-8") as f:
        first = next(csv.DictReader(f))
    assert held and {json.loads(b["raw"])["customer_id"] for b in held if b["raw"]} <= {first["customer_id"]}
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 27000 - 5 - len(held)
    assert conn.execute("SELECT COUNT(*) FROM orders WHERE customer_id=?", (first["customer_id"],)).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM billing_line").fetchone()[0] == 14 - 4
    assert conn.execute("SELECT COUNT(*) FROM billing_line WHERE unit='개' OR billed_qty IS NULL").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM monthly_ops WHERE ontime_cnt=99999").fetchone()[0] == 0
    snap = _snap(conn)  # 같은 불량 파일을 다시 돌려도 DB·격리 결과가 같다
    res2 = batch.run_batch(conn, MONTH, **p)
    assert _snap(conn) == snap and res2["rule_counts"] == res["rule_counts"]


def test_conflict_with_existing_row_is_quarantined_not_overwritten(conn, csvs, tmp_path):
    batch.run_batch(conn, MONTH, **_paths(csvs))
    before = _snap(conn)

    def change(h, rows):
        rows[0][8] = "999999999"  # 이미 들어간 청구 행의 금액만 다르게

    p = _paths(csvs)
    p["billing"] = _edit(csvs / "billing.csv", tmp_path / "b.csv", change)
    res = batch.run_batch(conn, MONTH, **p)
    assert [(b["row"], b["rule"]) for b in res["quarantine"]] == [(2, "conflict_existing")]
    assert _snap(conn) == before


def test_ops_row_must_match_orders(conn, csvs, tmp_path):
    def change(h, rows):
        rows[0][4] = str(int(rows[0][4]) - 1)  # 범위는 맞지만 주문 집계와 다름

    p = _paths(csvs)
    p["ops"] = _edit(csvs / "ops.csv", tmp_path / "p.csv", change)
    res = batch.run_batch(conn, MONTH, **p)
    assert [(b["file"], b["row"], b["rule"]) for b in res["quarantine"] if b["file"] == "ops.csv"] == [("ops.csv", 2, "orders_mismatch")]
    assert conn.execute("SELECT COUNT(*) FROM monthly_ops").fetchone()[0] == 3
    # 그 묶음의 주문은 함께 보류돼 KPI(월 실적)와 주문 건수가 일치한다
    assert {b["rule"] for b in res["quarantine"] if b["file"] == "orders.csv"} == {"bundle_held"}
    assert conn.execute("SELECT SUM(target_cnt) FROM monthly_ops").fetchone()[0] ==         conn.execute("SELECT COUNT(*) FROM orders WHERE cancelled=0").fetchone()[0]


def test_bad_header_stops_before_any_write(conn, csvs, tmp_path):
    p = _paths(csvs)
    p["orders"] = _edit(csvs / "orders.csv", tmp_path / "o.csv", lambda h, r: h.__setitem__(1, "centre"))
    with pytest.raises(ValueError):
        batch.run_batch(conn, MONTH, **p)
    assert _snap(conn) == {"billing_line": [], "monthly_ops": [], "orders": []}


def test_planted_billing_errors_pass_the_quality_gate(conn, csvs):
    """단가 누락·계약 단위 불일치·중복 청구는 형식이 맞는 행이라 격리하지 않고 정산 검토 큐로 보낸다."""
    res = batch.run_batch(conn, MONTH, billing=str(csvs / "billing.csv"))
    assert res["quarantine"] == [] and res["files"]["billing"]["inserted"] == 14


def test_seed_has_overhead_rows_without_changing_totals():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    tot = lambda item: c.execute("SELECT SUM(amount_krw) FROM monthly_ledger WHERE service_month=? AND item=?",
                                 (MONTH, item)).fetchone()[0]
    assert (tot("labor"), tot("transport"), tot("other")) == (150_000_000, 180_000_000, 98_000_000)
    pools = {(r[0], r[1]): r[2] for r in c.execute(
        "SELECT scope,item,amount_krw FROM monthly_ledger WHERE scope LIKE 'COMMON:%'")}
    assert pools == {("COMMON:A", "labor"): 5_000_000, ("COMMON:B", "other"): 3_000_000}
    d = alloc.allocate_month(c, MONTH)["data"]  # 배부 경로가 seed 로 실제 실행되고 고객별 비용은 그대로
    assert {k: v["opex"] // 1_000_000 for k, v in d["customers"].items()} == {"A": 141, "B": 106, "C": 96, "D": 85}
    assert d["ledger_total"] == d["allocated_total"] == 428_000_000


def test_cli_end_to_end(csvs, tmp_path, capsys):
    path = tmp_path / "t.db"
    _empty_db(str(path)).close()
    args = ["--month", MONTH, "--db", str(path), "--in-dir", str(csvs), "--out-dir", str(tmp_path / "out")]
    assert close.main(args) == 0
    out = capsys.readouterr().out
    assert "482" in out and "428" in out and "54" in out and "7/7" in out and "총" in out
    assert close.main(args) == 0  # 재실행
    assert "변화없음 27,000" in capsys.readouterr().out
    o = tmp_path / "out"
    assert (o / "quality_2026-11.md").exists() and (o / "quarantine_2026-11.csv").exists()
    assert len((o / "close_log.csv").read_text(encoding="utf-8").splitlines()) == 3  # 헤더 + 2회 실행
    assert close.main(["--month", "2026-13", "--db", str(path)]) == 2
