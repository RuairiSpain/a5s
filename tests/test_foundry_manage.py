"""The whole Cognitive Services SDK, cost controls and billing, against demo data."""

import json
import re
from pathlib import Path

import pytest

from azpane.api import Change, PanelInput, PanelsView, PluginError, Split, TableView
from azpane.azure import AzureError, check_arm_query
from azpane.demo import CONTOSO, DemoBackend
from azpane.plugins import Registry
from azpane.writes import ChangeRefused, check_change, name_to_confirm
from azpane_foundry import FoundryPlugin, billing, controls, cost
from azpane_foundry.catalogue import ACCOUNT_KINDS, EXCLUDED, operations
from azpane_foundry.manage import parse, writable

SDK = [
    line.split()
    for line in Path(__file__)
    .with_name("data")
    .joinpath("cognitiveservices-15.1.0b1.txt")
    .read_text()
    .splitlines()
    if line and not line.startswith("#")
]
ARM = "https://management.azure.com"


def concrete(path: str) -> str:
    return re.sub(r"quotaTiers/\{\}", "quotaTiers/default", path).replace("{}", "x")


# ---- the SDK ----------------------------------------------------------------


def test_every_sdk_operation_is_offered_or_excluded_with_a_reason():
    offered = operations()
    missing = [
        name
        for method, path, name in SDK
        if method != "HEAD" and (method, path) not in offered and name not in EXCLUDED
    ]
    assert not missing
    assert not offered - {(method, path) for method, path, _ in SDK}
    assert set(EXCLUDED) == {"accounts_list_keys", "accounts_regenerate_key"}


def test_core_allows_every_sdk_write_except_keys():
    refused = []
    for method, path, name in SDK:
        if method in ("GET", "HEAD"):
            continue
        url = f"{ARM}{concrete(path)}"
        change = Change(method, url, "arm", name, {"api-version": "x"}, {"properties": {"a": 1}})
        try:
            check_change(change)
        except ChangeRefused:
            try:
                check_arm_query(concrete(path))
            except AzureError:
                refused.append(name)
    assert sorted(refused) == sorted(EXCLUDED)


@pytest.mark.parametrize(
    "path",
    [
        "/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices/accounts/a/listKeys",
        "/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices/accounts/a"
        "/regenerateKey",
        "/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices/accounts/a"
        "/connections/c/listSecrets",
        "/subscriptions/s/resourceGroups/g/providers/Microsoft.Authorization/roleAssignments/r",
        "/subscriptions/s/resourceGroups/g",
    ],
)
@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE"])
def test_core_refuses_keys_and_other_services(path, method):
    with pytest.raises(ChangeRefused):
        check_change(Change(method, f"{ARM}{path}", "arm", "no", body={"properties": {}}))


def test_every_delete_needs_a_typed_name():
    base = f"{ARM}/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices"
    delete = Change("DELETE", f"{base}/accounts/a/deployments/my%20model", "arm", "d")
    assert name_to_confirm(delete) == "my model"
    batch = Change(
        "POST",
        f"{base}/accounts/a/raiBlocklists/words/deleteRaiBlocklistItems",
        "arm",
        "d",
        body=["t"],
    )
    assert name_to_confirm(batch) == "words"
    assert name_to_confirm(Change("PUT", f"{base}/accounts/a", "arm", "p")) == ""


# ---- the Manage screens -----------------------------------------------------


def panels(view: PanelsView) -> dict:
    found = {}

    def walk(node):
        if isinstance(node, Split):
            for child in node.children:
                walk(child)
        else:
            found[node.id] = node

    walk(view.root)
    return found


async def demo(name: str):
    plugin = FoundryPlugin()
    registry = Registry()
    assert registry.register(plugin), registry.problems
    backend = DemoBackend(registry.plugins)
    root, _ = await backend.hierarchy(CONTOSO)
    kind = "microsoft.cognitiveservices/accounts"
    if "/" in name:
        kind += "/projects"
    found, _ = await backend.resources(root, kind)
    resource = next(r for r in found if r.name.endswith(name))
    return plugin, backend, backend.context(CONTOSO.id), resource


async def test_estate_cost_driver_opens_account_cost_with_billing_breakdown():
    plugin, _backend, ctx, resource = await demo("aif-shop")
    command = next(c for c in plugin.scope_commands if c.word == "estate")
    estate = panels(await command.load([resource], ctx))
    accounts = await estate["accounts"].load(PanelInput())
    drivers = await estate["cost"].load(PanelInput(selected=accounts.rows[0].data))
    assert drivers.rows
    opened = panels(await drivers.rows[0].open())
    assert {"totals", "budgets", "views", "breakdown"} <= opened.keys()
    choices = await opened["views"].load(PanelInput())
    assert choices.rows
    chart = await opened["breakdown"].load(PanelInput(selected=choices.rows[0].data))
    assert chart.items


