"""Account management: models, projects, guardrails, quota and network."""

from __future__ import annotations

from typing import Any

from azpane.api import (
    Change,
    Context,
    Field,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import Category, detail, dig, settings, show, table

from .agents import respond_to
from .common import (
    ARM_API,
    Project,
    arm_change,
    document,
    endpoint_of,
    named,
    optional,
    seg,
    split_list,
    status,
)
from .readiness import account_patch, deployments_with_retirement, retirement_mark

SKUS = (
    "GlobalStandard",
    "DataZoneStandard",
    "Standard",
    "GlobalProvisionedManaged",
    "DataZoneProvisionedManaged",
    "ProvisionedManaged",
    "GlobalBatch",
    "DataZoneBatch",
)
UPGRADES = ("OnceNewDefaultVersionAvailable", "OnceCurrentVersionExpired", "NoAutoUpgrade")
SEVERITIES = ("Low", "Medium", "High")
FILTERS = ("Hate", "Sexual", "Violence", "Selfharm")
DEFAULT_POLICY = "Microsoft.DefaultV2"


def deployment_change(resource_id: str, name: str, summary: str, body: dict) -> Change:
    return arm_change("PUT", f"{resource_id}/deployments/{seg(name)}", ARM_API, summary, body)


def deployment_operations(resource: Resource, policies: list[str]) -> list[Operation]:
    choices = [DEFAULT_POLICY, *[p for p in policies if p != DEFAULT_POLICY]]

    def new(_: Any, v: dict) -> Change:
        body = {
            "sku": {"name": v["sku"], "capacity": v["capacity"]},
            "properties": {
                "model": {
                    "format": v["format"],
                    "name": v["model"],
                    "version": v["version"],
                },
                "raiPolicyName": v["policy"],
                "versionUpgradeOption": v["upgrade"],
            },
        }
        return deployment_change(
            resource.id, v["name"], f"Deploy {v['model']} as {v['name']}", body
        )

    def updated(item: dict, v: dict) -> dict:
        props = item.get("properties") or {}
        keep = (
            "model",
            "raiPolicyName",
            "versionUpgradeOption",
            "scaleSettings",
            "spilloverDeploymentName",
            "serviceTier",
            "capacitySettings",
            "dynamicThrottlingEnabled",
            "parentDeploymentName",
            "routing",
        )
        properties = {k: props[k] for k in keep if props.get(k) is not None}
        properties["model"] = {**(props.get("model") or {}), "version": v["version"]}
        properties["model"].pop("callRateLimit", None)
        properties.update(raiPolicyName=v["policy"], versionUpgradeOption=v["upgrade"])
        body = {
            "sku": {**(item.get("sku") or {}), "capacity": v["capacity"]},
            "properties": properties,
        }
        if item.get("tags"):
            body["tags"] = item["tags"]
        return body

    def edit(item: dict, v: dict) -> Change:
        return deployment_change(
            resource.id, item["name"], f"Update deployment {item['name']}", updated(item, v)
        )

    def delete(item: dict, _: dict) -> Change:
        return arm_change(
            "DELETE",
            f"{resource.id}/deployments/{seg(item['name'])}",
            ARM_API,
            f"Delete deployment {item['name']}",
        )

    common = [
        Field("capacity", "Capacity (thousands of tokens a minute, or PTU)", "int", 10),
        Field("policy", "Content filter policy", "choice", DEFAULT_POLICY, choices),
        Field("upgrade", "Version upgrade", "choice", UPGRADES[0], UPGRADES),
    ]
    return [
        Operation(
            "n",
            "Deploy",
            new,
            fields=[
                Field("name", "Deployment name"),
                Field("model", "Model name", help="See Available models on the Resources tab."),
                Field("version", "Model version"),
                Field("format", "Model format", default="OpenAI"),
                Field("sku", "Deployment type", "choice", SKUS[0], SKUS),
                *common,
            ],
            needs_row=False,
            warning="Provisioned types are billed by the hour from the moment they exist.",
        ),
        Operation(
            "e",
            "Edit",
            edit,
            fields=lambda d: [
                Field("version", "Model version", default=dig(d, "properties.model.version")),
                Field("capacity", "Capacity", "int", dig(d, "sku.capacity")),
                Field(
                    "policy",
                    "Content filter policy",
                    "choice",
                    dig(d, "properties.raiPolicyName") or DEFAULT_POLICY,
                    choices,
                ),
                Field(
                    "upgrade",
                    "Version upgrade",
                    "choice",
                    dig(d, "properties.versionUpgradeOption") or UPGRADES[0],
                    UPGRADES,
                ),
            ],
            warning="Changes apply to live traffic.",
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=named(),
            warning="Callers of this deployment fail at once.",
        ),
    ]


def clean_item(item: dict) -> dict:
    return {k: v for k, v in item.items() if not k.startswith("_")}


async def models_view(resource: Resource, ctx: Context) -> PanelsView:
    policies, _ = await optional(ctx.arm_get_all(f"{resource.id}/raiPolicies", ARM_API), [])

    async def deployments(_: PanelInput) -> View:
        items = await deployments_with_retirement(ctx, resource.id)
        items.sort(key=lambda d: d["_days"] if d["_days"] is not None else 10**6)
        return table(
            items,
            [
                ("Deployment", "name"),
                ("Model", "properties.model.name"),
                ("Version", "properties.model.version"),
                ("Type", "sku.name"),
                ("Capacity", "sku.capacity"),
                ("Retires", retirement_mark),
                ("State", lambda d: status(dig(d, "properties.provisioningState"))),
            ],
            empty="No model deployments. Press n to deploy one.",
        )

    async def selected(request: PanelInput) -> View:
        return await detail(PanelInput(selected=clean_item(request.selected)))

    async def playground(request: PanelInput) -> View:
        found = await ctx.arm_get_all(f"{resource.id}/projects", ARM_API)
        found.sort(key=lambda p: not dig(p, "properties.isDefault"))
        endpoint = next((e for p in found if (e := endpoint_of(p))), "")
        if not endpoint:
            raise PluginError("The playground needs a Foundry project on this account.")
        return await respond_to(
            Project(ctx, endpoint),
            f"{endpoint}/openai/v1",
            {"model": request.selected["name"], "input": request.text},
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "deployments",
                            "Deployments, soonest retirement first",
                            deployments,
                            size=3,
                            operations=deployment_operations(
                                resource, [p.get("name", "") for p in policies]
                            ),
                        ),
                        Panel("detail", "Detail", selected, follows="deployments", size=2),
                    ],
                    size=3,
                ),
                Panel(
                    "playground",
                    "Playground (uses tokens)",
                    playground,
                    follows="deployments",
                    prompt="Prompt the selected deployment, then press Enter",
                    size=2,
                ),
            ],
            direction="column",
        )
    )


