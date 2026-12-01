import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest
from test_core import client_for

from azpane.api import PluginError
from azpane.azure import AzureError, acr_scope, check_url
from azpane.backend import LiveBackend, resources_query
from azpane.demo import DemoBackend
from azpane.kql import literal, result_view
from azpane.models import Node, NodeKind
from azpane.redact import redact


@pytest.mark.parametrize(
    "method,url,audience",
    [
        ("GET", "https://graph.microsoft.com/v1.0/users", "graph"),
        ("GET", "https://api.fabric.microsoft.com/v1/workspaces", "fabric"),
        ("GET", "https://kv.vault.azure.net/secrets", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/db-password/versions", "keyvault"),
        ("GET", "https://kv.vault.azure.net/certificates/web/versions", "keyvault"),
        ("POST", "https://api.loganalytics.io/v1/workspaces/abc/query", "logs"),
        ("POST", "https://api.applicationinsights.io/v1/apps/abc/query", "appinsights"),
        ("GET", "https://reg.azurecr.io/acr/v1/_catalog", "acr"),
        ("GET", "https://kv.vault.azure.net/keys/k/rotationpolicy", "keyvault"),
        ("GET", "https://kv.vault.azure.net:443/secrets?$skiptoken=a", "keyvault"),
    ],
)
def test_allowed_data_requests(method, url, audience):
    assert check_url(url, audience, method).endswith("/.default")


@pytest.mark.parametrize(
    "method,url,audience",
    [
        # secret values can never be read
        ("GET", "https://kv.vault.azure.net/secrets/db-password", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/db-password/0123abc", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/versions/0123abc", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/a/versions/0123abc", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/a%2F..%2Fb/versions", "keyvault"),
        ("GET", "https://kv.vault.azure.net/keys/k", "keyvault"),
        ("GET", "https://kv.vault.azure.net/secrets/s/rotationpolicy", "keyvault"),
        ("GET", "https://kv.vault.azure.net/keys/k/backup", "keyvault"),
        ("GET", "https://kv.vault.azure.net/deletedsecrets/s", "keyvault"),
        ("POST", "https://kv.vault.azure.net/secrets", "keyvault"),
        # no writes
        ("POST", "https://graph.microsoft.com/v1.0/users", "graph"),
        ("DELETE", "https://graph.microsoft.com/v1.0/users/1", "graph"),
        ("PATCH", "https://api.fabric.microsoft.com/v1/workspaces/1", "fabric"),
        ("POST", "https://api.fabric.microsoft.com/v1/workspaces", "fabric"),
        ("POST", "https://api.loganalytics.io/v1/workspaces/abc/purge", "logs"),
        ("DELETE", "https://reg.azurecr.io/acr/v1/app", "acr"),
        ("GET", "https://reg.azurecr.io/v2/app/blobs/sha256:1", "acr"),
        # wrong hosts
        ("GET", "https://evilgraph.microsoft.com/v1.0/users", "graph"),
        ("GET", "https://graph.microsoft.com.evil.test/v1.0/users", "graph"),
        ("GET", "https://vault.azure.net.evil.test/secrets", "keyvault"),
        ("GET", "https://graph.microsoft.com:444/v1.0/users", "graph"),
        ("GET", "http://graph.microsoft.com/v1.0/users", "graph"),
        ("GET", "https://x@graph.microsoft.com/v1.0/users", "graph"),
        ("GET", "https://reg.azurecr.io/acr/v1/_catalog", "graph"),
    ],
)
def test_refused_data_requests(method, url, audience):
    with pytest.raises(AzureError):
        check_url(url, audience, method)


def test_dot_segments_cannot_reach_a_secret_value():
    # httpx resolves ".." before sending, so the check sees the real path
    with pytest.raises(AzureError):
        check_url("https://kv.vault.azure.net/secrets/a/versions/../../a", "keyvault")


def test_registry_token_is_limited_to_the_repository():
    assert acr_scope("/acr/v1/_catalog") == "registry:catalog:*"
    assert acr_scope("/acr/v1/team/api/_tags") == "repository:team/api:metadata_read"
    assert acr_scope("/acr/v1/team/api/_manifests") == "repository:team/api:metadata_read"
    assert acr_scope("/acr/v1/api") == "repository:api:metadata_read"


def test_registry_token_exchange():
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url), request.headers.get("authorization")))
        if request.url.path == "/oauth2/exchange":
            assert parse_qs(request.content.decode())["service"] == ["reg.azurecr.io"]
            return httpx.Response(200, json={"refresh_token": "refresh"})
        if request.url.path == "/oauth2/token":
            assert parse_qs(request.content.decode())["scope"] == ["registry:catalog:*"]
            return httpx.Response(200, json={"access_token": "limited"})
        return httpx.Response(200, json={"repositories": ["api"]})

    body = asyncio.run(
        client_for(handler).data_request(
            "GET", "https://reg.azurecr.io/acr/v1/_catalog", "t1", "acr"
        )
    )
    assert body == {"repositories": ["api"]}
    assert seen[-1][2] == "Bearer limited"
    assert [s[2] for s in seen[:2]] == [None, None]  # no bearer token on the exchange


