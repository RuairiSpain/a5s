"""Azure API Management: APIs, MCP servers, products, backends and policies."""

from __future__ import annotations

import asyncio
from typing import Any
from urllib.parse import quote

from azpane import metrics
from azpane.api import (
    API_VERSION,
    Action,
    BarsView,
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    ServiceError,
    Split,
    StatsView,
    Tab,
    TableView,
    TextView,
    TrendView,
    View,
)
from azpane.helpers import Category, browser, detail, dig, table
from azpane.metrics import RANGES, Range

from .demo import respond
from .policy import GATEWAY, gateway_features, scrub

API = "2024-05-01"
MCP_API = "2025-09-01-preview"
SERVICE = "microsoft.apimanagement/service"
SCAN_LIMIT = 50


def segment(name: str) -> str:
    return quote(name, safe=";=-_.")


async def listing(ctx: Context, res: Resource, path: str, version: str = API, params=None):
    return await ctx.arm_get_all(f"{res.id}/{path}", version, params)


async def policy_text(ctx: Context, res: Resource, scope: str, version: str = API) -> str:
    """The scrubbed policy at a scope such as "apis/orders", or "" if none."""
    prefix = f"{scope}/" if scope else ""
    try:
        body = await ctx.arm_get(f"{res.id}/{prefix}policies/policy", version, {"format": "rawxml"})
    except ServiceError as error:
        if error.status == 404:
            return ""
        raise
    return scrub(dig(body, "properties.value") or "")


async def policy_view(ctx: Context, res: Resource, scope: str, version: str = API) -> TextView:
    text = await policy_text(ctx, res, scope, version)
    return TextView(text or "No policy is set at this level.")


def apis_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def apis(_: PanelInput) -> View:
        items = await listing(ctx, res, "apis")
        return table(
            items,
            [
                ("API", lambda a: dig(a, "properties.displayName") or a.get("name")),
                ("Path", "properties.path"),
                ("Type", lambda a: dig(a, "properties.type") or "http"),
                ("Revision", "properties.apiRevision"),
                ("Current", "properties.isCurrent"),
                ("Key required", "properties.subscriptionRequired"),
            ],
            empty="No APIs",
        )

    async def operations(request: PanelInput) -> View:
        api = request.selected["name"]
        items = await listing(ctx, res, f"apis/{segment(api)}/operations")
        for item in items:
            item["_api"] = api
        return table(
            items,
            [
                ("Method", "properties.method"),
                ("URL", "properties.urlTemplate"),
                ("Operation", "properties.displayName"),
            ],
            empty="No operations",
        )

    async def api_policy(request: PanelInput) -> View:
        return await policy_view(ctx, res, f"apis/{segment(request.selected['name'])}")

    async def operation_policy(request: PanelInput) -> View:
        item = request.selected
        scope = f"apis/{segment(item['_api'])}/operations/{segment(item['name'])}"
        return await policy_view(ctx, res, scope)

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("apis", "APIs", apis, size=3),
                        Panel("definition", "Definition", detail, follows="apis", size=2),
                    ],
                    size=2,
                ),
                Split(
                    [
                        Panel("operations", "Operations", operations, follows="apis"),
                        Panel("apipolicy", "API policy", api_policy, follows="apis"),
                        Panel(
                            "oppolicy", "Operation policy", operation_policy, follows="operations"
                        ),
                    ],
                    size=3,
                ),
            ],
            direction="column",
        )
    )


def mcp_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def servers(_: PanelInput) -> View:
        items = await listing(ctx, res, "apis", MCP_API, {"$filter": "type eq 'mcp'"})
        items = [i for i in items if str(dig(i, "properties.type")).lower() == "mcp"]
        return table(
            items,
            [
                ("MCP server", lambda a: dig(a, "properties.displayName") or a.get("name")),
                ("Path", "properties.path"),
                (
                    "Source",
                    lambda a: (
                        "External"
                        if dig(a, "properties.serviceUrl") or dig(a, "properties.backendId")
                        else "From an API"
                    ),
                ),
                ("Transport", "properties.mcpProperties.transportType"),
            ],
            empty="No MCP servers",
            note=f"Uses preview API {MCP_API}",
        )

    async def tools(request: PanelInput) -> View:
        api = segment(request.selected["name"])
        items = await listing(ctx, res, f"apis/{api}/tools", MCP_API)
        if not items:
            items = request.selected.get("properties", {}).get("mcpTools") or []
        return table(
            items,
            [
                ("Tool", lambda t: dig(t, "properties.displayName") or t.get("name")),
                ("Description", lambda t: dig(t, "properties.description") or t.get("description")),
            ],
            empty="No tools listed. External servers discover tools at run time.",
        )

    async def server_policy(request: PanelInput) -> View:
        scope = f"apis/{segment(request.selected['name'])}"
        return await policy_view(ctx, res, scope, MCP_API)

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("servers", "MCP servers", servers, size=3),
                        Panel("definition", "Definition", detail, follows="servers", size=2),
                    ]
                ),
                Split(
                    [
                        Panel("tools", "Tools", tools, follows="servers"),
                        Panel("policy", "Server policy", server_policy, follows="servers"),
                    ]
                ),
            ],
            direction="column",
        )
    )