def project_operations(resource: Resource) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        body = {
            "location": resource.location,
            "identity": {"type": "SystemAssigned"},
            "properties": {
                "displayName": v["display"] or v["name"],
                "description": v["description"],
            },
        }
        return arm_change(
            "PUT",
            f"{resource.id}/projects/{seg(v['name'])}",
            ARM_API,
            f"Create project {v['name']}",
            body,
        )

    def short(item: dict) -> str:
        return str(item.get("name", "")).split("/")[-1]

    def delete(item: dict, _: dict) -> Change:
        return arm_change(
            "DELETE",
            f"{resource.id}/projects/{seg(short(item))}",
            ARM_API,
            f"Delete project {short(item)}",
        )

    return [
        Operation(
            "n",
            "New project",
            new,
            fields=[
                Field("name", "Project name"),
                Field("display", "Display name", required=False),
                Field("description", "Description", required=False),
            ],
            needs_row=False,
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=short,
            warning="Deletes the project with its agents, evaluations and files.",
        ),
    ]


async def projects_view(resource: Resource, ctx: Context, open_project) -> PanelsView:
    async def projects(_: PanelInput) -> View:
        items = await ctx.arm_get_all(f"{resource.id}/projects", ARM_API)

        return table(
            items,
            [
                ("Project (Enter: home)", lambda p: str(p.get("name", "")).split("/")[-1]),
                ("Display name", "properties.displayName"),
                ("Default", "properties.isDefault"),
                ("State", lambda p: status(dig(p, "properties.provisioningState"))),
            ],
            empty="No projects. Press n to create one.",
            open=open_project,
        )

    async def selected(request: PanelInput) -> View:
        return await detail(request)

    return PanelsView(
        Split(
            [
                Panel(
                    "projects",
                    "Projects",
                    projects,
                    size=3,
                    operations=project_operations(resource),
                ),
                Panel("detail", "Detail", selected, follows="projects", size=2),
            ]
        )
    )


