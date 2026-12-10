import pytest

from jk import prices

RATES = {"input": 2e-6, "output": 1e-5, "read": 2e-7, "write": 2.5e-6}


def test_candidates_map_each_agents_model_names():
    assert "anthropic/claude-sonnet-5.5" in prices.candidates("claude-sonnet-5-5[1m]")
    assert prices.candidates("openrouter/z-ai/glm-5.3-flash:low")[1] == "z-ai/glm-5.3-flash"
    assert "openai/gpt-5.6-sol" in prices.candidates("gpt-5.6-sol")


def test_rates_fall_back_when_the_catalogue_has_no_cache_rates():
    r = prices.rates("z-ai/glm-5.3", {"z-ai/glm-5.3": {"prompt": "1e-6", "completion": "2e-6"}})
    assert r == pytest.approx({"input": 1e-6, "output": 2e-6, "read": 1e-6, "write": 1e-6})
    assert prices.rates("nope", {}) is None and prices.rates(None, {}) is None


def test_a_bigger_context_costs_more_on_every_turn():
    small, big = prices.session(10_000, RATES), prices.session(20_000, RATES)
    # 10k more tokens: written once, then read on each of the 100 turns
    assert abs(big - small - 10_000 * (RATES["write"] + prices.TURNS * RATES["read"])) < 1e-9
