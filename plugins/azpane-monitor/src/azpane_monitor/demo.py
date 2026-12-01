"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.OperationalInsights/workspaces",
        "log-shop",
        properties={
            "customerId": "demo-workspace-id",
            "sku": {"name": "PerGB2018"},
            "retentionInDays": 30,
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.Insights/components",
        "appi-shop",
        kind="web",
        properties={
            "AppId": "demo-app-id",
            "RetentionInDays": 90,
            "IngestionMode": "LogAnalytics",
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.Insights/actiongroups",
        "ag-oncall",
        properties={
            "enabled": True,
            "emailReceivers": [{"name": "oncall", "emailAddress": "oncall@example.com"}],
            "webhookReceivers": [
                {"name": "chat", "serviceUri": "https://example.com/hook?code=demo-secret"}
            ],
        },
    ),
]

_WORKSPACE: dict[str, Any] = {
    "workspaces/tables": [
        {
            "name": "AzureActivity",
            "properties": {"plan": "Analytics", "retentionInDays": 90},
        },
        {"name": "AppRequests", "properties": {"plan": "Analytics", "retentionInDays": 90}},
    ],
    "workspaces/savedSearches": [
        {
            "name": "errors",
            "properties": {
                "displayName": "Errors",
                "category": "Ops",
                "query": "AzureDiagnostics | where Level == 'Error'",
            },
        }
    ],
}


def _table(columns: list[str], rows: list[list]) -> dict:
    return {
        "tables": [
            {"name": "PrimaryResult", "columns": [{"name": c} for c in columns], "rows": rows}
        ]
    }


def _graph(query: str) -> dict | None:
    if "alertsmanagementresources" in query:
        return {"data": [{"name": "High CPU", "severity": "Sev2", "condition": "Fired"}]}
    if query.startswith("resources\n| summarize count_ = count() by type"):
        return {"data": [{"type": "microsoft.storage/storageaccounts", "count_": 3}]}
    markers = (
        "healthresources",
        "servicehealthresources",
        "advisorresources",
        "authorizationresources",
        "resourcechanges",
        "'microsoft.insights/",
        "summarize count_ = count() by location",
        "isnull(tags)",
        "publicNetworkAccess) =~ 'Enabled'",
    )
    return {"data": []} if any(m in query for m in markers) else None


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        return _graph(str(body))
    if "api.loganalytics.io/v1/workspaces/" in url:
        return _table(["DataType", "GB"], [["AppTraces", 4.2], ["AzureDiagnostics", 1.1]])
    if "api.applicationinsights.io/v1/apps/" in url:
        return _table(
            ["operation_Name", "count", "failed", "p95"],
            [["GET /basket", 1204, 3, 88.4], ["POST /checkout", 311, 9, 420.0]],
        )
    if url.endswith("/providers/Microsoft.Insights/metricDefinitions"):
        return {
            "value": [
                {
                    "name": {"value": name, "localizedValue": name},
                    "unit": "Count",
                    "primaryAggregationType": "Total",
                }
                for name in ("Transactions", "Requests")
            ]
        }
    if url.endswith("/providers/Microsoft.Insights/diagnosticSettings"):
        return {
            "value": [
                {
                    "name": "to-workspace",
                    "properties": {
                        "workspaceId": "/x/workspaces/log-shop",
                        "logs": [{"categoryGroup": "allLogs", "enabled": True}],
                    },
                }
            ]
        }
    if url.endswith("/eventtypes/management/values"):
        return {
            "value": [
                {
                    "eventTimestamp": "2026-11-30T09:12:00Z",
                    "operationName": {"localizedValue": "Update storage account"},
                    "status": {"localizedValue": "Succeeded"},
                    "level": "Informational",
                    "caller": "demo@contoso.com",
                }
            ]
        }
    if url.endswith("/providers/Microsoft.AlertsManagement/alerts"):
        return {"value": []}
    if url.endswith("/availabilityStatuses/current"):
        return {"properties": {"availabilityState": "Available"}}
    for provider in ("Microsoft.OperationalInsights", "Microsoft.Insights", "Microsoft.Monitor"):
        found = arm_children(url, provider, _WORKSPACE)
        if found is not None:
            return found
    return None
