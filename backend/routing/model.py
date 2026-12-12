"""Pure-Python inference for the trained demo router (no sklearn at runtime).

The artifact is a JSON with standardized logistic-regression coefficients trained by
``backend/tests/eval/domain_router/train.py``. Deployment only needs math.exp.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional


def _sigmoid(value: float) -> float:
    if value >= 0:
        z = math.exp(-value)
        return 1.0 / (1.0 + z)
    z = math.exp(value)
    return z / (1.0 + z)


@dataclass(frozen=True)
class RouterModel:
    features: list[str]
    mean: list[float]
    scale: list[float]
    coef: list[float]
    intercept: float
    threshold: float
    meta: dict = field(default_factory=dict)

    def probability(self, features: Mapping[str, float]) -> float:
        total = self.intercept
        for index, name in enumerate(self.features):
            value = float(features.get(name, 0.0) or 0.0)
            scale = self.scale[index] or 1.0
            total += self.coef[index] * (value - self.mean[index]) / scale
        return _sigmoid(total)

    def contributions(self, features: Mapping[str, float]) -> list[tuple[str, float]]:
        """Standardized log-odds contribution per feature, largest |value| first."""
        items = []
        for index, name in enumerate(self.features):
            value = float(features.get(name, 0.0) or 0.0)
            scale = self.scale[index] or 1.0
            items.append((name, self.coef[index] * (value - self.mean[index]) / scale))
        items.sort(key=lambda item: abs(item[1]), reverse=True)
        return items


def load_router_model(path: str | Path) -> Optional[RouterModel]:
    model_path = Path(path)
    if not model_path.exists():
        return None
    payload = json.loads(model_path.read_text(encoding="utf-8"))
    features = list(payload["features"])
    mean = [float(value) for value in payload["scaler_mean"]]
    scale = [float(value) for value in payload["scaler_scale"]]
    coef = [float(value) for value in payload["coef"]]
    if not (len(features) == len(mean) == len(scale) == len(coef)):
        raise ValueError("router artifact has inconsistent feature/scaler/coef lengths")
    return RouterModel(
        features=features,
        mean=mean,
        scale=scale,
        coef=coef,
        intercept=float(payload["intercept"]),
        threshold=float(payload["threshold"]),
        meta=dict(payload.get("meta") or {}),
    )


__all__ = ["RouterModel", "load_router_model"]