def test_queries_are_posted_once():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(429)

    with pytest.raises(AzureError):
        asyncio.run(
            client_for(handler).data_request(
                "POST", "https://api.loganalytics.io/v1/workspaces/a/query", "t1", "logs", json={}
            )
        )
    assert len(calls) == 1


def test_wildcard_resource_types():
    assert "startswith 'microsoft.network/'" in resources_query("", "microsoft.network/*")
    sub = Node(NodeKind.SUBSCRIPTION, "s", "s", "t", subscription_id="sub-conn")
    found, _ = asyncio.run(DemoBackend().resources(sub, "microsoft.network/*"))
    assert [r.name for r in found] == ["afw-hub", "vnet-hub"]


async def test_resource_group_graph_scope_quotes_the_group_before_report_operators():
    def handler(request):
        body = json.loads(request.content)
        assert body["subscriptions"] == ["sub-apps"]
        assert body["query"] == (
            "Resources | where resourceGroup =~ 'Ops\\'West' | summarize total = count()"
        )
        return httpx.Response(200, json={"data": [{"total": 2}]})

    backend = LiveBackend(client_for(handler))
    try:
        rows, more = await backend.context("t1", ["sub-apps"], "Ops'West").graph(
            "Resources | summarize total = count()"
        )
        assert rows == [{"total": 2}] and not more
    finally:
        await backend.close()


@pytest.mark.parametrize(
    "query",
    [
        "union resources, resourcecontainers | count",
        "resources | project name | union resources",
        "resources | join (resources) on id",
        "let all = resources; all | count",
    ],
)
async def test_resource_group_graph_refuses_queries_it_cannot_scope(query):
    def handler(request):
        pytest.fail("An unscoped query must not be sent")

    backend = LiveBackend(client_for(handler))
    try:
        with pytest.raises(PluginError, match="single Resource Graph table"):
            await backend.context("t1", ["sub-apps"], "rg-web").graph(query)
    finally:
        await backend.close()


async def test_demo_graph_does_not_present_unscoped_canned_reports_as_group_results():
    from azpane_compute import ComputePlugin

    backend = DemoBackend([ComputePlugin()])
    context = backend.context("t1", ["sub-apps"], "rg-web")
    with pytest.raises(PluginError, match="Demo.*resource.group"):
        await context.graph(
            "resources | where type =~ 'microsoft.compute/virtualmachines' "
            "| summarize machines = count()"
        )


def test_query_results_become_a_table():
    view = result_view(
        {"tables": [{"columns": [{"name": "a"}, {"name": "b"}], "rows": [[1, None]]}]}
    )
    assert view.columns == ["a", "b"] and view.rows[0].cells == ["1", ""]
    assert result_view({}).rows == []
    assert literal("a'b\\\n") == "'a\\'b\\\\ '"


def test_redaction_keeps_queries_and_hides_secrets():
    shown = redact(
        {
            "query": "Heartbeat | take 1",
            "credentials": {"query": {"sig": ["x"]}},
            "env": [{"name": "API_KEY", "value": "s"}, {"name": "MODE", "value": "prod"}],
            "connectionString": "x",
            "InstrumentationKey": "x",
        }
    )
    assert shown["query"] == "Heartbeat | take 1"
    assert shown["credentials"]["query"]["sig"] == ["[redacted]"]
    assert [e["value"] for e in shown["env"]] == ["[redacted]", "prod"]
    assert shown["connectionString"] == shown["InstrumentationKey"] == "[redacted]"
