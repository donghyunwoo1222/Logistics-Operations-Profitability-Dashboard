"""개요의 '오늘 검토할 일': 여러 화면의 판정을 calc 결과에서 모아 우선순위(돈 → 고객 손익 → 서비스 → 재고) 순으로 보인다."""
import pytest

from app import calc, db, seed


@pytest.fixture()
def conn():
    c = db.connect(":memory:")
    db.init_schema(c)
    seed.seed(c)
    return c


def test_november_items_in_priority_order(conn):
    r = calc.get_action_items(conn, "2026-11")
    assert r["status"] == "ok"
    items = r["data"]["items"]
    assert [i["kind"] for i in items] == ["settlement_review", "loss_customer", "ontime_miss", "inventory", "inventory"]
    s, loss, ot = items[0], items[1], items[2]
    assert (s["count"], s["queued"], s["mismatch"], s["held"]) == (9, 9, 2, 7)
    assert (loss["customer"], loss["profit"], loss["profit_per_order"]) == ("D", -15_000_000, -5172)
    assert (ot["center"], ot["on_time"], ot["total"], ot["gap_to_target"]) == ("C", 5885, 6500, 420)
    assert [(i["customer"], i["status"]) for i in items[3:]] == [("C", "보충 검토"), ("B", "과잉 재고 검토")]
    assert items[3]["assumed"] is True  # 재고 판정은 가정 데이터라는 표시가 화면까지 간다


def test_sources_say_what_is_confirmed_and_what_is_missing(conn):
    src = calc.get_action_items(conn, "2026-11")["data"]["sources"]
    assert src == {"ledger": "customer", "ops": True, "settlement": True, "inventory_assumed": True}
    oct_ = calc.get_action_items(conn, "2026-10")["data"]
    assert oct_["sources"]["ledger"] == "total_only" and oct_["sources"]["ops"] is False
    assert {i["kind"] for i in oct_["items"]} <= {"inventory", "settlement_review"}  # 고객·센터 판정은 자료가 없어 만들지 않는다
    assert any("고객·센터" in u for u in oct_["unavailable"])


def test_settlement_item_counts_only_undecided_rows(conn):
    from app import review_queue
    line = review_queue.build_queue(conn, "2026-11")["data"]["items"][0]["line_id"]
    assert review_queue.decide(conn, "2026-11", line, "approve", "검토자", "계약서 확인")["status"] == "ok"
    s = calc.get_action_items(conn, "2026-11")["data"]["items"][0]
    assert (s["count"], s["queued"]) == (8, 9)  # 승인한 1행은 미결에서 빠진다


def test_action_list_stays_when_filter_scope_has_no_profit_data():
    from tests._ui import app_at, md
    at = app_at("overview", month="2026-10", center="C")  # 손익은 자료 없음, 회사 전체 검토 목록은 그대로
    assert "2026-10 검토할 일" in md(at)


def test_overview_sees_approvals_made_on_settlement_page():
    """정산 화면에서 승인한 행은 같은 세션의 개요 목록에서도 미결에서 빠진다."""
    from tests._ui import app_at, md
    at = app_at("settlement")
    from app import review_queue, ui_settlement
    c = ui_settlement.db.connect()
    c.deserialize(at.session_state[ui_settlement.KEY])
    line = review_queue.build_queue(c, "2026-11")["data"]["items"][0]["line_id"]
    review_queue.decide(c, "2026-11", line, "approve", "검토자", "계약서 확인")
    at.session_state[ui_settlement.KEY] = c.serialize()
    at.switch_page("views/overview.py").run()
    assert "미결 8행" in md(at)


def test_bad_month(conn):
    assert calc.get_action_items(conn, "2026-13")["status"] == "invalid"
    assert calc.get_action_items(conn, "2026-01")["status"] == "no_data"


def test_overview_shows_action_list_with_links():
    from tests._ui import app_at, md
    at = app_at("overview")
    text = md(at)
    assert "2026-11 검토할 일" in text and "검토 대상 9행" in text and "고객 D" in text and "보충 검토" in text
