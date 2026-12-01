"""KQL: a query workspace shared by the Monitor, App Insights and app plugins.

Queries only read data. Nothing runs until the user presses Ctrl+R or F5.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Any
from urllib.parse import quote

from .api import Context, Panel, PanelInput, PanelsView, Row, Split, TableView, View
from .helpers import detail, show

LOGS = "https://api.loganalytics.io/v1/workspaces"
APPS = "https://api.applicationinsights.io/v1/apps"
MAX_ROWS = 2000
SERVER_WAIT = "wait=60"

Runner = Callable[[str, str], Awaitable[View]]  # query, timespan


def literal(value: str) -> str:
    """A quoted KQL string."""
    escaped = value.replace("\\", "\\\\").replace("'", "\\'")
    return "'" + escaped.replace("\r", " ").replace("\n", " ") + "'"


def rows_view(columns: list[str], rows: list[list[Any]], note: str = "") -> TableView:
    shown = rows[:MAX_ROWS]
    if len(rows) > MAX_ROWS:
        note = f"First {MAX_ROWS:,} of {len(rows):,} rows. {note}".strip()
    out = [Row([show(v) for v in row], data=dict(zip(columns, row, strict=False))) for row in shown]
    return TableView(columns, out, note=note if out else (note or "No rows"))


def records_view(records: list[dict[str, Any]], truncated: bool = False) -> TableView:
    """A table from Resource Graph rows."""
    columns = list(dict.fromkeys(k for record in records for k in record))
    note = "Results were cut off." if truncated else ""
    return rows_view(columns or ["Result"], [[r.get(c) for c in columns] for r in records], note)


def result_view(body: dict[str, Any]) -> TableView:
    """The first table of a Log Analytics or Application Insights response."""
    tables = body.get("tables") or []
    if not tables:
        return TableView(["Result"], [], note="No rows")
    first = tables[0]
    columns = [c["name"] for c in first.get("columns", [])]
    notes = []
    if body.get("error"):
        notes.append("Partial result: the service reported a limit or error.")
    if len(tables) > 1:
        notes.append(f"{len(tables) - 1} more result tables not shown.")
    return rows_view(columns, first.get("rows", []), " ".join(notes))


async def workspace_query(ctx: Context, workspace_id: str, query: str, timespan: str) -> View:
    """workspace_id is the workspace's customerId, not its resource ID."""
    body = await ctx.request(
        "POST",
        f"{LOGS}/{quote(workspace_id, safe='')}/query",
        audience="logs",
        json={"query": query, "timespan": timespan},
        headers={"Prefer": SERVER_WAIT},
    )
    return result_view(body)


async def app_query(ctx: Context, app_id: str, query: str, timespan: str) -> View:
    body = await ctx.request(
        "POST",
        f"{APPS}/{quote(app_id, safe='')}/query",
        audience="appinsights",
        json={"query": query, "timespan": timespan},
        headers={"Prefer": SERVER_WAIT},
    )
    return result_view(body)


def query_workspace(
    run: Runner,
    samples: Sequence[tuple[str, str]],
    title: str = "Query: up to 30 days",
    timespan: str = "P30D",
) -> PanelsView:
    """Sample queries on the left; editor with results, and the selected row."""

    async def queries(_: PanelInput) -> View:
        rows = [Row([name], data=text) for name, text in samples]
        return TableView(["Query"], rows)

    async def results(request: PanelInput) -> View:
        return await run(request.text, timespan)

    editors = [
        Panel(
            "results",
            title,
            results,
            prompt="Ctrl+R or F5 runs",
            multiline=True,
            initial=samples[0][1] if samples else "",
            follows="samples",
            fill=str,
            size=3,
        ),
        Panel("row", "Selected row", detail, follows="results", size=2),
    ]
    return PanelsView(
        Split(
            [
                Panel("samples", "Samples", queries),
                Split(editors, direction="column", size=3),
            ]
        )
    )
