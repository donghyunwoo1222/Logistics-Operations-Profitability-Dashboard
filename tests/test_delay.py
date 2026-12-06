"""이슈 #19 / AC-007 지연 원인 분류와 615건 대사."""
import pytest

from app import db, delay, seed

CAUSE_CNT = {"picking_wait": 240, "packing_wait": 165, "dispatch_delay": 130, "unknown": 80}


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture(scope="module")
def data(conn):
    r = delay.get_center_delay(conn, "2026-11", "C")
    assert r["status"] == "ok"
    return r["data"]


def test_center_c_reconciles_to_615(data):
    assert (data["total"], data["on_time"], data["delay_count"]) == (6500, 5885, 615)
    assert {c["cause"]: c["count"] for c in data["causes"]} == CAUSE_CNT
    assert sum(c["count"] for c in data["causes"]) == data["delay_count"] == data["total"] - data["on_time"]


def test_target_97_needs_420_more(data):
    assert (data["target_on_time"], data["gap_to_target"], data["target_rate"]) == (6305, 420, 0.97)
    assert round(data["on_time_rate"], 3) == 0.905


def test_no_order_counted_twice(conn):
    ids = [o["order_id"] for o in delay.delayed_orders(conn, "2026-11", "C")]
    assert len(ids) == len(set(ids)) == 615


def test_customer_split_216_399(conn):
    by = {}
    for o in delay.delayed_orders(conn, "2026-11", "C"):
        by[o["customer_id"]] = by.get(o["customer_id"], 0) + 1
    assert by == {"C": 216, "D": 399}


def test_classification_matches_seed_answer_key_and_unknown_not_forced(conn):
    key = {"picking": "picking_wait", "packing": "packing_wait", "dispatch": "dispatch_delay", "unknown": "unknown"}
    rows = {r["order_id"]: r["delay_cause"] for r in conn.execute("SELECT order_id, delay_cause FROM orders WHERE center_id='C'")}
    for o in delay.delayed_orders(conn, "2026-11", "C"):
        assert o["cause"] == key[rows[o["order_id"]]]
    # 미확인 주문은 process 가 무작위로 채워져 있어도 그 공정 원인으로 넣지 않는다
    unk = [o for o in delay.delayed_orders(conn, "2026-11", "C") if o["cause_status"] == "unconfirmed"]
    assert len(unk) == 80 and {o["cause"] for o in unk} == {"unknown"}


def test_other_centers_also_reconcile(conn):
    for center, late in (("A", 240), ("B", 136)):
        d = delay.get_center_delay(conn, "2026-11", center)["data"]
        assert d["delay_count"] == late and sum(c["count"] for c in d["causes"]) == late


def test_no_data_and_invalid(conn):
    assert delay.get_center_delay(conn, "2026-10", "C")["status"] == "no_data"
    assert delay.get_center_delay(conn, "2026-11", "Z")["status"] == "no_data"
    assert delay.get_center_delay(conn, "202611", "C")["status"] == "invalid"


def test_cutoff_boundary():
    cut = "2026-11-02T12:00:00"
    assert not delay.is_delayed(cut, "2026-11-02T11:59:59")
    assert not delay.is_delayed(cut, "2026-11-02T12:00:00")  # 마감과 같은 시각은 정시
    assert delay.is_delayed(cut, "2026-11-02T12:00:01")      # 1초 뒤부터 지연
    assert delay.is_delayed(cut, None)                       # 미출고
    assert not delay.is_delayed(cut, None, cancelled=True)   # 취소는 대상 아님
    assert delay.delay_minutes(cut, "2026-11-02T12:00:01") == 1
    assert delay.delay_minutes(cut, "2026-11-02T13:00:00") == 60


@pytest.mark.parametrize("total,expected", [(6500, 6305), (100, 97), (101, 98), (1, 1)])
def test_target_on_time_ceil(total, expected):
    assert delay.target_on_time(total) == expected


def test_classify_delay_rules():
    f = lambda p, s: delay.classify_delay({"order_id": "x", "process": p, "shift": "day", "cause_status": s})
    assert f("picking", "confirmed")["data"]["cause"] == "picking_wait"
    assert f("packing", "confirmed")["data"]["cause"] == "packing_wait"
    assert f("dispatch", "confirmed")["data"]["cause"] == "dispatch_delay"
    assert f("picking", "unconfirmed")["data"]["cause"] == "unknown"
    assert f("picking", "not_delayed")["status"] == "invalid"
    assert delay.classify_delay({"process": "x", "cause_status": "confirmed"})["status"] == "invalid"
