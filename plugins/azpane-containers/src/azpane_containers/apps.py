"""Azure Container Apps: apps, jobs, environments and their logs."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    ScopeCommand,
    Split,
    Tab,
    View,
)
from azpane.arm import Child, Fields, Inline, Part, Spec, categories, segment
from azpane.helpers import Category, browser, detail, dig, table
from azpane.kql import literal, query_workspace, records_view, workspace_query
from azpane.metrics import Group, charts

from .demo import APPS, respond

API = "2026-07-01"
WORKSPACE_API = "2025-07-01"
APP = "microsoft.app/containerapps"
JOB = "microsoft.app/jobs"
ENVIRONMENT = "microsoft.app/managedenvironments"
POOL = "microsoft.app/sessionpools"

CONTAINERS = (
    ("Container", "name"),
    ("Image", "image"),
    ("CPU", "resources.cpu"),
    ("Memory", "resources.memory"),
)


def environment_id(body: dict) -> str:
    return str(
        dig(body, "properties.environmentId") or dig(body, "properties.managedEnvironmentId")
    )


SPECS: dict[str, tuple[Spec, ...]] = {
    APP: (
        Fields(
            "App",
            (
                ("Status", "properties.runningStatus"),
                ("Latest revision", "properties.latestRevisionName"),
                ("Latest ready revision", "properties.latestReadyRevisionName"),
                ("Address", "properties.configuration.ingress.fqdn"),
                ("External ingress", "properties.configuration.ingress.external"),
                ("Target port", "properties.configuration.ingress.targetPort"),
                ("Revision mode", "properties.configuration.activeRevisionsMode"),
                ("Minimum replicas", "properties.template.scale.minReplicas"),
                ("Maximum replicas", "properties.template.scale.maxReplicas"),
                ("Workload profile", "properties.workloadProfileName"),
                ("Environment", environment_id),
            ),
        ),
        Inline("Containers", "properties.template.containers", CONTAINERS),
        Inline("Init containers", "properties.template.initContainers", CONTAINERS),
        Part("Ingress", "properties.configuration.ingress"),
        Part("Scaling", "properties.template.scale"),
        Part("Dapr", "properties.configuration.dapr"),
        Inline(
            "Secret names",
            "properties.configuration.secrets",
            (("Secret", "name"), ("Key Vault reference", "keyVaultUrl")),
        ),
        Inline(
            "Registries",
            "properties.configuration.registries",
            (("Server", "server"), ("Identity", "identity")),
        ),
        Part("Volumes", "properties.template.volumes"),
        Part("Identity", "identity"),
        Child("Authentication", "authConfigs"),
        Child("Source control", "sourcecontrols"),
    ),
    JOB: (
        Fields(
            "Job",
            (
                ("Trigger", "properties.configuration.triggerType"),
                (
                    "Schedule",
                    "properties.configuration.scheduleTriggerConfig.cronExpression",
                ),
                ("Timeout (seconds)", "properties.configuration.replicaTimeout"),
                ("Retries", "properties.configuration.replicaRetryLimit"),
                ("Environment", environment_id),
            ),
        ),
        Child(
            "Executions",
            "executions",
            (
                ("Execution", "name"),
                ("Status", "properties.status"),
                ("Started", "properties.startTime"),
                ("Finished", "properties.endTime"),
            ),
        ),
        Inline("Containers", "properties.template.containers", CONTAINERS),
        Part("Trigger settings", "properties.configuration"),
        Part("Identity", "identity"),
    ),
    ENVIRONMENT: (
        Fields(
            "Environment",
            (
                ("Default domain", "properties.defaultDomain"),
                ("Static IP", "properties.staticIp"),
                ("Zone redundant", "properties.zoneRedundant"),
                ("Public network access", "properties.publicNetworkAccess"),
                ("Log destination", "properties.appLogsConfiguration.destination"),
                ("Provisioning", "properties.provisioningState"),
            ),
        ),
        Inline(
            "Workload profiles",
            "properties.workloadProfiles",
            (
                ("Profile", "name"),
                ("Type", "workloadProfileType"),
                ("Minimum", "minimumCount"),
                ("Maximum", "maximumCount"),
            ),
        ),
        Part("Network", "properties.vnetConfiguration"),
        Child("Certificates", "certificates"),
        Child("Managed certificates", "managedCertificates"),
        Child(
            "Dapr components",
            "daprComponents",
            (("Component", "name"), ("Type", "properties.componentType")),
        ),
        Child(".NET components", "dotNetComponents"),
        Child("Java components", "javaComponents"),
        Child("Storage mounts", "storages"),
        Child(
            "Usage",
            "usages",
            (("Usage", "name.value"), ("Current", "currentValue"), ("Limit", "limit")),
        ),
        Child("Private endpoints", "privateEndpointConnections"),
    ),
    POOL: (Part("Session pool", "properties"),),
}

METRICS: tuple[Group, ...] = (
    ("Requests", ("Requests",), "Total"),
    ("Replicas", ("Replicas",), "Maximum"),
    ("CPU (nanocores) and memory (bytes)", ("UsageNanoCores", "WorkingSetBytes"), "Average"),
)


def samples(name: str, job: bool) -> tuple[tuple[str, str], ...]:
    column = "ContainerJobName_s" if job else "ContainerAppName_s"
    where = f"| where {column} == {literal(name)}\n| where TimeGenerated > ago(24h)\n"
    latest = "| order by TimeGenerated desc\n| take 200"
    console = "ContainerAppConsoleLogs_CL\n" + where
    system = "ContainerAppSystemLogs_CL\n" + where
    errors = "| where Log_s has_any ('error', 'exception', 'fatal')\n"
    return (
        ("Console output", f"{console}| project TimeGenerated, ContainerName_s, Log_s\n{latest}"),
        ("System events", f"{system}| project TimeGenerated, Reason_s, Log_s\n{latest}"),
        ("Errors", f"{console}{errors}| project TimeGenerated, Log_s\n{latest}"),
    )


async def workspace_of(res: Resource, ctx: Context) -> str:
    """The Log Analytics workspace ID that the app's environment writes to."""
    environment = environment_id({"properties": res.properties})
    if not environment:
        environment = environment_id(await ctx.arm_get(res.id, API))
    if not environment:
        raise PluginError("Could not find the Container Apps environment")
    body = await ctx.arm_get(environment, API)
    found = dig(body, "properties.appLogsConfiguration.logAnalyticsConfiguration.customerId")
    if not found:
        raise PluginError(
            "This environment does not send logs straight to Log Analytics. "
            "If it uses Azure Monitor, query the workspace with :logs."
        )
    return str(found)


