"""Where the UI gets its data. LiveBackend talks to Azure."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Protocol

from .api import Change, PluginError
from .azure import TENANTS_API, AzureClient
from .discovery import HIERARCHY_QUERY, build_tree
from .models import Node, Resource, Tenant
from .writes import ChangeResult, audited, default_audit_path

MAX_RESOURCES = 5000


class Backend(Protocol):
    async def tenants(self) -> list[Tenant]: ...
    async def hierarchy(self, tenant: Tenant) -> tuple[Node, bool]: ...
    async def type_summary(self, node: Node) -> list[tuple[str, int]]: ...
    async def resources(
        self, node: Node, resource_type: str = ""
    ) -> tuple[list[Resource], bool]: ...
    def context(
        self,
        tenant_id: str,
        subscriptions: list[str] | None = None,
        resource_group: str = "",
    ) -> Any: ...
    async def change(self, tenant_id: str, change: Change) -> ChangeResult: ...
    async def close(self) -> None: ...


def kql_string(value: str) -> str:
    """Quote a value for use inside a KQL query."""
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def scoped_graph_query(query: str, resource_group: str) -> str:
    """Constrain the source rows, before a report can project or aggregate them."""
    if not resource_group:
        return query
    source, pipe, rest = query.partition("|")
    if not re.fullmatch(r"\s*[a-zA-Z]+\s*", source) or re.search(
        r"\|\s*(?:join|union)\b", query, re.IGNORECASE
    ):
        raise PluginError(
            "Resource-group queries must use a single Resource Graph table. "
            "Select a subscription for joins or unions."
        )
    return (
        f"{source.strip()} | where resourceGroup =~ {kql_string(resource_group)} "
        f"{pipe}{rest}"
    )


def resources_query(resource_group: str = "", resource_type: str = "") -> str:
    lines = ["resources"]
    if resource_group:
        lines.append(f"| where resourceGroup =~ {kql_string(resource_group)}")
    if resource_type.endswith("/*"):
        lines.append(f"| where type startswith {kql_string(resource_type[:-1])}")
    elif resource_type:
        lines.append(f"| where type =~ {kql_string(resource_type)}")
    lines.append(
        "| project id, name, type, tenantId, subscriptionId, resourceGroup, "
        "location, kind, sku, tags, properties"
    )
    lines.append("| order by id asc")
    return "\n".join(lines)


SUMMARY_QUERY = """
resources
| summarize total = count() by type
| order by type asc
""".strip()


class LiveContext:
    demo = False

    def __init__(
        self,
        client: AzureClient,
        tenant_id: str,
        subscriptions: list[str] | None = None,
        resource_group: str = "",
    ) -> None:
        self._client = client
        self.tenant_id = tenant_id
        self.subscriptions = subscriptions  # None means everything in the tenant
        self.resource_group = resource_group

    async def arm_query(self, path: str, api_version: str, body: Any) -> dict[str, Any]:
        return await self._client.arm_query(path, api_version, self.tenant_id, body)

    def stream(
        self,
        url: str,
        *,
        audience: str,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        return self._client.stream(url, self.tenant_id, audience, params, headers)

    async def graph(self, query: str) -> tuple[list[dict[str, Any]], bool]:
        result = await self._client.graph(
            scoped_graph_query(query, self.resource_group),
            self.tenant_id,
            self.subscriptions,
            max_rows=MAX_RESOURCES,
        )
        return result.rows, result.truncated

    @property
    def credential(self) -> Any:
        return self._client.credential(self.tenant_id)

    async def arm_get(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        return await self._client.get(path, api_version, self.tenant_id, params)

    async def arm_get_all(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        return await self._client.get_all(path, api_version, self.tenant_id, params)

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
        return await self._client.data_request(
            method, url, self.tenant_id, audience, params, json, headers
        )


class LiveBackend:
    def __init__(self, client: AzureClient, tenant: str = "", audit: Path | None = None) -> None:
        self._client = client
        self._only = tenant
        self._audit = audit or default_audit_path()

    async def tenants(self) -> list[Tenant]:
        if self._only:
            return [Tenant(self._only, self._only)]
        rows = await self._client.get_all("/tenants", TENANTS_API, None)
        found = [
            Tenant(r["tenantId"], r.get("displayName") or r.get("defaultDomain") or r["tenantId"])
            for r in rows
        ]
        return sorted(found, key=lambda t: t.name.lower())

    async def hierarchy(self, tenant: Tenant) -> tuple[Node, bool]:
        result = await self._client.graph(HIERARCHY_QUERY, tenant.id)
        return build_tree(tenant, result.rows), result.truncated

    async def type_summary(self, node: Node) -> list[tuple[str, int]]:
        result = await self._client.graph(SUMMARY_QUERY, node.tenant_id, node.subscription_ids())
        totals: dict[str, int] = {}
        for row in result.rows:  # batches can repeat a type
            totals[row["type"].lower()] = totals.get(row["type"].lower(), 0) + int(row["total"])
        return sorted(totals.items())

    async def resources(self, node: Node, resource_type: str = "") -> tuple[list[Resource], bool]:
        result = await self._client.graph(
            resources_query(node.resource_group, resource_type),
            node.tenant_id,
            node.subscription_ids(),
            max_rows=MAX_RESOURCES,
        )
        return [Resource.from_row(r, node.tenant_id) for r in result.rows], result.truncated

    def context(
        self,
        tenant_id: str,
        subscriptions: list[str] | None = None,
        resource_group: str = "",
    ) -> LiveContext:
        return LiveContext(self._client, tenant_id, subscriptions, resource_group)

    async def change(self, tenant_id: str, change: Change) -> ChangeResult:
        return await audited(
            self._audit, tenant_id, change, lambda: self._client.change(change, tenant_id)
        )

    async def close(self) -> None:
        await self._client.close()
