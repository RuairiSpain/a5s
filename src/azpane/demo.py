"""Made-up data so the UI and plugins can run without Azure."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Any

from .api import Change, PluginError, ServiceError
from .azure import check_arm_query, check_url
from .discovery import MG_TYPE, RG_TYPE, SUB_TYPE, build_tree
from .models import Node, Resource, Tenant
from .writes import ChangeResult, check_change

CONTOSO = Tenant("demo-tenant-contoso", "Contoso (demo)")
FABRIKAM = Tenant("demo-tenant-fabrikam", "Fabrikam (demo)")

_ROOT = {"name": "contoso-root", "displayName": "Contoso Root"}
_PLATFORM = {"name": "platform", "displayName": "Platform"}
_WORKLOADS = {"name": "workloads", "displayName": "Landing Zones"}

_SUBS = {
    "sub-conn": (CONTOSO, "Connectivity", [_PLATFORM, _ROOT], ["rg-network"]),
    "sub-apps": (
        CONTOSO,
        "Apps Production",
        [_WORKLOADS, _ROOT],
        ["rg-web", "rg-data", "rg-ai"],
    ),
    # No management group chain: a user with subscription rights only.
    "sub-sandbox": (FABRIKAM, "Sandbox", [], ["rg-playground"]),
}


def demo_resource(sub: str, group: str, rtype: str, name: str, **extra: Any) -> dict[str, Any]:
    provider = rtype
    if rtype.endswith("accounts/projects"):
        provider = rtype.removesuffix("/projects")
    rid = f"/subscriptions/{sub}/resourceGroups/{group}/providers/{provider}/{name}"
    return {
        "id": rid,
        "name": name,
        "type": rtype.lower(),
        "subscriptionId": sub,
        "resourceGroup": group,
        "location": "westeurope",
        **extra,
    }


def _storage(sub: str, group: str, name: str, public: str) -> dict[str, Any]:
    return demo_resource(
        sub,
        group,
        "Microsoft.Storage/storageAccounts",
        name,
        kind="StorageV2",
        sku={"name": "Standard_ZRS"},
        tags={"env": "demo", "owner": "data"},
        properties={
            "publicNetworkAccess": public,
            "minimumTlsVersion": "TLS1_2",
            "supportsHttpsTrafficOnly": True,
            "allowBlobPublicAccess": False,
            "allowSharedKeyAccess": False,
            "networkAcls": {"defaultAction": "Deny", "ipRules": [], "virtualNetworkRules": []},
            "primaryEndpoints": {
                "file": f"https://{name}.file.core.windows.net/",
                "blob": f"https://{name}.blob.core.windows.net/",
                "dfs": f"https://{name}.dfs.core.windows.net/",
            },
        },
    )


_RESOURCES = [
    demo_resource("sub-conn", "rg-network", "Microsoft.Network/virtualNetworks", "vnet-hub"),
    demo_resource("sub-conn", "rg-network", "Microsoft.Network/azureFirewalls", "afw-hub"),
    demo_resource("sub-apps", "rg-web", "Microsoft.Web/sites", "app-shop"),
    demo_resource("sub-apps", "rg-web", "Microsoft.KeyVault/vaults", "kv-shop"),
    _storage("sub-apps", "rg-data", "stshopdata", "Disabled"),
    _storage("sub-apps", "rg-data", "stshoplogs", "Enabled"),
    demo_resource("sub-apps", "rg-data", "Microsoft.Compute/virtualMachines", "vm-etl"),
    _storage("sub-sandbox", "rg-playground", "stsandbox", "Enabled"),
    demo_resource(
        "sub-apps",
        "rg-ai",
        "Microsoft.CognitiveServices/accounts",
        "aif-shop",
        kind="AIServices",
        sku={"name": "S0"},
        properties={
            "customSubDomainName": "aif-shop",
            "publicNetworkAccess": "Enabled",
            "disableLocalAuth": True,
            "allowProjectManagement": True,
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-ai",
        "Microsoft.CognitiveServices/accounts/projects",
        "aif-shop/projects/support",
        properties={
            "endpoints": {
                "AI Foundry API": "https://aif-shop.services.ai.azure.com/api/projects/support"
            }
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-ai",
        "Microsoft.Search/searchServices",
        "srch-shop",
        sku={"name": "standard"},
        properties={
            "replicaCount": 2,
            "partitionCount": 1,
            "publicNetworkAccess": "enabled",
            "disableLocalAuth": True,
            "semanticSearch": "standard",
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-ai",
        "Microsoft.ApiManagement/service",
        "apim-shop",
        sku={"name": "StandardV2", "capacity": 1},
        properties={
            "gatewayUrl": "https://apim-shop.azure-api.net",
            "provisioningState": "Succeeded",
        },
    ),
]


ARM = "https://management.azure.com"


def demo_resources(plugins: Sequence[Any]) -> list[dict[str, Any]]:
    """The core's made-up resources, plus (or replaced by) those from plugins."""
    found = {row["id"]: row for row in _RESOURCES}
    for plugin in plugins:
        for row in getattr(plugin, "demo_resources", ()):
            found[row["id"]] = row
    return list(found.values())


