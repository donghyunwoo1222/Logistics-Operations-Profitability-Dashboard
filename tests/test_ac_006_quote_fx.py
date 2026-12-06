"""AC-006 (docs/AC.md): 견적과 EUR 환산. 순수 계산이라 통과해야 한다."""
import pytest

from app import calc


def test_quote_is_15_625_000_won():
    r = calc.quote_price(12_500_000, 20)
    assert r["status"] == "ok" and r["data"]["price_krw"] == 15_625_000  # 1,562.5만원


@pytest.mark.parametrize("cost,margin", [(12_500_000, 100), (12_500_000, -1), (0, 20), (None, 20)])
def test_quote_blocked_on_bad_input(cost, margin):
    assert calc.quote_price(cost, margin)["status"] == "invalid"


def test_fx_effect_plus_150_000():
    d = calc.fx_effect(2000, 1500, 1575)["data"]
    assert (d["base_krw"], d["scenario_krw"], d["effect_krw"]) == (3_000_000, 3_150_000, 150_000)


@pytest.mark.parametrize("base,scenario", [(None, 1575), (1500, 0), (1500, None)])
def test_fx_blocked_on_missing_rate(base, scenario):
    assert calc.fx_effect(2000, base, scenario)["status"] == "invalid"