def products_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def products(_: PanelInput) -> View:
        return table(
            await listing(ctx, res, "products"),
            [
                ("Product", lambda p: dig(p, "properties.displayName") or p.get("name")),
                ("State", "properties.state"),
                ("Key required", "properties.subscriptionRequired"),
                ("Approval", "properties.approvalRequired"),
            ],
            empty="No products",
        )

    async def members(request: PanelInput) -> View:
        name = segment(request.selected["name"])
        return table(
            await listing(ctx, res, f"products/{name}/apis"),
            [
                ("API", lambda a: dig(a, "properties.displayName") or a.get("name")),
                ("Path", "properties.path"),
            ],
            empty="No APIs in this product",
        )

    async def product_policy(request: PanelInput) -> View:
        return await policy_view(ctx, res, f"products/{segment(request.selected['name'])}")

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("products", "Products", products, size=3),
                        Panel("definition", "Definition", detail, follows="products", size=2),
                    ]
                ),
                Split(
                    [
                        Panel("members", "APIs", members, follows="products"),
                        Panel("policy", "Product policy", product_policy, follows="products"),
                    ]
                ),
            ],
            direction="column",
        )
    )


def backends_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def backends(_: PanelInput) -> View:
        def breaker(item: dict) -> str:
            rules = dig(item, "properties.circuitBreaker.rules") or []
            return f"{len(rules)} rule(s)" if rules else ""

        def members(item: dict) -> str:
            pool = dig(item, "properties.pool.services") or []
            return f"{len(pool)} members" if pool else ""

        return table(
            await listing(ctx, res, "backends"),
            [
                ("Backend", "name"),
                ("Type", lambda b: dig(b, "properties.type") or "Single"),
                ("URL", "properties.url"),
                ("Pool", members),
                ("Circuit breaker", breaker),
            ],
            empty="No backends",
        )

    return PanelsView(
        Split(
            [
                Panel("backends", "Backends", backends, size=2),
                Panel("detail", "Detail", detail, follows="backends", size=3),
            ],
            direction="column",
        )
    )


def gateway_workspace(res: Resource, ctx: Context) -> PanelsView:
    """Which AI gateway policies are set globally and on each API."""

    async def scopes(_: PanelInput) -> View:
        apis = await listing(ctx, res, "apis")
        targets = [("All APIs (global)", "")] + [
            (dig(a, "properties.displayName") or a["name"], f"apis/{segment(a['name'])}")
            for a in apis[:SCAN_LIMIT]
        ]
        limit = asyncio.Semaphore(5)

        async def scan(label: str, scope: str) -> Row:
            async with limit:
                try:
                    text = await policy_text(ctx, res, scope)
                except PluginError as error:
                    return Row([label, *["?"] * len(GATEWAY)], data=str(error))
            found = gateway_features(text)
            return Row(
                [label, *["yes" if found[name] else "-" for name in GATEWAY]],
                data=text or "No policy is set at this level.",
            )

        rows = list(await asyncio.gather(*(scan(*t) for t in targets)))
        note = "Global and API level only. Product and operation policies are not scanned."
        if len(apis) > SCAN_LIMIT:
            note = f"First {SCAN_LIMIT} of {len(apis)} APIs. " + note
        return TableView(["Scope", *GATEWAY], rows, note=note)

    async def policy(request: PanelInput) -> View:
        return TextView(request.selected)

    return PanelsView(
        Split(
            [
                Panel("scopes", "AI gateway coverage", scopes, size=2),
                Panel("policy", "Policy", policy, follows="scopes", size=3),
            ],
            direction="column",
        )
    )


