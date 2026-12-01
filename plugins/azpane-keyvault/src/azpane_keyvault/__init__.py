"""Azure Key Vault: object lists, expiry, versions, access and settings.

Secret values and key material are never requested. The core refuses any
Key Vault address other than lists, versions and rotation policies.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlsplit

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    ScopeCommand,
    ServiceError,
    Split,
    Tab,
    TableView,
    TextView,
    View,
)
from azpane.arm import Child, Fields, Inline, Part, Spec, categories, tail
from azpane.helpers import Category, browser, dig, json_view, show, unmarked_detail
from azpane.kql import records_view
from azpane.metrics import Group, charts

from .demo import RESOURCES, respond

API = "2026-05-15"
DATA_API = "2026-04-01"
VAULT = "microsoft.keyvault/vaults"
HSM = "microsoft.keyvault/managedhsms"
MAX_OBJECTS = 1000
SOON = timedelta(days=30)
KINDS = (("Secrets", "secrets"), ("Keys", "keys"), ("Certificates", "certificates"))
DELETED = (
    ("Deleted secrets", "deletedsecrets"),
    ("Deleted keys", "deletedkeys"),
    ("Deleted certificates", "deletedcertificates"),
)

SPECS: dict[str, tuple[Spec, ...]] = {
    VAULT: (
        Fields(
            "Vault",
            (
                ("Address", "properties.vaultUri"),
                ("SKU", "properties.sku.name"),
                ("Azure RBAC", "properties.enableRbacAuthorization"),
                ("Soft delete", "properties.enableSoftDelete"),
                ("Retention (days)", "properties.softDeleteRetentionInDays"),
                ("Purge protection", "properties.enablePurgeProtection"),
                ("Public network access", "properties.publicNetworkAccess"),
                ("Default network action", "properties.networkAcls.defaultAction"),
                ("For VM deployment", "properties.enabledForDeployment"),
                ("For disk encryption", "properties.enabledForDiskEncryption"),
                ("For template deployment", "properties.enabledForTemplateDeployment"),
            ),
        ),
        Inline(
            "Access policies",
            "properties.accessPolicies",
            (
                ("Object ID", "objectId"),
                ("Secrets", "permissions.secrets"),
                ("Keys", "permissions.keys"),
                ("Certificates", "permissions.certificates"),
            ),
        ),
        Part("Network rules", "properties.networkAcls"),
        Child(
            "Private endpoints",
            "privateEndpointConnections",
            (
                ("Connection", "name"),
                ("Status", "properties.privateLinkServiceConnectionState.status"),
            ),
        ),
    ),
    HSM: (
        Part("Managed HSM", "properties"),
        Child("Private endpoints", "privateEndpointConnections"),
    ),
}

METRICS: tuple[Group, ...] = (
    ("API calls", ("ServiceApiHit",), "Count"),
    ("Latency (ms)", ("ServiceApiLatency",), "Average"),
    ("Availability (%)", ("Availability",), "Average"),
)


async def vault_url(res: Resource, ctx: Context) -> str:
    url = res.properties.get("vaultUri")
    if not url:
        url = dig(await ctx.arm_get(res.id, API), "properties.vaultUri")
    host = urlsplit(str(url)).hostname
    if not host:
        raise PluginError("This vault has no address")
    return f"https://{host}"


async def listing(ctx: Context, base: str, path: str) -> tuple[list[dict], bool]:
    """Follow nextLink. The core checks every address before sending a token."""
    url, params = f"{base}/{path}", {"api-version": DATA_API}
    found: list[dict] = []
    while url:
        try:
            body = await ctx.request("GET", url, audience="keyvault", params=params)
        except ServiceError as error:
            if error.status == 403:
                raise PluginError(
                    f"Access denied. Listing needs a role such as Key Vault Reader, and "
                    f"network access to the vault.\n{error}"
                ) from error
            raise
        found += body.get("value") or []
        url, params = body.get("nextLink"), None
        if len(found) >= MAX_OBJECTS and url:
            return found, True
    return found, False


def object_name(item: dict) -> str:
    identifier = str(item.get("id") or item.get("kid") or "")
    parts = urlsplit(identifier).path.strip("/").split("/")
    return parts[1] if len(parts) > 1 else identifier


def when(stamp: Any) -> str:
    if not stamp:
        return ""
    return datetime.fromtimestamp(int(stamp), timezone.utc).strftime("%Y-%m-%d")


def object_table(items: list[dict], truncated: bool, empty: str) -> TableView:
    rows = []
    for item in items:
        name = object_name(item)
        attributes = item.get("attributes") or {}
        rows.append(
            Row(
                [
                    name,
                    show(attributes.get("enabled")),
                    when(attributes.get("exp")),
                    when(attributes.get("updated") or item.get("deletedDate")),
                    show(item.get("contentType")),
                ],
                data=item,
                title=name,
            )
        )
    note = f"First {MAX_OBJECTS} objects" if truncated else ""
    return TableView(
        ["Name", "Enabled", "Expires", "Updated", "Content type"],
        rows,
        note=note or ("" if rows else empty),
    )


def objects(res: Resource, ctx: Context) -> PanelsView:
    async def kinds(_: PanelInput) -> View:
        names = [*KINDS, *DELETED]
        return TableView(["Kind"], [Row([label], data=path) for label, path in names])

    async def items(request: PanelInput) -> View:
        path = request.selected
        found, truncated = await listing(ctx, await vault_url(res, ctx), path)
        for item in found:
            item["_kind"] = path
        return object_table(found, truncated, "None")

    async def versions(request: PanelInput) -> View:
        kind = request.selected["_kind"]
        if kind.startswith("deleted"):
            return await unmarked_detail(request)
        name = object_name(request.selected)
        found, truncated = await listing(ctx, await vault_url(res, ctx), f"{kind}/{name}/versions")
        rows = []
        for item in found:
            attributes = item.get("attributes") or {}
            version = str(item.get("id") or item.get("kid") or "").rstrip("/")
            rows.append(
                Row(
                    [
                        tail(version),
                        show(attributes.get("enabled")),
                        when(attributes.get("created")),
                        when(attributes.get("exp")),
                    ],
                    data=item,
                )
            )
        rows.sort(key=lambda r: r.cells[2], reverse=True)
        note = "More versions exist" if truncated else ""
        return TableView(["Version", "Enabled", "Created", "Expires"], rows, note=note)

    async def rotation(request: PanelInput) -> View:
        if request.selected["_kind"] != "keys":
            return TextView("Rotation policies apply to keys.")
        name = object_name(request.selected)
        try:
            body = await ctx.request(
                "GET",
                f"{await vault_url(res, ctx)}/keys/{name}/rotationpolicy",
                audience="keyvault",
                params={"api-version": DATA_API},
            )
        except ServiceError as error:
            if error.status not in (403, 404):
                raise
            return TextView(f"No rotation policy to show ({error.status}).")
        return json_view(body)

    return PanelsView(
        Split(
            [
                Panel("kinds", "Objects", kinds),
                Split(
                    [
                        Panel("items", "Names, never values", items, follows="kinds", size=2),
                        Split(
                            [
                                Panel("versions", "Versions", versions, follows="items", size=2),
                                Panel("rotation", "Rotation", rotation, follows="items"),
                                Panel("detail", "Attributes", unmarked_detail, follows="items"),
                            ]
                        ),
                    ],
                    direction="column",
                    size=4,
                ),
            ]
        )
    )


async def expiring(res: Resource, ctx: Context, now: datetime | None = None) -> TableView:
    """Objects that have expired or will within 30 days."""
    limit = ((now or datetime.now(timezone.utc)) + SOON).timestamp()
    base = await vault_url(res, ctx)
    rows = []
    truncated = False
    for label, path in KINDS:
        found, cut = await listing(ctx, base, path)
        truncated = truncated or cut
        for item in found:
            expires = (item.get("attributes") or {}).get("exp")
            if expires and expires <= limit:
                rows.append(Row([label[:-1], object_name(item), when(expires)], data=item))
    rows.sort(key=lambda r: r.cells[2])
    note = "Not every object was checked" if truncated else ""
    return TableView(
        ["Kind", "Name", "Expires"],
        rows,
        note=note or ("" if rows else "Nothing expires within 30 days"),
    )


REPORT = (
    "resources | where type =~ 'microsoft.keyvault/vaults' | project id, name, "
    "rbac = tostring(properties.enableRbacAuthorization), "
    "purgeProtection = tostring(properties.enablePurgeProtection), "
    "publicAccess = tostring(properties.publicNetworkAccess), resourceGroup | order by id asc"
)


class KeyVaultPlugin:
    api_version = API_VERSION
    name = "keyvault"
    resource_types = (VAULT, HSM)
    aliases = ("kv", "keyvault")
    demo_resources = RESOURCES

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        async def load() -> View:
            return records_view(*await ctx.graph(REPORT))

        return browser([Category("Vaults", load)])

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("kv-overview", "Key Vault overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        if res.type == HSM:
            return [Tab("explore", "Managed HSM")]
        return [
            Tab("objects", "Objects"),
            Tab("expiring", "Expiring"),
            Tab("explore", "Vault"),
            Tab("metrics", "Metrics"),
        ]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "explore":
            return browser(categories(ctx, res, API, SPECS[res.type]))
        if res.type == VAULT:
            if tab_id == "objects":
                return objects(res, ctx)
            if tab_id == "expiring":
                return await expiring(res, ctx)
            if tab_id == "metrics":
                return charts(ctx, res.id, METRICS)
        raise PluginError(f"Unknown tab: {tab_id}")
