"""Microsoft Fabric through the Fabric REST API, plus Azure capacities. Read-only."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from urllib.parse import quote

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    PluginError,
    Resource,
    ScopeCommand,
    ServiceError,
    Tab,
    TenantService,
    View,
)
from azpane.arm import Fields, Part, Spec, categories
from azpane.directory import Listing, Relation, explorer
from azpane.helpers import Category, browser, table
from azpane.kql import records_view

from .demo import RESOURCES, respond

FABRIC = "https://api.fabric.microsoft.com/v1"
ARM_API = "2023-11-01"
CAPACITY = "microsoft.fabric/capacities"
LIMIT = 1000


async def fetch(
    ctx: Context, path: str, key: str = "value", limit: int = LIMIT
) -> tuple[list[dict[str, Any]], bool]:
    """Follow continuationUri. The core checks each address before sending a token."""
    url: str | None = f"{FABRIC}/{path}"
    found: list[dict[str, Any]] = []
    try:
        while url:
            body = await ctx.request("GET", url, audience="fabric")
            if key not in body:
                return [body] if body else [], False
            found += body[key] or []
            url = body.get("continuationUri")
            if len(found) >= limit:
                return found[:limit], bool(url) or len(found) > limit
    except ServiceError as error:
        if error.status in (401, 403):
            raise ServiceError(
                f"Access denied. Check your Fabric role for this item. Admin views need "
                f"a Fabric administrator.\n{error}",
                error.status,
            ) from error
        raise
    return found, False


def part(item: dict[str, Any], key: str = "id") -> str:
    return quote(str(item.get(key, "")), safe="")


# item type -> extra path under the workspace, response key, label
TYPE_DETAILS: dict[str, tuple[tuple[str, str, str], ...]] = {
    "Lakehouse": (
        ("Properties", "lakehouses/{item}", "value"),
        ("Tables", "lakehouses/{item}/tables", "data"),
    ),
    "Warehouse": (("Properties", "warehouses/{item}", "value"),),
    "Eventhouse": (("Properties", "eventhouses/{item}", "value"),),
    "KQLDatabase": (("Properties", "kqlDatabases/{item}", "value"),),
    "SemanticModel": (("Properties", "semanticModels/{item}", "value"),),
    "SQLDatabase": (("Properties", "sqlDatabases/{item}", "value"),),
}


async def item_details(ctx: Context, item: dict[str, Any]) -> tuple[list[dict], bool]:
    """Job runs, shortcuts and type-specific facts for one workspace item."""
    if "workspaceId" not in item or "type" not in item:
        return [], False
    workspace, identifier = part(item, "workspaceId"), part(item)
    base = f"workspaces/{workspace}"
    wanted = [
        ("Job run", f"items/{identifier}/jobs/instances", "value"),
        ("Shortcut", f"items/{identifier}/shortcuts", "value"),
        *(
            (label, path.format(item=identifier), key)
            for label, path, key in TYPE_DETAILS.get(item["type"], ())
        ),
    ]
    found = []
    for label, path, key in wanted:
        try:
            values, _ = await fetch(ctx, f"{base}/{path}", key, limit=100)
        except ServiceError as error:
            # Many item types have no jobs or shortcuts.
            if error.status not in (400, 404):
                found.append({"section": label, "unavailable": str(error).splitlines()[0]})
            continue
        found += [{"section": label, **v} for v in values]
    return found, False


def child(ctx: Context, name: str, path: str, owner: str = "id") -> Relation:
    async def load(item: dict[str, Any]):
        return await fetch(ctx, path.format(id=part(item, owner)))

    return Relation(name, load)


def listing(ctx: Context, name: str, path: str, columns, related=(), key: str = "value") -> Listing:
    async def load():
        return await fetch(ctx, path, key)

    return Listing(name, load, columns, related)


def listings(ctx: Context) -> list[Listing]:
    name = ("Name", "displayName")

    def assignments(items: str) -> Relation:
        async def load(item: dict[str, Any]):
            found, more = await fetch(ctx, f"{items}/{part(item)}/roleAssignments")
            return [
                {
                    **a,
                    "displayName": f"{(a.get('principal') or {}).get('displayName', '')} "
                    f"({a.get('role', '')})",
                }
                for a in found
            ], more

        return Relation("Role", load)

    return [
        listing(
            ctx,
            "Workspaces",
            "workspaces",
            (name, ("Type", "type"), ("Capacity ID", "capacityId")),
            (
                child(ctx, "Item", "workspaces/{id}/items"),
                assignments("workspaces"),
                child(ctx, "Folder", "workspaces/{id}/folders"),
                child(ctx, "Git connection", "workspaces/{id}/git/connection"),
                child(ctx, "Private endpoint", "workspaces/{id}/managedPrivateEndpoints"),
            ),
        ),
        listing(
            ctx,
            "Capacities",
            "capacities",
            (name, ("SKU", "sku"), ("Region", "region"), ("State", "state")),
        ),
        listing(
            ctx,
            "Connections",
            "connections",
            (name, ("Connectivity", "connectivityType"), ("Privacy", "privacyLevel")),
            (assignments("connections"),),
        ),
        listing(
            ctx,
            "Gateways",
            "gateways",
            (name, ("Type", "type")),
            (child(ctx, "Member", "gateways/{id}/members"), assignments("gateways")),
        ),
        listing(
            ctx,
            "Deployment pipelines",
            "deploymentPipelines",
            (name, ("Description", "description")),
            (
                child(ctx, "Stage", "deploymentPipelines/{id}/stages"),
                child(ctx, "Operation", "deploymentPipelines/{id}/operations"),
                assignments("deploymentPipelines"),
            ),
        ),
        listing(
            ctx,
            "Domains (admin)",
            "admin/domains",
            (name, ("Description", "description")),
            (child(ctx, "Workspace", "admin/domains/{id}/workspaces"),),
            key="domains",
        ),
        listing(
            ctx,
            "Tenant settings (admin)",
            "admin/tenantsettings",
            (("Setting", "title"), ("Enabled", "enabled"), ("Group", "tenantSettingGroup")),
            key="tenantSettings",
        ),
        listing(
            ctx,
            "All workspaces (admin)",
            "admin/workspaces",
            (("Name", "name"), ("Type", "type"), ("State", "state")),
            key="workspaces",
        ),
    ]


CAPACITY_SPECS: tuple[Spec, ...] = (
    Fields(
        "Capacity",
        (
            ("SKU", "sku.name"),
            ("State", "properties.state"),
            ("Provisioning", "properties.provisioningState"),
            ("Location", "location"),
        ),
    ),
    Part("Administrators", "properties.administration"),
)


def capacity_view(res: Resource, ctx: Context) -> View:
    async def workspaces() -> View:
        capacities, _ = await fetch(ctx, "capacities")
        matches = {
            c.get("id", "").lower()
            for c in capacities
            if str(c.get("displayName", "")).lower() == res.name.lower()
        }
        if not matches:
            raise PluginError("This capacity is not visible to you in the Fabric API")
        found, _ = await fetch(ctx, "workspaces")
        return table(
            [w for w in found if str(w.get("capacityId", "")).lower() in matches],
            [("Workspace", "displayName"), ("Type", "type"), ("ID", "id")],
            empty="No workspaces you can see use this capacity",
        )

    return browser(
        [*categories(ctx, res, ARM_API, CAPACITY_SPECS), Category("Workspaces", workspaces)]
    )


REPORT = (
    "resources | where type =~ 'microsoft.fabric/capacities' | project id, name, "
    "sku = tostring(sku.name), state = tostring(properties.state), location, resourceGroup "
    "| order by id asc"
)


class FabricPlugin:
    api_version = API_VERSION
    name = "fabric"
    resource_types = (CAPACITY,)
    aliases = ("capacity", "fabric-capacity")
    demo_resources = RESOURCES

    async def _service(self, ctx: Context) -> View:
        async def deeper(item: dict[str, Any]):
            return await item_details(ctx, item)

        return explorer(listings(ctx), deeper)

    @property
    def tenant_services(self) -> tuple[TenantService, ...]:
        return (TenantService("fabric", "Microsoft Fabric", self._service),)

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        async def load() -> View:
            return records_view(*await ctx.graph(REPORT))

        return browser([Category("Capacities", load)])

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("fabric-overview", "Fabric capacities", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        return [Tab("capacity", "Capacity")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "capacity":
            return capacity_view(res, ctx)
        raise PluginError(f"Unknown tab: {tab_id}")