def arm_children(url: str, provider: str, found: dict[str, Any]) -> dict[str, Any] | None:
    """Demo lookup for child objects of one provider's resources.

    Keys are the resource type then the child path, for example
    "virtualNetworks/subnets". A list value is returned as a collection.
    """
    marker = f"/providers/{provider.lower()}/"
    lower = url.lower()
    if marker not in lower:
        return None
    parts = url[lower.index(marker) + len(marker) :].split("/")
    key = "/".join([parts[0], *parts[2:]]).lower()
    if len(parts) <= 2 or "providers" in parts:
        return None
    for name, body in found.items():
        if name.lower() == key:
            return {"value": body} if isinstance(body, list) else body
    return {"value": []}  # a real resource with nothing of this kind


def _metrics(names: str) -> dict[str, Any]:
    result = []
    for index, name in enumerate(filter(None, names.split(","))):
        points = [
            {key: 20 + (index * 13 + i * 7) % 41 for key in ("total", "average", "maximum")}
            for i in range(24)
        ]
        result.append({"name": {"value": name}, "timeseries": [{"data": points}]})
    return {"value": result}


class DemoContext:
    """Answers requests from the plugins' demo handlers, using the real code paths."""

    demo = True
    credential = None

    def __init__(
        self,
        tenant_id: str,
        plugins: Sequence[Any] = (),
        subscriptions: list[str] | None = None,
        resource_group: str = "",
    ) -> None:
        self.tenant_id = tenant_id
        self.subscriptions = subscriptions
        self.resource_group = resource_group
        self._plugins = plugins

    def _answer(
        self, method: str, url: str, params: dict[str, str] | None, body: Any = None
    ) -> dict[str, Any]:
        for plugin in self._plugins:
            handler = getattr(plugin, "demo", None)
            if handler:
                found = handler(method, url, params or {}, body)
                if found is not None:
                    return found
        if url.endswith("/blobServices/default/containers"):
            return {"value": _CONTAINERS}
        if url.endswith("/providers/Microsoft.Insights/metrics"):
            return _metrics((params or {}).get("metricnames", ""))
        if method == "GET" and url.startswith(ARM):
            path = url.removeprefix(ARM).lower()
            for row in demo_resources(self._plugins):
                if row["id"].lower() == path:
                    return row
        raise ServiceError(f"Demo mode has no data for {method} {url}", 404)

    async def arm_get(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        query = {**(params or {}), "api-version": api_version}
        return self._answer("GET", f"{ARM}{path}", query)

    async def arm_get_all(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        return list((await self.arm_get(path, api_version, params)).get("value", []))

    async def request(
        self,
        method: str,
        url: str,
        *,
        audience: str,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        check_url(url, audience, method)
        return self._answer(method, url, params, json)

    async def arm_query(self, path: str, api_version: str, body: Any) -> dict[str, Any]:
        check_arm_query(path)
        return self._answer("POST", f"{ARM}{path}", {"api-version": api_version}, body)

    async def stream(
        self,
        url: str,
        *,
        audience: str,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        check_url(url, audience, "GET")
        for line in self._answer("STREAM", url, params).get("lines", []):
            await asyncio.sleep(0.05)
            yield line

    async def graph(self, query: str) -> tuple[list[dict[str, Any]], bool]:
        if self.resource_group:
            raise PluginError(
                "Demo Resource Graph reports cannot apply resource-group filters. "
                "Select a subscription or use live mode."
            )
        found = self._answer("GRAPH", "resourcegraph", None, query)
        return found["data"], False


_CONTAINERS = [
    {
        "name": name,
        "properties": {
            "publicAccess": "None",
            "leaseState": "available",
            "lastModifiedTime": modified,
        },
    }
    for name, modified in (("raw", "2026-11-28T09:14:00Z"), ("curated", "2026-11-30T06:02:00Z"))
]


def _matches(found: str, wanted: str) -> bool:
    if wanted.endswith("/*"):
        return found.startswith(wanted[:-1])
    return not wanted or found == wanted


class DemoBackend:
    def __init__(self, plugins: Sequence[Any] = ()) -> None:
        self._plugins = plugins

    async def tenants(self) -> list[Tenant]:
        return [CONTOSO, FABRIKAM]

    async def hierarchy(self, tenant: Tenant) -> tuple[Node, bool]:
        rows: list[dict[str, Any]] = []
        for sub, (owner, name, chain, groups) in _SUBS.items():
            if owner != tenant:
                continue
            rows.append(
                {
                    "id": f"/subscriptions/{sub}",
                    "name": name,
                    "type": SUB_TYPE,
                    "subscriptionId": sub,
                    "properties": {"managementGroupAncestorsChain": chain},
                }
            )
            rows += [
                {
                    "id": f"/subscriptions/{sub}/resourceGroups/{g}",
                    "name": g,
                    "type": RG_TYPE,
                    "subscriptionId": sub,
                }
                for g in groups
            ]
        if tenant == CONTOSO:
            for group in (_ROOT, _PLATFORM, _WORKLOADS):
                chain = [] if group is _ROOT else [_ROOT]
                rows.append(
                    {
                        "name": group["name"],
                        "type": MG_TYPE,
                        "properties": {
                            "displayName": group["displayName"],
                            "details": {"managementGroupAncestorsChain": chain},
                        },
                    }
                )
        return build_tree(tenant, rows), False

    async def resources(self, node: Node, resource_type: str = "") -> tuple[list[Resource], bool]:
        subs = set(node.subscription_ids())
        found = [
            Resource.from_row(r, node.tenant_id)
            for r in demo_resources(self._plugins)
            if r["subscriptionId"] in subs
            and (not node.resource_group or r["resourceGroup"] == node.resource_group)
            and _matches(r["type"], resource_type.lower())
        ]
        return sorted(found, key=lambda r: r.id), False

    async def type_summary(self, node: Node) -> list[tuple[str, int]]:
        totals: dict[str, int] = {}
        for res in (await self.resources(node))[0]:
            totals[res.type] = totals.get(res.type, 0) + 1
        return sorted(totals.items())

    def context(
        self,
        tenant_id: str,
        subscriptions: list[str] | None = None,
        resource_group: str = "",
    ) -> DemoContext:
        return DemoContext(tenant_id, self._plugins, subscriptions, resource_group)

    async def change(self, tenant_id: str, change: Change) -> ChangeResult:
        """Nothing leaves the machine. A plugin's demo data may update itself."""
        check_change(change)
        for plugin in self._plugins:
            handler = getattr(plugin, "demo", None)
            if handler:
                found = handler(change.method, change.url, change.params or {}, change.body)
                if found is not None:
                    return ChangeResult(200, found)
        raise ServiceError(f"Demo mode cannot apply {change.method} {change.url}", 404)

    async def close(self) -> None:
        pass
