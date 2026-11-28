"""P3 and P3-Hedged: storage-free decisions from causal learned forecasts.

P3 trusts every available numeric forecast. The hedge requires recent observed
reuse and a configurable savings margin, and retains P1's switching deadline.
These rules give empirical robustness, not a general competitive bound.
"""
from dataclasses import dataclass
from fractions import Fraction
from math import isfinite

from verify_repair.learned_demand import LearnedConfig
from verify_repair.policies.accumulated_threshold import AccumulatedThreshold
from verify_repair.policies.base import MaintenanceAction, StaleAccessContext


@dataclass(frozen=True)
class LearnedThreshold(AccumulatedThreshold):
    predictor: object
    hedged: bool = False
    trust_margin: float | None = None

    def __post_init__(self) -> None:
        if not isinstance(getattr(self.predictor, "config", None), LearnedConfig):
            raise ValueError("P3 requires a predictor with a LearnedConfig")
        if type(self.hedged) is not bool:
            raise ValueError("hedged must be boolean")
        margin = self.predictor.config.trust_margin if self.trust_margin is None else self.trust_margin
        if isinstance(margin, bool) or not isinstance(margin, (int, float)) or not isfinite(margin) or margin <= 0:
            raise ValueError("trust_margin must be finite and positive")
        object.__setattr__(self, "trust_margin", margin)

    @property
    def name(self) -> str:
        return "p3-hedged" if self.hedged else "p3"

    @property
    def learned_predictor(self):
        return self.predictor

    @property
    def learned_config(self) -> LearnedConfig:
        return self.predictor.config

    def snapshot(self) -> dict:
        return {"predictor": self.predictor.snapshot(), "hedged": self.hedged,
                "trust_margin": self.trust_margin}

    def on_stale_access(self, summary_id: str, query: str, *,
                        context: StaleAccessContext | None = None) -> MaintenanceAction:
        if context is None:
            raise ValueError("P3 requires a stale-access context")
        fallback = super().on_stale_access(summary_id, query, context=context)
        # Preserve P1's exact free-cost conventions under either policy.
        if context.verify_cost_units == 0 or context.repair_cost_units == 0:
            return fallback
        prediction = context.demand_prediction
        if prediction is None:
            return fallback
        if self.hedged and (fallback == MaintenanceAction.REPAIR or not prediction.confident):
            return fallback
        forecast_cost = (1 + Fraction(str(prediction.expected_accesses))) * Fraction(str(context.verify_cost_units))
        repair_cost = Fraction(str(context.repair_cost_units))
        if self.hedged:
            repair_cost *= Fraction(str(self.trust_margin))
        return MaintenanceAction.REPAIR if forecast_cost >= repair_cost else MaintenanceAction.VERIFY
