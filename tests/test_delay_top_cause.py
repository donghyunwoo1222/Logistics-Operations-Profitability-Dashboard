"""get_center_delay 의 top_cause / tied / unknown_count: 원인 순위는 calc 가 정하고 UI 는 읽기만 한다."""
import pytest

from app import calc, db, delay, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def _with_causes(monkeypatch, conn, counts):
    """원인 분류만 바꿔 경계 사례를 만든다: 모든 주문을 지연으로 보고 counts 순서대로 원인을 배정."""
    seq = iter([c for c, n in counts.items() for _ in range(n)])
    monkeypatch.setattr(delay, "_cause", lambda p, s: next(seq))
    monkeypatch.setattr(delay, "is_delayed", lambda a, b: True)
    return delay.get_center_delay(conn, "2026-11", "C")["data"]


def _total(conn):
    return delay.get_center_delay(conn, "2026-11", "C")["data"]["total"]


def test_nov_c_normal_case(conn):
    d = calc.get_center_delay(conn, "2026-11", "C")["data"]
    assert d["top_cause"] == {"cause": "picking_wait", "count": 240}
    assert d["tied"] == [] and d["unknown_count"] == 80
    assert sum(c["count"] for c in d["causes"]) == d["delay_count"] == 615


def test_all_unknown(monkeypatch, conn):
    n = _total(conn)
    d = _with_causes(monkeypatch, conn, {"unknown": n})
    assert d["top_cause"] is None and d["tied"] == [] and d["unknown_count"] == n


def test_zero_count_buckets_never_win(monkeypatch, conn):
    n = _total(conn)
    d = _with_causes(monkeypatch, conn, {"packing_wait": 3, "unknown": n - 3})
    assert d["top_cause"] == {"cause": "packing_wait", "count": 3} and d["tied"] == []


def test_tie_is_reported(monkeypatch, conn):
    n = _total(conn)
    d = _with_causes(monkeypatch, conn, {"picking_wait": 5, "packing_wait": 5, "dispatch_delay": 2, "unknown": n - 12})
    assert d["tied"] == ["picking_wait", "packing_wait"] and d["top_cause"]["count"] == 5
    assert d["unknown_count"] == n - 12


def test_no_delay(monkeypatch, conn):
    monkeypatch.setattr(delay, "is_delayed", lambda a, b: False)
    d = delay.get_center_delay(conn, "2026-11", "C")["data"]
    assert d["delay_count"] == 0 and d["top_cause"] is None and d["tied"] == [] and d["unknown_count"] == 0