def filled(text: str) -> str:
    """A form's JSON with placeholders replaced, as a user would."""
    return re.sub(r'"<[^<>"]*>(?=")', '"demo-value', text)


def answers(operation, data) -> dict:
    fields = operation.fields(data) if callable(operation.fields) else operation.fields
    values = {}
    for field in fields:
        value = field.default
        if field.id == "name":
            value = "made-in-test"
        elif field.kind == "multiline":
            value = filled(value).replace("[redacted]", "demo-value")
        values[field.id] = value
    return values


def offered(panel, data):
    return [o for o in panel.operations if (o.when is None or (data is not None and o.when(data)))]


async def walk_screen(view, backend, seen: set, sent: list, depth: int = 0):
    """Read every kind and item, then send every change the screen offers."""
    boxes = panels(view)
    kinds = await boxes["kinds"].load(PanelInput())
    for kind_row in kinds.rows:
        key = kind_row.data
        listed = await boxes["items"].load(PanelInput(selected=key))
        assert isinstance(listed, TableView), key
        assert listed.rows or key in ("raiPolicy", "project-capabilityHosts"), key
        seen.add(key)
        for operation in offered(boxes["kinds"], key):
            try:
                change = operation.build(key, answers(operation, key))
            except PluginError as exc:  # a fixed name that is already taken
                assert "already exists" in str(exc), (key, exc)
                continue
            check_change(change)
            sent.append((key, change))
        if not listed.rows:
            continue
        row = listed.rows[0]
        await boxes["detail"].load(PanelInput(selected=row.data))
        if row.open and depth < 2:
            await walk_screen(await row.open(), backend, seen, sent, depth + 1)
        # deletes last, so that the item still exists for the other changes
        found = offered(boxes["items"], row.data)
        for operation in sorted(found, key=lambda o: o.key == "d"):
            if operation.key == "n":
                continue
            change = operation.build(row.data, answers(operation, row.data))
            check_change(change)
            sent.append((key, change))
            if change.method == "DELETE":
                assert name_to_confirm(change), change.url
            if key not in ("account", "projects"):  # keep the estate for later kinds
                await backend.change(CONTOSO.id, change)


async def test_manage_reads_and_changes_every_account_kind():
    plugin, backend, ctx, resource = await demo("aif-shop")
    view = await plugin.load("manage", resource, ctx)
    seen, sent = set(), []
    await walk_screen(view, backend, seen, sent)
    assert {k.key for k in ACCOUNT_KINDS} <= seen
    assert {"applications", "agentDeployments", "applicationAgents", "workbenches"} <= seen
    assert {"raiBlocklistItems", "outboundRules", "accountAssociations"} <= seen
    methods = {(key, change.method) for key, change in sent}
    assert ("deployments", "PATCH") in methods and ("computes", "POST") in methods
    assert ("raiPolicy", "PUT") in methods and ("raiPolicy", "DELETE") in methods


async def test_manage_on_a_project():
    plugin, backend, ctx, resource = await demo("projects/support")
    view = await plugin.load("manage", resource, ctx)
    seen, sent = set(), []
    await walk_screen(view, backend, seen, sent)
    assert "project-costControls" in seen
    assert all("/projects/support" in change.url for _, change in sent)


async def test_new_item_is_sent_and_listed_and_names_are_not_reused():
    plugin, backend, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("manage", resource, ctx))
    before = await boxes["items"].load(PanelInput(selected="raiBindings"))
    new = next(o for o in offered(boxes["kinds"], "raiBindings") if o.key == "n")
    values = answers(new, "raiBindings")
    await backend.change(CONTOSO.id, new.build("raiBindings", values))
    after = await boxes["items"].load(PanelInput(selected="raiBindings"))
    assert len(after.rows) == len(before.rows) + 1
    with pytest.raises(PluginError, match="already exists"):
        new.build("raiBindings", values)


async def test_unfinished_requests_are_refused():
    for text, message in (
        ("{", "Not valid JSON"),
        ("[]", "JSON object"),
        ('{"a": "<name>"}', "placeholder"),
        ('{"a": {"<rule name>": 1}}', "placeholder"),
        ('{"a": "[redacted]"}', "hidden secret"),
    ):
        with pytest.raises(PluginError, match=message):
            parse(text)


