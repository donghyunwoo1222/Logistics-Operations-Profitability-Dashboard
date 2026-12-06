"""AC-004 (docs/AC.md): 비용 절감 시뮬레이터. 순수 계산이라 통과해야 한다."""
import copy

from app import calc

BASE = {"revenue": 482_000_000, "labor": 150_000_000, "transport": 180_000_000,
        "other": 98_000_000, "operating_profit": 54_000_000}


def test_10_5_0_percent():
    r = calc.simulate_savings({"labor": 10, "transport": 5, "other": 0}, BASE)
    d = r["data"]
    assert r["status"] == "ok"
    assert (d["monthly_saving"], d["annual_saving"], d["profit_after"]) == (24_000_000, 288_000_000, 78_000_000)
    assert round(d["margin_after"] * 100, 1) == 16.2


def test_reset_gives_zero_saving_and_original_profit():
    d = calc.simulate_savings({"labor": 0, "transport": 0, "other": 0}, BASE)["data"]
    assert d["monthly_saving"] == 0 and d["profit_after"] == 54_000_000


def test_boundaries_allowed_out_of_range_rejected():
    assert calc.simulate_savings({"labor": 20, "transport": 0, "other": 0}, BASE)["status"] == "ok"
    for bad in (-1, 21):
        r = calc.simulate_savings({"labor": bad, "transport": 0, "other": 0}, BASE)
        assert r["status"] == "invalid" and r["data"] is None


def test_base_is_not_modified():
    before = copy.deepcopy(BASE)
    calc.simulate_savings({"labor": 10, "transport": 5, "other": 0}, BASE)
    assert BASE == before