def configuration(res: Resource, ctx: Context) -> PanelsView:
    def category(name: str, path: str, *columns: tuple[str, str]) -> Category:
        async def load() -> View:
            items = await listing(ctx, res, path)
            if path == "namedValues":
                for item in items:  # values may hold keys even when not marked secret
                    item.get("properties", {}).pop("value", None)
            return table(items, [("Name", "name"), *columns], empty=f"No {name.lower()}")

        return Category(name, load)

    async def global_policy() -> View:
        return await policy_view(ctx, res, "")

    return browser(
        [
            category("Named values", "namedValues", ("Secret", "properties.secret")),
            category(
                "Subscriptions",
                "subscriptions",
                ("Display name", "properties.displayName"),
                ("State", "properties.state"),
            ),
            Category("Global policy", global_policy),
            category(
                "Policy fragments", "policyFragments", ("Description", "properties.description")
            ),
            category("Loggers", "loggers", ("Type", "properties.loggerType")),
            category(
                "Diagnostics", "diagnostics", ("Sampling %", "properties.sampling.percentage")
            ),
            category("Gateways", "gateways", ("Description", "properties.description")),
            category("Version sets", "apiVersionSets", ("Scheme", "properties.versioningScheme")),
            category("Workspaces", "workspaces", ("Display name", "properties.displayName")),
            category("Certificates", "certificates", ("Expires", "properties.expirationDate")),
        ]
    )


def traffic_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def ranges(_: PanelInput) -> View:
        return TableView(["Time range"], [Row([r.label], data=r) for r in RANGES])

    async def requests(period: Range) -> metrics.Series:
        return await metrics.query(
            ctx, res.id, ["Requests"], period, split=("GatewayResponseCodeCategory",)
        )

    async def average(name: str, period: Range) -> list[float]:
        try:
            found = await metrics.query(ctx, res.id, [name], period, "Average")
        except PluginError:
            return []  # some tiers do not emit every metric
        return found.get(name, {}).get("", [])

    async def totals(request: PanelInput) -> View:
        period: Range = request.selected
        by_code = (await requests(period)).get("Requests", {})
        items = [("Requests", f"{sum(map(sum, by_code.values())):,.0f}")]
        for name, label in (
            ("Duration", "Gateway duration (ms)"),
            ("BackendDuration", "Backend duration (ms)"),
            ("Capacity", "Capacity (%)"),
        ):
            points = await average(name, period)
            if points:
                items.append((label, f"{metrics.mean(points):,.0f}"))
        return StatsView(items)

    async def codes(request: PanelInput) -> View:
        by_code = (await requests(request.selected)).get("Requests", {})
        items = sorted((code or "(not reported)", sum(p)) for code, p in by_code.items())
        return BarsView(items, unit="requests", note="" if items else "No requests")

    async def trend(request: PanelInput) -> View:
        by_code = (await requests(request.selected)).get("Requests", {})
        series = sorted(by_code.items())
        duration = await average("Duration", request.selected)
        if duration:
            series.append(("Duration (ms)", duration))
        return TrendView(series, note=f"{request.selected.interval} steps")

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("range", "Range", ranges),
                        Panel("totals", "Totals", totals, follows="range", size=3),
                    ],
                    size=2,
                ),
                Split(
                    [
                        Panel("codes", "Response classes", codes, follows="range"),
                        Panel("trend", "Trend", trend, follows="range", size=2),
                    ],
                    size=3,
                ),
            ],
            direction="column",
        )
    )


WORKSPACES = {
    "apis": ("APIs", apis_workspace),
    "mcp": ("MCP servers", mcp_workspace),
    "products": ("Products", products_workspace),
    "backends": ("Backends", backends_workspace),
    "gateway": ("AI gateway", gateway_workspace),
    "config": ("Configuration", configuration),
    "traffic": ("Traffic", traffic_workspace),
}


class ApimPlugin:
    api_version = API_VERSION
    name = "apim"
    resource_types = (SERVICE,)
    aliases = ("apim",)

    def tabs(self, res: Resource) -> list[Tab]:
        return [Tab(key, title) for key, (title, _) in WORKSPACES.items()]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id not in WORKSPACES:
            raise PluginError(f"Unknown tab: {tab_id}")
        return WORKSPACES[tab_id][1](res, ctx)
