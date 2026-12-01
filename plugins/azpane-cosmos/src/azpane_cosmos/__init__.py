"""Azure Cosmos DB: data layout, NoSQL queries, account settings and metrics."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    PluginError,
    Resource,
    ScopeCommand,
    Tab,
    View,
)
from azpane.arm import Child, Fields, Inline, Part, Spec, categories
from azpane.helpers import Category, browser
from azpane.kql import records_view
from azpane.metrics import Group, charts

from .data import API, NOSQL, data_workspace, model, query_view
from .demo import RESOURCES, respond

ACCOUNT = "microsoft.documentdb/databaseaccounts"

SPECS: tuple[Spec, ...] = (
    Fields(
        "Account",
        (
            ("Endpoint", "properties.documentEndpoint"),
            ("Kind", "kind"),
            ("Consistency", "properties.consistencyPolicy.defaultConsistencyLevel"),
            ("Multi-region writes", "properties.enableMultipleWriteLocations"),
            ("Automatic failover", "properties.enableAutomaticFailover"),
            ("Free tier", "properties.enableFreeTier"),
            ("Analytical storage", "properties.enableAnalyticalStorage"),
            ("Public network access", "properties.publicNetworkAccess"),
            ("Local sign-in disabled", "properties.disableLocalAuth"),
            ("Minimum TLS", "properties.minimalTlsVersion"),
        ),
    ),
    Inline(
        "Regions",
        "properties.locations",
        (
            ("Region", "locationName"),
            ("Priority", "failoverPriority"),
            ("Zone redundant", "isZoneRedundant"),
        ),
    ),
    Part("Capabilities", "properties.capabilities"),
    Part("Backup policy", "properties.backupPolicy"),
    Part("Capacity limit", "properties.capacity"),
    Inline("IP rules", "properties.ipRules", (("Address", "ipAddressOrRange"),)),
    Inline("Virtual network rules", "properties.virtualNetworkRules", (("Subnet", "id"),)),
    Part("CORS", "properties.cors"),
    Part("Identity", "identity"),
    Child(
        "Data roles",
        "sqlRoleDefinitions",
        (("Role", "properties.roleName"), ("Type", "properties.type")),
    ),
    Child(
        "Data role assignments",
        "sqlRoleAssignments",
        (
            ("Principal", "properties.principalId"),
            ("Role", "properties.roleDefinitionId"),
            ("Scope", "properties.scope"),
        ),
    ),
    Child(
        "Usage",
        "usages",
        (("Usage", "name.value"), ("Current", "currentValue"), ("Limit", "limit")),
    ),
    Child(
        "Private endpoints",
        "privateEndpointConnections",
        (
            ("Connection", "name"),
            ("Status", "properties.privateLinkServiceConnectionState.status"),
        ),
    ),
)

METRICS: tuple[Group, ...] = (
    ("Requests", ("TotalRequests",), "Count"),
    ("Request units", ("TotalRequestUnits",), "Total"),
    ("Normalised RU use (%)", ("NormalizedRUConsumption",), "Maximum"),
)

REPORT = (
    "resources | where type =~ 'microsoft.documentdb/databaseaccounts' | project id, name, "
    "kind, consistency = tostring(properties.consistencyPolicy.defaultConsistencyLevel), "
    "publicAccess = tostring(properties.publicNetworkAccess), "
    "localAuthDisabled = tostring(properties.disableLocalAuth), resourceGroup | order by id asc"
)


class CosmosPlugin:
    api_version = API_VERSION
    name = "cosmos"
    resource_types = (ACCOUNT,)
    aliases = ("cosmos", "cosmosdb")
    demo_resources = RESOURCES

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        async def load() -> View:
            return records_view(*await ctx.graph(REPORT))

        return browser([Category("Accounts", load)])

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("cosmos-overview", "Cosmos DB overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        query = [Tab("query", "Query")] if model(res) is NOSQL else []
        return [
            Tab("data", f"Data ({model(res).name})"),
            *query,
            Tab("account", "Account"),
            Tab("metrics", "Metrics"),
        ]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "data":
            return data_workspace(res, ctx)
        if tab_id == "query" and model(res) is NOSQL:
            return query_view(res, ctx)
        if tab_id == "account":
            return browser(categories(ctx, res, API, SPECS))
        if tab_id == "metrics":
            return charts(ctx, res.id, METRICS)
        raise PluginError(f"Unknown tab: {tab_id}")
