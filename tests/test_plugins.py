"""Every tab and panel of the service plugins, against demo data."""

import re

import pytest
from test_ui import command, select, settle
from textual.widgets import Input, Static, TabbedContent, Tree

from azpane import metrics
from azpane.api import API_VERSION, PluginError
from azpane.app import AzPane
from azpane.azure import AzureError, check_url
from azpane.demo import CONTOSO, DemoBackend, DemoContext
from azpane.plugins import Registry
from azpane.widgets import PanelBox, ResourceDetail, ViewTable, Workspace
from azpane_apim import ApimPlugin
from azpane_apim.policy import gateway_features, scrub
from azpane_foundry import FoundryPlugin
from azpane_foundry.agents import render_response
from azpane_foundry.common import Project
from azpane_foundry_iq import FoundryIQPlugin, retrieval_request
from azpane_search import SearchPlugin, shorten
from azpane_storage import StoragePlugin
from azpane_token_analytics import TokenAnalyticsPlugin

PLUGINS = (
    StoragePlugin,
    FoundryPlugin,
    SearchPlugin,
    FoundryIQPlugin,
    TokenAnalyticsPlugin,
    ApimPlugin,
)
ACCOUNT = "microsoft.cognitiveservices/accounts"
PROJECT = "microsoft.cognitiveservices/accounts/projects"
SEARCH = "microsoft.search/searchservices"
APIM = "microsoft.apimanagement/service"
SIZE = (160, 48)


def _telemetry(method, url):
    return method == "POST" and bool(
        re.fullmatch(r"https://api\.applicationinsights\.io/v1/apps/[^/]+/query", url)
    )


def prompts(calls):
    return [c for c in calls if c[0] == "POST" and not _telemetry(*c)]


@pytest.fixture
def calls(monkeypatch):
    """Every request the plugins make, as (method, url)."""
    made = []
    request, arm_get = DemoContext.request, DemoContext.arm_get

    async def record_request(self, method, url, **kwargs):
        made.append((method, url))
        return await request(self, method, url, **kwargs)

    async def record_arm(self, path, *args, **kwargs):
        made.append(("GET", path))
        return await arm_get(self, path, *args, **kwargs)

    monkeypatch.setattr(DemoContext, "request", record_request)
    monkeypatch.setattr(DemoContext, "arm_get", record_arm)
    return made


def full_app():
    registry = Registry()
    for plugin in PLUGINS:
        assert registry.register(plugin()), registry.problems
    return AzPane(DemoBackend(registry.plugins), registry)


async def calm(pilot, rounds=5):
    """Wait out the follow delay and every load it starts."""
    for _ in range(rounds):
        await pilot.pause(0.25)
        await settle(pilot)


async def open_resource(pilot, resource_type):
    app = pilot.app
    await settle(pilot)
    root, _ = await app.backend.hierarchy(CONTOSO)
    found, _ = await app.backend.resources(root, resource_type)
    chosen = next((r for r in found if r.name == "aif-shop"), found[0])
    detail = ResourceDetail(
        chosen, app.registry.for_type(resource_type), app.backend.context(CONTOSO.id)
    )
    await app.push(detail)
    await calm(pilot, 3)
    return detail


def errors(app):
    return [str(w.render()) for w in app.query(".error")]


def text_of(widget):
    return "\n".join(str(w.render()) for w in widget.query(Static))


def box(app, panel_id) -> PanelBox:
    return app._workspace().boxes[panel_id]


def table_of(app, panel_id) -> ViewTable:
    return box(app, panel_id).query_one(ViewTable)


async def show(pilot, detail, title):
    """Open the tab with this title."""
    titles = [name for name, _ in detail._specs]
    detail.query_one(TabbedContent).active = f"tab-{titles.index(title)}"
    await calm(pilot, 3)