def test_replace_drops_read_only_fields():
    kind = next(k for k in ACCOUNT_KINDS if k.key == "deployments")
    item = {
        "id": "x",
        "name": "chat",
        "systemData": {},
        "etag": "1",
        "sku": {"name": "S"},
        "properties": {"model": {"name": "m"}, "provisioningState": "Succeeded"},
    }
    assert writable(kind, item) == {"sku": {"name": "S"}, "properties": {"model": {"name": "m"}}}


async def test_every_tool_runs_only_with_a_complete_request():
    plugin, backend, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("manage", resource, ctx))
    tools = await boxes["tools"].load(PanelInput())
    assert len(tools.rows) == 9
    for row in tools.rows:
        text = boxes["query"].fill(row.data)
        if "<" in text:
            with pytest.raises(PluginError, match="placeholder"):
                await boxes["query"].load(PanelInput(selected=row.data, text=text))
        view = (
            await boxes["query"].load(PanelInput(selected=row.data, text=filled(text)))
            if row.data != "raiPolicy"
            else await boxes["query"].load(
                PanelInput(selected=row.data, text='{"name": "org-baseline"}')
            )
        )
        assert json.loads(view.text) is not None


# ---- cost controls ----------------------------------------------------------


def control_values(**over) -> dict:
    base = {f.id: f.default for f in controls.form(None)}
    return {**base, "name": "spend", "category": "Cost", "amount": 100, **over}


def test_cost_control_request():
    account = "/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices/accounts/a"
    connection = f"{account}/connections/events"
    change = controls.create(
        account,
        "",
        control_values(
            per="Each agent",
            projects="support",
            agents="triage",
            alert=True,
            connection=connection,
        ),
    )
    check_change(change)
    assert change.headers == {"If-None-Match": "*"}
    assert change.params == {"api-version": "2026-11-15-preview"}
    properties = change.body["properties"]
    assert properties["grouping"] == [{"name": "agent", "type": "AdditionalInfoKey"}]
    assert [c["additionalInfo"]["name"] for c in properties["filter"]["and"]] == [
        "project",
        "agent",
    ]
    assert properties["timePeriod"]["startDate"].endswith("T00:00:00Z")
    (alert,) = properties["notifications"].values()
    assert alert["threshold"] == 80 and alert["eventGridConnectionId"] == connection
    (block,) = properties["providerProperties"]["actions"].values()
    assert block == {
        "type": "Block",
        "operator": "GreaterThanOrEqualTo",
        "threshold": 100,
        "thresholdType": "Percentage",
    }


def test_project_cost_control_always_filters_its_project():
    owner = (
        "/subscriptions/s/resourceGroups/g/providers/Microsoft.CognitiveServices"
        "/accounts/a/projects/support"
    )
    values = control_values(projects="other", category="Tokens", amount=5000, token_types="input")
    properties = controls.create(owner, "support", values).body["properties"]
    found = controls.clauses(properties)
    assert found == {"project": ["support"], "tokenType": ["input"]}
    assert properties["amount"] == 5000


@pytest.mark.parametrize(
    ("over", "message"),
    [
        ({"name": "bad name"}, "Names take"),
        ({"amount": 0}, "more than zero"),
        ({"category": "Tokens", "amount": 1.5}, "whole number"),
        ({"start": "2020-01-01"}, "today or later"),
        ({"end": "2020-01-01"}, "end date"),
        ({"end": "soon"}, "YYYY-MM-DD"),
        ({"agents": "triage"}, "exactly one project"),
        ({"agents": "triage", "projects": "a, b"}, "exactly one project"),
        ({"sessions": ",".join(map(str, range(21)))}, "at most 20"),
        ({"token_types": "input"}, "only to token budgets"),
        ({"deployments": "/subscriptions/x"}, "names, not resource IDs"),
        ({"block": False}, "an alert, a block or both"),
        ({"block_at": 101}, "at most 100"),
        ({"alert": True}, "Event Grid"),
        ({"alert": True, "alert_at": 90, "block_at": 50}, "at or below"),
    ],
)
def test_cost_control_rules(over, message):
    with pytest.raises(PluginError, match=message):
        controls.create("/subscriptions/s", "", control_values(**over))


