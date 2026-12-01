"""Spend, projection and budgets for a Foundry account."""

from __future__ import annotations

import calendar
import re
import time
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from azpane.api import (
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
    StatsView,
    TableView,
    TrendView,
    View,
)
from azpane.helpers import dig

from .common import arm_change, document, optional, seg, split_list

QUERY_API = "2025-03-01"
BUDGET_API = "2024-08-01"
CACHE_SECONDS = 300
_EMAIL = re.compile(r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")


def today() -> date:
    return datetime.now(UTC).date()


def group_scope(resource: Resource) -> str:
    return f"/subscriptions/{resource.subscription_id}/resourceGroups/{resource.resource_group}"


async def cost_query(ctx: Context, cache: dict, scope: str, body: dict) -> list[dict]:
    """Run a cost query. Results are kept for five minutes: the API throttles hard."""
    key = ("cost", ctx.tenant_id, scope, repr(body))
    found = cache.get(key)
    if found and time.monotonic() - found[0] < CACHE_SECONDS:
        return found[1]
    result = await ctx.arm_query(
        f"{scope}/providers/Microsoft.CostManagement/query", QUERY_API, body
    )
    names = [c.get("name") for c in dig(result, "properties.columns") or []]
    rows = [dict(zip(names, r, strict=False)) for r in dig(result, "properties.rows") or []]
    if dig(result, "properties.nextLink"):
        rows.append({"_partial": True})
    cache[key] = (time.monotonic(), rows)
    return rows


def daily_body(resource_ids: list[str], start: date, end: date, group_by: str = "Meter") -> dict:
    return {
        "type": "ActualCost",
        "timeframe": "Custom",
        "timePeriod": {
            "from": f"{start.isoformat()}T00:00:00Z",
            "to": f"{end.isoformat()}T23:59:59Z",
        },
        "dataset": {
            "granularity": "Daily",
            "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": group_by}],
            "filter": {
                "dimensions": {"name": "ResourceId", "operator": "In", "values": resource_ids}
            },
        },
    }


@dataclass
class Spend:
    currency: str = ""
    month: float = 0.0
    previous: float = 0.0
    projected: float | None = None
    days: list[float] = field(default_factory=list)  # last 30 days, oldest first
    meters: dict[str, float] = field(default_factory=dict)
    meter_window: str = "this month"
    partial: bool = False  # the service split the result, so totals may be low


def usage_day(value: Any) -> date | None:
    text = str(value)[:10].replace("-", "")[:8]
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError:
        return None


def summarise(rows: list[dict], now: date) -> Spend:
    spend = Spend()
    this_month = now.replace(day=1)
    previous_month = (this_month - timedelta(days=1)).replace(day=1)
    by_day: dict[date, float] = {}
    recent: dict[str, float] = {}
    for row in rows:
        spend.partial = spend.partial or bool(row.get("_partial"))
        day = usage_day(row.get("UsageDate"))
        if day is None:
            continue
        cost = float(row.get("Cost", row.get("totalCost", 0)) or 0)
        meter = str(row.get("Meter") or "other")
        spend.currency = spend.currency or str(row.get("Currency", ""))
        by_day[day] = by_day.get(day, 0) + cost
        if day >= this_month:
            spend.month += cost
            spend.meters[meter] = spend.meters.get(meter, 0) + cost
        elif day >= previous_month:
            spend.previous += cost
        if day > now - timedelta(days=30):
            recent[meter] = recent.get(meter, 0) + cost
    spend.days = [by_day.get(now - timedelta(days=n), 0.0) for n in range(29, -1, -1)]
    if not spend.meters:
        spend.meters, spend.meter_window = recent, "last 30 days"
    elapsed = max((d.day for d in by_day if d >= this_month), default=0)
    if elapsed:
        total = calendar.monthrange(now.year, now.month)[1]
        spend.projected = spend.month / elapsed * total
    return spend