def policy_body(v: dict) -> dict:
    filters = []
    for source in ("Prompt", "Completion"):
        for name in FILTERS:
            filters.append(
                {
                    "name": name,
                    "source": source,
                    "enabled": True,
                    "blocking": v["blocking"],
                    "severityThreshold": v[name],
                }
            )
    if v["jailbreak"]:
        filters.append({"name": "Jailbreak", "source": "Prompt", "enabled": True, "blocking": True})
    return {
        "properties": {
            "basePolicyName": DEFAULT_POLICY,
            "mode": v["mode"],
            "contentFilters": filters,
        }
    }


def policy_operations(resource: Resource) -> list[Operation]:
    def save(_: Any, v: dict) -> Change:
        if v["name"].lower().startswith("microsoft."):
            raise PluginError("Names starting with Microsoft. are built in")
        return arm_change(
            "PUT",
            f"{resource.id}/raiPolicies/{seg(v['name'])}",
            ARM_API,
            f"Save content filter policy {v['name']}",
            policy_body(v),
        )

    def delete(item: dict, _: dict) -> Change:
        return arm_change(
            "DELETE",
            f"{resource.id}/raiPolicies/{seg(item['name'])}",
            ARM_API,
            f"Delete content filter policy {item['name']}",
        )

    custom = lambda p: not str(p.get("name", "")).startswith("Microsoft.")  # noqa: E731
    return [
        Operation(
            "n",
            "New policy",
            save,
            fields=[
                Field("name", "Policy name"),
                *[
                    Field(
                        name,
                        f"{name}: block from this severity",
                        "choice",
                        "Medium",
                        SEVERITIES,
                    )
                    for name in FILTERS
                ],
                Field("blocking", "Block, not only annotate", "bool", True),
                Field("jailbreak", "Prompt shields for jailbreaks", "bool", True),
                Field("mode", "Mode", "choice", "Default", ("Default", "Asynchronous_filter")),
            ],
            needs_row=False,
            warning="A policy with the same name is replaced.",
        ),
        Operation("d", "Delete", delete, confirm_name=named(), when=custom),
    ]


def blocklist_operations(resource: Resource) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        return arm_change(
            "PUT",
            f"{resource.id}/raiBlocklists/{seg(v['name'])}",
            ARM_API,
            f"Create blocklist {v['name']}",
            {"properties": {"description": v["description"]}},
        )

    def add(item: dict, v: dict) -> Change:
        return arm_change(
            "PUT",
            f"{resource.id}/raiBlocklists/{seg(item['name'])}/raiBlocklistItems/{seg(v['item'])}",
            ARM_API,
            f"Add a term to {item['name']}",
            {"properties": {"pattern": v["pattern"], "isRegex": v["regex"]}},
        )

    def delete(item: dict, _: dict) -> Change:
        return arm_change(
            "DELETE",
            f"{resource.id}/raiBlocklists/{seg(item['name'])}",
            ARM_API,
            f"Delete blocklist {item['name']}",
        )

    return [
        Operation(
            "n",
            "New list",
            new,
            fields=[
                Field("name", "Blocklist name"),
                Field("description", "Description", required=False),
            ],
            needs_row=False,
        ),
        Operation(
            "a",
            "Add term",
            add,
            fields=[
                Field("item", "Term ID, such as term-1"),
                Field("pattern", "Text or pattern to block"),
                Field("regex", "The pattern is a regular expression", "bool", False),
            ],
        ),
        Operation("d", "Delete", delete, confirm_name=named()),
    ]


def policy_view(item: dict) -> View:
    props = item.get("properties") or {}
    lines = [
        f"{f.get('source', ''):<11}{f.get('name', ''):<28}"
        f"{'on' if f.get('enabled') else 'off':<5}"
        f"{'blocks' if f.get('blocking') else 'annotates':<11}{f.get('severityThreshold', '')}"
        for f in props.get("contentFilters") or []
    ]
    return document(
        [
            (str(item.get("name")), f"Mode: {props.get('mode', '')}"),
            ("Filters", "\n".join(lines)),
            ("Blocklists", props.get("customBlocklists")),
        ]
    )


