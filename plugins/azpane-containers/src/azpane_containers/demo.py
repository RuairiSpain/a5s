"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

_ENV = (
    "/subscriptions/sub-apps/resourceGroups/rg-web/providers/Microsoft.App/"
    "managedEnvironments/cae-shop"
)

REGISTRIES = [
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.ContainerRegistry/registries",
        "crshop",
        sku={"name": "Premium"},
        properties={
            "loginServer": "crshop.azurecr.io",
            "adminUserEnabled": False,
            "publicNetworkAccess": "Enabled",
        },
    )
]

APPS = [
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.App/containerApps",
        "ca-orders",
        properties={
            "environmentId": _ENV,
            "runningStatus": "Running",
            "latestRevisionName": "ca-orders--r2",
            "configuration": {
                "ingress": {"fqdn": "ca-orders.example.io", "external": True, "targetPort": 8080},
                "secrets": [{"name": "db"}],
            },
            "template": {
                "containers": [
                    {
                        "name": "api",
                        "image": "crshop.azurecr.io/orders:1.4",
                        "env": [{"name": "API_KEY", "value": "demo-secret"}],
                        "resources": {"cpu": 0.5, "memory": "1Gi"},
                    }
                ],
                "scale": {"minReplicas": 1, "maxReplicas": 5},
            },
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.App/managedEnvironments",
        "cae-shop",
        properties={
            "defaultDomain": "example.io",
            "appLogsConfiguration": {
                "destination": "log-analytics",
                "logAnalyticsConfiguration": {"customerId": "demo-workspace-id"},
            },
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.App/jobs",
        "job-nightly",
        properties={
            "environmentId": _ENV,
            "configuration": {"triggerType": "Schedule"},
        },
    ),
]

_CHILDREN: dict[str, Any] = {
    "containerApps/revisions": [
        {
            "name": "ca-orders--r2",
            "properties": {
                "active": True,
                "trafficWeight": 100,
                "replicas": 2,
                "healthState": "Healthy",
                "runningState": "Running",
            },
        }
    ],
    "containerApps/revisions/ca-orders--r2/replicas": [
        {
            "name": "ca-orders--r2-abc",
            "properties": {"runningState": "Running", "containers": [{"restartCount": 1}]},
        }
    ],
    "jobs/executions": [{"name": "job-nightly-001", "properties": {"status": "Succeeded"}}],
}

_REGISTRY_CHILDREN: dict[str, Any] = {
    "registries/replications": [
        {"name": "northeurope", "location": "northeurope", "properties": {}}
    ],
    "registries/listUsages": [
        {"name": "Size", "currentValue": 1073741824, "limit": 536870912000, "unit": "Bytes"}
    ],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        query = str(body)
        if "'microsoft.app/" in query or "'microsoft.containerregistry/" in query:
            return {"data": []}
        return None
    if ".azurecr.io/acr/v1/" in url:
        if url.endswith("/_catalog"):
            return {"repositories": ["orders", "web/frontend"]}
        if url.endswith("/_tags"):
            return {
                "tags": [{"name": "1.4", "digest": "sha256:ab12", "lastUpdateTime": "2026-11-29"}]
            }
        if url.endswith("/_manifests"):
            return {
                "manifests": [
                    {"digest": "sha256:ab12", "tags": ["1.4"], "os": "linux", "imageSize": 73400320}
                ]
            }
    # Only Container Apps log tables. Other log queries belong to Monitor.
    if "api.loganalytics.io/v1/workspaces/" in url and "ContainerApp" in str(body):
        return {
            "tables": [
                {
                    "columns": [{"name": "TimeGenerated"}, {"name": "Log_s"}],
                    "rows": [["2026-11-30T09:00:00Z", "listening on :8080"]],
                }
            ]
        }
    for provider, found in (
        ("Microsoft.App", _CHILDREN),
        ("Microsoft.ContainerRegistry", _REGISTRY_CHILDREN),
    ):
        result = arm_children(url, provider, found)
        if result is not None:
            return result
    return None
