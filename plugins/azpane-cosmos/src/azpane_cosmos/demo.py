"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-data",
        "Microsoft.DocumentDB/databaseAccounts",
        "cosmos-shop",
        kind="GlobalDocumentDB",
        properties={
            "documentEndpoint": "https://cosmos-shop.documents.azure.com:443/",
            "consistencyPolicy": {"defaultConsistencyLevel": "Session"},
            "disableLocalAuth": True,
            "locations": [{"locationName": "West Europe", "failoverPriority": 0}],
        },
    )
]

_CHILDREN: dict[str, Any] = {
    "databaseAccounts/sqlDatabases": [{"name": "shop"}],
    "databaseAccounts/sqlDatabases/shop/containers": [
        {
            "name": "orders",
            "properties": {"resource": {"partitionKey": {"paths": ["/customerId"]}}},
        }
    ],
    "databaseAccounts/sqlDatabases/shop/containers/orders/throughputSettings/default": {
        "properties": {"resource": {"autoscaleSettings": {"maxThroughput": 4000}}}
    },
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        if "'microsoft.documentdb/databaseaccounts'" not in str(body):
            return None
        return {"data": [{"id": RESOURCES[0]["id"], "name": "cosmos-shop"}]}
    return arm_children(url, "Microsoft.DocumentDB", _CHILDREN)
