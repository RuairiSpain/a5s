"""Tenant services, the query editor and per-resource monitoring in the UI."""

import asyncio
import json
import re

import httpx
import pytest
from test_core import client_for
from test_plugins import box, calm, errors, open_resource, table_of
from test_ui import command, make_app, select, settle
from textual.widgets import TabbedContent, TextArea, Tree

from azpane.api import Panel, PanelInput, PanelsView, Row, Split, TableView
from azpane.app import AzPane
from azpane.backend import LiveBackend
from azpane.demo import CONTOSO, DemoBackend, DemoContext
from azpane.models import Node, NodeKind
from azpane.plugins import DEFAULT_ALLOWED, load_plugins
from azpane.widgets import Pane, ViewTable, Workspace
from azpane_compute import ComputePlugin

SIZE = (160, 48)


async def test_refresh_while_workspace_is_waiting_for_its_first_table():
    app = make_app()
    panel_ready = asyncio.Event()
    reload_ready = asyncio.Event()
    reload_started = asyncio.Event()
    loads = 0

    async def table(_):
        await panel_ready.wait()
        return TableView(["Name"], [Row(["ready"])])

    async def load():
        nonlocal loads
        loads += 1
        if loads > 1:
            reload_started.set()
            await reload_ready.wait()
        return PanelsView(Split([Panel("items", "Items", table)]))

    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        pane = Pane(load)
        await app._show_root(pane)
        await pilot.pause(0.15)
        assert pane.query(Workspace) and not pane.query(ViewTable)
        await pilot.press("r")
        await asyncio.wait_for(reload_started.wait(), 2)
        await pilot.pause(0.35)
        assert app.is_running
        assert not pane.query(Workspace)
        reload_ready.set()
        panel_ready.set()
        await settle(pilot)
        await pilot.pause(0.15)
        assert pane.query_one(ViewTable).view.rows[0].cells == ["ready"]
        assert app.focused is pane.query_one(ViewTable)


@pytest.mark.parametrize(
    "kind,group,expected",
    [
        (NodeKind.RESOURCE_GROUP, "rg-web", ["vm-web"]),
        (NodeKind.SUBSCRIPTION, "", ["vm-web", "vm-other"]),
        (NodeKind.MANAGEMENT_GROUP, "", ["vm-web", "vm-other"]),
        (NodeKind.TENANT, "", ["vm-web", "vm-other"]),
    ],
)
async def test_compute_command_preserves_scope_before_projection_and_aggregation(
    kind, group, expected
):
    machines = [
        {"name": "vm-web", "resourceGroup": "rg-web", "size": "Standard_D2s_v5"},
        {"name": "vm-other", "resourceGroup": "rg-other", "size": "Standard_D2s_v5"},
    ]

    def graph(request):
        body = json.loads(request.content)
        assert body["subscriptions"] == ["sub-apps"]
        query = body["query"]
        # A small Resource Graph fixture: only predicates before projection or
        # aggregation can select the original resources.
        source = re.split(r"\|\s*(?:project|summarize)\b", query, maxsplit=1)[0]
        selected = machines
        if "resourceGroup =~ 'rg-web'" in source:
            selected = [machines[0]]
        if "summarize machines" in query:
            rows = [{"size": "Standard_D2s_v5", "machines": len(selected)}]
        else:
            rows = [{"name": m["name"], "size": m["size"]} for m in selected]
        return httpx.Response(200, json={"data": rows})

    app = make_app(ComputePlugin())
    live = LiveBackend(client_for(graph))
    app.backend.context = live.context
    subscription = Node(
        NodeKind.SUBSCRIPTION, "sub-apps", "Apps", CONTOSO.id, subscription_id="sub-apps"
    )
    node = Node(
        kind,
        "scope",
        "Scope",
        CONTOSO.id,
        subscription_id=(
            "sub-apps" if kind in (NodeKind.RESOURCE_GROUP, NodeKind.SUBSCRIPTION) else ""
        ),
        resource_group=group,
        children=[subscription] if kind in (NodeKind.TENANT, NodeKind.MANAGEMENT_GROUP) else [],
    )
    try:
        async with app.run_test(size=SIZE) as pilot:
            await settle(pilot)
            app.show_command(node, app.registry.scope_commands["compute"])
            await settle(pilot)
            pane = app._stack[-1]
            view = pane.query_one(Workspace).view
            panels = {p.id: p for p in view.root.children}
            categories = await panels["nav"].load(PanelInput())
            listed = await categories.rows[0].data.load()
            assert [r.cells[0] for r in listed.rows] == expected
            grouped = await categories.rows[1].data.load()
            assert grouped.rows[0].cells == ["Standard_D2s_v5", str(len(expected))]
    finally:
        await live.close()


