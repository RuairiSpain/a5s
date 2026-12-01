"""Tenant services, the query editor and per-resource monitoring in the UI."""

from test_plugins import box, calm, errors, open_resource, table_of
from test_ui import command, select, settle
from textual.widgets import TabbedContent, TextArea, Tree

from azpane.app import AzPane
from azpane.demo import DemoBackend, DemoContext
from azpane.plugins import DEFAULT_ALLOWED, load_plugins
from azpane.widgets import ViewTable

SIZE = (160, 48)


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
