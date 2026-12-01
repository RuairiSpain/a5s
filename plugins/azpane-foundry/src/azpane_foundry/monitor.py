"""Agent insight monitors: what is going wrong, how often and the proposed fix."""

from __future__ import annotations

from typing import Any

from azpane.api import (
    Change,
    Field,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig, table

from .agents import agent_rows
from .common import (
    MONITORS,
    Project,
    count,
    document,
    enabled,
    model_field,
    named,
    seg,
    split_list,
    status,
    when,
)
from .traces import Telemetry, trace_panels

SEVERITY = {"high": ("bad", 0), "medium": ("warn", 1), "low": ("info", 2)}
BASE = "/agent_insight_monitors"
PREVIEW = "Agent insights is a preview service."


def severity(value: Any) -> Mark:
    tone, _ = SEVERITY.get(str(value).lower(), ("", 3))
    return Mark(str(value or ""), tone)


def insight_order(item: dict) -> tuple:
    return (
        item.get("status") != "active",
        SEVERITY.get(str(item.get("severity")).lower(), ("", 3))[1],
        -(item.get("trace_count") or 0),
    )


async def monitors_of(project: Project) -> list[dict]:
    return await project.list(BASE, MONITORS)


async def insights_of(project: Project, monitor_id: str, details: bool = True) -> list[dict]:
    items = await project.list(
        f"{BASE}/{seg(monitor_id)}/insights",
        MONITORS,
        params={"include_details": "true"} if details else None,
    )
    items.sort(key=insight_order)
    return [{**i, "monitor_id": i.get("monitor_id") or monitor_id} for i in items]


def monitor_operations(project: Project, agents: list[str], models: list[str]) -> list[Operation]:
    def priorities(v: dict) -> dict:
        return {
            "categories": split_list(v["categories"]),
            "instructions": v["instructions"] or None,
        }

    def new(_: Any, v: dict) -> Change:
        body: dict[str, Any] = {
            "agent_name": v["agent"],
            "enabled": v["enabled"],
            "model_deployment_name": v["model"],
            "run_interval_hours": v["interval"],
        }
        if v["categories"] or v["instructions"]:
            body["priorities"] = priorities(v)
        return project.change(
            "POST", BASE, f"Create an insight monitor for {v['agent']}", body, MONITORS
        )

    def edit(monitor: dict, v: dict) -> Change:
        body = {
            "enabled": v["enabled"],
            "model_deployment_name": v["model"],
            "run_interval_hours": v["interval"],
            "priorities": priorities(v),
        }
        return project.change(
            "PATCH",
            f"{BASE}/{seg(monitor['id'])}",
            f"Update the monitor of {monitor.get('agent_name')}",
            body,
            MONITORS,
            merge=True,
        )

    def run(monitor: dict, v: dict) -> Change:
        return project.change(
            "POST",
            f"{BASE}/{seg(monitor['id'])}/runs",
            f"Analyse {monitor.get('agent_name')} now",
            {"lookback_hours": v["hours"]},
            MONITORS,
        )

    def reset(monitor: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"{BASE}/{seg(monitor['id'])}:reset",
            f"Reset the monitor of {monitor.get('agent_name')}",
            feature=MONITORS,
        )

    def delete(monitor: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"{BASE}/{seg(monitor['id'])}",
            f"Delete the monitor of {monitor.get('agent_name')}",
            feature=MONITORS,
        )

    def edit_fields(monitor: dict) -> list[Field]:
        current = monitor.get("priorities") or {}
        return [
            Field("enabled", "Run on a schedule", "bool", bool(monitor.get("enabled"))),
            model_field(models, default=monitor.get("model_deployment_name", "")),
            Field("interval", "Hours between runs", "int", monitor.get("run_interval_hours", 24)),
            Field(
                "categories",
                "Priority categories, comma separated",
                default=", ".join(current.get("categories") or []),
                required=False,
            ),
            Field(
                "instructions",
                "Guidance for the analysis",
                "multiline",
                current.get("instructions") or "",
                required=False,
            ),
        ]

    return [
        Operation(
            "n",
            "New",
            new,
            fields=[
                Field("agent", "Agent", "choice", agents[0], agents)
                if agents
                else Field("agent", "Agent name"),
                model_field(models, label="Analysis model (GPT-5 or later)"),
                Field("interval", "Hours between runs", "int", 24),
                Field("enabled", "Run on a schedule", "bool", True),
                Field(
                    "categories",
                    "Priority categories, comma separated",
                    required=False,
                    help="Blank uses the service defaults.",
                ),
                Field("instructions", "Guidance for the analysis", "multiline", required=False),
            ],
            needs_row=False,
            warning=f"{PREVIEW} A scheduled monitor may run at once and bills the model.",
        ),
        Operation("e", "Edit", edit, fields=edit_fields, warning="Disabling keeps active runs."),
        Operation(
            "g",
            "Run now",
            run,
            fields=[Field("hours", "Hours of traces to analyse", "int", 24)],
            warning="Analysis bills the model.",
        ),
        Operation(
            "t",
            "Reset",
            reset,
            confirm_name=named("agent_name"),
            warning="Clears the monitor's analysis state.",
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=named("agent_name"),
            warning="Deletes the monitor with its runs and insights.",
        ),
    ]


def insight_operations(project: Project) -> list[Operation]:
    def mark(value: str, label: str):
        def build(item: dict, _: dict) -> Change:
            return project.change(
                "PATCH",
                f"{BASE}/{seg(item['monitor_id'])}/insights/{seg(item['id'])}",
                f"{label}: {item.get('title')}",
                {"status": value},
                MONITORS,
                merge=True,
            )

        return build

    return [
        Operation(
            "s",
            "Resolve",
            mark("resolved", "Resolve"),
            when=lambda i: i.get("status") != "resolved",
        ),
        Operation(
            "i", "Ignore", mark("ignored", "Ignore"), when=lambda i: i.get("status") != "ignored"
        ),
        Operation(
            "o", "Reopen", mark("active", "Reopen"), when=lambda i: i.get("status") != "active"
        ),
    ]


def run_operations(project: Project) -> list[Operation]:
    def cancel(run: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"{BASE}/{seg(run['monitor_id'])}/runs/{seg(run['id'])}:cancel",
            "Cancel the analysis run",
            feature=MONITORS,
        )

    return [
        Operation(
            "x", "Cancel", cancel, when=lambda r: r.get("status") in ("queued", "in_progress")
        )
    ]


def insight_view(item: dict) -> View:
    summary = "\n".join(
        f"{label}: {value}"
        for label, value in (
            ("Severity", item.get("severity")),
            ("Category", item.get("category")),
            ("Status", item.get("status")),
            ("Agent version", item.get("agent_version")),
            ("Traces affected", item.get("trace_count")),
            ("First seen", when(item.get("created_at"))),
            ("Last updated", when(item.get("updated_at"))),
        )
        if value not in (None, "")
    )
    fix = dig(item, "details.recommended_actions.proposed_fix") or {}
    sections: list[tuple[str, Any]] = [
        (str(item.get("title", "")), summary),
        ("What is happening", item.get("description")),
        ("Proposed fix", fix.get("text")),
    ]
    for change in fix.get("changes") or []:
        where = change.get("path") or change.get("target") or "change"
        if change.get("diff"):
            body = change["diff"]
        else:
            body = f"Now: {change.get('old_value')}\nProposed: {change.get('new_value')}"
        sections.append((f"Change to {where}", str(body)))
    examples = dig(item, "details.highlighted_traces") or []
    if examples:
        sections.append(
            (
                "Example traces",
                "\n".join(f"{t.get('trace_id')}  {t.get('summary', '')}" for t in examples),
            )
        )
    sections.append(
        (
            "Next",
            "Enter on a trace in Affected traces. Apply the fix with a new "
            "version on the Agents tab, then evaluate it.",
        )
    )
    return document(sections)


def monitor_note(monitor: dict) -> str:
    suspension = monitor.get("suspension") or {}
    if suspension:
        return f"suspended: {suspension.get('code')}"
    return "enabled" if monitor.get("enabled") else "disabled"


def monitor_mark(monitor: dict) -> Mark:
    if monitor.get("suspension"):
        return Mark(monitor_note(monitor), "bad")
    return enabled(monitor.get("enabled"))


async def monitor_view(project: Project, telemetry: Telemetry) -> PanelsView:
    agents = [a["name"] for a in await agent_rows(project)]
    models = await project.deployments()

    async def monitors(_: PanelInput) -> View:
        items = await monitors_of(project)
        return table(
            items,
            [
                ("Agent", "agent_name"),
                ("State", monitor_mark),
                ("Every", lambda m: f"{m.get('run_interval_hours')} h"),
                ("Next run", lambda m: when(m.get("next_scheduled_run_at"))),
                (
                    "Est. cost",
                    lambda m: (
                        f"{dig(m, 'estimated_cost.amount')} {dig(m, 'estimated_cost.currency')}"
                        if m.get("estimated_cost")
                        else ""
                    ),
                ),
            ],
            empty="No monitors. Press n to create one (preview).",
        )

    async def insights(request: PanelInput) -> View:
        items = await insights_of(project, request.selected["id"])
        return table(
            items,
            [
                ("Severity", lambda i: severity(i.get("severity"))),
                ("Status", lambda i: status(i.get("status"))),
                ("Insight", "title"),
                ("Category", "category"),
                ("Traces", "trace_count"),
            ],
            empty="No insights yet. Press g on the monitor to run an analysis.",
        )

    async def runs(request: PanelInput) -> View:
        monitor = request.selected
        items = await project.list(f"{BASE}/{seg(monitor['id'])}/runs", MONITORS, pages=2)
        items = [{**r, "monitor_id": monitor["id"]} for r in items]
        return table(
            items,
            [
                ("Status", lambda r: status(r.get("status"))),
                ("Started", lambda r: when(r.get("created_at"))),
                ("Trigger", "trigger"),
                ("Traces", "result.traces_analyzed"),
                ("New", "result.insights_created"),
                ("Reopened", "result.insights_reopened"),
                ("Tokens", lambda r: count(dig(r, "result.token_usage.total_tokens"))),
                ("Error", "error.message"),
            ],
            empty="No runs yet",
        )

    async def detail(request: PanelInput) -> View:
        return insight_view(request.selected)

    async def affected(request: PanelInput) -> View:
        item = request.selected
        examples = {t.get("trace_id"): t for t in dig(item, "details.highlighted_traces") or []}
        linked = dig(item, "details.linked_traces") or []
        ids = list(dict.fromkeys([*examples, *[t.get("trace_id") for t in linked]]))

        def opener(trace_id: str):
            async def open_trace() -> View:
                async def one(_: PanelInput) -> View:
                    row = Row([trace_id], data={"operation_Id": trace_id})
                    return TableView(["Trace"], [row])

                return PanelsView(trace_panels(Panel("runs", "Trace", one), telemetry))

            return open_trace

        rows = [
            Row(
                [str(i), str(dig(examples.get(i) or {}, "summary"))],
                data=i,
                open=opener(str(i)),
                title=str(i),
            )
            for i in ids
            if i
        ]
        return TableView(
            ["Trace (Enter for waterfall)", "Why it matters"],
            rows,
            note="" if rows else "No traces linked",
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "monitors",
                            "Insight monitors (preview)",
                            monitors,
                            size=2,
                            operations=monitor_operations(project, agents, models),
                        ),
                        Panel(
                            "runs",
                            "Analysis runs",
                            runs,
                            follows="monitors",
                            size=3,
                            operations=run_operations(project),
                            refresh=30,
                        ),
                    ],
                    size=2,
                ),
                Split(
                    [
                        Panel(
                            "insights",
                            "Insights, worst first",
                            insights,
                            follows="monitors",
                            size=3,
                            operations=insight_operations(project),
                        ),
                        Split(
                            [
                                Panel(
                                    "detail", "Detail and fix", detail, follows="insights", size=3
                                ),
                                Panel(
                                    "affected",
                                    "Affected traces",
                                    affected,
                                    follows="insights",
                                    size=2,
                                ),
                            ],
                            direction="column",
                            size=3,
                        ),
                    ],
                    size=4,
                ),
            ],
            direction="column",
        )
    )
