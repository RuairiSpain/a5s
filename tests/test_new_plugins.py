"""Every new plugin loads on demo data, and none of them writes or reads secrets."""

import re
from datetime import datetime, timezone

import pytest
from walk import walk_package

from azpane.azure import check_url
from azpane.demo import CONTOSO, DemoContext
from azpane.models import Resource
from azpane.plugins import DEFAULT_ALLOWED, load_plugins
from azpane.redact import redact
from azpane_entra import expiring
from azpane_keyvault import object_name
from azpane_network.reports import open_rules, overlaps

PACKAGES = [
    "azpane-network",
    "azpane-compute",
    "azpane-monitor",
    "azpane-sql",
    "azpane-cosmos",
    "azpane-storage",
    "azpane-containers",
    "azpane-keyvault",
    "azpane-entra",
    "azpane-fabric",
]
QUERY_URLS = (
    "https://api.loganalytics.io/v1/workspaces/",
    "https://api.applicationinsights.io/v1/apps/",
)


@pytest.fixture
def calls(monkeypatch):
    seen = []
    original = DemoContext._answer

    def record(self, method, url, params, body=None):
        seen.append((method, url))
        return original(self, method, url, params, body)

    monkeypatch.setattr(DemoContext, "_answer", record)
    return seen


def test_every_plugin_registers_without_clashes():
    registry = load_plugins(DEFAULT_ALLOWED)
    assert registry.problems == []
    assert len(registry.plugins) == 17
    declared = {}
    for plugin in registry.plugins:
        commands = [c.word for c in getattr(plugin, "scope_commands", ())]
        commands += [s.word for s in getattr(plugin, "tenant_services", ())]
        for word in commands:
            assert word not in declared, f"{word}: {declared.get(word)} and {plugin.name}"
            declared[word] = plugin.name
    # a command word must not hide a resource type alias
    assert [w for w in declared if registry.resolve_type(w)] == []
    assert {"entra", "fabric", "network", "kql", "logs"} <= set(declared)


@pytest.mark.parametrize("package", PACKAGES)
async def test_every_view_loads_and_only_queries_are_posted(package, calls):
    registry = load_plugins([package])
    errors, seen = await walk_package(registry)
    assert errors == []
    assert len(seen) > 20
    for method, url in calls:
        assert method in ("GET", "GRAPH") or (method == "POST" and url.startswith(QUERY_URLS)), (
            method,
            url,
        )
        assert not re.search(r"listkeys|listsecrets|listcredential|sharedkey", url, re.I), url
        if ".vault.azure.net" in url:
            check_url(url, "keyvault", method)  # lists, versions and rotation only


async def test_all_plugins_together(calls):
    errors, _ = await walk_package(load_plugins([p for p in DEFAULT_ALLOWED if p in PACKAGES]))
    assert errors == []


def test_overlapping_address_spaces():
    nets = [
        {"id": "a", "name": "a", "prefixes": ["10.0.0.0/16", "fd00::/48"]},
        {"id": "b", "name": "b", "prefixes": ["10.0.1.0/24", "not-a-prefix"]},
        {"id": "c", "name": "c", "prefixes": ["10.1.0.0/16"]},
    ]
    assert [(a["name"], b["name"]) for a, _, b, _ in overlaps(nets)] == [("a", "b")]


def test_open_rules_ignore_deny_outbound_and_private_sources():
    def rule(name, access="Allow", direction="Inbound", **source):
        return {
            "name": name,
            "properties": {"access": access, "direction": direction, "priority": 100, **source},
        }

    nsg = {
        "name": "n",
        "rules": [
            rule("any", sourceAddressPrefix="*"),
            rule("list", sourceAddressPrefixes=["10.0.0.0/8", "0.0.0.0/0"]),
            rule("private", sourceAddressPrefix="10.0.0.0/8"),
            rule("deny", access="Deny", sourceAddressPrefix="*"),
            rule("out", direction="Outbound", sourceAddressPrefix="*"),
        ],
    }
    assert [r["name"] for _, r, _ in open_rules([nsg])] == ["any", "list"]


def test_expiring_credentials_leave_secret_hints_out():
    apps = [
        {
            "displayName": "a",
            "passwordCredentials": [
                {"endDateTime": "2026-11-01T00:00:00Z", "hint": "abc", "keyId": "k1"},
                {"endDateTime": "2027-11-01T00:00:00Z", "keyId": "k2"},
            ],
            "keyCredentials": [{"endDateTime": "2026-12-15T00:00:00Z", "keyId": "k3"}],
        }
    ]
    found = expiring(apps, datetime(2026, 11, 30, tzinfo=timezone.utc))
    assert [(f["credential"], f["state"]) for f in found] == [("k1", "expired"), ("k3", "expiring")]
    assert "abc" not in str(found) and "abc" not in str(redact(apps))


def test_network_secrets_are_hidden():
    shown = redact({"properties": {"sharedKey": "x", "authorizationKey": "y", "serviceKey": "z"}})
    assert set(shown["properties"].values()) == {"[redacted]"}


def test_key_vault_names():
    assert object_name({"id": "https://v.vault.azure.net/secrets/db/abc"}) == "db"
    assert object_name({"kid": "https://v.vault.azure.net/keys/k"}) == "k"


async def test_container_logs_explain_a_missing_workspace():
    from azpane.api import PluginError
    from azpane_containers.apps import workspace_of

    class Context(DemoContext):
        async def arm_get(self, path, api_version, params=None):
            return {"properties": {"appLogsConfiguration": {"destination": "azure-monitor"}}}

    res = Resource.from_row(
        {"id": "/x", "name": "x", "type": "t", "properties": {"environmentId": "/env"}},
        CONTOSO.id,
    )
    with pytest.raises(PluginError, match=":logs"):
        await workspace_of(res, Context(CONTOSO.id))


async def test_graph_permission_errors_name_the_permission():
    from azpane.api import ServiceError
    from azpane_entra import fetch

    class Context:
        async def request(self, *args, **kwargs):
            raise ServiceError("HTTP 403. Forbidden", 403)

    with pytest.raises(ServiceError, match="Policy.Read.All") as info:
        await fetch(Context(), "identity/conditionalAccess/policies", permission="Policy.Read.All")
    assert info.value.status == 403


async def test_graph_paging_stops_at_the_limit():
    from azpane_entra import fetch

    seen = []

    class Context:
        async def request(self, method, url, **kwargs):
            seen.append((url, kwargs.get("params")))
            return {"value": [{}] * 3, "@odata.nextLink": "https://graph.microsoft.com/v1.0/next"}

    found, more = await fetch(Context(), "users", {"$top": "3"}, limit=5)
    assert len(found) == 5 and more
    assert seen[1] == ("https://graph.microsoft.com/v1.0/next", None)


def test_cosmos_token_only_goes_to_cosmos_hosts():
    from azpane.api import PluginError
    from azpane_cosmos.data import endpoint

    res = Resource.from_row({"id": "/x", "name": "x", "type": "t"}, CONTOSO.id)
    assert endpoint(res, "https://a.documents.azure.com:443/")
    for url in ("http://a.documents.azure.com/", "https://documents.azure.com.evil.test/", None):
        with pytest.raises(PluginError):
            endpoint(res, str(url))
