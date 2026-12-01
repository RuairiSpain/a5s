"""Traces from the Application Insights resource linked to a project."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any

from azpane.api import (
    Change,
    Field,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig
from azpane.redact import redact

from .common import (
    DATA_JOBS,
    Project,
    count,
    document,
    model_field,
    optional,
    seg,
    when,
)

COMPONENT_API = "2020-02-02"
QUERY_URL = "https://api.applicationinsights.io/v1/apps/{app}/query"
SLOW_MS = 10_000
BAR = 28
_ID = re.compile(r"[0-9A-Za-z_\-.:|]{4,128}")

# Spans that come from agents or models. success is text in this schema.
SPANS = """
union isfuzzy=true dependencies, requests
| extend d = customDimensions
| extend op = tostring(d["gen_ai.operation.name"]),
    agent = coalesce(tostring(d["gen_ai.agent.name"]),
        tostring(d["azure.ai.agentserver.agent_name"])),
    conversation = tostring(d["gen_ai.conversation.id"]),
    response = tostring(d["gen_ai.response.id"]),
    tin = tolong(d["gen_ai.usage.input_tokens"]),
    tout = tolong(d["gen_ai.usage.output_tokens"]),
    failed = tostring(success) =~ "false"
| where isnotempty(op) or isnotempty(agent)
""".strip()

# One row per trace. Model call tokens are summed; the agent run total is the fallback.
RUNS = (
    SPANS
    + """
| summarize start = min(timestamp), ends = max(timestamp + duration * 1ms),
    spans = count(), errors = countif(failed), agent = max(agent),
    conversation = max(conversation),
    chat = sumif(coalesce(tin, 0) + coalesce(tout, 0), op == "chat"),
    run = maxif(coalesce(tin, 0) + coalesce(tout, 0), op == "invoke_agent")
    by operation_Id
| extend ms = datetime_diff("millisecond", ends, start),
    tokens = iff(chat > 0, chat, coalesce(run, 0))
"""
)


def quoted(value: str) -> str:
    """An identifier safe to put inside a query."""
    if not _ID.fullmatch(value):
        raise PluginError("That does not look like an identifier")
    return f'"{value}"'


class Telemetry:
    """Queries the project's Application Insights."""

    def __init__(self, project: Project, cache: dict) -> None:
        self.project = project
        self.cache = cache

    async def component(self) -> str:
        """The resource ID of the linked Application Insights."""
        items = await self.project.list("/connections")
        for item in items:
            if str(item.get("type", "")).lower() != "appinsights":
                continue
            for value in (item.get("target"), dig(item, "metadata.ResourceId")):
                if str(value).lower().startswith("/subscriptions/"):
                    return str(value)
            raise PluginError(
                "The Application Insights connection does not give a resource ID. "
                "Open the component in the tree and use its logs."
            )
        raise PluginError(
            "No Application Insights is connected to this project. Connect one in the "
            "Foundry portal (Agents, Traces, Connect) to see traces and run metrics."
        )

    async def app_id(self) -> str:
        key = ("app", self.project.endpoint)
        if key not in self.cache:
            resource = await self.component()
            body = await self.project.ctx.arm_get(resource, COMPONENT_API)
            found = dig(body, "properties.AppId")
            if not found:
                raise PluginError("The Application Insights component reports no application ID")
            self.cache[key] = str(found)
        return self.cache[key]

    async def query(self, kql: str, timespan: str = "P1D") -> list[dict[str, Any]]:
        url = QUERY_URL.format(app=seg(await self.app_id()))
        body = await self.project.ctx.request(
            "POST", url, audience="appinsights", json={"query": kql, "timespan": timespan}
        )
        tables = body.get("tables") or []
        if not tables:
            return []
        names = [c["name"] for c in tables[0].get("columns", [])]
        return [dict(zip(names, row, strict=False)) for row in tables[0].get("rows", [])]


def duration_text(ms: Any) -> str:
    try:
        value = float(ms)
    except (TypeError, ValueError):
        return ""
    return f"{value / 1000:.1f} s" if value >= 1000 else f"{value:.0f} ms"


def duration_mark(ms: Any) -> Mark:
    slow = isinstance(ms, (int, float)) and ms >= SLOW_MS
    return Mark(duration_text(ms), "warn" if slow else "")


# name, KQL tail, time span
VIEWS: Sequence[tuple[str, str, str]] = (
    ("Recent, 24 h", "| order by start desc", "P1D"),
    ("Failed, 24 h", "| where errors > 0 | order by start desc", "P1D"),
    ("Slow (over 10 s), 24 h", f"| where ms > {SLOW_MS} | order by ms desc", "P1D"),
    ("Most tokens, 24 h", "| order by tokens desc", "P1D"),
    ("Recent, 7 days", "| order by start desc", "P7D"),
    ("Failed, 7 days", "| where errors > 0 | order by start desc", "P7D"),
)