def window() -> tuple[date, date]:
    """The start of last month, and today."""
    now = today()
    return (now.replace(day=1) - timedelta(days=1)).replace(day=1), now


async def spend_of(ctx: Context, cache: dict, resource: Resource) -> Spend:
    start, now = window()
    rows = await cost_query(
        ctx, cache, group_scope(resource), daily_body([resource.id], start, now)
    )
    return summarise(rows, now)


async def spend_by_account(
    ctx: Context, cache: dict, subscription_id: str, resources: list[Resource]
) -> dict[str, Spend]:
    """One query for a whole subscription: the cost service throttles hard."""
    start, now = window()
    body = daily_body(sorted(r.id for r in resources), start, now, "ResourceId")
    rows = await cost_query(ctx, cache, f"/subscriptions/{subscription_id}", body)
    currency = next((str(r["Currency"]) for r in rows if r.get("Currency")), "")
    result = {}
    for resource in resources:
        mine = [
            r
            for r in rows
            if r.get("_partial") or str(r.get("ResourceId", "")).lower() == resource.id.lower()
        ]
        spend = summarise(mine, now)
        spend.currency = spend.currency or currency
        result[resource.id] = spend
    return result


async def budgets_of(ctx: Context, resource: Resource) -> list[dict]:
    """Budgets at the resource group and subscription that count this account."""
    found: list[dict] = []
    problems = []
    for label, scope in (
        ("resource group", group_scope(resource)),
        ("subscription", f"/subscriptions/{resource.subscription_id}"),
    ):
        items, problem = await optional(
            ctx.arm_get_all(f"{scope}/providers/Microsoft.Consumption/budgets", BUDGET_API), []
        )
        if problem:
            problems.append(problem)
        for item in items:
            if covers(item, resource.id):
                found.append({**item, "_scope": scope, "_level": label})
    if problems and not found:
        raise PluginError(problems[0])
    return found


def covers(budget: dict, resource_id: str) -> bool:
    """False only if the budget's filter clearly leaves this resource out."""
    text = dig(budget, "properties.filter") or {}
    clauses = text.get("and") or [text]
    for clause in clauses:
        dimension = clause.get("dimensions") or {}
        if str(dimension.get("name", "")).lower() == "resourceid":
            values = [str(v).lower() for v in dimension.get("values") or []]
            return resource_id.lower() in values
    return True


def used(budget: dict) -> float | None:
    amount = dig(budget, "properties.amount")
    spent = dig(budget, "properties.currentSpend.amount")
    if not amount or spent == "":
        return None
    return float(spent) / float(amount)


def used_mark(budget: dict) -> Mark:
    share = used(budget)
    if share is None:
        return Mark("")
    return Mark(f"{share:.0%}", "bad" if share >= 1 else "warn" if share >= 0.8 else "ok")


def money(value: float | None, currency: str) -> str:
    return "" if value is None else f"{value:,.2f} {currency}".strip()


GRAINS = ("Monthly", "Quarterly", "Annually")
LEVELS = ("Resource group", "Subscription")
MAX_NOTICES = 5
MAX_EMAILS = 5
_ACTION_GROUP = re.compile(
    r"/subscriptions/[^/]+/resourceGroups/[^/]+/providers/microsoft\.insights/actionGroups/[^/]+",
    re.IGNORECASE,
)


