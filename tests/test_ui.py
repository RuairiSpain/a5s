from textual.widgets import Input, Log, TabbedContent, Tree

from azpane.api import API_VERSION, LogView, Row, Tab, TableView, TreeItem, TreeView
from azpane.app import AzPane
from azpane.demo import DemoBackend
from azpane.plugins import Registry
from azpane.widgets import ResourceDetail, ViewTable
from azpane_storage import StoragePlugin


async def settle(pilot):
    for _ in range(4):
        await pilot.pause()
        await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def make_app(*plugins):
    registry = Registry()
    for plugin in plugins or [StoragePlugin()]:
        assert registry.register(plugin)
    return AzPane(DemoBackend(registry.plugins), registry)


def find(app, label):
    stack = [app.query_one("#hierarchy", Tree).root]
    while stack:
        node = stack.pop()
        if str(node.label).startswith(label):
            return node
        stack.extend(node.children)
    raise AssertionError(f"no tree node {label}")


async def select(pilot, label):
    tree = pilot.app.query_one("#hierarchy", Tree)
    node = find(pilot.app, label)
    parent = node.parent
    while parent:
        parent.expand()
        parent = parent.parent
    await settle(pilot)
    tree.move_cursor(node)
    tree.focus()
    await pilot.press("enter")
    await settle(pilot)
    return node


async def command(pilot, text):
    await pilot.press("colon")
    pilot.app.query_one("#command", Input).value = text
    await pilot.press("enter")
    await settle(pilot)


def top_table(app) -> ViewTable:
    table = app._table()
    assert table is not None
    return table


async def test_browse_filter_drill_and_back():
    app = make_app()
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        assert any("storageaccounts" in str(r.cells[0]) for r in top_table(app).view.rows)

        await command(pilot, ":st")
        table = top_table(app)
        assert [r.cells[0] for r in table.visible_rows] == ["stshopdata", "stshoplogs"]

        await pilot.press("slash", *"logs", "enter")
        assert [r.cells[0] for r in table.visible_rows] == ["stshoplogs"]
        await pilot.press("escape")
        assert len(table.visible_rows) == 2

        table.focus()
        await pilot.press("enter")
        await settle(pilot)
        detail = app._stack[-1]
        assert isinstance(detail, ResourceDetail)
        assert top_table(app).view.columns[0] == "Container"

        await pilot.press("y")
        assert app.clipboard.endswith("/stshopdata")
        await pilot.press("e")
        await settle(pilot)
        assert app.clipboard == "https://stshopdata.blob.core.windows.net/"

        top_table(app).focus()
        await pilot.press("enter")  # container -> blobs
        await settle(pilot)
        assert top_table(app).view.columns[0] == "Name"
        await pilot.press("enter")  # folder -> files
        await settle(pilot)
        assert top_table(app).visible_rows[0].cells[0] == "orders.parquet"
        for _ in range(3):
            await pilot.press("escape")
            await settle(pilot)
        assert len(app._stack) == 1


async def test_every_tab_renders():
    app = make_app()
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        await command(pilot, ":st")
        top_table(app).focus()
        await pilot.press("enter")
        await settle(pilot)
        tabs = app._stack[-1].query_one(TabbedContent)
        for index in range(6):
            tabs.active = f"tab-{index}"
            await settle(pilot)
            assert not app.query(".error")


async def test_resource_group_shows_services_and_generic_view():
    app = make_app()
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        group = find(app, "rg-web")
        group.expand()
        await settle(pilot)
        labels = [str(c.label) for c in group.children]
        assert labels == ["keyvault/vaults (1)", "web/sites (1)"]
        await select(pilot, "web/sites")
        top_table(app).focus()
        await pilot.press("enter")
        await settle(pilot)
        assert top_table(app).view.columns == ["Property", "Value"]


async def test_second_tenant_loads_on_expand():
    app = make_app()
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        find(app, "Fabrikam").expand()
        await settle(pilot)
        await select(pilot, "Sandbox")
        assert "Fabrikam" in str(app.query_one("#context").render())


class OtherViews:
    api_version = API_VERSION
    name = "other"
    resource_types = ("microsoft.web/sites",)
    aliases = ("web",)

    def tabs(self, res):
        return [Tab("tree", "Tree"), Tab("log", "Log"), Tab("bad", "[bold]Bad")]

    def actions(self, res):
        return []

    async def load(self, tab_id, res, ctx):
        if tab_id == "tree":
            return TreeView("root", [TreeItem("a", [TreeItem("[/oops]")])])
        if tab_id == "log":

            async def lines():
                yield "one\x1b[2J"

            return LogView(lines())
        raise RuntimeError("[/broken] plugin")


async def test_other_views_and_plugin_failures_do_not_crash():
    app = make_app(OtherViews())
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        await command(pilot, ":web")
        top_table(app).focus()
        await pilot.press("enter")
        await settle(pilot)
        tabs = app._stack[-1].query_one(TabbedContent)
        tabs.active = "tab-1"
        await settle(pilot)
        assert app.query_one(Log).lines[0] == "one[2J"
        tabs.active = "tab-2"
        await settle(pilot)
        assert "broken" in str(app.query_one(".error").render())
        await command(pilot, ":[/x]")


async def test_hostile_names_render_as_text():
    app = make_app()
    async with app.run_test() as pilot:
        await settle(pilot)

        async def load():
            return TableView(["[/c]"], [Row(["[/x]\x1b]0;t\x07"])], note="[/n]")

        from azpane.widgets import Pane

        await app._show_root(Pane(load, title="[/t]"))
        await settle(pilot)
        assert top_table(app).row_count == 1


async def test_tabs_switch_from_the_keyboard():
    app = make_app()
    async with app.run_test(size=(130, 36)) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        await command(pilot, ":st")
        await pilot.press("enter")
        await settle(pilot)
        tabs = app._stack[-1].query_one(TabbedContent)
        await pilot.press("right_square_bracket")
        await settle(pilot)
        assert tabs.active == "tab-1"
        assert top_table(app).view.columns[0] == "Share"
        await pilot.press("left_square_bracket")
        await settle(pilot)
        assert tabs.active == "tab-0"
        await pilot.press("left_square_bracket")
        await settle(pilot)
        assert tabs.active == f"tab-{tabs.tab_count - 1}"
        await pilot.press("escape")
        await settle(pilot)
        assert len(app._stack) == 1


async def test_sign_in_failure_is_reported_without_crashing():
    from azure.identity.aio import AzureCliCredential

    from azpane.azure import AzureClient
    from azpane.backend import LiveBackend

    class Broken(AzureCliCredential):
        async def get_token(self, *scopes, **kwargs):
            raise RuntimeError("Please run az login")

    client = AzureClient(lambda tenant: Broken(tenant_id=tenant or ""))
    app = AzPane(LiveBackend(client), Registry())
    async with app.run_test() as pilot:
        await settle(pilot)
        assert any("az login" in n.message for n in app._notifications)
        await pilot.press("r")
        await settle(pilot)
