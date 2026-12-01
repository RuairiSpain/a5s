"""Azure SQL: servers, databases, elastic pools and managed instances.

Management plane only. No T-SQL is run, so database contents are never read.
"""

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
from azpane.arm import Child, Fields, Part, Single, Spec, categories, tail
from azpane.helpers import Category, browser, dig
from azpane.kql import records_view
from azpane.metrics import Group, charts

from .demo import RESOURCES, respond

API = "2025-01-01"
SERVER = "microsoft.sql/servers"
DATABASE = "microsoft.sql/servers/databases"
POOL = "microsoft.sql/servers/elasticpools"
INSTANCE = "microsoft.sql/managedinstances"
INSTANCE_DB = "microsoft.sql/managedinstances/databases"

DATABASE_COLUMNS = (
    ("Database", "name"),
    ("Status", "properties.status"),
    ("SKU", "sku.name"),
    ("Capacity", "sku.capacity"),
    ("Max bytes", "properties.maxSizeBytes"),
    ("Elastic pool", lambda d: tail(dig(d, "properties.elasticPoolId"))),
    ("Zone redundant", "properties.zoneRedundant"),
    ("Backup redundancy", "properties.currentBackupStorageRedundancy"),
)
FIREWALL = (
    ("Rule", "name"),
    ("Start", "properties.startIpAddress"),
    ("End", "properties.endIpAddress"),
)
ADMINS = (
    ("Name", "properties.login"),
    ("Object ID", "properties.sid"),
    ("Tenant", "properties.tenantId"),
)
ADVISORS = (
    ("Advisor", "name"),
    ("Auto execute", "properties.autoExecuteStatus"),
    ("Last checked", "properties.lastChecked"),
)
USAGES = (
    ("Usage", "name"),
    ("Current", "properties.currentValue"),
    ("Limit", "properties.limit"),
)
ENDPOINTS = (
    ("Connection", "name"),
    ("Status", "properties.privateLinkServiceConnectionState.status"),
)

SPECS: dict[str, tuple[Spec, ...]] = {
    SERVER: (
        Fields(
            "Server",
            (
                ("FQDN", "properties.fullyQualifiedDomainName"),
                ("Version", "properties.version"),
                ("State", "properties.state"),
                ("Public network access", "properties.publicNetworkAccess"),
                ("Minimum TLS", "properties.minimalTlsVersion"),
                ("Outbound restricted", "properties.restrictOutboundNetworkAccess"),
                ("SQL administrator", "properties.administratorLogin"),
                ("Entra-only sign-in", "properties.administrators.azureADOnlyAuthentication"),
            ),
        ),
        Child("Databases", "databases", DATABASE_COLUMNS),
        Child("Elastic pools", "elasticPools"),
        Child("Firewall rules", "firewallRules", FIREWALL),
        Child("IPv6 firewall rules", "ipv6FirewallRules"),
        Child("Virtual network rules", "virtualNetworkRules"),
        Child("Outbound firewall rules", "outboundFirewallRules"),
        Child("Entra administrators", "administrators", ADMINS),
        Child("Entra-only authentication", "azureADOnlyAuthentications"),
        Child("Failover groups", "failoverGroups"),
        Single("Auditing", "auditingSettings/default"),
        Child("Threat protection", "securityAlertPolicies"),
        Child("TDE protector", "encryptionProtector"),
        Child("Keys", "keys"),
        Child("Advisors", "advisors", ADVISORS),
        Child("Usage", "usages", USAGES),
        Child("Private endpoints", "privateEndpointConnections", ENDPOINTS),
        Child("Deleted databases", "restorableDroppedDatabases"),
        Child("Elastic job agents", "jobAgents"),
    ),
    DATABASE: (
        Fields(
            "Database",
            (
                ("Status", "properties.status"),
                ("SKU", "sku.name"),
                ("Tier", "sku.tier"),
                ("Capacity", "sku.capacity"),
                ("Max bytes", "properties.maxSizeBytes"),
                ("Collation", "properties.collation"),
                ("Zone redundant", "properties.zoneRedundant"),
                ("Read scale", "properties.readScale"),
                ("Auto-pause delay", "properties.autoPauseDelay"),
                ("Minimum capacity", "properties.minCapacity"),
                ("Earliest restore", "properties.earliestRestoreDate"),
                ("Ledger", "properties.isLedgerOn"),
            ),
        ),
        Child("Replicas", "replicationLinks"),
        Child("Short-term backups", "backupShortTermRetentionPolicies"),
        Child("Long-term backups", "backupLongTermRetentionPolicies"),
        Child("Geo backup", "geoBackupPolicies"),
        Child("Transparent data encryption", "transparentDataEncryption"),
        Single("Auditing", "auditingSettings/default"),
        Single("Threat protection", "securityAlertPolicies/default"),
        Child("Advisors", "advisors", ADVISORS),
        Child("Data masking rules", "dataMaskingPolicies/Default/rules"),
        Child("Sensitivity labels", "currentSensitivityLabels"),
        Child("Operations", "operations"),
        Child("Usage", "usages", USAGES),
    ),
    POOL: (
        Fields(
            "Pool",
            (
                ("State", "properties.state"),
                ("SKU", "sku.name"),
                ("Capacity", "sku.capacity"),
                ("Max bytes", "properties.maxSizeBytes"),
                ("Per database", "properties.perDatabaseSettings"),
                ("Zone redundant", "properties.zoneRedundant"),
            ),
        ),
        Child("Databases", "databases", DATABASE_COLUMNS),
    ),
    INSTANCE: (
        Fields(
            "Instance",
            (
                ("FQDN", "properties.fullyQualifiedDomainName"),
                ("State", "properties.state"),
                ("SKU", "sku.name"),
                ("vCores", "properties.vCores"),
                ("Storage (GB)", "properties.storageSizeInGB"),
                ("Public data endpoint", "properties.publicDataEndpointEnabled"),
                ("Minimum TLS", "properties.minimalTlsVersion"),
                ("Zone redundant", "properties.zoneRedundant"),
            ),
        ),
        Child("Databases", "databases"),
        Child("Entra administrators", "administrators", ADMINS),
        Child("Entra-only authentication", "azureADOnlyAuthentications"),
        Child("TDE protector", "encryptionProtector"),
        Child("Threat protection", "securityAlertPolicies"),
        Child("Private endpoints", "privateEndpointConnections", ENDPOINTS),
    ),
    INSTANCE_DB: (
        Part("Database", "properties"),
        Child("Short-term backups", "backupShortTermRetentionPolicies"),
        Child("Long-term backups", "backupLongTermRetentionPolicies"),
    ),
}

