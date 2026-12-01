"""Every Foundry account in scope on one screen."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence

from azpane.api import (
    Context,
    Mark,
    Panel,
    PanelInput,
    PanelsView,
    Resource,
    Row,
    Split,
    StatsView,
    TableView,
    View,
)

from .billing import breakdown_panels
from .common import optional
from .cost import cost_view, money, spend_by_account, spend_of
from .readiness import ORDER, assess, health_view, score

KINDS = ("aiservices", "openai")
MAX_ACCOUNTS = 40


def estate_view(resources: Sequence[Resource], ctx: Context, cache: dict) -> View:
    accounts = [r for r in resources if r.kind.lower() in KINDS]
    if not accounts:
        return TableView(["Account"], [], note="No Foundry accounts in this scope")
    shown = sorted(accounts, key=lambda r: r.name)[:MAX_ACCOUNTS]
    limit = asyncio.Semaphore(4)
    shared: dict[str, asyncio.Task] = {}

    async def one(resource: Resource) -> dict:
        async with limit:
            result, problem = await optional(assess(ctx, resource))
        return {"resource": resource, "result": result, "problem": problem, "spend": None}

    async def costs() -> tuple[dict, str]:
        found: dict = {}
        problem = ""
        for sub in sorted({r.subscription_id for r in shown}):
            mine = [r for r in shown if r.subscription_id == sub]
            spends, refused = await optional(spend_by_account(ctx, cache, sub, mine), {})
            found.update(spends)
            problem = problem or refused
        return found, problem

    async def gather() -> list[dict]:
        found, (spends, problem) = await asyncio.gather(
            asyncio.gather(*(one(r) for r in shown)), costs()
        )
        for item in found:
            item["spend"] = spends.get(item["resource"].id)
            item["cost_problem"] = problem
        return list(found)

    async def collected() -> list[dict]:
        task = shared.get("task")
        if task is None or task.done() and task.exception() is not None:
            task = shared["task"] = asyncio.ensure_future(gather())
        return await asyncio.shield(task)

    async def tiles(_: PanelInput) -> View:
        found = await collected()
        checks = [c for f in found if f["result"] for c in f["result"][1]]
        spends = [f["spend"] for f in found if f["spend"]]
        currencies = {s.currency for s in spends if s.currency}
        total = ""
        if len(currencies) == 1:
            total = money(sum(s.month for s in spends), next(iter(currencies)))
        failing = sum(c.tone == "bad" for c in checks)
        retiring = sum(c.id == "retirement" and c.tone in ("bad", "warn") for c in checks)
        notes = []
        if len(shown) < len(accounts):
            notes.append(f"Showing the first {len(shown)} accounts.")
        if any(f["cost_problem"] for f in found):
            notes.append(
                "Some cost is missing. It needs Cost Management Reader on the subscription."
            )
        if any(s.partial for s in spends):
            notes.append("Cost is partial, so totals may be low.")
        return StatsView(
            [
                ("Accounts", str(len(accounts))),
                ("Failing checks", Mark(str(failing), "bad" if failing else "ok")),
                (
                    "With retiring models",
                    Mark(str(retiring), "warn" if retiring else "ok"),
                ),
                ("Month to date", total or "see accounts"),
            ],
            note=" ".join(notes),
        )

    def rank(item: dict) -> tuple:
        if not item["result"]:
            return (0, 0, item["resource"].name)
        checks = item["result"][1]
        return (
            1,
            -sum(c.tone == "bad" for c in checks) * 100 - sum(c.tone == "warn" for c in checks),
            item["resource"].name,
        )

    async def table(_: PanelInput) -> View:
        rows = []
        for item in sorted(await collected(), key=rank):
            resource, spend = item["resource"], item["spend"]
            if item["result"]:
                checks = sorted(item["result"][1], key=lambda c: ORDER[c.tone])
                ready = score(checks)
                worst = next((c for c in checks if c.tone in ("bad", "warn")), None)
                finding = f"{worst.area}: {worst.detail}" if worst else "All checks pass"
            else:
                ready, finding = Mark("unknown", "dim"), item["problem"]

            def opener(res: Resource = resource):
                async def open_health() -> View:
                    return health_view(res, ctx, cache)

                return open_health

            rows.append(
                Row(
                    [
                        resource.name,
                        resource.location,
                        ready,
                        money(spend.month, spend.currency) if spend else "",
                        money(spend.projected, spend.currency) if spend else "",
                        finding,
                    ],
                    data=resource,
                    open=opener(),
                    title=resource.name,
                )
            )
        return TableView(
            [
                "Account (Enter: health)",
                "Region",
                "Ready",
                "Month to date",
                "Projected",
                "Most urgent",
            ],
            rows,
        )

    async def cost(request: PanelInput) -> View:
        resource = request.selected
        spend = await spend_of(ctx, cache, resource)

        async def open_cost() -> View:
            return cost_view(resource, ctx, cache, breakdown_panels(resource, ctx, cache))

        return TableView(
            ["Meter (Enter: cost and budgets)", spend.currency or "Cost"],
            [
                Row([name, f"{value:,.2f}"], open=open_cost, title=f"{resource.name} cost")
                for name, value in sorted(spend.meters.items(), key=lambda kv: -kv[1])[:10]
            ],
            note=f"Top meters, {spend.meter_window}",
        )

    return PanelsView(
        Split(
            [
                Panel("tiles", "Foundry estate", tiles, size=2),
                Panel("accounts", "Accounts, most urgent first", table, size=5),
                Panel("cost", "Cost drivers", cost, follows="accounts", size=3),
            ],
            direction="column",
        )
    )