def run_table(rows: list[dict], empty: str = "No traces in this window") -> TableView:
    found = [
        Row(
            [
                Mark("failed", "bad") if r.get("errors") else Mark("ok", "ok"),
                when(r.get("start")),
                str(r.get("agent") or "(no agent name)"),
                duration_mark(r.get("ms")),
                count(r.get("tokens")),
                str(r.get("spans", "")),
                str(r.get("operation_Id", "")),
            ],
            data=r,
        )
        for r in rows
    ]
    return TableView(
        ["Result", "Start (UTC)", "Agent", "Duration", "Tokens", "Spans", "Trace"],
        found,
        note="" if found else empty,
    )


def attributes(span: dict) -> dict:
    value = span.get("customDimensions")
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return {}
    return value if isinstance(value, dict) else {}


def waterfall(spans: list[dict]) -> list[tuple[int, dict, int, int]]:
    """Order spans as a tree. Returns (depth, span, bar offset, bar length)."""
    ids = {s.get("id") for s in spans}
    children: dict[Any, list[dict]] = {}
    for span in spans:
        parent = span.get("parent")
        key = parent if parent in ids and parent != span.get("id") else None
        children.setdefault(key, []).append(span)

    def begin(span: dict) -> float:
        found = _seconds(span.get("timestamp"))
        return found * 1000

    start = min((begin(s) for s in spans), default=0)
    total = max((begin(s) - start + float(s.get("duration") or 0) for s in spans), default=0) or 1
    ordered: list[tuple[int, dict, int, int]] = []
    seen: set[int] = set()
    stack = [(0, s) for s in sorted(children.get(None, []), key=begin, reverse=True)]
    while stack:
        depth, span = stack.pop()
        if id(span) in seen:
            continue
        seen.add(id(span))
        offset = min(int((begin(span) - start) / total * BAR), BAR - 1)
        length = max(1, min(round(float(span.get("duration") or 0) / total * BAR), BAR - offset))
        ordered.append((depth, span, offset, length))
        below = sorted(children.get(span.get("id"), []), key=begin, reverse=True)
        stack.extend((depth + 1, child) for child in below)
    return ordered


def _seconds(value: Any) -> float:
    from .common import moment

    found = moment(value)
    return found.timestamp() if found else 0.0


def waterfall_table(spans: list[dict]) -> TableView:
    rows = []
    for depth, span, offset, length in waterfall(spans):
        failed = str(span.get("success", "")).lower() == "false"
        extra = attributes(span)
        tokens = [extra.get(f"gen_ai.usage.{k}_tokens") for k in ("input", "output")]
        rows.append(
            Row(
                [
                    Mark("", "bad" if failed else "ok"),
                    f"{'  ' * min(depth, 8)}{span.get('name', '')}",
                    duration_text(span.get("duration")),
                    Mark(" " * offset + "█" * length, "bad" if failed else "info", symbol=False),
                    "/".join(str(t) for t in tokens if t is not None),
                ],
                data=span,
            )
        )
    return TableView(
        ["", "Span", "Duration", "Timeline", "Tokens in/out"],
        rows,
        note="" if rows else "No spans found. Ingestion can take a few minutes.",
    )


MESSAGE_KEYS = (
    ("Input messages", "gen_ai.input.messages"),
    ("Output messages", "gen_ai.output.messages"),
    ("System instructions", "gen_ai.system_instructions"),
    ("Tool arguments", "gen_ai.tool.call.arguments"),
    ("Tool result", "gen_ai.tool.call.result"),
)


def span_view(span: dict) -> View:
    extra = dict(attributes(span))
    failed = str(span.get("success", "")).lower() == "false"
    summary = "\n".join(
        f"{label}: {value}"
        for label, value in (
            ("Span", span.get("name")),
            ("Result", "failed" if failed else "ok"),
            ("Result code", span.get("resultCode")),
            ("Error type", extra.get("error.type")),
            ("Duration", duration_text(span.get("duration"))),
            ("Started", span.get("timestamp")),
            ("Operation", extra.get("gen_ai.operation.name")),
            ("Model", extra.get("gen_ai.request.model")),
            ("Tool", extra.get("gen_ai.tool.name")),
            ("Input tokens", extra.get("gen_ai.usage.input_tokens")),
            ("Output tokens", extra.get("gen_ai.usage.output_tokens")),
            ("Response ID", extra.get("gen_ai.response.id")),
            ("Conversation", extra.get("gen_ai.conversation.id")),
        )
        if value not in (None, "")
    )
    sections: list[tuple[str, Any]] = [("", summary)]
    if span.get("exception"):
        sections.append(("Exception", str(redact(str(span["exception"])))))
    for heading, key in MESSAGE_KEYS:
        value = extra.pop(key, None)
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                value = str(redact(value))
        sections.append((heading, value))
    sections.append(("All attributes", extra))
    return document(sections)


