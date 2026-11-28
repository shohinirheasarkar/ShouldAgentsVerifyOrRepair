"""Exact P3/hedge economic boundaries and deliberately incorrect forecasts."""
from dataclasses import FrozenInstanceError
import pytest

from verify_repair.demand import DemandPrediction
from verify_repair.learned_demand import LearnedConfig
from verify_repair.policies.accumulated_threshold import AccumulatedThreshold
from verify_repair.policies.base import StaleAccessContext
from verify_repair.policies.learned_threshold import LearnedThreshold


class Predictor:
    config = LearnedConfig()
    def snapshot(self):
        return {"model_id": "fake"}


def decision(policy, expected, confident=True, count=0, verify=1, repair=5):
    prediction = None if expected is None else DemandPrediction(expected, confident)
    return policy.on_stale_access("Alice", "where", context=StaleAccessContext(count, verify, repair, prediction))


def test_low_forecasts_can_delay_p3_beyond_p1_but_hedge_preserves_deadline():
    p3, hedge = LearnedThreshold(Predictor()), LearnedThreshold(Predictor(), hedged=True)
    assert decision(p3, 0, count=100) == "VERIFY"
    assert decision(hedge, 0, count=4) == "REPAIR"
    assert decision(p3, 100, confident=False) == "REPAIR"
    assert decision(hedge, 100, confident=False) == "VERIFY"
    assert decision(hedge, 100, confident=True) == "REPAIR"
    assert decision(p3, None, count=4) == decision(hedge, None, count=4) == "REPAIR"
    assert decision(p3, None) == decision(hedge, None) == "VERIFY"


def test_explicit_trust_margin_boundaries_and_policy_metadata():
    hedge = LearnedThreshold(Predictor(), hedged=True, trust_margin=2)
    assert decision(hedge, 8.999999999) == "VERIFY"
    assert decision(hedge, 9) == "REPAIR"
    assert decision(hedge, 0, count=4) == "REPAIR"
    assert hedge.name == "p3-hedged" and LearnedThreshold(Predictor()).name == "p3"
    assert hedge.learned_predictor is hedge.predictor
    assert hedge.learned_config == Predictor.config
    assert hedge.snapshot() == {"predictor": {"model_id": "fake"}, "hedged": True, "trust_margin": 2}
    assert hedge.on_correction(["Alice"]) == hedge.on_maintenance_tick([]) == []
    assert hedge.refresh_interval_events is None
    with pytest.raises(FrozenInstanceError):
        hedge.trust_margin = 1


@pytest.mark.parametrize("hedged", [False, True])
@pytest.mark.parametrize("verify,repair,expected,action", [
    (0, 5, 1e300, "VERIFY"), (0, 0, 0, "REPAIR"), (1, 0, 0, "REPAIR"),
    (.1, .3, 2, "REPAIR"), (.1, .30000000000000004, 2, "VERIFY"),
    (1e-300, 1e300, 1e300, "VERIFY"), (1e300, 1e-300, 0, "REPAIR"),
])
def test_exact_costs_extremes_and_free_cost_rules(hedged, verify, repair, expected, action):
    policy = LearnedThreshold(Predictor(), hedged=hedged)
    assert decision(policy, expected, verify=verify, repair=repair) == action


@pytest.mark.parametrize("hedged", [False, True])
def test_missing_prediction_is_exact_p1_for_every_count(hedged):
    policy = LearnedThreshold(Predictor(), hedged=hedged)
    for count in range(15):
        context = StaleAccessContext(count, .1, .30000000000000004)
        assert policy.on_stale_access("x", "q", context=context) == AccumulatedThreshold().on_stale_access("x", "q", context=context)


def test_invalid_policy_settings_and_context():
    for kwargs in ({"predictor": None}, {"predictor": Predictor(), "hedged": 1},
                   *({"predictor": Predictor(), "trust_margin": value}
                     for value in (True, 0, -1, float("nan"), float("inf")))):
        with pytest.raises(ValueError):
            LearnedThreshold(**kwargs)
    with pytest.raises(ValueError, match="context"):
        LearnedThreshold(Predictor()).on_stale_access("x", "q")
    for context in (StaleAccessContext(-1, 1, 5), StaleAccessContext(0, float("nan"), 5)):
        with pytest.raises(ValueError):
            LearnedThreshold(Predictor()).on_stale_access("x", "q", context=context)
