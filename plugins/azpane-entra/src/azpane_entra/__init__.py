"""Microsoft Entra ID through Microsoft Graph. Read-only: GET requests only."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote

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
    ServiceError,
    Split,
    Tab,
    TableView,
    TenantService,
    View,
)
from azpane.directory import Listing, Relation, explorer
from azpane.helpers import detail, dig, table

from .demo import respond

GRAPH = "https://graph.microsoft.com/v1.0"
LIMIT = 500
SOON = timedelta(days=30)


async def fetch(
    ctx: Context,
    path: str,
    params: dict[str, str] | None = None,
    permission: str = "Directory.Read.All",
    limit: int = LIMIT,
    headers: dict[str, str] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Read a collection (or one object) from Graph, following next links."""
    url: str | None = f"{GRAPH}/{path}"
    found: list[dict[str, Any]] = []
    try:
        while url:
            body = await ctx.request("GET", url, audience="graph", params=params, headers=headers)
            if "value" not in body:
                return [body], False
            found += body["value"]
            url, params = body.get("@odata.nextLink"), None
            if len(found) >= limit:
                return found[:limit], bool(url) or len(found) > limit
    except ServiceError as error:
        if error.status in (401, 403):
            raise ServiceError(
                f"Access denied. This needs the Graph permission {permission} and a "
                f"suitable directory role.\n{error}",
                error.status,
            ) from error
        raise
    return found, False


def select(fields: str, top: int | None = 100) -> dict[str, str]:
    params = {"$select": fields}
    if top:
        params["$top"] = str(top)
    return params


USER_FIELDS = "id,displayName,userPrincipalName,userType,accountEnabled,createdDateTime"
GROUP_FIELDS = (
    "id,displayName,groupTypes,securityEnabled,mailEnabled,isAssignableToRole,membershipRule"
)
APP_FIELDS = (
    "id,appId,displayName,signInAudience,createdDateTime,passwordCredentials,keyCredentials,"
    "requiredResourceAccess,web,spa,publicClient"
)
SP_FIELDS = (
    "id,appId,displayName,servicePrincipalType,accountEnabled,appOwnerOrganizationId,"
    "appRoleAssignmentRequired"
)


def relation(
    ctx: Context, name: str, path: str, permission: str = "Directory.Read.All"
) -> Relation:
    """path may contain {id}."""

    async def load(item: dict[str, Any]):
        owner = quote(str(item.get("id", "")), safe="")
        return await fetch(ctx, path.format(id=owner), permission=permission, limit=100)

    return Relation(name, load)


def listing(
    ctx: Context,
    name: str,
    path: str,
    columns,
    params: dict[str, str] | None = None,
    related: tuple[Relation, ...] = (),
    permission: str = "Directory.Read.All",
    limit: int = LIMIT,
) -> Listing:
    async def load():
        return await fetch(ctx, path, params, permission, limit)

    return Listing(name, load, columns, related)