def budget_body(resource: Resource, v: dict, now: date) -> dict:
    emails = split_list(v.get("emails") or "")
    group = (v.get("action_group") or "").strip()
    if group and not _ACTION_GROUP.fullmatch(group):
        raise PluginError("The action group must be a full resource ID")
    if not (emails or group) or not all(_EMAIL.fullmatch(e) for e in emails):
        raise PluginError("Give email addresses, separated by commas, or an action group")
    if len(emails) > MAX_EMAILS:
        raise PluginError(f"A budget alert takes at most {MAX_EMAILS} email addresses")
    try:
        thresholds = [float(t) for t in split_list(v["thresholds"])]
    except ValueError:
        raise PluginError("Thresholds must be numbers, such as 50, 80, 100") from None
    if v["amount"] <= 0:
        raise PluginError("The amount must be more than zero")
    count = len(thresholds) + bool(v["forecast"])
    if not thresholds or count > MAX_NOTICES:
        raise PluginError(f"A budget takes 1 to {MAX_NOTICES} alerts, counting the forecast alert")
    if any(not 0.01 <= t <= 1000 for t in thresholds):
        raise PluginError("Thresholds run from 0.01 to 1000 percent")

    def notice(threshold: float, kind: str) -> dict:
        found = {
            "enabled": True,
            "operator": "GreaterThan",
            "threshold": threshold,
            "thresholdType": kind,
            "contactEmails": emails,
        }
        if group:
            found["contactGroups"] = [group]
        return found

    notifications = {f"actual_{t:g}".replace(".", "_"): notice(t, "Actual") for t in thresholds}
    if v["forecast"]:
        notifications["forecast_100"] = notice(100, "Forecasted")
    start = now.replace(day=1)
    properties: dict[str, Any] = {
        "category": "Cost",
        "amount": v["amount"],
        "timeGrain": v.get("grain") or GRAINS[0],
        "timePeriod": {
            "startDate": f"{start.isoformat()}T00:00:00Z",
            "endDate": f"{start.year + 5}-{start.month:02d}-01T00:00:00Z",
        },
        "notifications": notifications,
    }
    if not v["whole_group"]:
        properties["filter"] = {
            "dimensions": {"name": "ResourceId", "operator": "In", "values": [resource.id]}
        }
    return {"properties": properties}


def create_budget(resource: Resource, v: dict) -> Change:
    name = v["name"].strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{1,63}", name):
        raise PluginError("Use letters, numbers, hyphens or underscores in the budget name")
    scope = group_scope(resource)
    if v.get("level") == LEVELS[1]:
        scope = f"/subscriptions/{resource.subscription_id}"
    grain = (v.get("grain") or GRAINS[0]).lower()
    return arm_change(
        "PUT",
        f"{scope}/providers/Microsoft.Consumption/budgets/{seg(name)}",
        BUDGET_API,
        f"Create {grain} budget {name}: {v['amount']:g}",
        budget_body(resource, v, today()),
    )


def budget_fields(resource: Resource, suggested: float | str = "") -> list[Field]:
    return [
        Field("name", "Budget name", default=f"{resource.name}-monthly"),
        Field(
            "amount",
            "Amount each period, in the billing currency",
            "number",
            suggested,
        ),
        Field("grain", "Resets", "choice", GRAINS[0], GRAINS),
        Field("level", "Keep the budget on the", "choice", LEVELS[0], LEVELS),
        Field(
            "whole_group",
            "Count everything at that level, not just this account",
            "bool",
            False,
        ),
        Field("thresholds", "Alert at these percentages", default="50, 80, 100"),
        Field("forecast", "Also alert when the forecast passes 100%", "bool", True),
        Field("emails", "Alert email addresses (up to 5)", required=False),
        Field("action_group", "Action group resource ID", required=False),
    ]


def budget_operations(resource: Resource) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        return create_budget(resource, v)

    def path(item: dict) -> str:
        return f"{item['_scope']}/providers/Microsoft.Consumption/budgets/{seg(item['name'])}"

    def edit(item: dict, v: dict) -> Change:
        if v["amount"] <= 0:
            raise PluginError("The amount must be more than zero")
        keep = {
            k: value
            for k, value in (item.get("properties") or {}).items()
            if k not in ("currentSpend", "forecastSpend")
        }
        body: dict[str, Any] = {"properties": {**keep, "amount": v["amount"]}}
        if item.get("eTag"):
            body["eTag"] = item["eTag"]
        return arm_change(
            "PUT", path(item), BUDGET_API, f"Set budget {item['name']} to {v['amount']:g}", body
        )

    def delete(item: dict, _: dict) -> Change:
        return arm_change("DELETE", path(item), BUDGET_API, f"Delete budget {item['name']}")

    return [
        Operation(
            "n",
            "New budget",
            new,
            fields=budget_fields(resource),
            needs_row=False,
            warning="A budget alerts after a daily check. It does not stop spending.",
        ),
        Operation(
            "e",
            "Change amount",
            edit,
            fields=lambda b: [Field("amount", "Amount", "number", dig(b, "properties.amount"))],
        ),
        Operation("d", "Delete", delete, confirm_name=lambda b: str(b.get("name"))),
    ]