def everything():
    registry = load_plugins(DEFAULT_ALLOWED)
    assert not registry.problems
    return AzPane(DemoBackend(registry.plugins), registry)


def posts(monkeypatch):
    seen = []
    original = DemoContext.request

    async def record(self, method, url, **kwargs):
        if method == "POST":
            seen.append(kwargs.get("json"))
        return await original(self, method, url, **kwargs)

    monkeypatch.setattr(DemoContext, "request", record)
    return seen


async def tab(pilot, detail, title):
    titles = [t for t, _ in detail._specs]
    detail.query_one(TabbedContent).active = f"tab-{titles.index(title)}"
    await calm(pilot, 4)
    return titles


async def test_tenant_services_appear_in_the_tree_and_open():
    app = everything()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        labels = []
        stack = [app.query_one("#hierarchy", Tree).root]
        while stack:
            node = stack.pop()
            labels.append(str(node.label))
            stack.extend(node.children)
        assert {"Entra ID *", "Entra search *", "Microsoft Fabric *"} <= set(labels)
        for word, expected in (("entra", "Organisation"), ("fabric", "Workspaces")):
            await command(pilot, f":{word}")
            await calm(pilot, 4)
            assert not errors(app), errors(app)
            assert table_of(app, "nav").view.rows[0].cells[0] == expected
            if word == "entra":  # the organisation has no related items; users do
                table_of(app, "nav").focus()
                table_of(app, "nav").move_cursor(row=1)
                await calm(pilot, 4)
            table_of(app, "items").focus()
            await calm(pilot)
            assert table_of(app, "related").row_count


async def test_every_scope_command_opens():
    app = everything()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        for word in app.registry.scope_commands:
            await command(pilot, f":{word}")
            await calm(pilot, 4)
            assert app._workspace() is not None, word
            assert not errors(app), (word, errors(app))


async def test_query_runs_only_on_ctrl_r(monkeypatch):
    sent = posts(monkeypatch)
    app = everything()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        detail = await open_resource(pilot, "microsoft.operationalinsights/workspaces")
        titles = await tab(pilot, detail, "Query")
        assert titles[0] == "Query" and titles[-1] == "Monitor"
        editor = box(app, "results").query_one(TextArea)
        assert editor.text.startswith("Usage")
        table_of(app, "samples").focus()
        table_of(app, "samples").move_cursor(row=1)
        await calm(pilot)
        assert editor.text.startswith("Heartbeat")
        assert sent == []
        editor.focus()
        editor.load_text("Heartbeat\n| take 5")
        await pilot.press("q", "b", "z")  # typing, not app shortcuts
        assert app.is_running and len(editor.text) > len("Heartbeat\n| take 5")
        editor.load_text("Heartbeat\n| take 5")
        await pilot.press("ctrl+r")
        await calm(pilot, 4)
        assert [s["query"] for s in sent] == ["Heartbeat\n| take 5"]
        assert box(app, "results").query_one(ViewTable).row_count == 2
        editor.focus()
        await pilot.press("escape")
        assert not isinstance(app.focused, TextArea)
        assert app._stack[-1] is detail  # Esc left the editor, not the view


async def test_monitoring_tabs_follow_the_generic_ones(monkeypatch):
    sent = posts(monkeypatch)
    app = everything()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        detail = await open_resource(pilot, "microsoft.web/sites")
        titles = [t for t, _ in detail._specs]
        assert titles == ["Overview", "Tags", "JSON", "Metrics explorer", "Monitor"]
        for title in titles:
            await tab(pilot, detail, title)
            assert not errors(app), (title, errors(app))
        assert sent == []


async def test_new_resource_tabs_render():
    types = (
        "microsoft.network/virtualnetworks",
        "microsoft.compute/virtualmachines",
        "microsoft.sql/servers",
        "microsoft.documentdb/databaseaccounts",
        "microsoft.storage/storageaccounts",
        "microsoft.containerregistry/registries",
        "microsoft.app/containerapps",
        "microsoft.keyvault/vaults",
        "microsoft.fabric/capacities",
        "microsoft.insights/components",
    )
    app = everything()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        for resource_type in types:
            detail = await open_resource(pilot, resource_type)
            for title, _ in detail._specs:
                await tab(pilot, detail, title)
                assert not errors(app), (resource_type, title, errors(app))
            await pilot.press("escape")
            await settle(pilot)
