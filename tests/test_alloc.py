"""이슈 #11: 공통비 배부와 원장 대사."""
import pytest

from app import alloc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _pool(conn, center, item, amt):
    with conn:
        conn.execute("INSERT INTO monthly_ledger VALUES ('2026-11',?,?,?)", (f"COMMON:{center}", item, amt))


def test_split_residual_goes_to_largest_fraction_then_id_order():
    # 동률(소수 잔여 모두 1/3): 남은 1원은 ID 순으로 A
    assert alloc.split(10, {"C": 1, "A": 1, "B": 1}) == {"A": 4, "B": 3, "C": 3}
    # 3 을 3:1 → A 2.25 / B 0.75: 몫 2,0 에 남은 1원은 소수 잔여가 큰 B(ID 순이었다면 A)
    assert alloc.split(3, {"A": 3, "B": 1}) == {"A": 2, "B": 1}
    # 5 를 2:3:5 → 1, 1.5, 2.5: B·C 동률이라 ID 순으로 B 가 1원을 받는다
    assert alloc.split(5, {"A": 2, "B": 3, "C": 5}) == {"A": 1, "B": 2, "C": 2}
    assert alloc.split(0, {"A": 1}) == {"A": 0}


@pytest.mark.parametrize("total,w", [(1_000_003, {"C": 3600, "D": 2900}), (7, {"A": 1, "B": 1, "C": 1, "D": 1})])
def test_split_sum_is_exact(total, w):
    assert sum(alloc.split(total, w).values()) == total


def test_split_zero_denominator_is_none():
    assert alloc.split(100, {"C": 0, "D": 0}) is None
    assert alloc.split(100, {}) is None


def test_nov_seed_reproduces_customer_opex_and_profit(conn):
    d = alloc.allocate_month(conn, "2026-11")["data"]
    got = {c: (v["opex"] // 1_000_000, v["profit"] // 1_000_000) for c, v in d["customers"].items()}
    assert got == {"A": (141, 29), "B": (106, 26), "C": (96, 14), "D": (85, -15)}
    assert d["ledger_total"] == d["allocated_total"] == 428_000_000 and d["unallocated_total"] == 0


def test_common_pool_allocated_by_target_cnt_and_reconciles(conn):
    base = alloc.allocate_month(conn, "2026-11")["data"]["customers"]
    _pool(conn, "C", "labor", 6_500_001)  # C 3600 : D 2900
    _pool(conn, "C", "other", 1_000_000)
    d = alloc.allocate_month(conn, "2026-11")["data"]
    add = {c: d["customers"][c]["opex"] - base[c]["opex"] for c in "ABCD"}
    assert add["A"] == add["B"] == 0 and add["C"] + add["D"] == 7_500_001
    assert add["C"] > add["D"]  # 건수가 많은 C 가 더 부담
    assert d["ledger_total"] == d["allocated_total"] + d["unallocated_total"] == 428_000_000 + 7_500_001


def test_pool_with_zero_denominator_is_unallocated_not_lost(conn):
    with conn:
        conn.execute("UPDATE monthly_ops SET target_cnt=0, ontime_cnt=0 WHERE center_id='C'")
    _pool(conn, "C", "labor", 1_000)
    d = alloc.allocate_month(conn, "2026-11")["data"]
    assert d["unallocated"] == {"C": {"labor": 1_000, "other": 0}}
    assert d["ledger_total"] == d["allocated_total"] + 1_000


def test_mismatch_is_reported_as_invalid(conn, monkeypatch):
    _pool(conn, "C", "labor", 1_000)
    monkeypatch.setattr(alloc, "split", lambda total, w: {k: 0 for k in w})  # 금액이 사라지는 버그를 흉내
    r = alloc.allocate_month(conn, "2026-11")
    assert r["status"] == "invalid" and "대사 불일치" in r["reason"]


def test_transport_pool_rejected_and_old_month_no_data(conn):
    _pool(conn, "C", "transport", 1_000)
    assert alloc.allocate_month(conn, "2026-11")["status"] == "invalid"
    assert alloc.allocate_month(conn, "2026-10")["status"] == "no_data"
