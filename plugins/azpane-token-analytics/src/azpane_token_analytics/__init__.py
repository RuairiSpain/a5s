"""Token, request, latency and cost analytics for Foundry accounts."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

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
    ScopeCommand,
    Split,
    StatsView,
    Tab,
    TableView,
    TrendView,
    View,
)
from azpane.metrics import RANGES, Range

from .demo import respond

ACCOUNT = "microsoft.cognitiveservices/accounts"
DEPLOYMENT = ("ModelDeploymentName",)
CORE = ["InputTokens", "OutputTokens", "TotalTokens", "ModelRequests"]
# Not every account emits these, so each is asked for on its own.
EXTRA = {
    "cacheReadInputTokens": "Cache read tokens",
    "AudioInputTokens": "Audio input tokens",
    "AudioOutputTokens": "Audio output tokens",
    "FoundryModelEstimatedCost": "Estimated cost, USD (preview)",
}
AVERAGES = {
    "TimeToResponse": "Time to response (ms)",
    "TimeToLastByte": "Time to last byte (ms)",
    "NormalizedTimeToFirstToken": "Normalised time to first token",
    "NormalizedTimeBetweenTokens": "Normalised time between tokens",
    "TokensPerSecond": "Tokens per second",
    "ProvisionedUtilization": "Provisioned utilisation (%)",
    "ModelAvailabilityRate": "Availability (%)",
}
ACCOUNT_LIMIT = 100


def compact(value: float) -> str:
    for size, suffix in ((1e9, "B"), (1e6, "M"), (1e3, "k")):
        if abs(value) >= size:
            return f"{value / size:.2f}{suffix}"
    return f"{value:,.0f}"


def total(series: metrics.Series, name: str, label: str | None = None) -> float:
    """Sum one metric, for one dimension value or all of them."""
    values = series.get(name, {})
    if label is None:
        return sum(sum(points) for points in values.values())
    return sum(values.get(label, []))


async def optional(
    ctx: Context, resource_id: str, name: str, period: Range, aggregation: str = "Total"
) -> metrics.Series:
    """A metric this account may not have. Errors give an empty result."""
    try:
        return await metrics.query(ctx, resource_id, [name], period, aggregation, DEPLOYMENT)
    except PluginError:
        return {}


@dataclass
class Selection:
    period: Range
    deployment: str


class Cache:
    """Results for one open workspace. Reloading the tab starts a new one."""

    def __init__(self, ctx: Context, resource_id: str) -> None:
        self.ctx = ctx
        self.resource_id = resource_id
        self._tasks: dict[tuple, asyncio.Task] = {}

    async def _once(self, key: tuple, start) -> Any:
        task = self._tasks.get(key)
        if task is None:
            task = self._tasks[key] = asyncio.ensure_future(start())
        try:
            return await asyncio.shield(task)
        except PluginError:
            self._tasks.pop(key, None)
            raise

    async def core(self, period: Range) -> metrics.Series:
        return await self._once(
            ("core", period),
            lambda: metrics.query(self.ctx, self.resource_id, CORE, period, split=DEPLOYMENT),
        )

    async def one(self, name: str, period: Range, aggregation: str = "Total") -> metrics.Series:
        return await self._once(
            (name, period, aggregation),
            lambda: optional(self.ctx, self.resource_id, name, period, aggregation),
        )


async def ranges(_: PanelInput) -> TableView:
    return TableView(["Time range"], [Row([r.label], data=r) for r in RANGES])


def account_workspace(res: Resource, ctx: Context) -> PanelsView:
    cache = Cache(ctx, res.id)

    async def totals(request: PanelInput) -> View:
        period: Range = request.selected
        core = await cache.core(period)
        extras = await asyncio.gather(*(cache.one(name, period) for name in EXTRA))
        items = [
            ("Total tokens", compact(total(core, "TotalTokens"))),
            ("Input tokens", compact(total(core, "InputTokens"))),
            ("Output tokens", compact(total(core, "OutputTokens"))),
            ("Requests", compact(total(core, "ModelRequests"))),
        ]
        for (name, label), series in zip(EXTRA.items(), extras, strict=True):
            value = total(series, name)
            if value:
                cost = name == "FoundryModelEstimatedCost"
                items.append((label, f"{value:,.2f}" if cost else compact(value)))
        return StatsView(items, note="Cost is Azure Monitor's estimate, not your bill.")

    async def deployments(request: PanelInput) -> View:
        period: Range = request.selected
        core = await cache.core(period)
        cost = await cache.one("FoundryModelEstimatedCost", period)
        names = sorted(
            {label for metric in core.values() for label in metric},
            key=lambda n: total(core, "TotalTokens", n),
            reverse=True,
        )
        everything = total(core, "TotalTokens")
        rows = []
        for name in names:
            tokens = total(core, "TotalTokens", name)
            requests = total(core, "ModelRequests", name)
            spend = total(cost, "FoundryModelEstimatedCost", name)
            rows.append(
                Row(
                    [
                        name or "(not reported)",
                        compact(total(core, "InputTokens", name)),
                        compact(total(core, "OutputTokens", name)),
                        compact(tokens),
                        f"{tokens / everything:.0%}" if everything else "",
                        compact(requests),
                        f"{tokens / requests:,.0f}" if requests else "",
                        f"{spend:,.2f}" if spend else "",
                    ],
                    data=Selection(period, name),
                )
            )
        columns = [
            "Deployment",
            "Input",
            "Output",
            "Total",
            "Share",
            "Requests",
            "Tokens/request",
            "Est. USD",
        ]
        note = "" if rows else "No token metrics in this time range"
        return TableView(columns, rows, note=note)

    async def share(request: PanelInput) -> View:
        core = await cache.core(request.selected)
        items = sorted(
            (
                (name or "(not reported)", sum(points))
                for name, points in core.get("TotalTokens", {}).items()
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        return BarsView(items[:10], unit="tokens", note="" if items else "No data")

    async def trend(request: PanelInput) -> View:
        chosen: Selection = request.selected
        core = await cache.core(chosen.period)
        series = [
            (label, core.get(name, {}).get(chosen.deployment, []))
            for name, label in (
                ("InputTokens", "Input tokens"),
                ("OutputTokens", "Output tokens"),
                ("ModelRequests", "Requests"),
            )
        ]
        return TrendView(series, note=f"{chosen.deployment}, {chosen.period.interval} steps")

    async def performance(request: PanelInput) -> View:
        chosen: Selection = request.selected
        results = await asyncio.gather(
            *(cache.one(name, chosen.period, "Average") for name in AVERAGES)
        )
        peak = await cache.one("ProvisionedUtilization", chosen.period, "Maximum")
        rows = []
        for (name, label), series in zip(AVERAGES.items(), results, strict=True):
            points = series.get(name, {}).get(chosen.deployment, [])
            if any(points):
                rows.append(Row([label, f"{metrics.mean(points):,.1f}"]))
        peaks = peak.get("ProvisionedUtilization", {}).get(chosen.deployment, [])
        if any(peaks):
            rows.append(Row(["Peak provisioned utilisation (%)", f"{max(peaks):,.1f}"]))
        note = "Average of the intervals with data" if rows else "No latency data"
        return TableView(["Measure", "Value"], rows, note=note)

    async def statuses(request: PanelInput) -> View:
        chosen: Selection = request.selected
        series = await cache._once(
            ("status", chosen.period),
            lambda: metrics.query(
                ctx,
                res.id,
                ["ModelRequests"],
                chosen.period,
                split=("ModelDeploymentName", "StatusCode"),
            ),
        )
        prefix = f"{chosen.deployment} / "
        items = sorted(
            (label.removeprefix(prefix), sum(points))
            for label, points in series.get("ModelRequests", {}).items()
            if label.startswith(prefix)
        )
        return BarsView(items, unit="requests", note="By HTTP status code" if items else "No data")

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("range", "Range", ranges),
                        Panel("totals", "Totals", totals, follows="range", size=4),
                    ],
                    size=2,
                ),
                Split(
                    [
                        Panel("deployments", "Deployments", deployments, follows="range", size=3),
                        Panel("share", "Tokens by deployment", share, follows="range", size=2),
                    ],
                    size=3,
                ),
                Split(
                    [
                        Panel("trend", "Trend", trend, follows="deployments", size=2),
                        Panel(
                            "performance", "Performance", performance, follows="deployments", size=2
                        ),
                        Panel("statuses", "Responses", statuses, follows="deployments"),
                    ],
                    size=3,
                ),
            ],
            direction="column",
        )
    )


async def all_accounts(resources: list[Resource], ctx: Context) -> PanelsView:
    """Compare token use across every account in the selected scope."""
    chosen = resources[:ACCOUNT_LIMIT]
    limit = asyncio.Semaphore(5)
    cache: dict[Range, list] = {}

    async def fetch(period: Range) -> list[tuple[Resource, metrics.Series | None, str]]:
        if period in cache:
            return cache[period]

        async def one(res: Resource):
            async with limit:
                try:
                    return res, await metrics.query(ctx, res.id, CORE, period), ""
                except PluginError as error:
                    return res, None, str(error)

        found = list(await asyncio.gather(*(one(r) for r in chosen)))
        found.sort(key=lambda f: total(f[1] or {}, "TotalTokens"), reverse=True)
        cache[period] = found
        return found

    async def accounts(request: PanelInput) -> View:
        found = await fetch(request.selected)
        rows = []
        for res, series, error in found:
            cells = [res.name, res.resource_group]
            if series is None:
                cells += ["", "", "", "", error]
            else:
                cells += [compact(total(series, name)) for name in CORE] + [""]

            async def open_account(res: Resource = res) -> View:
                return account_workspace(res, ctx)

            rows.append(Row(cells, open=open_account, data=res))
        note = "Enter opens an account" if rows else "No Foundry accounts in this scope"
        if len(resources) > len(chosen):
            note = f"First {len(chosen)} of {len(resources)} accounts. Narrow the scope."
        columns = ["Account", "Resource group", "Input", "Output", "Total", "Requests", "Problem"]
        return TableView(columns, rows, note=note)

    async def summary(request: PanelInput) -> View:
        found = await fetch(request.selected)
        series = [s for _, s, _ in found if s is not None]
        items = [
            (label, compact(sum(total(s, name) for s in series)))
            for name, label in zip(
                CORE, ("Input tokens", "Output tokens", "Total tokens", "Requests"), strict=True
            )
        ]
        items.append(("Accounts read", f"{len(series)} of {len(resources)}"))
        return StatsView(items)

    async def share(request: PanelInput) -> View:
        found = await fetch(request.selected)
        items = [(r.name, total(s, "TotalTokens")) for r, s, _ in found if s is not None]
        return BarsView(items[:10], unit="tokens", note="" if items else "No data")

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("range", "Range", ranges),
                        Panel("summary", "Scope totals", summary, follows="range", size=4),
                    ],
                    size=2,
                ),
                Panel("accounts", "Accounts", accounts, follows="range", size=3),
                Panel("share", "Top accounts", share, follows="range", size=3),
            ],
            direction="column",
        )
    )


class TokenAnalyticsPlugin:
    api_version = API_VERSION
    name = "token-analytics"
    resource_types = (ACCOUNT,)
    aliases = ("usage",)
    scope_commands = (ScopeCommand("tokens", "Token analytics", (ACCOUNT,), all_accounts),)

    def tabs(self, res: Resource) -> list[Tab]:
        return [Tab("tokens", "Tokens")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "tokens":
            return account_workspace(res, ctx)
        raise PluginError(f"Unknown tab: {tab_id}")
