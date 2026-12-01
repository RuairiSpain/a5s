import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from azpane.azure import AzureClient, AzureError
from azpane.backend import LiveBackend, kql_string, resources_query
from azpane.discovery import MG_TYPE, RG_TYPE, SUB_TYPE, build_tree
from azpane.models import Node, NodeKind, Tenant
from azpane.plugins import Registry, allowed_from_config, load_plugins
from azpane.widgets import clean
from azpane_storage import StoragePlugin

TENANT = Tenant("t1", "T1")


class FakeCredential:
    async def get_token(self, scope):
        return SimpleNamespace(token="secret")

    async def close(self):
        pass


def client_for(handler, sleeps=None):
    async def sleep(seconds):
        if sleeps is not None:
            sleeps.append(seconds)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return AzureClient(lambda tenant: FakeCredential(), http=http, sleep=sleep)


def shape(node):
    return (node.name, [shape(c) for c in node.children])


def test_tree_nests_groups_subscriptions_and_resource_groups():
    chain = [{"name": "child", "displayName": "Child"}, {"name": "root", "displayName": "Root"}]
    rows = [
        {"type": RG_TYPE, "name": "rg1", "id": "x", "subscriptionId": "s1"},
        {
            "type": SUB_TYPE,
            "name": "Sub",
            "id": "/subscriptions/s1",
            "subscriptionId": "s1",
            "properties": {"managementGroupAncestorsChain": chain},
        },
        {
            "type": MG_TYPE,
            "name": "empty",
            "properties": {"displayName": "Empty", "details": {"parent": {"name": "root"}}},
        },
    ]
    assert shape(build_tree(TENANT, rows)) == (
        "T1",
        [("Root", [("Child", [("Sub", [("rg1", [])])]), ("Empty", [])])],
    )


def test_tree_survives_partial_access():
    rows = [{"type": RG_TYPE, "name": "only-rg", "id": "x", "subscriptionId": "s9"}]
    tree = build_tree(TENANT, rows)
    assert shape(tree) == ("T1", [("s9", [("only-rg", [])])])
    assert tree.subscription_ids() == ["s9"]


def test_graph_follows_skip_token():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if "$skipToken" not in body["options"]:
            return httpx.Response(
                200, json={"data": [{"id": "a"}], "$skipToken": "next", "resultTruncated": "false"}
            )
        return httpx.Response(200, json={"data": [{"id": "b"}], "resultTruncated": "false"})

    result = asyncio.run(client_for(handler).graph("q", "t1", ["s1"]))
    assert [r["id"] for r in result.rows] == ["a", "b"] and not result.truncated
    assert seen[1]["options"]["$skipToken"] == "next"
    assert seen[1]["subscriptions"] == ["s1"]


def test_graph_batches_caps_and_skips_empty_scope():
    calls = []

    def handler(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"data": [{"id": "a"}, {"id": "b"}]})

    client = client_for(handler)
    assert asyncio.run(client.graph("q", "t1", [])).rows == []
    assert calls == []
    result = asyncio.run(client.graph("q", "t1", [str(i) for i in range(1001)]))
    assert [len(c["subscriptions"]) for c in calls] == [1000, 1]
    assert len(result.rows) == 4
    assert asyncio.run(client.graph("q", "t1", max_rows=1)).truncated


def test_throttling_retries_then_waits_for_quota():
    responses = [
        httpx.Response(429, headers={"x-ms-user-quota-resets-after": "00:00:03"}),
        httpx.Response(
            200,
            json={"data": []},
            headers={"x-ms-user-quota-remaining": "0", "x-ms-user-quota-resets-after": "00:00:05"},
        ),
        httpx.Response(200, json={"data": []}),
    ]
    sleeps = []
    client = client_for(lambda request: responses.pop(0), sleeps)

    async def run():
        await client.graph("q", "t1")
        await client.graph("q", "t1")

    asyncio.run(run())
    assert 3 <= sleeps[0] < 4 and 4 < sleeps[1] <= 5


def test_errors_are_readable():
    client = client_for(
        lambda r: httpx.Response(
            403, json={"error": {"code": "AuthorizationFailed", "message": "No."}}
        )
    )
    with pytest.raises(AzureError, match="AuthorizationFailed") as info:
        asyncio.run(client.get_all("/tenants", "x", None))
    assert info.value.status == 403


def test_token_is_not_sent_to_foreign_next_link():
    hosts = []

    def handler(request):
        hosts.append(request.url.host)
        return httpx.Response(
            200, json={"value": [], "nextLink": "https://management.azure.com.evil.test/x"}
        )

    with pytest.raises(AzureError, match="Refusing"):
        asyncio.run(client_for(handler).get_all("/tenants", "x", None))
    assert hosts == ["management.azure.com"]


def test_live_backend_lists_tenants_and_merges_summaries():
    def handler(request):
        if request.url.path == "/tenants":
            return httpx.Response(200, json={"value": [{"tenantId": "t1", "displayName": "One"}]})
        return httpx.Response(
            200, json={"data": [{"type": "A/B", "total": 2}, {"type": "a/b", "total": 1}]}
        )

    backend = LiveBackend(client_for(handler))
    node = Node(NodeKind.SUBSCRIPTION, "id", "s", "t1", subscription_id="s1")
    assert asyncio.run(backend.tenants()) == [Tenant("t1", "One")]
    assert asyncio.run(backend.type_summary(node)) == [("a/b", 3)]


def test_kql_values_are_escaped():
    assert kql_string("a'b\\") == "'a\\'b\\\\'"
    assert "'x\\' | take 1'" in resources_query("x' | take 1")


def test_control_characters_are_removed():
    assert clean("a\x1b[2Jb\x07\x9b") == "a[2Jb"


def entry(name, dist, factory):
    return SimpleNamespace(name=name, dist=SimpleNamespace(name=dist), load=factory)


def test_unlisted_plugin_is_never_imported():
    def boom():
        raise AssertionError("imported")

    registry = load_plugins(
        ["azpane-storage"],
        [
            entry("bad", "evil-package", boom),
            entry("storage", "AzPane_Storage", lambda: StoragePlugin),
        ],
    )
    assert [p.name for p in registry.plugins] == ["storage"]
    assert "allow-list" in registry.problems[0]


def test_registry_rejects_bad_plugins():
    registry = Registry()
    assert registry.register(StoragePlugin())
    assert not registry.register(StoragePlugin())
    old = StoragePlugin()
    old.api_version = 99
    assert not registry.register(old)
    assert not registry.register(object())
    assert registry.resolve_type("st") == "microsoft.storage/storageaccounts"
    assert registry.resolve_type("microsoft.web/sites") == "microsoft.web/sites"
    assert registry.resolve_type("nope") is None


def test_config(tmp_path):
    path = tmp_path / "c.toml"
    assert "azpane-storage" in allowed_from_config(path)
    path.write_text('allowed_plugins = ["x"]')
    assert allowed_from_config(path) == ["x"]
    path.write_text('allowed_plugins = "x"')
    with pytest.raises(ValueError):
        allowed_from_config(path)