def cost_view(resource: Resource, ctx: Context, cache: dict, breakdown: Split) -> PanelsView:
    async def spend() -> Spend:
        return await spend_of(ctx, cache, resource)

    async def totals(_: PanelInput) -> View:
        found = await spend()
        budgets, _problem = await optional_budgets(ctx, resource)
        tightest = min(
            (b for b in budgets if dig(b, "properties.amount")),
            key=lambda b: float(dig(b, "properties.amount")),
            default=None,
        )
        projected: Any = money(found.projected, found.currency) or "no data yet"
        items: list[tuple[str, Any]] = [
            ("Month to date", money(found.month, found.currency)),
            ("Last month", money(found.previous, found.currency)),
        ]
        if tightest:
            amount = float(dig(tightest, "properties.amount"))
            if found.projected is not None and tightest.get("properties", {}).get("filter"):
                over = found.projected > amount
                projected = Mark(str(projected), "bad" if over else "ok")
            items.append(("Smallest budget", money(amount, found.currency)))
            items.append(("Budget used", used_mark(tightest)))
        else:
            items.append(("Budget", Mark("none", "warn")))
        items.insert(1, ("Projected month end", projected))
        note = (
            "Actual cost for this account. It can lag by a day. The projection is "
            "a straight line from this month's daily cost."
        )
        if found.partial:
            note = "Partial result: the cost service split it, so totals may be low."
        return StatsView(items, note=note)

    async def budgets(_: PanelInput) -> View:
        items = await budgets_of(ctx, resource)
        rows = []
        for item in items:
            alerts = dig(item, "properties.notifications") or {}
            thresholds = sorted(n.get("threshold", 0) for n in alerts.values())
            rows.append(
                Row(
                    [
                        str(item.get("name")),
                        item["_level"],
                        f"{float(dig(item, 'properties.amount') or 0):,.0f}",
                        f"{float(dig(item, 'properties.currentSpend.amount') or 0):,.2f}",
                        used_mark(item),
                        ", ".join(f"{t:g}%" for t in thresholds) or Mark("no alerts", "warn"),
                    ],
                    data=item,
                )
            )
        return TableView(
            ["Budget", "Scope", "Amount", "Spent", "Used", "Alerts at"],
            rows,
            note="" if rows else "No budget covers this account. Press n to create one.",
        )

    async def budget(request: PanelInput) -> View:
        item = {k: v for k, v in request.selected.items() if not k.startswith("_")}
        return document([(str(item.get("name")), item.get("properties"))])

    async def trend(_: PanelInput) -> View:
        found = await spend()
        return TrendView(
            [(f"Daily cost, last 30 days ({found.currency})", found.days)],
            note="Today is usually incomplete.",
        )

    return PanelsView(
        Split(
            [
                Panel("totals", "Spend", totals, size=3),
                Split(
                    [
                        Panel(
                            "budgets",
                            "Budgets",
                            budgets,
                            size=3,
                            operations=budget_operations(resource),
                        ),
                        Panel("budget", "Budget detail", budget, follows="budgets", size=2),
                    ],
                    size=3,
                ),
                Split([Panel("trend", "Trend", trend, size=2), replace(breakdown, size=3)], size=5),
            ],
            direction="column",
        )
    )


async def optional_budgets(ctx: Context, resource: Resource) -> tuple[list[dict], str]:
    try:
        return await budgets_of(ctx, resource), ""
    except PluginError as exc:
        return [], str(exc)
