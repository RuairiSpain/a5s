"""Small view builders that plugins share."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from .api import Mark, Panel, PanelInput, PanelsView, Row, Split, TableView, TextView, View
from .redact import redact


def json_view(value: Any) -> TextView:
    """Pretty JSON with secrets hidden."""
    return TextView(json.dumps(redact(value), indent=2, sort_keys=True, default=str))


def dig(value: Any, path: str) -> Any:
    """dig(item, "properties.model.name"). Returns "" if anything is missing."""
    for part in path.split("."):
        if not isinstance(value, dict):
            return ""
        value = value.get(part)
    return "" if value is None else value


def show(value: Any) -> Any:
    """A value as table text. A Mark is kept as it is, for its status."""
    if isinstance(value, Mark):
        return value
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return f"{value:,}"
    if isinstance(value, list):
        return ", ".join(show(v) for v in value)
    if isinstance(value, dict):
        return json.dumps(redact(value), default=str)
    return str(value)


def table(
    items: Iterable[dict[str, Any]],
    columns: Sequence[tuple[str, str | Callable[[dict], Any]]],
    empty: str = "Nothing here",
    note: str = "",
    open: Callable[[dict], Callable[[], Awaitable[View]]] | None = None,
) -> TableView:
    """A table from API objects. Each row keeps the object as its data."""
    rows = []
    for item in items:
        cells = [show(c(item) if callable(c) else dig(item, c)) for _, c in columns]
        rows.append(Row(cells, data=item, title=str(cells[0]), open=open(item) if open else None))
    return TableView([name for name, _ in columns], rows, note=note if rows else empty)


def settings(pairs: Iterable[tuple[str, Any]], note: str = "") -> TableView:
    rows = [Row([name, show(v) if v not in (None, "") else "not reported"]) for name, v in pairs]
    return TableView(["Setting", "Value"], rows, note=note)


# Fields azpane adds to an item so that later panels know where it came from.
_MARKERS = ("_path", "_kind")


async def detail(request: PanelInput) -> View:
    """Panel loader: the selected row as JSON."""
    return json_view(request.selected)


async def unmarked_detail(request: PanelInput) -> View:
    """Like detail, without the fields azpane added."""
    item = request.selected
    return json_view({k: v for k, v in item.items() if k not in _MARKERS})


@dataclass(frozen=True)
class Category:
    """One kind of thing a service holds, such as "Connections"."""

    name: str
    load: Callable[[], Awaitable[View]]


def browser(categories: Sequence[Category]) -> PanelsView:
    """Three panels: categories, the items in one, and the selected item."""

    async def names(_: PanelInput) -> View:
        return TableView(["Capability"], [Row([c.name], data=c) for c in categories])

    async def items(request: PanelInput) -> View:
        return await request.selected.load()

    return PanelsView(
        Split(
            [
                Panel("nav", "Capabilities", names),
                Panel("items", "Items", items, follows="nav", size=2),
                Panel("detail", "Detail", detail, follows="items", size=2),
            ]
        )
    )
