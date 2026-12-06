"""이슈 #21 / AC-007 개선안 A/B 비교와 원본 불변."""
import hashlib

import pytest

from app import db, seed
from app.scenarios import compare_scenarios

A = {"name": "A", "extra_on_time": 450, "monthly_cost_krw": 3_600_000}
B = {"name": "B", "extra_on_time": 350, "monthly_cost_krw": 1_500_000}


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


def _hash(conn):
    h = hashlib.sha256()
    for line in conn.iterdump():
        h.update(line.encode())
    return h.hexdigest()


def _res(conn, scs):
    r = compare_scenarios(conn, "2026-11", "C", scs)
    assert r["status"] == "ok", r["reason"]
    return {x["name"]: x for x in r["data"]["results"]}, r["data"]


def test_a_and_b_numbers(conn):
    res, data = _res(conn, [A, B])
    a, b = res["A"], res["B"]
    assert (a["projected_on_time"], round(a["projected_rate"], 3), a["meets_target"], a["shortfall"]) == (6335, 0.975, True, 0)
    assert (b["projected_on_time"], round(b["projected_rate"], 3), b["meets_target"], b["shortfall"]) == (6235, 0.959, False, 70)
    assert (a["monthly_cost_krw"], a["cost_per_order_krw"]) == (3_600_000, 8000)
    assert (b["monthly_cost_krw"], b["cost_per_order_krw"]) == (1_500_000, 4286)
    assert data["target_rate"] == 0.97


def test_assumptions_returned(conn):
    _, data = _res(conn, [A, B])
    s = data["assumptions"]
    assert s["volume_fixed"] == 6500 and s["base_on_time"] == 5885 and s["target_on_time"] == 6305
    assert s["inputs_are_examples"] and s["independent"]


def test_independent_not_combined(conn):
    together, _ = _res(conn, [A, B])
    assert together["A"] == _res(conn, [A])[0]["A"]
    assert together["B"] == _res(conn, [B])[0]["B"]
    assert all(x["projected_on_time"] != 5885 + 800 for x in together.values())  # A+B 합산(6,685) 없음
    assert together["A"]["projected_on_time"] == 5885 + 450


def test_original_data_unchanged(conn):
    before = _hash(conn)
    compare_scenarios(conn, "2026-11", "C", [A, B])
    compare_scenarios(conn, "2026-11", "C", [{"name": "X", "extra_on_time": 9999, "monthly_cost_krw": 1}])  # 거절 경로
    assert _hash(conn) == before
    assert conn.execute("SELECT SUM(ontime_cnt) FROM monthly_ops WHERE center_id='C'").fetchone()[0] == 5885


@pytest.mark.parametrize("extra", [0, -1, 616, 450.5, True, None])
def test_invalid_extra(conn, extra):
    r = compare_scenarios(conn, "2026-11", "C", [{"name": "X", "extra_on_time": extra, "monthly_cost_krw": 1000}])
    assert r["status"] == "invalid" and r["data"] is None


def test_extra_equal_to_delay_count_ok(conn):
    res, _ = _res(conn, [{"name": "X", "extra_on_time": 615, "monthly_cost_krw": 0}])
    assert res["X"]["projected_on_time"] == 6500 and res["X"]["cost_per_order_krw"] == 0


@pytest.mark.parametrize("scs", [[], None, [{"name": "A", "extra_on_time": 1, "monthly_cost_krw": -1}],
                                 [A, A], [{"extra_on_time": 1, "monthly_cost_krw": 1}]])
def test_invalid_scenarios(conn, scs):
    assert compare_scenarios(conn, "2026-11", "C", scs)["status"] == "invalid"


def test_no_data_passthrough(conn):
    assert compare_scenarios(conn, "2026-10", "C", [A])["status"] == "no_data"
