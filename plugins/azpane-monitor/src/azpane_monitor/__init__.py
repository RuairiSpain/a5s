"""Azure Monitor, Log Analytics, Application Insights and KQL."""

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
    Row,
    ScopeCommand,
    Split,
    Tab,
    TableView,
    View,
)
from azpane.arm import Child, Fields, Part, Spec, explorer, tail
from azpane.helpers import Category, browser, detail, dig
from azpane.kql import app_query, query_workspace, records_view, workspace_query

from .demo import RESOURCES, respond
from .diagnostics import metrics_explorer, monitoring
from .queries import ALERT_REPORTS, APPLICATION, GRAPH, WORKSPACE

WORKSPACE_TYPE = "microsoft.operationalinsights/workspaces"
COMPONENT_TYPE = "microsoft.insights/components"
LOGS_API = "2025-07-01"
COMPONENT_API = "2020-02-02"

WORKSPACE_SPECS: tuple[Spec, ...] = (
    Fields(
        "Workspace",
        (
            ("Workspace ID", "properties.customerId"),
            ("SKU", "properties.sku.name"),
            ("Retention (days)", "properties.retentionInDays"),
            ("Daily cap (GB)", "properties.workspaceCapping.dailyQuotaGb"),
            ("Public ingestion", "properties.publicNetworkAccessForIngestion"),
            ("Public query", "properties.publicNetworkAccessForQuery"),
        ),
    ),
    Child(
        "Tables",
        "tables",
        (
            ("Table", "name"),
            ("Plan", "properties.plan"),
            ("Retention", "properties.retentionInDays"),
            ("Total retention", "properties.totalRetentionInDays"),
            ("Type", "properties.schema.tableType"),
        ),
    ),
    Child(
        "Saved searches",
        "savedSearches",
        (("Name", "properties.displayName"), ("Category", "properties.category")),
    ),
    Child("Data exports", "dataExports"),
    Child("Linked services", "linkedServices"),
    Part("Features", "properties.features"),
)

COMPONENT_SPECS: tuple[Spec, ...] = (
    Fields(
        "Component",
        (
            ("Application ID", "properties.AppId"),
            ("Kind", "kind"),
            ("Workspace", lambda b: tail(dig(b, "properties.WorkspaceResourceId"))),
            ("Retention (days)", "properties.RetentionInDays"),
            ("Sampling (%)", "properties.SamplingPercentage"),
            ("Ingestion", "properties.IngestionMode"),
            ("Local sign-in disabled", "properties.DisableLocalAuth"),
        ),
    ),
    Child("Continuous export", "exportconfiguration", version="2015-05-01"),
    Part("All properties", "properties"),
)


def _parts(*names: str) -> tuple[Spec, ...]:
    return tuple(Part(label, f"properties.{name}") for label, name in (n.split(":") for n in names))


# type -> API version, specs
SIMPLE: dict[str, tuple[str, tuple[Spec, ...]]] = {
    "microsoft.insights/actiongroups": (
        "2023-01-01",
        _parts(
            "Email:emailReceivers",
            "SMS:smsReceivers",
            "Webhooks:webhookReceivers",
            "Logic Apps:logicAppReceivers",
            "Functions:azureFunctionReceivers",
            "Event Hubs:eventHubReceivers",
            "Azure roles:armRoleReceivers",
        ),
    ),
    "microsoft.insights/metricalerts": (
        "2018-03-01",
        (Part("Rule", "properties"), Part("Criteria", "properties.criteria")),
    ),
    "microsoft.insights/scheduledqueryrules": (
        "2023-12-01",
        (
            Part("Rule", "properties"),
            Part("Criteria", "properties.criteria"),
            Part("Actions", "properties.actions"),
        ),
    ),
    "microsoft.insights/activitylogalerts": (
        "2020-10-01",
        _parts("Condition:condition", "Actions:actions", "Scopes:scopes"),
    ),
    "microsoft.insights/autoscalesettings": (
        "2022-10-01",
        _parts("Profiles:profiles", "Notifications:notifications", "Target:targetResourceUri"),
    ),
    "microsoft.insights/datacollectionrules": (
        "2023-03-11",
        (
            *_parts(
                "Data sources:dataSources",
                "Destinations:destinations",
                "Data flows:dataFlows",
                "Stream declarations:streamDeclarations",
            ),
            Child("Associations", "associations"),
        ),
    ),
    "microsoft.insights/datacollectionendpoints": ("2023-03-11", (Part("All", "properties"),)),
    "microsoft.insights/webtests": ("2022-06-15", (Part("Test", "properties"),)),
    "microsoft.insights/workbooks": ("2023-06-01", (Part("Workbook", "properties"),)),
    "microsoft.monitor/accounts": ("2023-04-03", (Part("Prometheus", "properties"),)),
}


def _reports(run, samples: Sequence[tuple[str, str]]) -> PanelsView:
    def category(name: str, text: str) -> Category:
        async def load() -> View:
            return await run(text, "P7D")

        return Category(name, load)

    return browser([category(name, text) for name, text in samples])


async def _property(ctx: Context, res: Resource, version: str, name: str) -> str:
    found = res.properties.get(name)
    if not found:
        found = dig(await ctx.arm_get(res.id, version), f"properties.{name}")
    if not found:
        raise PluginError(f"This resource has no {name}")
    return str(found)


