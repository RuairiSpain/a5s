"""Made-up responses for --demo and tests."""

from __future__ import annotations

import math
from typing import Any

_APIS = [
    {
        "name": "orders",
        "properties": {
            "displayName": "Orders",
            "path": "orders",
            "apiRevision": "2",
            "isCurrent": True,
            "subscriptionRequired": True,
        },
    },
    {
        "name": "openai",
        "properties": {
            "displayName": "OpenAI gateway",
            "path": "openai",
            "apiRevision": "1",
            "isCurrent": True,
            "subscriptionRequired": True,
        },
    },
]
_MCP = [
    {
        "name": "orders-mcp",
        "properties": {
            "displayName": "Orders MCP",
            "path": "orders-mcp",
            "type": "mcp",
            "mcpProperties": {"transportType": "streamable"},
        },
    }
]
_POLICIES = {
    "": "<policies>\n  <inbound>\n    <cors />\n  </inbound>\n</policies>",
    "apis/openai": """<policies>
  <inbound>
    <base />
    <set-backend-service backend-id="foundry-pool" />
    <llm-token-limit counter-key="@(context.Subscription.Id)" tokens-per-minute="5000" />
    <llm-emit-token-metric namespace="llm" />
    <set-header name="api-key" exists-action="override">
      <value>demo-literal-key</value>
    </set-header>
  </inbound>
</policies>""",
}
_LISTS: dict[str, list] = {
    "products": [
        {
            "name": "starter",
            "properties": {
                "displayName": "Starter",
                "state": "published",
                "subscriptionRequired": True,
            },
        }
    ],
    "backends": [
        {
            "name": "foundry-eastus",
            "properties": {
                "url": "https://aif-shop.services.ai.azure.com/openai",
                "protocol": "http",
                "circuitBreaker": {"rules": [{"name": "throttle"}]},
                "credentials": {"header": {"api-key": ["demo-secret"]}},
            },
        },
        {
            "name": "foundry-pool",
            "properties": {
                "type": "Pool",
                "pool": {"services": [{"id": "foundry-eastus", "priority": 1}]},
            },
        },
    ],
    "namedValues": [
        {"name": "backend-key", "properties": {"secret": False, "value": "demo-secret"}}
    ],
    "subscriptions": [
        {"name": "team-a", "properties": {"displayName": "Team A", "state": "active"}}
    ],
    "policyFragments": [{"name": "auth", "properties": {"description": "Token check"}}],
    "loggers": [
        {
            "name": "appinsights",
            "properties": {
                "loggerType": "applicationInsights",
                "credentials": {"key": "demo-secret"},
            },
        }
    ],
    "diagnostics": [
        {"name": "applicationinsights", "properties": {"sampling": {"percentage": 100}}}
    ],
    "gateways": [],
    "apiVersionSets": [],
    "workspaces": [],
    "certificates": [],
}
_POINTS = {"PT1H": 24, "PT6H": 28, "P1D": 30}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if "/providers/Microsoft.ApiManagement/service/" not in url:
        return None
    path = url.split("/providers/Microsoft.ApiManagement/service/", 1)[1].split("/", 1)[1]
    parts = path.split("/")
    if path == "providers/Microsoft.Insights/metrics":
        return _metrics(params)
    if path.endswith("policies/policy"):
        text = _POLICIES.get(path.removesuffix("policies/policy").rstrip("/"))
        return {"properties": {"value": text}} if text else None  # None reads as 404
    if path == "apis":
        return {"value": _MCP if "mcp" in params.get("$filter", "") else _APIS}
    if parts[0] == "apis" and parts[-1] == "operations":
        return {
            "value": [
                {
                    "name": "list",
                    "properties": {"method": "GET", "urlTemplate": "/", "displayName": "List"},
                },
                {
                    "name": "create",
                    "properties": {"method": "POST", "urlTemplate": "/", "displayName": "Create"},
                },
            ]
        }
    if parts[0] == "apis" and parts[-1] == "tools":
        return {
            "value": [
                {
                    "name": "list_orders",
                    "properties": {
                        "displayName": "list_orders",
                        "description": "List a customer's orders",
                    },
                }
            ]
        }
    if parts[0] == "products" and parts[-1] == "apis":
        return {"value": _APIS[:1]}
    if path in _LISTS:
        return {"value": _LISTS[path]}
    return None


def _metrics(params: dict) -> dict:
    field = params["aggregation"].lower()
    split = "$filter" in params
    value = []
    for name in params["metricnames"].split(","):
        series = []
        typical = {"Duration": 214, "BackendDuration": 171, "Capacity": 38}.get(name, 180)
        classes = {"2xx": 900, "4xx": 40, "5xx": 6} if split else {"": typical}
        for label, level in classes.items():
            series.append(
                {
                    "metadatavalues": [
                        {"name": {"value": "gatewayresponsecodecategory"}, "value": label}
                    ]
                    if split
                    else [],
                    "data": [
                        {field: round(level * (1 + 0.5 * math.sin(i / 3)))}
                        for i in range(_POINTS[params["interval"]])
                    ],
                }
            )
        value.append({"name": {"value": name}, "timeseries": series})
    return {"value": value}
