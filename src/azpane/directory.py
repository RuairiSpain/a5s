"""Four panels for tenant services: category, items, related, detail."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from .api import (
    Panel,
    PanelInput,
    PanelsView,
    Row,
    ServiceError,
    Split,
    TableView,
    View,
)
from .arm import Columns
from .helpers import json_view, table

# Returns the items and whether there are more than were read.
Loader = Callable[[], Awaitable[tuple[list[dict[str, Any]], bool]]]
ItemLoader = Callable[[dict[str, Any]], Awaitable[tuple[list[dict[str, Any]], bool]]]


@dataclass(frozen=True)
class Relation:
    """Things that belong to a selected item."""

    name: str
    load: ItemLoader


@dataclass(frozen=True)
class Listing:
    name: str
    load: Loader
    columns: Columns
    related: tuple[Relation, ...] = ()


def label(item: dict[str, Any]) -> str:
    for key in ("displayName", "name", "userPrincipalName", "id"):
        if item.get(key):
            return str(item[key])
    return ""


def explorer(listings: Sequence[Listing], deeper: ItemLoader | None = None) -> PanelsView:
    """deeper loads a fourth level for an item chosen in the related panel."""

    async def categories(_: PanelInput) -> View:
        return TableView(["Capability"], [Row([entry.name], data=entry) for entry in listings])

    async def items(request: PanelInput) -> View:
        listing: Listing = request.selected
        found, more = await listing.load()
        view = table(
            found,
            listing.columns,
            empty="Nothing here",
            note=f"First {len(found):,} items" if more else "",
        )
        rows = [Row(r.cells, data=(listing, r.data), title=r.title) for r in view.rows]
        return TableView(view.columns, rows, note=view.note)

    async def related(request: PanelInput) -> View:
        listing, item = request.selected
        if not listing.related:
            return json_view(item)
        rows = []
        notes = []
        for relation in listing.related:
            try:
                found, more = await relation.load(item)
            except ServiceError as error:
                reason = str(error).splitlines()[0]
                rows.append(Row([relation.name, f"unavailable: {reason}", ""], data=str(error)))
                continue
            if more:
                notes.append(f"{relation.name}: first {len(found):,}")
            for child in found:
                kind = str(child.get("type") or child.get("@odata.type", "")).split(".")[-1]
                rows.append(
                    Row(
                        [relation.name, label(child), kind],
                        data={**child, "_parent": item},
                    )
                )
        note = "; ".join(notes) or ("" if rows else "Nothing related")
        return TableView(["Relation", "Name", "Type"], rows, note=note)

    async def further(request: PanelInput) -> View:
        data = request.selected
        if isinstance(data, dict):
            # _parent is only there so loaders know what the item belongs to
            data = {k: v for k, v in data.items() if k != "_parent"}
            if deeper:
                try:
                    found, more = await deeper(request.selected)
                except ServiceError as error:
                    return json_view({"item": data, "more": str(error)})
                if found:
                    data = {"item": data, "more": found, "truncated": more}
        return json_view(data)

    return PanelsView(
        Split(
            [
                Panel("nav", "Capabilities", categories, size=3),
                Panel("items", "Items", items, follows="nav", size=6),
                Split(
                    [
                        Panel("related", "Related", related, follows="items", size=2),
                        Panel(
                            "detail",
                            "Detail",
                            further,
                            follows="related",
                            size=2,
                        ),
                    ],
                    direction="column",
                    size=6,
                ),
            ]
        )
    )