def credentials(app: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [("Secret", c) for c in app.get("passwordCredentials") or []] + [
        ("Certificate", c) for c in app.get("keyCredentials") or []
    ]


def expiring(apps: list[dict], now: datetime) -> list[dict[str, Any]]:
    """Credentials that have expired or will within 30 days. No secret data."""
    found = []
    for app in apps:
        for kind, credential in credentials(app):
            try:
                end = datetime.fromisoformat(str(credential.get("endDateTime"))[:19])
            except ValueError:
                continue
            end = end.replace(tzinfo=timezone.utc)
            if end <= now + SOON:
                found.append(
                    {
                        "displayName": app.get("displayName"),
                        "kind": kind,
                        "credential": credential.get("displayName") or credential.get("keyId"),
                        "ends": end.strftime("%Y-%m-%d"),
                        "state": "expired" if end <= now else "expiring",
                        "appId": app.get("appId"),
                    }
                )
    return sorted(found, key=lambda f: f["ends"])


def listings(ctx: Context) -> list[Listing]:
    def make(*args, **kwargs) -> Listing:
        return listing(ctx, *args, **kwargs)

    def rel(*args, **kwargs) -> Relation:
        return relation(ctx, *args, **kwargs)

    async def expiry():
        apps, more = await fetch(
            ctx,
            "applications",
            select("displayName,appId,passwordCredentials,keyCredentials", 100),
            "Application.Read.All",
            limit=2000,
        )
        return expiring(apps, datetime.now(timezone.utc)), more

    name = ("Name", "displayName")
    owners = "Application.Read.All"
    policy = "Policy.Read.All"
    return [
        make(
            "Organisation",
            "organization",
            (name, ("Tenant ID", "id"), ("Type", "tenantType")),
        ),
        make(
            "Users",
            "users",
            (
                name,
                ("Sign-in name", "userPrincipalName"),
                ("Type", "userType"),
                ("Enabled", "accountEnabled"),
            ),
            select(USER_FIELDS),
            (
                rel("Member of", "users/{id}/memberOf"),
                rel("Licences", "users/{id}/licenseDetails"),
                rel("App roles", "users/{id}/appRoleAssignments"),
                rel("Owned objects", "users/{id}/ownedObjects"),
            ),
            permission="User.Read.All",
        ),
        make(
            "Groups",
            "groups",
            (
                name,
                ("Types", "groupTypes"),
                ("Security", "securityEnabled"),
                ("Role assignable", "isAssignableToRole"),
                ("Dynamic rule", "membershipRule"),
            ),
            select(GROUP_FIELDS),
            (
                rel("Member", "groups/{id}/members", "GroupMember.Read.All"),
                rel("Owner", "groups/{id}/owners", "Group.Read.All"),
                rel("Member of", "groups/{id}/memberOf", "Group.Read.All"),
            ),
            permission="Group.Read.All",
        ),
        make(
            "App registrations",
            "applications",
            (
                name,
                ("Application ID", "appId"),
                ("Audience", "signInAudience"),
                ("Secrets", lambda a: len(a.get("passwordCredentials") or [])),
                ("Certificates", lambda a: len(a.get("keyCredentials") or [])),
                ("Created", "createdDateTime"),
            ),
            select(APP_FIELDS),
            (
                rel("Owner", "applications/{id}/owners", owners),
                rel(
                    "Federated credential",
                    "applications/{id}/federatedIdentityCredentials",
                    owners,
                ),
            ),
            permission="Application.Read.All",
        ),
        Listing(
            "Expiring credentials",
            expiry,
            (
                ("Application", "displayName"),
                ("Kind", "kind"),
                ("Credential", "credential"),
                ("Ends", "ends"),
                ("State", "state"),
            ),
        ),
        make(
            "Enterprise applications",
            "servicePrincipals",
            (
                name,
                ("Type", "servicePrincipalType"),
                ("Enabled", "accountEnabled"),
                ("Assignment required", "appRoleAssignmentRequired"),
                ("Application ID", "appId"),
            ),
            select(SP_FIELDS),
            (
                rel("Assigned to", "servicePrincipals/{id}/appRoleAssignedTo"),
                rel("Application permission", "servicePrincipals/{id}/appRoleAssignments"),
                rel("Delegated permission", "servicePrincipals/{id}/oauth2PermissionGrants"),
                rel("Owner", "servicePrincipals/{id}/owners", owners),
            ),
            permission="Application.Read.All",
        ),
        make(
            "Managed identities",
            "servicePrincipals",
            (name, ("Application ID", "appId"), ("Object ID", "id")),
            {
                **select(SP_FIELDS),
                "$filter": "servicePrincipalType eq 'ManagedIdentity'",
            },
            (
                rel("Application permission", "servicePrincipals/{id}/appRoleAssignments"),
                rel("Member of", "servicePrincipals/{id}/memberOf"),
            ),
            permission="Application.Read.All",
        ),
        make(
            "Agent identities",
            "servicePrincipals/microsoft.graph.agentIdentity",
            (
                name,
                ("Enabled", "accountEnabled"),
                ("Blueprint", "agentIdentityBlueprintId"),
                ("Object ID", "id"),
            ),
            permission="AgentIdentity.Read.All",
        ),
        make(
            "Agent blueprints",
            "applications/microsoft.graph.agentIdentityBlueprint",
            (name, ("Application ID", "appId"), ("Object ID", "id")),
            permission="AgentIdentityBlueprint.Read.All",
        ),
        make(
            "Devices",
            "devices",
            (
                name,
                ("OS", "operatingSystem"),
                ("Version", "operatingSystemVersion"),
                ("Join type", "trustType"),
                ("Compliant", "isCompliant"),
                ("Last sign-in", "approximateLastSignInDateTime"),
            ),
            permission="Device.Read.All",
        ),
        make(
            "Active directory roles",
            "directoryRoles",
            (name, ("Description", "description")),
            related=(
                rel("Member", "directoryRoles/{id}/members", "RoleManagement.Read.Directory"),
            ),
            permission="RoleManagement.Read.Directory",
        ),
        make(
            "Role definitions",
            "roleManagement/directory/roleDefinitions",
            (name, ("Built in", "isBuiltIn"), ("Enabled", "isEnabled")),
            permission="RoleManagement.Read.Directory",
        ),
        make(
            "Role assignments",
            "roleManagement/directory/roleAssignments",
            (
                ("Principal", "principal.displayName"),
                ("Role definition", "roleDefinitionId"),
                ("Scope", "directoryScopeId"),
            ),
            {"$expand": "principal"},
            permission="RoleManagement.Read.Directory",
        ),
        make(
            "Eligible roles (PIM)",
            "roleManagement/directory/roleEligibilityScheduleInstances",
            (
                ("Principal ID", "principalId"),
                ("Role definition", "roleDefinitionId"),
                ("Scope", "directoryScopeId"),
                ("Ends", "endDateTime"),
            ),
            permission="RoleEligibilitySchedule.Read.Directory",
        ),
        make(
            "Administrative units",
            "directory/administrativeUnits",
            (name, ("Description", "description")),
            related=(
                rel(
                    "Member",
                    "directory/administrativeUnits/{id}/members",
                    "AdministrativeUnit.Read.All",
                ),
            ),
            permission="AdministrativeUnit.Read.All",
        ),
        make(
            "Conditional Access policies",
            "identity/conditionalAccess/policies",
            (name, ("State", "state"), ("Modified", "modifiedDateTime")),
            permission=policy,
        ),
        make(
            "Named locations",
            "identity/conditionalAccess/namedLocations",
            (name, ("Modified", "modifiedDateTime")),
            permission=policy,
        ),
        make(
            "Authentication methods",
            "policies/authenticationMethodsPolicy",
            (name, ("Modified", "lastModifiedDateTime")),
            permission=policy,
        ),
        make(
            "Authorisation policy",
            "policies/authorizationPolicy",
            (name, ("Invitations", "allowInvitesFrom")),
            permission=policy,
        ),
        make(
            "Cross-tenant partners",
            "policies/crossTenantAccessPolicy/partners",
            (("Tenant ID", "tenantId"),),
            permission=policy,
        ),
        make(
            "Domains",
            "domains",
            (
                ("Domain", "id"),
                ("Default", "isDefault"),
                ("Verified", "isVerified"),
                ("Authentication", "authenticationType"),
            ),
            permission="Domain.Read.All",
        ),
        make(
            "Licences",
            "subscribedSkus",
            (
                ("SKU", "skuPartNumber"),
                ("Used", "consumedUnits"),
                ("Enabled", "prepaidUnits.enabled"),
                ("Status", "capabilityStatus"),
            ),
            permission="Organization.Read.All",
        ),
        make(
            "Sign-in logs",
            "auditLogs/signIns",
            (
                ("Time", "createdDateTime"),
                ("User", "userPrincipalName"),
                ("Application", "appDisplayName"),
                ("Error", "status.errorCode"),
                ("Conditional Access", "conditionalAccessStatus"),
                ("IP address", "ipAddress"),
            ),
            {"$top": "100"},
            permission="AuditLog.Read.All",
            limit=100,
        ),
        make(
            "Audit logs",
            "auditLogs/directoryAudits",
            (
                ("Time", "activityDateTime"),
                ("Activity", "activityDisplayName"),
                ("Result", "result"),
                ("Category", "category"),
                (
                    "By",
                    lambda a: (
                        dig(a, "initiatedBy.user.userPrincipalName")
                        or dig(a, "initiatedBy.app.displayName")
                    ),
                ),
            ),
            {"$top": "100"},
            permission="AuditLog.Read.All",
            limit=100,
        ),
        make(
            "Risky users",
            "identityProtection/riskyUsers",
            (
                ("User", "userPrincipalName"),
                ("Level", "riskLevel"),
                ("State", "riskState"),
                ("Updated", "riskLastUpdatedDateTime"),
            ),
            permission="IdentityRiskyUser.Read.All",
        ),
        make(
            "Access reviews",
            "identityGovernance/accessReviews/definitions",
            (name, ("Status", "status")),
            permission="AccessReview.Read.All",
        ),
        make(
            "Deleted users",
            "directory/deletedItems/microsoft.graph.user",
            (name, ("Sign-in name", "userPrincipalName"), ("Deleted", "deletedDateTime")),
            permission="User.Read.All",
        ),
    ]


SEARCHES = (
    ("Users", "users", USER_FIELDS, "User.Read.All"),
    ("Groups", "groups", GROUP_FIELDS, "Group.Read.All"),
    ("App registrations", "applications", APP_FIELDS, "Application.Read.All"),
    ("Enterprise applications", "servicePrincipals", SP_FIELDS, "Application.Read.All"),
)


def search_view(ctx: Context) -> PanelsView:
    async def kinds(_: PanelInput) -> View:
        return TableView(["Search in"], [Row([k[0]], data=k) for k in SEARCHES])

    async def results(request: PanelInput) -> View:
        _, path, fields, permission = request.selected
        term = request.text.replace("\\", " ").replace('"', " ").strip()
        if not term:
            raise PluginError("Type part of a display name")
        found, more = await fetch(
            ctx,
            path,
            {**select(fields, 50), "$search": f'"displayName:{term}"', "$count": "true"},
            permission,
            limit=50,
            headers={"ConsistencyLevel": "eventual"},
        )
        return table(
            found,
            (
                ("Name", "displayName"),
                ("Sign-in name or app ID", lambda i: i.get("userPrincipalName") or i.get("appId")),
                ("Object ID", "id"),
            ),
            empty="No matches",
            note="First 50 matches" if more else "",
        )

    return PanelsView(
        Split(
            [
                Panel("kinds", "Kind", kinds),
                Panel(
                    "results",
                    "Search",
                    results,
                    follows="kinds",
                    prompt="Part of a display name, then Enter",
                    size=3,
                ),
                Panel("detail", "Detail", detail, follows="results", size=2),
            ]
        )
    )


class EntraPlugin:
    api_version = API_VERSION
    name = "entra"
    resource_types = ()
    aliases = ()

    async def _directory(self, ctx: Context) -> View:
        return explorer(listings(ctx))

    async def _search(self, ctx: Context) -> View:
        return search_view(ctx)

    @property
    def tenant_services(self) -> tuple[TenantService, ...]:
        return (
            TenantService("entra", "Entra ID", self._directory),
            TenantService("entrasearch", "Entra search", self._search),
        )

    def tabs(self, res: Resource) -> list[Tab]:
        return []

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        raise PluginError("Entra ID has no resource tabs")