METRICS: dict[str, tuple[Group, ...]] = {
    DATABASE: (
        ("CPU and DTU (%)", ("cpu_percent",), "Average"),
        ("Storage and memory", ("storage_percent",), "Maximum"),
        ("Connections", ("connection_successful", "connection_failed", "deadlock"), "Total"),
    ),
    POOL: (
        ("CPU (%)", ("cpu_percent",), "Average"),
        ("Storage (%)", ("storage_percent",), "Maximum"),
    ),
    INSTANCE: (
        ("CPU (%)", ("avg_cpu_percent",), "Average"),
        ("Storage (MB)", ("storage_space_used_mb",), "Average"),
    ),
}

REPORTS = (
    (
        "Servers",
        "resources | where type =~ 'microsoft.sql/servers' | project id, name, "
        "publicAccess = tostring(properties.publicNetworkAccess), "
        "minTls = tostring(properties.minimalTlsVersion), "
        "entraOnly = tostring(properties.administrators.azureADOnlyAuthentication), "
        "resourceGroup | order by id asc",
    ),
    (
        "Databases",
        "resources | where type =~ 'microsoft.sql/servers/databases' | project id, name, "
        "sku = tostring(sku.name), status = tostring(properties.status), "
        "zoneRedundant = tostring(properties.zoneRedundant), resourceGroup | order by id asc",
    ),
    (
        "Elastic pools",
        "resources | where type =~ 'microsoft.sql/servers/elasticpools' | project id, name, "
        "sku = tostring(sku.name), capacity = toint(sku.capacity), resourceGroup "
        "| order by id asc",
    ),
    (
        "Managed instances",
        "resources | where type =~ 'microsoft.sql/managedinstances' | project id, name, "
        "sku = tostring(sku.name), vCores = toint(properties.vCores), resourceGroup "
        "| order by id asc",
    ),
)


def _report(ctx: Context, name: str, query: str) -> Category:
    async def load() -> View:
        return records_view(*await ctx.graph(query))

    return Category(name, load)


class SqlPlugin:
    api_version = API_VERSION
    name = "sql"
    resource_types = tuple(SPECS)
    aliases = (
        ("sql", SERVER),
        ("sqldb", DATABASE),
        ("sqlpool", POOL),
        ("sqlmi", INSTANCE),
    )
    demo_resources = RESOURCES

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        return browser([_report(ctx, name, query) for name, query in REPORTS])

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("sql-overview", "Azure SQL overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        tabs = [Tab("explore", "SQL")]
        if res.type in METRICS:
            tabs.append(Tab("metrics", "Metrics"))
        return tabs

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "explore":
            return browser(categories(ctx, res, API, SPECS[res.type]))
        if tab_id == "metrics" and res.type in METRICS:
            return charts(ctx, res.id, METRICS[res.type])
        raise PluginError(f"Unknown tab: {tab_id}")