async def guardrails_view(resource: Resource, ctx: Context) -> PanelsView:
    async def listed(child: str) -> list[dict]:
        return await ctx.arm_get_all(f"{resource.id}/{child}", ARM_API)

    async def policies(_: PanelInput) -> View:
        deployments, _problem = await optional(listed("deployments"), [])
        using: dict[str, int] = {}
        for item in deployments:
            name = dig(item, "properties.raiPolicyName") or DEFAULT_POLICY
            using[name] = using.get(name, 0) + 1
        return table(
            await listed("raiPolicies"),
            [
                ("Policy", "name"),
                ("Type", "properties.type"),
                ("Deployments", lambda p: using.get(p.get("name"), 0)),
            ],
            empty="No content filter policies",
        )

    async def policy(request: PanelInput) -> View:
        return policy_view(request.selected)

    async def blocklists(_: PanelInput) -> View:
        return table(
            await listed("raiBlocklists"),
            [("Blocklist", "name"), ("Description", "properties.description")],
            empty="No blocklists",
        )

    async def terms(request: PanelInput) -> View:
        items = await listed(f"raiBlocklists/{seg(request.selected['name'])}/raiBlocklistItems")
        items = [{**i, "_list": request.selected["name"]} for i in items]
        return table(
            items,
            [("Term", "name"), ("Pattern", "properties.pattern"), ("Regex", "properties.isRegex")],
            empty="No terms. Press a on the blocklist to add one.",
        )

    def remove_term(item: dict, _: dict) -> Change:
        return arm_change(
            "DELETE",
            f"{resource.id}/raiBlocklists/{seg(item['_list'])}/raiBlocklistItems/"
            f"{seg(item['name'])}",
            ARM_API,
            f"Delete term {item['name']}",
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "policies",
                            "Content filter policies",
                            policies,
                            size=2,
                            operations=policy_operations(resource),
                        ),
                        Panel("policy", "Filters", policy, follows="policies", size=3),
                    ],
                    size=3,
                ),
                Split(
                    [
                        Panel(
                            "blocklists",
                            "Blocklists",
                            blocklists,
                            size=2,
                            operations=blocklist_operations(resource),
                        ),
                        Panel(
                            "terms",
                            "Terms",
                            terms,
                            follows="blocklists",
                            size=3,
                            operations=[
                                Operation("d", "Delete term", remove_term, confirm_name=named())
                            ],
                        ),
                    ],
                    size=2,
                ),
            ],
            direction="column",
        )
    )


def arm_category(resource: Resource, ctx: Context, name: str, child: str) -> Category:
    async def load() -> View:
        items = await ctx.arm_get_all(f"{resource.id}/{child}", ARM_API)
        columns = [
            ("Name", lambda i: i.get("name") or dig(i, "model.name")),
            (
                "Type",
                lambda i: (
                    dig(i, "properties.category")
                    or dig(i, "properties.type")
                    or dig(i, "format")
                    or dig(i, "properties.capabilityHostKind")
                ),
            ),
            (
                "State",
                lambda i: (
                    dig(i, "properties.provisioningState")
                    or dig(i, "properties.state")
                    or dig(i, "lifecycleStatus")
                    or dig(i, "version")
                ),
            ),
        ]
        return table(items, columns)

    return Category(name, load)


async def quota_view(resource: Resource, ctx: Context) -> TableView:
    items = await ctx.arm_get_all(
        f"/subscriptions/{resource.subscription_id}/providers/Microsoft.CognitiveServices"
        f"/locations/{seg(resource.location)}/usages",
        ARM_API,
    )

    def share(item: dict) -> float:
        limit = item.get("limit") or 0
        return (item.get("currentValue") or 0) / limit if limit else 0.0

    items = sorted((i for i in items if i.get("currentValue")), key=share, reverse=True)
    rows = []
    for item in items:
        used = share(item)
        tone = "bad" if used >= 0.95 else "warn" if used >= 0.8 else "ok"
        rows.append(
            Row(
                [
                    show(dig(item, "name.localizedValue") or dig(item, "name.value")),
                    Mark(f"{used:.0%}", tone),
                    Mark("█" * round(min(used, 1) * 20), tone, symbol=False),
                    f"{item.get('currentValue', 0):,.0f}",
                    f"{item.get('limit', 0):,.0f}",
                ],
                data=item,
            )
        )
    return TableView(
        ["Quota", "Used", "", "Current", "Limit"],
        rows,
        note=f"Subscription quota in {resource.location}, shared by every account there"
        if rows
        else "No quota in use in this region",
    )


