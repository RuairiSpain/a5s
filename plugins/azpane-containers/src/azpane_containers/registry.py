"""Azure Container Registry."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from azpane.api import (
    API_VERSION,
    Action,
    ActionResult,
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Split,
    Tab,
    TableView,
    View,
)
from azpane.arm import Child, Fields, Part, Spec, categories
from azpane.helpers import browser, detail, dig, table
from azpane.metrics import Group, charts

from .demo import REGISTRIES, respond

API = "2026-11-01"
TASKS_API = "2025-03-01-preview"
TYPE = "microsoft.containerregistry/registries"
PAGE = "100"

SPECS: tuple[Spec, ...] = (
    Fields(
        "Registry",
        (
            ("Login server", "properties.loginServer"),
            ("SKU", "sku.name"),
            ("Admin user", "properties.adminUserEnabled"),
            ("Anonymous pull", "properties.anonymousPullEnabled"),
            ("Public network access", "properties.publicNetworkAccess"),
            ("Zone redundancy", "properties.zoneRedundancy"),
            ("Dedicated data endpoints", "properties.dataEndpointEnabled"),
            ("Role assignment mode", "properties.roleAssignmentMode"),
        ),
    ),
    Child(
        "Replications",
        "replications",
        (("Replica", "name"), ("Location", "location"), ("State", "properties.provisioningState")),
    ),
    Child(
        "Webhooks",
        "webhooks",
        (("Webhook", "name"), ("Status", "properties.status"), ("Events", "properties.actions")),
    ),
    Child("Tasks", "tasks", version=TASKS_API),
    Child(
        "Task runs",
        "runs",
        (
            ("Run", "name"),
            ("Status", "properties.status"),
            ("Task", "properties.task"),
            ("Started", "properties.startTime"),
            ("Finished", "properties.finishTime"),
        ),
        version=TASKS_API,
    ),
    Child("Tokens", "tokens", (("Token", "name"), ("Status", "properties.status"))),
    Child("Scope maps", "scopeMaps", (("Scope map", "name"), ("Actions", "properties.actions"))),
    Child(
        "Cache rules",
        "cacheRules",
        (
            ("Rule", "name"),
            ("Source", "properties.sourceRepository"),
            ("Target", "properties.targetRepository"),
        ),
    ),
    Child("Credential sets", "credentialSets"),
    Child("Connected registries", "connectedRegistries"),
    Child(
        "Usage",
        "listUsages",
        (("Usage", "name"), ("Current", "currentValue"), ("Limit", "limit"), ("Unit", "unit")),
    ),
    Child("Private endpoints", "privateEndpointConnections"),
    Part("Policies", "properties.policies"),
    Part("Network rules", "properties.networkRuleSet"),
    Part("Encryption", "properties.encryption"),
)

METRICS: tuple[Group, ...] = (
    ("Pulls", ("TotalPullCount", "SuccessfulPullCount"), "Total"),
    ("Pushes", ("TotalPushCount", "SuccessfulPushCount"), "Total"),
    ("Storage (bytes)", ("StorageUsed",), "Average"),
)


async def login_server(res: Resource, ctx: Context) -> str:
    found = res.properties.get("loginServer")
    if not found:
        found = dig(await ctx.arm_get(res.id, API), "properties.loginServer")
    if not found:
        raise PluginError("This registry has no login server")
    return str(found)


async def _get(res: Resource, ctx: Context, path: str, params: dict[str, str]) -> dict:
    server = await login_server(res, ctx)
    return await ctx.request(
        "GET", f"https://{server}/acr/v1/{path}", audience="acr", params=params
    )


def _listing(items: list[dict], columns, empty: str) -> TableView:
    note = f"First {PAGE}, newest first" if len(items) >= int(PAGE) else ""
    view = table(items, columns, empty=empty)
    return TableView(view.columns, view.rows, note=note or view.note)


def repositories(res: Resource, ctx: Context) -> PanelsView:
    async def names(_: PanelInput) -> View:
        body = await _get(res, ctx, "_catalog", {"n": "1000"})
        items = [{"name": n} for n in body.get("repositories") or []]
        return table(items, [("Repository", "name")], empty="No repositories")

    def path(request: PanelInput) -> str:
        return quote(request.selected["name"], safe="/")

    async def tags(request: PanelInput) -> View:
        body = await _get(res, ctx, f"{path(request)}/_tags", {"n": PAGE, "orderby": "timedesc"})
        return _listing(
            body.get("tags") or [],
            [
                ("Tag", "name"),
                ("Updated", "lastUpdateTime"),
                ("Signed", "signed"),
                ("Digest", "digest"),
            ],
            "No tags",
        )

    async def manifests(request: PanelInput) -> View:
        body = await _get(
            res, ctx, f"{path(request)}/_manifests", {"n": PAGE, "orderby": "timedesc"}
        )
        return _listing(
            body.get("manifests") or [],
            [
                ("Digest", "digest"),
                ("Tags", "tags"),
                ("OS", "os"),
                ("Architecture", "architecture"),
                ("Bytes", "imageSize"),
                ("Created", "createdTime"),
            ],
            "No manifests",
        )

    return PanelsView(
        Split(
            [
                Panel("repositories", "Repositories", names),
                Split(
                    [
                        Panel("tags", "Tags", tags, follows="repositories"),
                        Panel("manifests", "Manifests", manifests, follows="repositories"),
                        Panel("detail", "Tag detail", detail, follows="tags"),
                    ],
                    direction="column",
                    size=3,
                ),
            ]
        )
    )


async def copy_server(res: Resource, ctx: Context) -> ActionResult:
    server = await login_server(res, ctx)
    return ActionResult(f"Copied {server}", clipboard=server)


class RegistryPlugin:
    api_version = API_VERSION
    name = "acr"
    resource_types = (TYPE,)
    aliases = ("acr",)
    demo_resources = REGISTRIES

    def tabs(self, res: Resource) -> list[Tab]:
        return [
            Tab("repositories", "Repositories"),
            Tab("registry", "Registry"),
            Tab("metrics", "Metrics"),
        ]

    def actions(self, res: Resource) -> list[Action]:
        return [Action("c", "Copy login server", copy_server)]

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "repositories":
            return repositories(res, ctx)
        if tab_id == "registry":
            return browser(categories(ctx, res, API, SPECS))
        if tab_id == "metrics":
            return charts(ctx, res.id, METRICS)
        raise PluginError(f"Unknown tab: {tab_id}")