@pytest.mark.parametrize("resource_type", [ACCOUNT, PROJECT, SEARCH, APIM])
async def test_every_tab_and_row_loads(resource_type, calls):
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        detail = await open_resource(pilot, resource_type)
        tabs = detail.query_one(TabbedContent)
        for index in range(len(detail._specs)):
            tabs.active = f"tab-{index}"
            await calm(pilot, 4)
            title = detail._specs[index][0]
            assert not errors(app), (title, errors(app))
            workspace = app._workspace()
            if workspace is None:
                continue
            # Visit every row of the panels that drive other panels.
            leaders = {b.panel.follows for b in workspace.boxes.values() if b.panel.follows}
            for leader in sorted(leaders):
                tables = workspace.boxes[leader].query(ViewTable)
                if not tables:
                    continue
                table = tables.first()
                for row in range(table.row_count):
                    table.move_cursor(row=row)
                    await calm(pilot, 2)
                    assert not errors(app), (title, leader, row, errors(app))
    # The only POSTs allowed while browsing are read-only telemetry queries.
    sent = [c for c in calls if c[0] != "GET" and not _telemetry(*c)]
    assert not sent, "browsing must never send a change or a prompt"
    assert not [c for c in calls if "listKeys" in c[1] or "listSecrets" in c[1]]


async def test_all_plugins_register_with_commands():
    registry = Registry()
    for plugin in PLUGINS:
        assert registry.register(plugin()), registry.problems
    assert not registry.problems
    assert registry.resolve_type("iq") == registry.resolve_type("search") == SEARCH
    assert registry.preferred_plugin("iq") == "foundry-iq"
    assert "tokens" in registry.scope_commands
    old = StoragePlugin()
    old.api_version, old.name = 1, "old"
    assert Registry().register(old) and API_VERSION > 1  # old plugins still load


async def test_workspace_hides_tree_and_zooms():
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        await show(pilot, await open_resource(pilot, ACCOUNT), "Models")
        tree = app.query_one("#hierarchy", Tree)
        assert not tree.display
        await pilot.press("b")
        assert tree.display
        await pilot.press("b")
        assert not tree.display

        table_of(app, "deployments").focus()
        await pilot.press("z")
        shown = [b.panel.id for b in app.query(PanelBox) if b.region.width]
        assert shown == ["deployments"]
        await pilot.press("escape")
        await pilot.pause()
        assert len([b for b in app.query(PanelBox) if b.region.width]) > 1


@pytest.mark.parametrize("size", [(160, 48), (110, 32), (80, 40)])
@pytest.mark.parametrize("resource_type", [ACCOUNT, PROJECT, SEARCH, APIM])
async def test_panels_stay_on_screen(resource_type, size):
    app = full_app()
    async with app.run_test(size=size) as pilot:
        detail = await open_resource(pilot, resource_type)
        tabs = detail.query_one(TabbedContent)
        for index in range(len(detail._specs)):
            tabs.active = f"tab-{index}"
            await calm(pilot, 2)
            workspace = app._workspace()
            if workspace is None:
                continue
            area = workspace.region
            for panel in workspace.boxes.values():
                where = (detail._specs[index][0], panel.panel.id, panel.region, area)
                if size[0] < Workspace.NARROW:  # stacked, and the workspace scrolls
                    assert panel.outer_size.height == Workspace.STACKED, where
                    assert 60 < panel.outer_size.width <= area.width, where
                else:
                    assert panel.region.width >= 10 and panel.region.height >= 3, where
                    assert area.contains_region(panel.region), where


async def test_narrow_terminal_scrolls_to_the_focused_panel():
    app = full_app()
    async with app.run_test(size=(80, 30)) as pilot:
        await open_resource(pilot, SEARCH)
        assert not errors(app)
        last = list(app._workspace().boxes.values())[-2]  # the query panel
        last.query_one(Input).focus()
        await calm(pilot, 2)
        assert app._workspace().region.contains_region(last.query_one(Input).region)
        await pilot.press("z")  # typing z in a prompt is text, not zoom
        assert app._workspace().zoomed is None


async def test_prompt_is_only_sent_on_enter(calls):
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        await show(pilot, await open_resource(pilot, ACCOUNT), "Models")
        prompt = box(app, "playground").query_one(Input)
        prompt.focus()
        prompt.value = "hello"
        table_of(app, "deployments").move_cursor(row=1)
        await calm(pilot)
        assert not prompts(calls)

        prompt.focus()
        await pilot.press("enter")
        await calm(pilot)
        assert prompts(calls) == [
            (
                "POST",
                "https://aif-shop.services.ai.azure.com/api/projects/support/openai/v1/responses",
            )
        ]
        assert "Demo reply from chat: hello" in text_of(box(app, "playground"))

        # moving on clears the old answer and does not resend
        table_of(app, "deployments").move_cursor(row=0)
        await calm(pilot)
        assert "Demo reply" not in text_of(box(app, "playground"))
        assert len(prompts(calls)) == 1


