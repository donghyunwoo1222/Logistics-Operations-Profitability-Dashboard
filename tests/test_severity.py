"""이슈 #23 / AX-AC-3 심각도·에스컬레이션·통지문 초안."""
import hashlib

import pytest

from app import db, seed, severity as sv


def _s(minutes=10, sla="standard", fin=0, cause="picking_wait"):
    return sv.severity({"cause": cause, "delay_minutes": minutes, "customer_sla": sla, "financial_krw": fin})


@pytest.fixture(scope="module")
def conn():
    c = db.connect()
    db.init_schema(c)
    seed.seed(c)
    return c


@pytest.fixture(scope="module")
def result(conn):
    r = sv.process_center_delays(conn, "2026-11", "C")
    assert r["status"] == "ok"
    return r["data"]


def test_level_is_max_of_three_axes():
    d = _s(minutes=10, sla="standard", fin=0)["data"]
    assert d["axes"] == {"financial": 1, "customer": 1, "time": 1} and d["level"] == 1
    d = _s(minutes=10, sla="penalty", fin=0)["data"]
    assert d["axes"]["customer"] == 3 and d["level"] == 3 and d["drivers"] == ["customer"]
    d = _s(minutes=10, sla="standard", fin=500_000)["data"]
    assert d["level"] == 4 and d["drivers"] == ["financial"]
    d = _s(minutes=400, sla="sla", fin=0)["data"]
    assert d["axes"] == {"financial": 1, "customer": 2, "time": 4} and d["level"] == 4
    d = _s(minutes=1440, sla="penalty", fin=2_000_000)["data"]
    assert d["level"] == 5 and set(d["drivers"]) == {"financial", "time"}


@pytest.mark.parametrize("minutes,level", [(0, 1), (59, 1), (60, 2), (179, 2), (180, 3), (359, 3), (360, 4), (1439, 4), (1440, 5)])
def test_time_axis_boundaries(minutes, level):
    assert _s(minutes=minutes)["data"]["axes"]["time"] == level


@pytest.mark.parametrize("krw,level", [(0, 1), (49_999, 1), (50_000, 2), (149_999, 2), (150_000, 3), (499_999, 3),
                                       (500_000, 4), (1_999_999, 4), (2_000_000, 5)])
def test_financial_axis_boundaries(krw, level):
    assert _s(fin=krw)["data"]["axes"]["financial"] == level


def test_deterministic():
    assert _s(200, "sla", 70_000) == _s(200, "sla", 70_000)


@pytest.mark.parametrize("bad", [{"delay_minutes": -1}, {"delay_minutes": 1.5}, {"financial_krw": -5}, {"customer_sla": "vip"},
                                 {"cause": "weather"}, {"delay_minutes": True}])
def test_invalid_inputs(bad):
    base = {"cause": "picking_wait", "delay_minutes": 10, "customer_sla": "sla", "financial_krw": 0}
    assert sv.severity({**base, **bad})["status"] == "invalid"
    assert sv.severity(None)["status"] == "invalid"


def test_escalation_targets():
    assert _s(10)["data"]["escalation_to"] == ["담당자"]
    assert _s(200)["data"]["escalation_to"] == ["담당자", "센터장"]
    assert _s(400)["data"]["escalation_to"] == ["담당자", "센터장", "영업"]


def test_every_delay_gets_cause_severity_notice(result):
    items = result["items"]
    assert len(items) == 615 and result["summary"]["delay_count"] == 615
    assert all(i["cause"] and i["severity"] and i["notice"] and i["escalation_to"] for i in items)
    assert sum(result["summary"]["by_level"].values()) == 615
    for i in items:
        assert i["severity"]["level"] == max(i["severity"]["axes"].values())


def test_notice_states_facts_and_no_unconfirmed_cause_or_promise(result):
    banned = ["적자", "손실", "손익", "보상", "배상", "재발", "약속", "반드시", "보장", "책임"]
    for i in result["items"]:
        n = i["notice"]
        assert i["order_id"] in n and f"마감 후 {i['delay_minutes']}분" in n and i["cutoff_ts"] in n and i["actual_ship_ts"] in n
        assert not any(w in n for w in banned), n
        if i["cause"] == "unknown":
            assert "확인 중" in n and "피킹" not in n and "포장" not in n and "배차" not in n
            assert i["needs_review"]
        else:
            assert "확인 중" not in n
    assert sum(1 for i in result["items"] if i["cause"] == "unknown") == 80


def test_metrics_for_ax5_and_db_unchanged(conn):
    h = hashlib.sha256("".join(conn.iterdump()).encode()).hexdigest()
    r = sv.process_center_delays(conn, "2026-11", "C")["data"]
    assert r["metrics"]["processed"] == 615 and r["metrics"]["elapsed_seconds"] >= 0
    assert hashlib.sha256("".join(conn.iterdump()).encode()).hexdigest() == h


def test_no_data(conn):
    assert sv.process_center_delays(conn, "2026-10", "C")["status"] == "no_data"
