"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-data",
        "Microsoft.Sql/servers",
        "sql-shop",
        properties={
            "fullyQualifiedDomainName": "sql-shop.database.windows.net",
            "version": "12.0",
            "state": "Ready",
            "publicNetworkAccess": "Disabled",
            "minimalTlsVersion": "1.2",
            "administrators": {"azureADOnlyAuthentication": True},
        },
    ),
    {
        **demo_resource(
            "sub-apps",
            "rg-data",
            "Microsoft.Sql/servers",
            "sql-shop/databases/orders",
            sku={"name": "GP_S_Gen5", "tier": "GeneralPurpose", "capacity": 4},
            properties={"status": "Online", "zoneRedundant": False},
        ),
        "type": "microsoft.sql/servers/databases",
        "name": "orders",
    },
]

_CHILDREN: dict[str, Any] = {
    "servers/databases": [
        {
            "name": "orders",
            "sku": {"name": "GP_S_Gen5", "capacity": 4},
            "properties": {"status": "Online", "zoneRedundant": False},
        },
        {
            "name": "catalogue",
            "sku": {"name": "HS_Gen5", "capacity": 8},
            "properties": {"status": "Online", "zoneRedundant": True},
        },
        {
            "name": "reporting",
            "sku": {"name": "GP_S_Gen5", "capacity": 2},
            "properties": {"status": "Paused", "zoneRedundant": False},
        },
    ],
    "servers/firewallRules": [
        {
            "name": "office",
            "properties": {"startIpAddress": "203.0.113.10", "endIpAddress": "203.0.113.20"},
        }
    ],
    "servers/databases/orders/replicationLinks": [],
    "servers/databases/orders/transparentDataEncryption": [
        {"name": "current", "properties": {"state": "Enabled"}}
    ],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        query = str(body)
        if "'microsoft.sql/" not in query:
            return None
        if "'microsoft.sql/servers'" in query:
            return {"data": [{"id": RESOURCES[0]["id"], "name": "sql-shop"}]}
        return {"data": []}
    return arm_children(url, "Microsoft.Sql", _CHILDREN)