async def test_cost_controls_screen_creates_edits_and_deletes():
    plugin, backend, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("controls", resource, ctx))
    listed = await boxes["controls"].load(PanelInput())
    names = {str(r.cells[0]): str(r.cells[1]) for r in listed.rows}
    assert names == {"shop-spend": "account", "support-tokens": "project support"}
    new, edit, delete = boxes["controls"].operations
    await backend.change(CONTOSO.id, new.build(None, control_values(name="second")))
    listed = await boxes["controls"].load(PanelInput())
    second = next(r.data for r in listed.rows if str(r.cells[0]) == "second")
    values = {f.id: f.default for f in edit.fields(second)}
    change = edit.build(second, {**values, "amount": 250})
    assert change.body["properties"]["amount"] == 250
    assert change.body["properties"]["category"] == "Cost"
    await backend.change(CONTOSO.id, change)
    await backend.change(CONTOSO.id, delete.build(second, {}))
    assert delete.confirm_name(second) == "second"
    assert len((await boxes["controls"].load(PanelInput())).rows) == 2
    first = listed.rows[0].data
    assert "Blocks at 100%" in controls.explain(first)


async def test_project_sees_account_controls_read_only():
    plugin, backend, ctx, resource = await demo("projects/support")
    boxes = panels(await plugin.load("controls", resource, ctx))
    listed = await boxes["controls"].load(PanelInput())
    inherited = next(r.data for r in listed.rows if str(r.cells[1]) == "account")
    own = next(r.data for r in listed.rows if str(r.cells[1]) != "account")

    def keys(data):
        return [o.key for o in offered(boxes["controls"], data) if o.needs_row]

    assert keys(inherited) == [] and keys(own) == ["e", "d"]


async def test_usage_data_connection_must_belong_to_the_account():
    plugin, backend, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("controls", resource, ctx))
    row = (await boxes["setup"].load(PanelInput())).rows[0]
    (connect,) = boxes["setup"].operations
    with pytest.raises(PluginError):
        connect.build(row.data, {"connection": "/subscriptions/other/connections/x"})
    change = connect.build(row.data, {"connection": f"{resource.id}/connections/appi"})
    check_change(change)
    await backend.change(CONTOSO.id, change)


# ---- budgets and billing ----------------------------------------------------


def budget_values(resource, **over) -> dict:
    base = {f.id: f.default for f in cost.budget_fields(resource)}
    return {**base, "amount": 500, "emails": "sre@example.com", **over}


async def test_budget_levels_periods_and_limits():
    _, backend, _, resource = await demo("aif-shop")
    group = f"/subscriptions/{resource.subscription_id}/resourceGroups/rg-ai/providers/x"
    values = budget_values(
        resource,
        grain="Quarterly",
        level="Subscription",
        emails="",
        action_group=group.replace("providers/x", "providers/Microsoft.Insights/actionGroups/g"),
    )
    change = cost.create_budget(resource, values)
    assert "/resourceGroups/" not in change.url
    assert change.body["properties"]["timeGrain"] == "Quarterly"
    assert all(n["contactGroups"] for n in change.body["properties"]["notifications"].values())
    await backend.change(CONTOSO.id, change)
    for over, message in (
        ({"thresholds": "10,20,30,40,50"}, "1 to 5 alerts"),
        ({"thresholds": "1001"}, "0.01 to 1000"),
        ({"emails": ",".join(f"a{n}@example.com" for n in range(6))}, "at most 5"),
        ({"emails": ""}, "action group"),
        ({"action_group": "nope"}, "full resource ID"),
    ):
        with pytest.raises(PluginError, match=message):
            cost.create_budget(resource, budget_values(resource, **over))


async def test_cost_breakdowns():
    plugin, _, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("cost", resource, ctx))
    views = await boxes["views"].load(PanelInput())
    assert len(views.rows) == len(billing.BREAKDOWNS)
    for row in views.rows:
        chart = await boxes["breakdown"].load(PanelInput(selected=row.data))
        assert chart.items, row.data
    projects = await boxes["breakdown"].load(PanelInput(selected="project"))
    assert "(not tagged)" in dict(projects.items)


async def test_price_search_and_exports():
    plugin, backend, ctx, resource = await demo("aif-shop")
    boxes = panels(await plugin.load("prices", resource, ctx))
    found = await boxes["prices"].load(PanelInput(text="gpt-5 outp"))
    assert len(found.rows) == 2 and "Searched" in found.note
    listed = await boxes["exports"].load(PanelInput())
    row = listed.rows[0].data
    history = await boxes["history"].load(PanelInput(selected=row))
    assert len(history.rows) == 3
    new, run, delete = boxes["exports"].operations
    values = {f.id: f.default for f in new.fields}
    values.update(
        name="nightly",
        storage=f"/subscriptions/{resource.subscription_id}/resourceGroups/rg-ai"
        "/providers/Microsoft.Storage/storageAccounts/stcost",
    )
    for change in (new.build(None, values), run.build(row, {}), delete.build(row, {})):
        check_change(change)
        await backend.change(CONTOSO.id, change)
    with pytest.raises(PluginError):
        new.build(None, {**values, "storage": "https://elsewhere"})
