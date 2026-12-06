"""calc.py 가 각 모듈 구현으로 실제 연결되는지(스텁이 남지 않았는지) 확인. 인자명 충돌 버그 재발 방지."""
import pytest

from app import calc
from app.db import connect, init_schema
from app.seed import seed


@pytest.fixture
def conn():
    c = connect()  # 메모리 DB: 파일 없이 CI 에서도 동일하게 실행
    init_schema(c)
    seed(c)
    yield c
    c.close()


def test_center_delay_wired(conn):
    d = calc.get_center_delay(conn, "2026-11", "C")["data"]
    assert (d["delay_count"], d["gap_to_target"]) == (615, 420)


def test_scenarios_wired_and_independent(conn):
    r = calc.compare_scenarios(conn, "2026-11", "C", [
        {"name": "A", "extra_on_time": 450, "monthly_cost_krw": 3_600_000},
        {"name": "B", "extra_on_time": 350, "monthly_cost_krw": 1_500_000}])["data"]["results"]
    assert [(x["projected_on_time"], x["meets_target"]) for x in r] == [(6335, True), (6235, False)]


def test_settlement_and_severity_wired(conn):
    assert calc.reconcile_settlement(conn, "2026-11")["status"] == "ok"
    assert callable(calc.classify_delay) and callable(calc.severity)