@pytest.mark.parametrize(
    ("resource_type", "tab", "panel", "expected"),
    [
        (PROJECT, "Agents", "chat", "Demo reply from triage"),
        (SEARCH, None, "query", "Result 1 for question"),
    ],
)
async def test_other_prompts(resource_type, tab, panel, expected):
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        detail = await open_resource(pilot, resource_type)
        if tab:
            await show(pilot, detail, tab)
        prompt = box(app, panel).query_one(Input)
        prompt.focus()
        prompt.value = "question"
        await pilot.press("enter")
        await calm(pilot)
        assert not errors(app)
        if panel == "query":
            rows = table_of(app, panel).view.rows
            assert any(expected in " ".join(r.cells) for r in rows)
            assert "[12 numbers]" in text_of(box(app, "document"))
        else:
            assert expected in text_of(box(app, panel))


async def test_hosted_agent_uses_its_own_endpoint(calls):
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        await show(pilot, await open_resource(pilot, PROJECT), "Agents")
        table_of(app, "agents").move_cursor(row=1)
        await calm(pilot)
        prompt = box(app, "chat").query_one(Input)
        prompt.focus()
        prompt.value = "hi"
        await pilot.press("enter")
        await calm(pilot)
        assert "Demo reply from refunds: hi" in text_of(box(app, "chat"))
        assert prompts(calls)[0][1].endswith(
            "/api/projects/support/agents/refunds/endpoint/protocols/openai/responses"
        )


async def test_foundry_iq_retrieve():
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        await command(pilot, ":iq")
        await pilot.press("enter")
        await calm(pilot)
        detail = app._stack[-1]
        assert detail._specs[detail.initial][0] == "Knowledge bases"
        prompt = box(app, "retrieve").query_one(Input)
        prompt.focus()
        prompt.value = "returns?"
        await pilot.press("enter")
        await calm(pilot)
        answer = text_of(box(app, "retrieve"))
        assert "Demo answer to: returns?" in answer and "Returns policy" in answer


async def test_tokens_command_across_scope():
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        await settle(pilot)
        await select(pilot, "Apps Production")
        await command(pilot, ":tokens")
        await calm(pilot)
        assert not errors(app)
        assert not app.query_one("#hierarchy", Tree).display
        accounts = [str(r.cells[0]) for r in table_of(app, "accounts").view.rows]
        assert sorted(accounts) == ["aif-lab", "aif-shop"]
        table_of(app, "accounts").move_cursor(row=accounts.index("aif-shop"))
        await calm(pilot, 2)
        table_of(app, "accounts").focus()
        await pilot.press("enter")
        await calm(pilot)
        assert [r.cells[0] for r in table_of(app, "deployments").view.rows] == [
            "chat",
            "embed",
            "reason",
        ]
        assert isinstance(app._workspace(), Workspace)
        await pilot.press("escape")
        await calm(pilot, 2)
        assert "accounts" in app._workspace().boxes


async def test_open_project_and_agent_from_account():
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        detail = await open_resource(pilot, ACCOUNT)
        await show(pilot, detail, "Projects")
        app._table().focus()
        await pilot.press("enter")
        await calm(pilot)
        screens = app._table()
        titles = [str(r.cells[0]) for r in screens.view.rows]
        screens.move_cursor(row=titles.index("Agents"))
        await pilot.press("enter")
        await calm(pilot, 4)
        names = [str(r.cells[0]) for r in table_of(app, "agents").view.rows]
        assert "triage" in names and "refunds" in names
        assert not errors(app)


async def test_secrets_never_reach_the_screen():
    app = full_app()
    async with app.run_test(size=SIZE) as pilot:
        detail = await open_resource(pilot, APIM)
        tabs = detail.query_one(TabbedContent)
        titles = [title for title, _ in detail._specs]
        for title in ("Backends", "AI gateway", "Configuration"):
            tabs.active = f"tab-{titles.index(title)}"
            await calm(pilot)
            workspace = app._workspace()
            leader = {"Backends": "backends", "AI gateway": "scopes", "Configuration": "nav"}
            table = table_of(app, leader[title])
            for row in range(table.row_count):
                table.move_cursor(row=row)
                await calm(pilot, 2)
                for panel in workspace.boxes.values():
                    shown = text_of(panel)
                    assert "demo-secret" not in shown and "demo-literal-key" not in shown
                    for inner in panel.query(ViewTable):
                        cells = " ".join(str(c) for r in inner.view.rows for c in r.cells)
                        assert "demo-secret" not in cells


