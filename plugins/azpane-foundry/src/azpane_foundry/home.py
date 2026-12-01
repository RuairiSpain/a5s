"""The project home: what needs attention, and how the agents are doing."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from azpane.api import (
    Context,
    Mark,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Row,
    Split,
    StatsView,
    TableView,
    TrendView,
    View,
)
from azpane.helpers import dig

from .agents import agent_rows, agents_view, kind_of, sessions_view
from .common import (
    EVALUATIONS,
    Project,
    count,
    optional,
    percent,
    seg,
)
from .evaluate import PASS_TARGET, automate_view, counts, eval_runs, evaluate_view, pass_rate
from .monitor import insights_of, monitor_view, monitors_of
from .readiness import RETIRE_BAD_DAYS, RETIRE_WARN_DAYS, deployments_with_retirement
from .traces import (
    RUNS,
    SLOW_MS,
    Telemetry,
    duration_mark,
    quoted,
    run_table,
    trace_panels,
)

SUCCESS_TARGET = 0.95

STATS = (
    RUNS
    + """| summarize runs = count(), failed = countif(errors > 0), p50 = percentile(ms, 50),
    p95 = percentile(ms, 95), tokens = sum(tokens) by agent
| order by runs desc"""
)
TOTALS = (
    RUNS
    + """| summarize runs = count(), failed = countif(errors > 0),
    p95 = percentile(ms, 95), tokens = sum(tokens)"""
)
HOURLY = (
    RUNS
    + """| summarize runs = count(), failed = countif(errors > 0),
    p95 = percentile(ms, 95), tokens = sum(tokens) by hour = bin(start, 1h)