def network_operations(resource: Resource, latest: dict) -> list[Operation]:
    """latest holds the properties last read, so forms never show a stale value."""

    def now() -> dict:
        return latest.get("properties") or resource.properties

    def public(_: Any, v: dict) -> Change:
        return account_patch(
            resource,
            f"Set public network access to {v['access']}",
            {"publicNetworkAccess": v["access"]},
        )

    def local(_: Any, v: dict) -> Change:
        return account_patch(
            resource,
            f"{'Disable' if v['disable'] else 'Allow'} key authentication",
            {"disableLocalAuth": v["disable"]},
        )

    def rules(_: Any, v: dict) -> Change:
        ranges = split_list(v["ranges"])
        acls = dict(now().get("networkAcls") or {})
        acls.update(defaultAction=v["default"], ipRules=[{"value": r} for r in ranges])
        return account_patch(resource, "Update network rules", {"networkAcls": acls})

    return [
        Operation(
            "p",
            "Public access",
            public,
            fields=lambda _: [
                Field(
                    "access",
                    "Public network access",
                    "choice",
                    now().get("publicNetworkAccess", "Enabled"),
                    ("Enabled", "Disabled"),
                )
            ],
            needs_row=False,
            confirm_name=lambda _: resource.name,
        ),
        Operation(
            "a",
            "Key auth",
            local,
            fields=lambda _: [
                Field(
                    "disable",
                    "Disable key authentication",
                    "bool",
                    bool(now().get("disableLocalAuth")),
                )
            ],
            needs_row=False,
            confirm_name=lambda _: resource.name,
        ),
        Operation(
            "e",
            "IP rules",
            rules,
            fields=lambda _: [
                Field(
                    "default",
                    "Default action",
                    "choice",
                    dig(now(), "networkAcls.defaultAction") or "Allow",
                    ("Allow", "Deny"),
                ),
                Field(
                    "ranges",
                    "Allowed addresses or ranges, comma separated",
                    default=", ".join(
                        r.get("value", "") for r in dig(now(), "networkAcls.ipRules") or []
                    ),
                    required=False,
                ),
            ],
            needs_row=False,
            confirm_name=lambda _: resource.name,
            warning="The address list replaces the current one.",
        ),
    ]


async def network_view(resource: Resource, ctx: Context) -> PanelsView:
    latest: dict = {}

    async def current(_: PanelInput) -> View:
        account = await ctx.arm_get(resource.id, ARM_API)
        props = latest["properties"] = account.get("properties") or {}
        acls = props.get("networkAcls") or {}
        return settings(
            [
                ("Kind", resource.kind),
                ("Public network access", props.get("publicNetworkAccess")),
                ("Default network action", acls.get("defaultAction")),
                ("Allowed addresses", [r.get("value") for r in acls.get("ipRules") or []]),
                ("Local (key) auth disabled", props.get("disableLocalAuth")),
                ("Restrict outbound access", props.get("restrictOutboundNetworkAccess")),
                ("Custom subdomain", props.get("customSubDomainName")),
                ("Project management", props.get("allowProjectManagement")),
            ]
        )

    async def endpoints(_: PanelInput) -> View:
        items = await ctx.arm_get_all(f"{resource.id}/privateEndpointConnections", ARM_API)
        return table(
            items,
            [
                ("Private endpoint", "name"),
                ("Status", "properties.privateLinkServiceConnectionState.status"),
                ("State", "properties.provisioningState"),
            ],
            empty="No private endpoint connections",
        )

    return PanelsView(
        Split(
            [
                Panel(
                    "settings",
                    "Network and sign-in",
                    current,
                    size=3,
                    operations=network_operations(resource, latest),
                ),
                Panel("endpoints", "Private endpoints", endpoints, size=2),
            ],
            direction="column",
        )
    )
