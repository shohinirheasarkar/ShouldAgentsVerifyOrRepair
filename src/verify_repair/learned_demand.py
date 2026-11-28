"""Causal P3 features and a hash-verified, optional XGBoost demand model.

The simulator supplies completed-access history and event-time changes. Future
trace events, group labels, and realized future costs are never accepted here.
Training is separate; loading a model requires the optional learned extra.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from math import isfinite, log
from pathlib import Path

from verify_repair.demand import DemandPrediction, decayed_count
from verify_repair.memory.access import AccessHistoryStore
from verify_repair.models import SummaryNotFound, parse, stamp, utc

FEATURE_SCHEMA = "p3-features-v1"
MODEL_FORMAT = "p3-model-v1"
CHANGE_TYPES = ("CORRECTION", "UPDATE", "RETRACTION", "TEMPORARY_EXCEPTION", "EXPIRY")
FEATURE_NAMES = (
    "total_accesses", "decayed_accesses", "access_rate_per_second", "recency_seconds", "accesses_since_change",
    "changes_seen", "seconds_since_change",
    *(f"change_type_{kind.lower()}" for kind in CHANGE_TYPES),
    "fact_count", "parent_count", "child_count", "summary_chars", "verify_cost",
    "repair_cost", "budget_enabled", "budget_remaining", "budget_capacity",
    "budget_window_seconds",
)


@dataclass(frozen=True)
class LearnedConfig:
    """Versioned forecast horizon and explicit hedge confidence settings."""

    horizon_seconds: float = 3600.0
    half_life_seconds: float = 3600.0
    min_accesses: int = 3
    min_episode_accesses: int = 2
    trust_margin: float = 1.0

    def __post_init__(self) -> None:
        for name in ("horizon_seconds", "half_life_seconds", "trust_margin"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value) or value <= 0:
                raise ValueError(f"{name} must be finite and positive")
        for name in ("min_accesses", "min_episode_accesses"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")


def _elapsed(at_time: datetime, previous: datetime | None, name: str) -> float:
    if previous is None:
        return -1.0
    seconds = (utc(at_time) - utc(previous)).total_seconds()
    if seconds < 0:
        raise ValueError(f"{name} timestamps must not move backwards")
    return seconds


class LearnedFeatureStore:
    """Read prior-only numeric features; callers own the enclosing transaction."""

    def __init__(self, db: sqlite3.Connection, config: LearnedConfig):
        if not isinstance(config, LearnedConfig):
            raise ValueError("learned features require a LearnedConfig")
        self.db, self.config = db, config
        self.access_history = AccessHistoryStore(db, config.half_life_seconds)

    def _row(self, summary_id: str):
        if self.db.execute("SELECT 1 FROM summaries WHERE summary_id=?", (summary_id,)).fetchone() is None:
            raise SummaryNotFound(summary_id)
        return self.db.execute("SELECT * FROM summary_learned_history WHERE summary_id=?", (summary_id,)).fetchone()

    def features(self, summary_id: str, at_time: datetime, verify_cost: float,
                 repair_cost: float, budget_state=None) -> dict[str, float]:
        """Build features before observing the current retrieved-summary access."""
        now = utc(at_time)
        row = self._row(summary_id)
        history = self.access_history.get(summary_id)
        decay = decayed_count(history, now, self.config.half_life_seconds)
        change_at = parse(row["last_change_at"]) if row else None
        kind = row["last_change_type"] if row else None
        remaining = budget_state.remaining if budget_state is not None else 0.0
        # BudgetState accepts an EPSILON-sized float residue at exact fits.
        # The usable-resource feature is zero after such a reservation.
        if remaining < 0:
            from verify_repair.simulator.budget import EPSILON
            if remaining >= -EPSILON:
                remaining = 0.0
        result = {
            "total_accesses": float(history.total_accesses),
            "decayed_accesses": decay,
            "access_rate_per_second": decay * log(2) / self.config.half_life_seconds,
            "recency_seconds": _elapsed(now, history.last_access_at, "access"),
            "accesses_since_change": float(row["accesses_since_change"] if row else 0),
            "changes_seen": float(row["changes_seen"] if row else 0),
            "seconds_since_change": _elapsed(now, change_at, "change"),
            **{f"change_type_{value.lower()}": float(kind == value) for value in CHANGE_TYPES},
            "fact_count": float(self.db.execute("SELECT count(*) FROM summary_slots WHERE summary_id=?", (summary_id,)).fetchone()[0]),
            "parent_count": float(self.db.execute("SELECT count(*) FROM summary_dependencies WHERE child_summary_id=?", (summary_id,)).fetchone()[0]),
            "child_count": float(self.db.execute("SELECT count(*) FROM summary_dependencies WHERE parent_summary_id=?", (summary_id,)).fetchone()[0]),
            "summary_chars": float(self.db.execute("SELECT length(text) FROM summaries WHERE summary_id=?", (summary_id,)).fetchone()[0]),
            "verify_cost": verify_cost,
            "repair_cost": repair_cost,
            "budget_enabled": float(budget_state is not None),
            "budget_remaining": remaining,
            "budget_capacity": budget_state.config.units if budget_state is not None else 0.0,
            "budget_window_seconds": budget_state.config.window_seconds if budget_state is not None else 0.0,
        }
        _validate_features(result)
        return result

    def observe_access(self, summary_id: str, at_time: datetime, *, observe_history: bool = True) -> None:
        row = self._row(summary_id)
        if row:
            _elapsed(at_time, parse(row["last_change_at"]), "change")
        if observe_history:
            self.access_history.observe(summary_id, at_time)
        self.db.execute("""
            INSERT INTO summary_learned_history(summary_id, accesses_since_change, changes_seen)
            VALUES (?,1,0) ON CONFLICT(summary_id) DO UPDATE SET
            accesses_since_change=accesses_since_change+1
            """, (summary_id,))

    def observe_change(self, affected_ids, at_time: datetime, change_type) -> None:
        kind = str(change_type)
        if kind not in CHANGE_TYPES:
            raise ValueError("unsupported learned-history change type")
        now = stamp(at_time)
        # One source event can reach a summary through several DAG paths.
        for summary_id in sorted(set(affected_ids)):
            row = self._row(summary_id)
            if row:
                _elapsed(at_time, parse(row["last_change_at"]), "change")
            self.db.execute("""
                INSERT INTO summary_learned_history
                  (summary_id, accesses_since_change, changes_seen, last_change_at, last_change_type)
                VALUES (?,0,1,?,?) ON CONFLICT(summary_id) DO UPDATE SET
                  accesses_since_change=0, changes_seen=changes_seen+1,
                  last_change_at=excluded.last_change_at, last_change_type=excluded.last_change_type
                """, (summary_id, now, kind))


def _validate_features(features: dict[str, float]) -> None:
    if set(features) != set(FEATURE_NAMES):
        raise ValueError("learned features must match p3-features-v1 exactly")
    for name, value in features.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
            raise ValueError(f"feature {name} must be numeric and finite")
        missing_duration = name in {"recency_seconds", "seconds_since_change"} and value == -1
        if value < 0 and not missing_duration:
            raise ValueError(f"feature {name} is out of range")


class XGBoostDemandPredictor:
    """Optional CPU predictor loaded only after validating its saved manifest."""

    @classmethod
    def load(cls, path: str | Path) -> XGBoostDemandPredictor:
        path = Path(path)
        raw = path.read_bytes()
        def invalid_constant(value):
            raise ValueError(f"invalid JSON numeric constant {value}")
        data = json.loads(raw, parse_constant=invalid_constant)
        if not isinstance(data, dict) or data.get("format") != MODEL_FORMAT or data.get("feature_schema") != FEATURE_SCHEMA:
            raise ValueError("unsupported learned-model manifest format/schema")
        names = data.get("feature_names")
        if (not isinstance(names, list) or not names or any(type(name) is not str for name in names)
                or len(names) != len(set(names)) or not set(names) <= set(FEATURE_NAMES)):
            raise ValueError("invalid learned-model feature names")
        config = data.get("config")
        if not isinstance(config, dict) or set(config) != set(LearnedConfig.__dataclass_fields__):
            raise ValueError("invalid learned-model configuration")
        config = LearnedConfig(**config)
        filename = data.get("model_file")
        if (not isinstance(filename, str) or not filename or Path(filename).name != filename
                or filename in {".", ".."}):
            raise ValueError("model_file must be a local basename")
        model_path = path.parent / filename
        model_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
        if data.get("model_sha256") != model_hash:
            raise ValueError("learned-model checksum mismatch")
        try:
            import xgboost as xgb
        except ImportError as exc:
            raise ValueError("P3 requires the optional learned dependencies") from exc
        instance = cls()
        instance.config = config
        instance.feature_names = tuple(names)
        instance.model_id = hashlib.sha256(raw).hexdigest()
        instance.model_sha256 = model_hash
        instance.manifest_path = path.resolve()
        instance.model_path = model_path.resolve()
        instance._booster = xgb.Booster(params={"nthread": 1})
        instance._booster.load_model(str(model_path))
        if instance._booster.num_features() != len(names):
            raise ValueError("learned-model feature count disagrees with manifest")
        saved_names = instance._booster.feature_names
        if saved_names is not None and saved_names != names:
            raise ValueError("learned-model feature order disagrees with manifest")
        return instance

    def snapshot(self) -> dict:
        return {"model_id": self.model_id, "model_sha256": self.model_sha256,
                "feature_schema": FEATURE_SCHEMA, "feature_names": list(self.feature_names),
                "config": asdict(self.config)}

    def predict(self, features: dict[str, float]) -> DemandPrediction:
        _validate_features(features)
        import numpy as np
        matrix = np.asarray([[features[name] for name in self.feature_names]], dtype=np.float64)
        result = self._booster.inplace_predict(matrix)
        if result.shape != (1,):
            raise ValueError("learned model must return one demand estimate")
        expected = float(result[0])
        if not isfinite(expected):
            # Corrupt model output is an invariant violation, not usable evidence.
            raise ValueError("learned model returned a nonfinite forecast")
        confident = (features["total_accesses"] >= self.config.min_accesses
                     and features["accesses_since_change"] >= self.config.min_episode_accesses
                     and 0 <= features["recency_seconds"] <= self.config.half_life_seconds)
        return DemandPrediction(max(0.0, expected), confident)