def test_policy_scrub():
    xml = """<policies><inbound>
<set-header name="x-keep" exists-action="delete" />
<set-header name="Authorization"><value>Bearer abc123secret</value></set-header>
<set-header name="api-key"><value>{{backend-key}}</value></set-header>
<set-header name="Ocp-Apim-Subscription-Key"><value>@("literal-key-0123456789abcdef")</value>
</set-header>
<set-header name="Authorization"><value>@("Bearer " + (string)context.Variables["t"])</value>
</set-header>
<authentication-basic username="u" password="hunter2" />
<issuer-signing-keys><key>c2lnbmluZy1rZXk=</key></issuer-signing-keys>
<set-variable name="apiKey" value="plain-variable-key" />
<set-backend-service base-url="https://x.example/?sig=topsecretsig" />
<rate-limit-by-key counter-key="@(context.Request.IpAddress)" calls="5" />
</inbound></policies>"""
    out = scrub(xml)
    for secret in (
        "abc123secret",
        "literal-key-0123",
        "hunter2",
        "c2lnbmluZy1rZXk",
        "plain-variable-key",
        "topsecretsig",
    ):
        assert secret not in out, secret
    for kept in (
        "{{backend-key}}",
        'context.Variables["t"]',
        "context.Request.IpAddress",
        'name="x-keep"',
        'username="u"',
    ):
        assert kept in out, kept


def test_gateway_features_ignore_comments():
    xml = '<llm-token-limit tokens-per-minute="1"/><!-- <llm-content-safety backend-id="x"/> -->'
    found = gateway_features(xml)
    assert found["Token limit"] and not found["Content safety"]


def test_metrics_labels_follow_requested_order():
    body = {
        "value": [
            {
                "name": {"value": "ModelRequests"},
                "timeseries": [
                    {
                        "metadatavalues": [
                            {"name": {"value": "statuscode"}, "value": "429"},
                            {"name": {"value": "modeldeploymentname"}, "value": "chat"},
                        ],
                        "data": [{"total": 2}, {}],
                    }
                ],
            }
        ]
    }
    parsed = metrics.parse(body, "total", ("ModelDeploymentName", "StatusCode"))
    assert parsed == {"ModelRequests": {"chat / 429": [2.0, 0.0]}}
    assert metrics.mean([0, 4, 6]) == 5


class Pages:
    def __init__(self, *bodies):
        self.bodies, self.calls = list(bodies), []

    async def request(self, method, url, **kwargs):
        check_url(url, "foundry")
        self.calls.append((url, kwargs.get("params")))
        return self.bodies.pop(0)


async def test_foundry_paging_both_styles():
    base = "https://a.services.ai.azure.com/api/projects/p"
    ctx = Pages({"data": [1], "has_more": True, "last_id": "x"}, {"data": [2]})
    assert await Project(ctx, base).list("/agents") == [1, 2]
    assert ctx.calls[1][1] == {"api-version": "v1", "after": "x"}

    ctx = Pages({"value": [1], "nextLink": f"{base}/skills?token=2"}, {"value": [2]})
    assert await Project(ctx, base).list("/skills") == [1, 2]
    assert ctx.calls[1] == (f"{base}/skills?token=2&api-version=v1", None)


async def test_next_link_to_another_host_is_refused():
    ctx = Pages({"value": [], "nextLink": "https://evil.example/steal"})
    with pytest.raises((AzureError, PluginError)):
        await Project(ctx, "https://a.services.ai.azure.com/api/projects/p").list("/skills")


async def test_unknown_demo_path_is_an_error():
    ctx = DemoContext(CONTOSO.id, [FoundryPlugin()])
    with pytest.raises(PluginError):
        await ctx.request(
            "GET", "https://a.services.ai.azure.com/api/projects/p/nope", audience="foundry"
        )


def test_request_shapes():
    assert "messages" in retrieval_request(
        {"models": [1], "retrievalReasoningEffort": {"kind": "low"}}, "q"
    )
    assert "intents" in retrieval_request({"retrievalReasoningEffort": {"kind": "minimal"}}, "q")
    text = render_response(
        {"status": "completed", "output": [{"type": "function_call", "name": "lookup"}]}
    )
    assert "[function_call lookup]" in text
    assert shorten({"v": [0.0] * 20}) == {"v": "[20 numbers]"}
