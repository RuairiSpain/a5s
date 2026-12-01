"""Where the money went, what things cost and exports of the raw data."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from azpane.api import (
    BarsView,
    Change,
    Context,
    Field,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig

from .common import arm_change, document, optional, seg, status, when
from .cost import cost_query, group_scope, today

PRICE_API = "2026-06-01"
EXPORT_API = "2025-03-01"
PRICE_PAGES = 20
PRICE_PAGE_SIZE = 1000
PRICE_MATCHES = 100
RECURRENCE = ("Daily", "Weekly", "Monthly")
LEVELS = ("Resource group", "Subscription")
_STORAGE = re.compile(
    r"/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Storage/storageAccounts/[^/]+",
    re.IGNORECASE,
)

# key: (title, grouping type, grouping name, note)
BREAKDOWNS: dict[str, tuple[str, str, str, str]] = {
    "meter": ("By meter", "Dimension", "Meter", "Input, output and cached tokens bill apart."),
    "deployment": (
        "By deployment",
        "TagKey",
        "deployment",
        "From the deployment tag on cost records.",
    ),
    "project": (
        "By project",
        "TagKey",
        "project",
        "Preview tag, for models sold by Azure. Tag views need not add up to the total.",
    ),
    "agent": (
        "By agent",
        "TagKey",
        "agent.name",
        "The agent tag starts in November 2026. Older cost shows as untagged.",
    ),
    "group": (
        "Resource group, all resources",
        "Dimension",
        "ResourceId",
        "Includes partner models bought through Marketplace, which bill outside the account.",
    ),
}


# ---- breakdown --------------------------------------------------------------


def breakdown_body(resource: Resource, key: str) -> dict:
    _, kind, name, _ = BREAKDOWNS[key]
    end = today()
    start = end - timedelta(days=29)
    dataset: dict[str, Any] = {
        "granularity": "None",
        "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
        "grouping": [{"type": kind, "name": name}],
    }
    if key != "group":
        dataset["filter"] = {
            "dimensions": {"name": "ResourceId", "operator": "In", "values": [resource.id]}
        }
    return {
        "type": "ActualCost",
        "timeframe": "Custom",
        "timePeriod": {
            "from": f"{start.isoformat()}T00:00:00Z",
            "to": f"{end.isoformat()}T23:59:59Z",
        },
        "dataset": dataset,
    }


def totals_by(rows: list[dict], key: str) -> tuple[list[tuple[str, float]], str]:
    """(label, cost) pairs, largest first, and the currency."""
    _, kind, name, _ = BREAKDOWNS[key]
    sums: dict[str, float] = {}
    currency = ""
    for row in rows:
        if row.get("_partial"):
            continue
        label = row.get("TagValue") if kind == "TagKey" else row.get(name)
        label = str(label or "(not tagged)")
        if key == "group":
            label = label.rsplit("/", 1)[-1]
        sums[label] = sums.get(label, 0) + float(row.get("Cost", row.get("totalCost", 0)) or 0)
        currency = currency or str(row.get("Currency", ""))
    ordered = sorted(sums.items(), key=lambda kv: kv[1], reverse=True)
    return [(label, round(value, 2)) for label, value in ordered], currency


def breakdown_panels(resource: Resource, ctx: Context, cache: dict) -> Split:
    async def views(_: PanelInput) -> View:
        return TableView(["Last 30 days"], [Row([v[0]], data=k) for k, v in BREAKDOWNS.items()])

    async def chart(request: PanelInput) -> View:
        key = request.selected
        scope = group_scope(resource)
        rows = await cost_query(ctx, cache, scope, breakdown_body(resource, key))
        items, currency = totals_by(rows, key)
        note = BREAKDOWNS[key][3]
        if any(r.get("_partial") for r in rows):
            note = f"Partial result, so some cost is missing. {note}"
        return BarsView(items[:15], unit=currency, note=note if items else "No cost recorded")

    return Split(
        [
            Panel("views", "Break down", views),
            Panel("breakdown", "Cost", chart, follows="views", size=3),
        ]
    )


# ---- prices -----------------------------------------------------------------


async def search_prices(ctx: Context, subscription: str, text: str) -> tuple[list[dict], str]:
    """Look through the price sheet for meters whose name holds every word."""
    words = text.lower().split()
    path = f"/subscriptions/{subscription}/providers/Microsoft.Consumption/pricesheets/default"
    params = {"$expand": "properties/meterDetails", "$top": str(PRICE_PAGE_SIZE)}
    found: list[dict] = []
    read = 0
    for _ in range(PRICE_PAGES):
        body = await ctx.arm_get(path, PRICE_API, params)
        sheet = dig(body, "properties.pricesheets") or []
        read += len(sheet)
        for item in sheet:
            details = item.get("meterDetails") or {}
            haystack = " ".join(
                str(details.get(k, ""))
                for k in ("meterName", "meterCategory", "meterSubCategory", "serviceName")
            ).lower()
            if all(word in haystack for word in words):
                found.append(item)
        following = str(dig(body, "properties.nextLink") or "")
        token = parse_qs(urlsplit(following).query).get("$skiptoken")
        if len(found) >= PRICE_MATCHES or not token:
            break
        params = {**params, "$skiptoken": token[0]}
    else:
        following = "more"
    rest = " The sheet has more that were not searched." if following else ""
    return found[:PRICE_MATCHES], f"Searched {read:,} prices.{rest}"


def price_panel(resource: Resource, ctx: Context) -> Panel:
    async def load(request: PanelInput) -> View:
        items, note = await search_prices(ctx, resource.subscription_id, request.text)
        rows = []
        for item in items:
            details = item.get("meterDetails") or {}
            rows.append(
                Row(
                    [
                        str(details.get("meterName", "")),
                        str(details.get("meterSubCategory", "")),
                        str(item.get("unitOfMeasure", "")),
                        f"{item.get('unitPrice', '')} {item.get('currencyCode', '')}".strip(),
                    ],
                    data=item,
                )
            )
        return TableView(
            ["Meter", "Group", "Unit", "Unit price"],
            rows,
            note=note if rows else f"No match. {note}",
        )

    return Panel(
        "prices",
        "Your price sheet",
        load,
        prompt="Meter words, such as gpt-5 input, then Enter",
        size=3,
    )


# ---- exports ----------------------------------------------------------------


def export_body(v: dict) -> dict:
    storage = v["storage"].strip()
    if not _STORAGE.fullmatch(storage):
        raise PluginError("The storage account must be a full resource ID")
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{1,61})[a-z0-9]", v["container"]):
        raise PluginError("That is not a valid container name")
    start = today() + timedelta(days=1)
    return {
        "properties": {
            "format": "Csv",
            "definition": {
                "type": "ActualCost",
                "timeframe": "MonthToDate",
                "dataSet": {"granularity": "Daily"},
            },
            "deliveryInfo": {
                "destination": {
                    "resourceId": storage,
                    "container": v["container"],
                    "rootFolderPath": v["folder"],
                }
            },
            "schedule": {
                "status": "Active",
                "recurrence": v["recurrence"],
                "recurrencePeriod": {
                    "from": f"{start.isoformat()}T00:00:00Z",
                    "to": f"{start.year + 1}-{start.month:02d}-01T00:00:00Z",
                },
            },
        }
    }


def export_operations(resource: Resource) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        name = v["name"].strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{1,64}", name):
            raise PluginError("Use letters, numbers, hyphens or underscores in the export name")
        scope = group_scope(resource)
        if v["level"] == LEVELS[1]:
            scope = f"/subscriptions/{resource.subscription_id}"
        return arm_change(
            "PUT",
            f"{scope}/providers/Microsoft.CostManagement/exports/{seg(name)}",
            EXPORT_API,
            f"Create {v['recurrence'].lower()} cost export {name}",
            export_body(v),
        )

    def path(item: dict) -> str:
        return f"{item['_scope']}/providers/Microsoft.CostManagement/exports/{seg(item['name'])}"

    def run(item: dict, _: dict) -> Change:
        return arm_change("POST", f"{path(item)}/run", EXPORT_API, f"Run export {item['name']}")

    def delete(item: dict, _: dict) -> Change:
        return arm_change("DELETE", path(item), EXPORT_API, f"Delete export {item['name']}")

    return [
        Operation(
            "n",
            "New",
            new,
            fields=[
                Field("name", "Export name"),
                Field("level", "Export the cost of the", "choice", LEVELS[0], LEVELS),
                Field("recurrence", "How often", "choice", RECURRENCE[0], RECURRENCE),
                Field("storage", "Storage account resource ID"),
                Field("container", "Container", default="cost-exports"),
                Field("folder", "Folder", default="foundry"),
            ],
            needs_row=False,
            warning="Cost data will be written to that storage account every run.",
        ),
        Operation("x", "Run now", run),
        Operation("d", "Delete", delete, confirm_name=lambda i: str(i.get("name"))),
    ]


async def exports_of(ctx: Context, resource: Resource) -> tuple[list[dict], list[str]]:
    found: list[dict] = []
    problems = []
    for level, scope in (
        ("resource group", group_scope(resource)),
        ("subscription", f"/subscriptions/{resource.subscription_id}"),
    ):
        items, problem = await optional(
            ctx.arm_get_all(f"{scope}/providers/Microsoft.CostManagement/exports", EXPORT_API),
            [],
        )
        found += [{**i, "_scope": scope, "_level": level} for i in items]
        if problem:
            problems.append(problem)
    return found, problems


def prices_view(resource: Resource, ctx: Context) -> PanelsView:
    async def listed(_: PanelInput) -> View:
        items, problems = await exports_of(ctx, resource)
        rows = []
        for item in items:
            schedule = dig(item, "properties.schedule") or {}
            container = dig(item, "properties.deliveryInfo.destination.container")
            rows.append(
                Row(
                    [
                        str(item.get("name")),
                        item["_level"],
                        str(schedule.get("recurrence", "")),
                        status(schedule.get("status")),
                        str(container),
                    ],
                    data=item,
                )
            )
        note = "" if rows else "No exports. Press n to schedule one."
        if problems:
            note = f"Partial list. {problems[0]}"
        return TableView(["Export", "Level", "Runs", "Status", "Container"], rows, note=note)

    async def history(request: PanelInput) -> View:
        item = request.selected
        path = f"{item['_scope']}/providers/Microsoft.CostManagement/exports/{seg(item['name'])}"
        body = await ctx.arm_get(f"{path}/runHistory", EXPORT_API)
        rows = []
        for run in body.get("value") or []:
            props = run.get("properties") or {}
            rows.append(
                Row(
                    [
                        when(props.get("submittedTime")),
                        status(props.get("status")),
                        str(props.get("executionType", "")),
                        str(props.get("fileName", "")).rsplit("/", 1)[-1] or Mark("none", "dim"),
                    ],
                    data=run,
                )
            )
        return TableView(
            ["Submitted", "Status", "Type", "File"], rows, note="" if rows else "No runs yet"
        )

    async def about(_: PanelInput) -> View:
        return document(
            [
                (
                    "Prices",
                    "Prices come from the price sheet of your agreement, so Enterprise "
                    "Agreement discounts show there. Not every agreement type returns it. "
                    "The portal can download price sheets for EA and Microsoft Customer "
                    "Agreement accounts.",
                ),
                (
                    "Access",
                    "Reading cost needs Cost Management Reader or similar. Foundry roles "
                    "do not grant it. Budgets and exports need Cost Management Contributor "
                    "or Contributor.",
                ),
                ("Delay", "Cost arrives 8 to 24 hours after use."),
            ]
        )

    return PanelsView(
        Split(
            [
                Split(
                    [price_panel(resource, ctx), Panel("about", "Notes", about, size=2)],
                    size=3,
                ),
                Split(
                    [
                        Panel(
                            "exports",
                            "Scheduled exports",
                            listed,
                            size=3,
                            operations=export_operations(resource),
                        ),
                        Panel("history", "Runs", history, follows="exports", size=2),
                    ],
                    size=2,
                ),
            ],
            direction="column",
        )
    )