| order by hour asc"""
)


@dataclass
class Item:
    tone: str
    area: str
    text: str
    open: Callable[[], Awaitable[View]] | None = None


def success_mark(runs: float, failed: float) -> Mark:
    if not runs:
        return Mark("no runs", "dim")
    share = 1 - failed / runs
    tone = "ok" if share >= SUCCESS_TARGET else "bad"
    return Mark(percent(runs - failed, runs), tone)


class Home:
    """Collects the signals once and shares them between the panels."""

    def __init__(self, project: Project, telemetry: Telemetry, ctx: Context) -> None:
        self.project = project
        self.telemetry = telemetry
        self.ctx = ctx

    # ---- telemetry -----------------------------------------------------

    async def totals(self) -> dict:
        rows = await self.telemetry.query(TOTALS)
        return rows[0] if rows else {}

    async def agent_stats(self) -> list[dict]:
        return await self.telemetry.query(STATS)

    def failed_traces(self, agent: str, slow: bool = False) -> Callable[[], Awaitable[View]]:
        async def open_traces() -> View:
            async def runs(_: PanelInput) -> View:
                match = f"| where agent == {quoted(agent)}" if agent else ""
                order = (
                    f"| where ms > {SLOW_MS} | order by ms desc"
                    if slow
                    else "| order by errors desc, start desc"
                )
                rows = await self.telemetry.query(f"{RUNS}{match}\n{order}\n| take 100")
                return run_table(rows)

            panel = Panel("runs", f"Traces of {agent or 'all agents'}", runs, size=2)
            return PanelsView(trace_panels(panel, self.telemetry))

        return open_traces

    # ---- attention list ------------------------------------------------

    async def from_telemetry(self) -> list[Item]:
        try:
            stats = await self.agent_stats()
        except PluginError as exc:
            return [Item("bad", "Tracing", str(exc).split("\n")[0])]
        found = []
        for row in stats:
            name = str(row.get("agent") or "")
            runs, failed = row.get("runs") or 0, row.get("failed") or 0
            label = name or "(no agent name)"
            if runs and 1 - failed / runs < SUCCESS_TARGET:
                found.append(
                    Item(
                        "bad",
                        "Reliability",
                        f"{label}: {failed} of {runs} runs failed in 24 h",
                        self.failed_traces(name),
                    )
                )
            if (row.get("p95") or 0) > SLOW_MS:
                found.append(
                    Item(
                        "warn",
                        "Latency",
                        f"{label}: p95 is {row['p95'] / 1000:.1f} s",
                        self.failed_traces(name, slow=True),
                    )
                )
        return found

    async def from_agents(self) -> list[Item]:
        agents, problem = await optional(agent_rows(self.project))
        if agents is None:
            return [Item("dim", "Agents", f"Could not check: {problem}")]
        found = [
            Item(
                "warn",
                "Agents",
                f"{a['name']} is disabled",
                lambda n=a["name"]: agents_view(self.project, n),
            )
            for a in agents
            if a.get("state") == "disabled"
        ]
        for agent in [a for a in agents if kind_of(a) == "hosted"][:10]:
            name = agent["name"]
            sessions, _ = await optional(
                self.project.list(f"/agents/{seg(name)}/endpoint/sessions", pages=1), []
            )
            failed = sum(s.get("status") == "failed" for s in sessions)
            if failed:
                found.append(
                    Item(
                        "bad",
                        "Sessions",
                        f"{name}: {failed} failed session(s)",
                        lambda: sessions_view(self.project),
                    )
                )
        return found

    async def from_monitors(self) -> list[Item]:
        monitors, problem = await optional(monitors_of(self.project))
        if monitors is None:
            return [Item("dim", "Insights", f"Could not check: {problem}")]

        def go() -> Awaitable[View]:
            return monitor_view(self.project, self.telemetry)

        found = []
        if not any(m.get("enabled") for m in monitors):
            found.append(Item("warn", "Insights", "No insight monitor is running", go))
        for monitor in monitors[:10]:
            name = monitor.get("agent_name")
            if monitor.get("suspension"):
                reason = dig(monitor, "suspension.message") or dig(monitor, "suspension.code")
                found.append(Item("bad", "Insights", f"Monitor of {name} suspended: {reason}", go))
            insights, _ = await optional(
                insights_of(self.project, monitor["id"], details=False), []
            )
            for insight in insights:
                level = str(insight.get("severity")).lower()
                if insight.get("status") == "active" and level in ("high", "medium"):
                    found.append(
                        Item(
                            "bad" if level == "high" else "warn",
                            "Insights",
                            f"{name}: {insight.get('title')} "
                            f"({insight.get('trace_count', 0)} traces)",
                            go,
                        )
                    )
        return found

    async def evaluations(self) -> list[tuple[dict, dict]]:
        """Each evaluation with its latest finished run."""
        evals = await self.project.list("/evals", openai=True, pages=1)

        async def last(item: dict):
            runs, _ = await optional(eval_runs(self.project, item["id"]), [])
            done = [r for r in runs if r.get("status") in ("completed", "failed")]
            return (item, done[0]) if done else None

        return [pair for pair in await asyncio.gather(*(last(e) for e in evals[:10])) if pair]

    async def from_evaluations(self) -> list[Item]:
        pairs, problem = await optional(self.evaluations())
        if pairs is None:
            return [Item("dim", "Quality", f"Could not check: {problem}")]

        def go() -> Awaitable[View]:
            return evaluate_view(self.project)

        found = []
        for item, run in pairs:
            rate = pass_rate(run)
            if run.get("status") == "failed":
                found.append(Item("bad", "Quality", f"{item.get('name')}: last run failed", go))
            elif rate is not None and rate < PASS_TARGET:
                passed, total, _ = counts(run)
                found.append(
                    Item(
                        "bad" if rate < 0.75 else "warn",
                        "Quality",
                        f"{item.get('name')}: {passed} of {total} passed in the last run",
                        go,
                    )
                )
        rules, _ = await optional(self.project.list("/evaluationrules", EVALUATIONS))
        if rules is not None and not any(r.get("enabled") for r in rules):
            found.append(
                Item(
                    "warn",
                    "Quality",
                    "No continuous evaluation is enabled",
                    lambda: automate_view(self.project),
                )
            )
        return found

    async def from_models(self) -> list[Item]:
        account = self.project.account_id
        if not account:
            return []
        deployments, problem = await optional(deployments_with_retirement(self.ctx, account))
        if deployments is None:
            return [Item("dim", "Models", f"Could not check: {problem}")]
        return [
            Item(
                "bad" if d["_days"] <= RETIRE_BAD_DAYS else "warn",
                "Models",
                f"{d['name']} retires on {d['_retires']} ({d['_days']} days)",
            )
            for d in deployments
            if d.get("_days") is not None and d["_days"] <= RETIRE_WARN_DAYS
        ]

    async def attention(self) -> list[Item]:
        groups = await asyncio.gather(
            self.from_telemetry(),
            self.from_agents(),
            self.from_monitors(),
            self.from_evaluations(),
            self.from_models(),
        )
        order = {"bad": 0, "warn": 1, "dim": 2}
        return sorted((i for g in groups for i in g), key=lambda i: order.get(i.tone, 3))


def home_view(project: Project, telemetry: Telemetry, ctx: Context) -> PanelsView:
    home = Home(project, telemetry, ctx)

    async def tiles(_: PanelInput) -> View:
        try:
            totals = await home.totals()
        except PluginError as exc:
            return TableView(["Run metrics"], [], note=str(exc))
        runs, failed = totals.get("runs") or 0, totals.get("failed") or 0
        pairs, _problem = await optional(home.evaluations(), [])
        passed = sum(counts(r)[0] for _, r in pairs)
        total = sum(counts(r)[1] for _, r in pairs)
        quality: Any = "no runs"
        if total:
            quality = Mark(
                percent(passed, total), "ok" if passed / total >= PASS_TARGET else "warn"
            )
        return StatsView(
            [
                ("Runs, 24 h", count(runs)),
                ("Succeeded", success_mark(runs, failed)),
                ("p95 duration", duration_mark(totals.get("p95")) if runs else "no runs"),
                ("Tokens", count(totals.get("tokens") or 0)),
                ("Latest evaluations", quality),
            ]
        )

    async def attention(_: PanelInput) -> View:
        items = await home.attention()
        rows = [
            Row(
                [
                    Mark({"bad": "act now", "warn": "look", "dim": "unknown"}[i.tone], i.tone),
                    i.area,
                    i.text,
                ],
                open=i.open,
                title=i.text,
            )
            for i in items
        ]
        return TableView(
            ["", "Area", "Finding (Enter opens)"],
            rows,
            note="" if rows else "Nothing needs attention",
        )

    async def agents(_: PanelInput) -> View:
        stats = await home.agent_stats()
        rows = [
            Row(
                [
                    str(s.get("agent") or "(no agent name)"),
                    count(s.get("runs")),
                    success_mark(s.get("runs") or 0, s.get("failed") or 0),
                    duration_mark(s.get("p50")),
                    duration_mark(s.get("p95")),
                    count(s.get("tokens")),
                ],
                open=home.failed_traces(str(s.get("agent") or "")),
                title=str(s.get("agent")),
            )
            for s in stats
        ]
        return TableView(
            ["Agent (Enter: traces)", "Runs", "Succeeded", "p50", "p95", "Tokens"],
            rows,
            note="" if rows else "No agent runs in the last 24 hours",
        )

    async def trend(_: PanelInput) -> View:
        rows = await telemetry.query(HOURLY)
        return TrendView(
            [
                ("Runs per hour", [r.get("runs") or 0 for r in rows]),
                ("Failed runs per hour", [r.get("failed") or 0 for r in rows]),
                ("p95 duration, seconds", [(r.get("p95") or 0) / 1000 for r in rows]),
                ("Tokens per hour", [r.get("tokens") or 0 for r in rows]),
            ],
            note="" if rows else "No data in the last 24 hours",
        )

    return PanelsView(
        Split(
            [
                Panel("tiles", "Last 24 hours", tiles, size=2, refresh=60),
                Split(
                    [
                        Panel("attention", "Needs attention", attention, size=3),
                        Panel("agents", "Agents, last 24 hours", agents, size=2),
                    ],
                    size=4,
                ),
                Panel("trend", "Trend, hours with runs", trend, size=4),
            ],
            direction="column",
        )
    )