def logs(res: Resource, ctx: Context) -> PanelsView:
    async def run(query: str, timespan: str) -> View:
        return await workspace_query(ctx, await workspace_of(res, ctx), query, timespan)

    return query_workspace(run, samples(res.name, res.type == JOB))


def revisions(res: Resource, ctx: Context) -> PanelsView:
    async def listing(_: PanelInput) -> View:
        items = await ctx.arm_get_all(f"{res.id}/revisions", API)
        return table(
            items,
            [
                ("Revision", "name"),
                ("Active", "properties.active"),
                ("Traffic (%)", "properties.trafficWeight"),
                ("Replicas", "properties.replicas"),
                ("Health", "properties.healthState"),
                ("Running", "properties.runningState"),
                ("Created", "properties.createdTime"),
            ],
            empty="No revisions",
        )

    async def replicas(request: PanelInput) -> View:
        name = segment(request.selected["name"])
        items = await ctx.arm_get_all(f"{res.id}/revisions/{name}/replicas", API)
        return table(
            items,
            [
                ("Replica", "name"),
                ("State", "properties.runningState"),
                (
                    "Restarts",
                    lambda r: sum(
                        c.get("restartCount", 0) for c in dig(r, "properties.containers") or []
                    ),
                ),
                ("Created", "properties.createdTime"),
            ],
            empty="No running replicas",
        )

    return PanelsView(
        Split(
            [
                Panel("revisions", "Revisions", listing),
                Split(
                    [
                        Panel("replicas", "Replicas", replicas, follows="revisions"),
                        Panel("definition", "Revision detail", detail, follows="revisions"),
                    ]
                ),
            ],
            direction="column",
        )
    )


REPORTS = (
    (
        "Apps",
        "resources | where type =~ 'microsoft.app/containerapps' | project id, name, "
        "external = tostring(properties.configuration.ingress.external), "
        "address = tostring(properties.configuration.ingress.fqdn), "
        "status = tostring(properties.runningStatus), resourceGroup | order by id asc",
    ),
    (
        "Jobs",
        "resources | where type =~ 'microsoft.app/jobs' | project id, name, "
        "trigger = tostring(properties.configuration.triggerType), resourceGroup "
        "| order by id asc",
    ),
    (
        "Environments",
        "resources | where type =~ 'microsoft.app/managedenvironments' | project id, name, "
        "domain = tostring(properties.defaultDomain), location, resourceGroup | order by id asc",
    ),
    (
        "Registries",
        "resources | where type =~ 'microsoft.containerregistry/registries' "
        "| project id, name, sku = tostring(sku.name), "
        "adminUser = tostring(properties.adminUserEnabled), "
        "publicAccess = tostring(properties.publicNetworkAccess), resourceGroup "
        "| order by id asc",
    ),
)


class ContainerAppsPlugin:
    api_version = API_VERSION
    name = "aca"
    resource_types = tuple(SPECS)
    aliases = (
        ("aca", APP),
        ("containerapps", APP),
        ("acajobs", JOB),
        ("acaenv", ENVIRONMENT),
    )
    demo_resources = APPS

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        def category(name: str, query: str) -> Category:
            async def load() -> View:
                return records_view(*await ctx.graph(query))

            return Category(name, load)

        return browser([category(n, q) for n, q in REPORTS])

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("containers", "Containers overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        if res.type == APP:
            return [
                Tab("revisions", "Revisions"),
                Tab("explore", "App"),
                Tab("logs", "Logs"),
                Tab("metrics", "Metrics"),
            ]
        if res.type == JOB:
            return [Tab("explore", "Job"), Tab("logs", "Logs")]
        return [Tab("explore", "Details")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "explore":
            return browser(categories(ctx, res, API, SPECS[res.type]))
        if tab_id == "revisions" and res.type == APP:
            return revisions(res, ctx)
        if tab_id == "logs" and res.type in (APP, JOB):
            return logs(res, ctx)
        if tab_id == "metrics" and res.type == APP:
            return charts(ctx, res.id, METRICS)
        raise PluginError(f"Unknown tab: {tab_id}")