def _workspace_runner(res: Resource, ctx: Context):
    async def run(query: str, timespan: str) -> View:
        key = await _property(ctx, res, LOGS_API, "customerId")
        return await workspace_query(ctx, key, query, timespan)

    return run


def _component_runner(res: Resource, ctx: Context):
    async def run(query: str, timespan: str) -> View:
        key = await _property(ctx, res, COMPONENT_API, "AppId")
        return await app_query(ctx, key, query, timespan)

    return run


async def _graph_console(resources: Sequence[Resource], ctx: Context) -> View:
    async def run(query: str, timespan: str) -> View:
        return records_view(*await ctx.graph(query))

    return query_workspace(run, GRAPH, title="Resource Graph query: selected scope")


async def _logs_console(resources: Sequence[Resource], ctx: Context) -> View:
    """Pick a workspace or component, then query it."""

    async def targets(_: PanelInput) -> View:
        rows = [
            Row(
                [r.name, "Workspace" if r.type == WORKSPACE_TYPE else "App Insights"],
                data=r,
                title=r.name,
            )
            for r in sorted(resources, key=lambda r: (r.type, r.name))
        ]
        note = "" if rows else "No workspaces or components in this scope"
        return TableView(["Target", "Kind"], rows, note=note)

    def starter(res: Resource) -> str:
        samples = WORKSPACE if res.type == WORKSPACE_TYPE else APPLICATION
        return samples[0][1]

    async def run(request: PanelInput) -> View:
        res = request.selected
        make = _workspace_runner if res.type == WORKSPACE_TYPE else _component_runner
        return await make(res, ctx)(request.text, "P30D")

    return PanelsView(
        Split(
            [
                Panel("targets", "Targets", targets),
                Split(
                    [
                        Panel(
                            "results",
                            "Query: up to 30 days",
                            run,
                            follows="targets",
                            prompt="Ctrl+R or F5 runs",
                            multiline=True,
                            fill=starter,
                            size=3,
                        ),
                        Panel("row", "Selected row", detail, follows="results", size=2),
                    ],
                    direction="column",
                    size=3,
                ),
            ]
        )
    )


async def _alerts(resources: Sequence[Resource], ctx: Context) -> View:
    def category(name: str, query: str) -> Category:
        async def load() -> View:
            return records_view(*await ctx.graph(query))

        return Category(name, load)

    return browser([category(name, query) for name, query in ALERT_REPORTS])


class MonitorPlugin:
    api_version = API_VERSION
    name = "monitor"
    resource_types = (WORKSPACE_TYPE, COMPONENT_TYPE, *SIMPLE)
    aliases = (
        ("law", WORKSPACE_TYPE),
        ("appi", COMPONENT_TYPE),
        ("appinsights", COMPONENT_TYPE),
        ("actiongroups", "microsoft.insights/actiongroups"),
        ("alertrules", "microsoft.insights/metricalerts"),
        ("dcr", "microsoft.insights/datacollectionrules"),
        ("workbooks", "microsoft.insights/workbooks"),
    )
    scope_commands = (
        ScopeCommand("kql", "Resource Graph query", (), _graph_console),
        ScopeCommand("logs", "Log queries", (WORKSPACE_TYPE, COMPONENT_TYPE), _logs_console),
        ScopeCommand("alerts", "Alerts and health", (), _alerts),
    )
    demo_resources = RESOURCES

    def tabs(self, res: Resource) -> list[Tab]:
        if res.type == WORKSPACE_TYPE:
            return [Tab("query", "Query"), Tab("explore", "Workspace")]
        if res.type == COMPONENT_TYPE:
            return [
                Tab("reports", "Application"),
                Tab("query", "Query"),
                Tab("explore", "Component"),
            ]
        return [Tab("explore", "Details")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if res.type == WORKSPACE_TYPE:
            if tab_id == "query":
                return query_workspace(_workspace_runner(res, ctx), WORKSPACE)
            if tab_id == "explore":
                return explorer(ctx, res, LOGS_API, WORKSPACE_SPECS)
        if res.type == COMPONENT_TYPE:
            if tab_id == "reports":
                return _reports(_component_runner(res, ctx), APPLICATION)
            if tab_id == "query":
                return query_workspace(_component_runner(res, ctx), APPLICATION)
            if tab_id == "explore":
                return explorer(ctx, res, COMPONENT_API, COMPONENT_SPECS)
        if tab_id == "explore" and res.type in SIMPLE:
            version, specs = SIMPLE[res.type]
            return explorer(ctx, res, version, specs)
        raise PluginError(f"Unknown tab: {tab_id}")


class DiagnosticsPlugin:
    """Metrics, logs settings, activity and health for every resource."""

    api_version = API_VERSION
    name = "diagnostics"
    resource_types = ("*",)
    aliases = ()

    def tabs(self, res: Resource) -> list[Tab]:
        return [Tab("metricsx", "Metrics explorer"), Tab("monitor", "Monitor")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "metricsx":
            return metrics_explorer(res, ctx)
        if tab_id == "monitor":
            return monitoring(res, ctx)
        raise PluginError(f"Unknown tab: {tab_id}")
