"""Monitoring views that apply to any resource."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from azpane import metrics
from azpane.api import (
    Context,
    Panel,
    PanelInput,
    PanelsView,
    Resource,
    Split,
    TrendView,
    View,
)
from azpane.arm import tail
from azpane.helpers import Category, browser, dig, json_view, table

DEFINITIONS = "2024-02-01"
SETTINGS = "2021-05-01-preview"
ACTIVITY = "2015-04-01"
ALERTS = "2019-03-01"
HEALTH = "2022-10-01"
AGGREGATIONS = {"Total", "Average", "Maximum", "Minimum", "Count"}


def metrics_explorer(res: Resource, ctx: Context) -> PanelsView:
    async def definitions(_: PanelInput) -> View:
        items = await ctx.arm_get_all(
            f"{res.id}/providers/Microsoft.Insights/metricDefinitions", DEFINITIONS
        )
        return table(
            items,
            [
                ("Metric", "name.value"),
                ("Display name", "name.localizedValue"),
                ("Unit", "unit"),
                ("Aggregation", "primaryAggregationType"),
                ("Category", "category"),
            ],
            empty="This resource publishes no metrics",
        )

    async def trend(request: PanelInput) -> View:
        name = dig(request.selected, "name.value")
        aggregation = dig(request.selected, "primaryAggregationType")
        if aggregation not in AGGREGATIONS:
            aggregation = "Average"
        found = await asyncio.gather(
            *(metrics.query(ctx, res.id, [name], r, aggregation) for r in metrics.RANGES)
        )
        series = [
            (period.label, result.get(name, {}).get("", []))
            for period, result in zip(metrics.RANGES, found, strict=True)
        ]
        series = [s for s in series if s[1]]
        note = f"{aggregation}. Gaps show as zero." if series else "No data in the last 30 days"
        return TrendView(series, note=note)

    return PanelsView(
        Split(
            [
                Panel("definitions", "Metrics", definitions, size=3),
                Panel("trend", "Trend", trend, follows="definitions", size=2),
            ],
            direction="column",
        )
    )


def monitoring(res: Resource, ctx: Context) -> PanelsView:
    async def settings_() -> View:
        items = await ctx.arm_get_all(
            f"{res.id}/providers/Microsoft.Insights/diagnosticSettings", SETTINGS
        )
        return table(
            items,
            [
                ("Setting", "name"),
                ("Workspace", lambda i: tail(dig(i, "properties.workspaceId"))),
                ("Storage", lambda i: tail(dig(i, "properties.storageAccountId"))),
                ("Event Hub", "properties.eventHubName"),
                (
                    "Log categories on",
                    lambda i: [
                        x.get("category") or x.get("categoryGroup")
                        for x in dig(i, "properties.logs") or []
                        if x.get("enabled")
                    ],
                ),
            ],
            empty="No diagnostic settings: resource logs are not being collected",
        )

    async def activity() -> View:
        end = datetime.now(timezone.utc)
        stamp = "%Y-%m-%dT%H:%M:%SZ"
        start = (end - timedelta(days=7)).strftime(stamp)
        quoted = res.id.replace("'", "''")
        body = await ctx.arm_get(
            f"/subscriptions/{res.subscription_id}/providers/Microsoft.Insights"
            "/eventtypes/management/values",
            ACTIVITY,
            {
                "$filter": f"eventTimestamp ge '{start}' and eventTimestamp le "
                f"'{end.strftime(stamp)}' and resourceUri eq '{quoted}'"
            },
        )
        view = table(
            body.get("value", []),
            [
                ("Time", "eventTimestamp"),
                ("Operation", "operationName.localizedValue"),
                ("Status", "status.localizedValue"),
                ("Level", "level"),
                ("Caller", "caller"),
            ],
            empty="No activity in the last 7 days",
        )
        if body.get("nextLink"):
            return type(view)(view.columns, view.rows, note="Newest events only")
        return view

    async def alerts() -> View:
        items = await ctx.arm_get_all(
            f"/subscriptions/{res.subscription_id}/providers/Microsoft.AlertsManagement/alerts",
            ALERTS,
            {"targetResource": res.id, "timeRange": "7d"},
        )
        return table(
            items,
            [
                ("Alert", "name"),
                ("Severity", "properties.essentials.severity"),
                ("Condition", "properties.essentials.monitorCondition"),
                ("State", "properties.essentials.alertState"),
                ("Started", "properties.essentials.startDateTime"),
            ],
            empty="No alerts in the last 7 days",
        )

    async def health() -> View:
        return json_view(
            await ctx.arm_get(
                f"{res.id}/providers/Microsoft.ResourceHealth/availabilityStatuses/current",
                HEALTH,
            )
        )

    return browser(
        [
            Category("Diagnostic settings", settings_),
            Category("Activity log", activity),
            Category("Alerts", alerts),
            Category("Resource health", health),
        ]
    )
