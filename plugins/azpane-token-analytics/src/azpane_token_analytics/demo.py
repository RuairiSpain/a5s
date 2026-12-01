"""Made-up metrics for --demo and tests."""

from __future__ import annotations

import math
from typing import Any

_DEPLOYMENTS = {"chat": 1.0, "reason": 0.35, "embed": 0.6}
_BASE = {
    "InputTokens": 42_000,
    "OutputTokens": 9_500,
    "TotalTokens": 51_500,
    "ModelRequests": 60,
    "cacheReadInputTokens": 6_000,
    "FoundryModelEstimatedCost": 0.42,
    "TimeToResponse": 820,
    "TimeToLastByte": 2_400,
    "TokensPerSecond": 74,
    "ModelAvailabilityRate": 99.8,
}
_POINTS = {"PT1H": 24, "PT6H": 28, "P1D": 30}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if "Microsoft.CognitiveServices" not in url or not url.endswith("Microsoft.Insights/metrics"):
        return None
    field = params["aggregation"].lower()
    split = "$filter" in params
    codes = {"200": 0.96, "429": 0.04} if "StatusCode" in params.get("$filter", "") else {"": 1.0}
    value = []
    for name in params["metricnames"].split(","):
        series = []
        for deployment, weight in (_DEPLOYMENTS if split else {"": 1.95}).items():
            for code, part in codes.items():
                labels = [("modeldeploymentname", deployment)] if split else []
                if code:
                    labels.append(("statuscode", code))
                level = _BASE.get(name, 0)
                if field == "total":
                    level *= weight * part
                wave = 0 if name == "ModelAvailabilityRate" else 0.6
                digits = 3 if name == "FoundryModelEstimatedCost" else 0
                series.append(
                    {
                        "metadatavalues": [{"name": {"value": k}, "value": v} for k, v in labels],
                        "data": [
                            {field: round(level * (1 + wave * math.sin(i / 3 + weight)), digits)}
                            for i in range(_POINTS[params["interval"]])
                        ],
                    }
                )
        value.append({"name": {"value": name}, "timeseries": series})
    return {"value": value}
