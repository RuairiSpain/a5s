"""Tabs the core provides for every resource, with or without a plugin."""

from __future__ import annotations

from dataclasses import asdict

from .api import Row, Tab, TableView, View
from .helpers import json_view
from .models import Resource

TABS = [Tab("overview", "Overview"), Tab("tags", "Tags"), Tab("json", "JSON")]


def load(tab_id: str, res: Resource) -> View:
    if tab_id == "overview":
        fields = [
            ("Name", res.name),
            ("Type", res.type),
            ("Location", res.location),
            ("Kind", res.kind),
            ("SKU", str(res.sku.get("name", ""))),
            ("Resource group", res.resource_group),
            ("Subscription", res.subscription_id),
            ("ID", res.id),
        ]
        return TableView(["Property", "Value"], [Row([k, v]) for k, v in fields if v])
    if tab_id == "tags":
        rows = [Row([k, str(v)]) for k, v in sorted(res.tags.items())]
        return TableView(["Tag", "Value"], rows, note="" if rows else "No tags")
    return json_view(asdict(res))