async def trace_spans(telemetry: Telemetry, operation: str) -> list[dict]:
    key = quoted(operation)
    spans = await telemetry.query(
        f"""union isfuzzy=true dependencies, requests
| where operation_Id == {key}
| project timestamp, id, parent = operation_ParentId, name, duration, success,
    resultCode, customDimensions
| order by timestamp asc
| take 500""",
        "P30D",
    )
    errors, _ = await optional(
        telemetry.query(
            f"""exceptions
| where operation_Id == {key}
| project parent = operation_ParentId, type, message = outerMessage
| take 100""",
            "P30D",
        ),
        [],
    )
    for error in errors:
        for span in spans:
            if span.get("id") == error.get("parent"):
                span["exception"] = f"{error.get('type')}: {error.get('message')}"
    return spans


def trace_operations(project: Project, evals: list[dict], models: list[str]) -> list[Operation]:
    def generate(run: dict, v: dict) -> Change:
        body = {
            "name": v["name"],
            "scenario": "evaluation",
            "sources": [{"type": "traces", "trace_ids": [run["operation_Id"]]}],
            "generation_configuration": {
                "type": "traces",
                "max_samples": v["samples"],
                "model_options": {"model": v["model"]},
                "redact_private_content": v["redact"],
            },
            "output_configuration": {"name": v["name"]},
        }
        return project.change(
            "POST", "/data_generation_jobs", f"Generate test data {v['name']}", body, DATA_JOBS
        )

    names = {f"{e.get('name') or 'unnamed'} ({e['id']})": e["id"] for e in evals if e.get("id")}

    def evaluate(run: dict, v: dict) -> Change:
        eval_id = names.get(v["eval"], v["eval"])
        body = {
            "name": v["name"],
            "data_source": {"type": "azure_ai_traces", "trace_ids": [run["operation_Id"]]},
        }
        return project.change(
            "POST",
            f"/evals/{seg(eval_id)}/runs",
            f"Evaluate trace {run['operation_Id']}",
            body,
            openai=True,
        )

    return [
        Operation(
            "e",
            "Evaluate",
            evaluate,
            fields=lambda r: [
                Field(
                    "eval",
                    "Evaluation",
                    "choice" if names else "text",
                    next(iter(names), ""),
                    list(names),
                    help="Use an evaluation made for traces.",
                ),
                Field("name", "Run name", default=f"trace-{str(r.get('operation_Id'))[:8]}"),
            ],
            warning="Evaluators call a model and use tokens.",
        ),
        Operation(
            "g",
            "Make test data",
            generate,
            fields=lambda r: [
                Field("name", "Dataset name", default=f"from-trace-{str(r['operation_Id'])[:8]}"),
                model_field(models),
                Field("samples", "Most samples", "int", 15),
                Field("redact", "Redact private content", "bool", True),
            ],
            warning="Generation calls a model and uses tokens.",
        ),
    ]


def trace_panels(runs: Panel, telemetry: Telemetry) -> Split:
    async def spans(request: PanelInput) -> View:
        return waterfall_table(
            await trace_spans(telemetry, str(request.selected.get("operation_Id", "")))
        )

    async def span(request: PanelInput) -> View:
        return span_view(request.selected)

    return Split(
        [
            runs,
            Split(
                [
                    Panel("spans", "Waterfall", spans, follows=runs.id, size=3),
                    Panel("span", "Span", span, follows="spans", size=2),
                ],
                size=3,
            ),
        ],
        direction="column",
        size=4,
    )


async def traces_view(project: Project, telemetry: Telemetry) -> PanelsView:
    await telemetry.app_id()  # fail early, with the reason, if nothing is connected
    models = await project.deployments()
    evals, _ = await optional(project.list("/evals", openai=True), [])
    operations = trace_operations(project, evals, models)

    async def views(_: PanelInput) -> View:
        rows = [Row([name], data=(tail, span)) for name, tail, span in VIEWS]
        rows.append(Row(["Find by ID or agent (Enter)"], open=find, title="Find a trace"))
        return TableView(["View"], rows)

    async def find() -> View:
        async def results(request: PanelInput) -> View:
            key = quoted(request.text)
            rows = await telemetry.query(
                f"""{SPANS}
| where operation_Id == {key} or conversation == {key} or response == {key} or agent == {key}
| distinct operation_Id
| take 100
| join kind=inner ({RUNS}) on operation_Id
| order by start desc""",
                "P30D",
            )
            return run_table(rows, "Nothing found in the last 30 days")

        panel = Panel(
            "found",
            "Matches",
            results,
            prompt="Trace, conversation or response ID, or exact agent name",
            size=2,
            operations=operations,
        )
        return PanelsView(trace_panels(panel, telemetry))

    async def runs(request: PanelInput) -> View:
        if request.selected is None:
            return TableView(["Result"], [], note="Press Enter on Find to search")
        tail, span = request.selected
        return run_table(await telemetry.query(f"{RUNS}{tail}\n| take 100", span))

    panel = Panel("runs", "Traces", runs, follows="views", size=2, operations=operations)
    return PanelsView(Split([Panel("views", "Views", views), trace_panels(panel, telemetry)]))
