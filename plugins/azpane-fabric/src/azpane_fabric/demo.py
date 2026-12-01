"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-data",
        "Microsoft.Fabric/capacities",
        "fabshop",
        sku={"name": "F8", "tier": "Fabric"},
        properties={"state": "Active", "provisioningState": "Succeeded"},
    )
]
_BASE = "https://api.fabric.microsoft.com/v1/"

_DATA: dict[str, dict[str, Any]] = {
    "workspaces": {
        "value": [
            {"id": "w1", "displayName": "Sales analytics", "type": "Workspace", "capacityId": "c1"}
        ]
    },
    "capacities": {
        "value": [
            {"id": "c1", "displayName": "fabshop", "sku": "F8", "state": "Active"},
        ]
    },
    "workspaces/w1/items": {
        "value": [
            {"id": "i1", "displayName": "bronze", "type": "Lakehouse", "workspaceId": "w1"},
            {"id": "i2", "displayName": "Load orders", "type": "DataPipeline", "workspaceId": "w1"},
        ]
    },
    "workspaces/w1/roleAssignments": {
        "value": [{"principal": {"displayName": "Ada Demo"}, "role": "Admin"}]
    },
    "workspaces/w1/items/i1/jobs/instances": {
        "value": [{"id": "j1", "jobType": "TableMaintenance", "status": "Completed"}]
    },
    "workspaces/w1/lakehouses/i1/tables": {
        "data": [{"name": "orders", "type": "Managed", "format": "delta"}]
    },
    "admin/domains": {"domains": []},
    "admin/tenantsettings": {"tenantSettings": []},
    "admin/workspaces": {"workspaces": []},
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        if "'microsoft.fabric/capacities'" not in str(body):
            return None
        return {"data": [{"id": RESOURCES[0]["id"], "name": "fabshop"}]}
    if url.startswith(_BASE):
        return _DATA.get(url.removeprefix(_BASE), {"value": []})
    return arm_children(url, "Microsoft.Fabric", {})
