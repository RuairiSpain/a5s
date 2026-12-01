"""Everything in azure-mgmt-cognitiveservices 15.1.0b1, described as data.

Each Kind is one resource type: where it lives, what can be read and what can
be changed. The Manage tab draws any Kind the same way. A test compares this
list with the SDK's operations, so a gap shows up as a failure.

Listing and regenerating account keys are left out on purpose.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

API = "2026-11-15-preview"
PROVIDER = "/providers/Microsoft.CognitiveServices"

# The SDK operations azpane will not offer, and why.
EXCLUDED = {
    "accounts_list_keys": "Returns account keys. azpane never reads secrets.",
    "accounts_regenerate_key": "Replaces an account key and returns it.",
}

Template = dict | list | Callable[[dict], Any]


@dataclass(frozen=True)
class Verb:
    """An action on one item, such as start or stop.

    path is added to the item path. With from_account it is added to the
    account path and "{name}" is replaced by the item name.
    """

    key: str
    label: str
    path: str
    method: str = "POST"
    template: Template | None = None
    warning: str = ""
    from_account: bool = False


@dataclass(frozen=True)
class Kind:
    """One resource type.

    scope: account, project, group, subscription, location, tenant or item
    (below a parent item).
    shape: list, one (the scope itself), named (no list, open by name) or
    query (a read that needs input).
    """

    key: str
    title: str
    group: str
    scope: str
    path: str
    shape: str = "list"
    item: bool = True
    create: Template | None = None
    replace: bool = False
    update: Template | None = None
    delete: bool = False
    keep_option: bool = False
    force_option: bool = False
    verbs: tuple[Verb, ...] = ()
    children: tuple[Kind, ...] = ()
    fixed_name: str = ""
    read_only: tuple[str, ...] = ()
    item_path: str = ""
    method: str = "GET"
    note: str = ""
    warning: str = ""


def _sku(item: dict) -> dict:
    return {"sku": item.get("sku") or {}, "tags": item.get("tags") or {}}


def _pick(*names: str) -> Callable[[dict], dict]:
    """Start a PATCH from the item's current values of these properties."""

    def build(item: dict) -> dict:
        props = item.get("properties") or {}
        return {"properties": {n: props[n] for n in names if props.get(n) is not None}}

    return build


def _tags(item: dict) -> dict:
    return {"tags": item.get("tags") or {}}


# ---- connections and capability hosts (account and project) -----------------

_CONNECTION = {
    "properties": {
        "authType": "AAD",
        "category": "<category, such as AzureOpenAI or CognitiveSearch>",
        "target": "<https://the-service-address>",
        "metadata": {},
    }
}


def _connections(scope: str) -> Kind:
    return Kind(
        "connections" if scope == "account" else "project-connections",
        "Connections",
        "Connections and network",
        scope,
        "connections",
        create=_CONNECTION,
        update=_pick("authType", "category", "target", "metadata", "isSharedToAll"),
        delete=True,
        read_only=("createdByWorkspaceArmId", "group"),
        note="Credentials are never read. There is no replace, so secrets are not lost.",
        warning="A secret typed here is hidden in the preview and not logged.",
    )


def _capability_hosts(scope: str) -> Kind:
    properties = {
        "aiServicesConnections": ["<connection name>"],
        "storageConnections": ["<connection name>"],
        "threadStorageConnections": ["<connection name>"],
        "vectorStoreConnections": ["<connection name>"],
    }
    if scope == "account":
        properties = {"capabilityHostKind": "Agents", "customerSubnet": "<subnet resource ID>"}
    return Kind(
        "capabilityHosts" if scope == "account" else "project-capabilityHosts",
        "Capability hosts",
        "Connections and network",
        scope,
        "capabilityHosts",
        create={"properties": properties},
        delete=True,
        read_only=("provisioningState",),
        note="A capability host cannot be updated. Delete it and create it again.",
        warning="Capability hosts decide where agent data is stored.",
    )


def _cost_controls(scope: str) -> Kind:
    return Kind(
        "costControls" if scope == "account" else "project-costControls",
        "Cost controls (raw)",
        "Money",
        scope,
        "costControls",
        create={
            "properties": {
                "category": "Cost",
                "amount": 100,
                "timeGrain": "Monthly",
                "timePeriod": {"startDate": "<YYYY-MM-DD>", "endDate": "<YYYY-MM-DD>"},
                "providerProperties": {
                    "actions": {
                        "block": {
                            "type": "Block",
                            "thresholdType": "Percentage",
                            "threshold": 100,
                            "operator": "GreaterThanOrEqualTo",
                        }
                    }
                },
            }
        },
        replace=True,
        update=_pick("amount", "timePeriod", "notifications", "providerProperties"),
        delete=True,
        note="The Controls tab has a form for these, with checks.",
    )


# ---- project ----------------------------------------------------------------

_AGENT_DEPLOYMENTS = Kind(
    "agentDeployments",
    "Agent deployments",
    "Projects and agents",
    "item",
    "agentDeployments",
    create={
        "properties": {
            "deploymentType": "Managed",
            "displayName": "<display name>",
            "agents": [{"agentName": "<agent name>", "agentVersion": "<version>"}],
            "protocols": [{"protocol": "Responses", "version": "1.0"}],
        }
    },
    replace=True,
    delete=True,
    verbs=(
        Verb("s", "Start", "start"),
        Verb("x", "Stop", "stop", warning="Calls to this deployment will fail."),
    ),
    read_only=("provisioningState", "state"),
    note="deploymentType is Managed or Hosted. Hosted also takes minReplicas and maxReplicas.",
)

_APPLICATIONS = Kind(
    "applications",
    "Agent applications",
    "Projects and agents",
    "project",
    "applications",
    create={
        "properties": {
            "displayName": "<display name>",
            "agents": [{"agentName": "<agent name>"}],
            "authorizationPolicy": {"type": "Default"},
        }
    },
    replace=True,
    delete=True,
    verbs=(
        Verb("s", "Enable", "enable"),
        Verb("x", "Disable", "disable", warning="The application stops serving requests."),
    ),
    children=(
        _AGENT_DEPLOYMENTS,
        Kind(
            "applicationAgents",
            "Agents in this application",
            "Projects and agents",
            "item",
            "listAgents",
            shape="query",
            method="POST",
            item=False,
        ),
    ),
    read_only=("provisioningState", "baseUrl", "agentIdentityBlueprint", "defaultInstanceIdentity"),
    note="Enter opens its deployments and agents. Traffic rules are in trafficRoutingPolicy.",
)

_WORKBENCHES = Kind(
    "workbenches",
    "Workbenches",
    "Compute",
    "project",
    "workbenches",
    create={
        "properties": {
            "targetClusterId": "<attached AKS cluster or compute resource ID>",
            "imageLink": "<container image>",
            "instanceType": "<instance type>",
            "idleTimeBeforeShutdown": "PT1H",
        }
    },
    replace=True,
    update=_pick("targetClusterId", "idleTimeBeforeShutdown", "instanceType", "gpuCount"),
    delete=True,
    verbs=(
        Verb("s", "Start", "start", warning="A running workbench is billed."),
        Verb("x", "Stop", "stop"),
        Verb("t", "Restart", "restart"),
    ),
    read_only=(
        "connectivityEndpoints",
        "webEndpoint",
        "provisioningState",
        "status",
        "errors",
        "creationTime",
    ),
)

PROJECT_KINDS: tuple[Kind, ...] = (
    Kind(
        "project",
        "This project",
        "Projects and agents",
        "project",
        "",
        shape="one",
        replace=True,
        update={"properties": {"displayName": "<name>", "description": "<description>"}},
        delete=True,
        read_only=("provisioningState", "endpoints", "isDefault"),
        warning="Deleting a project removes its agents and data.",
    ),
    _APPLICATIONS,
    _connections("project"),
    _capability_hosts("project"),
    _WORKBENCHES,
    _cost_controls("project"),
)

# ---- account ----------------------------------------------------------------

_ACCOUNT_READ_ONLY = (
    "provisioningState",
    "endpoint",
    "internalId",
    "capabilities",
    "isMigrated",
    "skuChangeInfo",
    "privateEndpointConnections",
    "dateCreated",
    "callRateLimit",
    "quotaLimit",
    "endpoints",
    "deletionDate",
    "scheduledPurgeDate",
    "commitmentPlanAssociations",
    "abusePenalty",
)

_PROJECTS = Kind(
    "projects",
    "Projects",
    "Projects and agents",
    "account",
    "projects",
    create={
        "location": "<region of the account>",
        "identity": {"type": "SystemAssigned"},
        "properties": {"displayName": "<name>", "description": "<description>"},
    },
    replace=True,
    update=_pick("displayName", "description"),
    delete=True,
    children=PROJECT_KINDS[1:],
    read_only=("provisioningState", "endpoints", "isDefault"),
    note="Enter opens applications, connections, workbenches and more.",
    warning="Deleting a project removes its agents and data.",
)

_DEPLOYMENTS = Kind(
    "deployments",
    "Deployments",
    "Models",
    "account",
    "deployments",
    create={
        "sku": {"name": "GlobalStandard", "capacity": 10},
        "properties": {
            "model": {"format": "OpenAI", "name": "<model name>", "version": "<version>"},
            "raiPolicyName": "Microsoft.DefaultV2",
            "versionUpgradeOption": "OnceNewDefaultVersionAvailable",
        },
    },
    replace=True,
    update=_sku,
    delete=True,
    verbs=(
        Verb("p", "Pause", "pause", warning="Calls to this deployment will fail until resumed."),
        Verb("g", "Resume", "resume"),
    ),
    children=(
        Kind(
            "deploymentSkus",
            "Available SKUs",
            "Models",
            "item",
            "skus",
            item=False,
        ),
    ),
    read_only=(
        "provisioningState",
        "capabilities",
        "callRateLimit",
        "rateLimits",
        "dynamicThrottlingEnabled",
        "deploymentState",
    ),
    note="Enter shows the SKUs this deployment can move to.",
)

ACCOUNT_KINDS: tuple[Kind, ...] = (
    Kind(
        "account",
        "This account",
        "Account",
        "account",
        "",
        shape="one",
        replace=True,
        update={"properties": {"publicNetworkAccess": "Disabled"}},
        delete=True,
        read_only=_ACCOUNT_READ_ONLY,
        warning="Changes here affect every project and deployment in the account.",
    ),
    Kind("skus", "SKUs for this account", "Account", "account", "skus", item=False),
    Kind("usages", "Usage against limits", "Account", "account", "usages", item=False),
    _DEPLOYMENTS,
    Kind(
        "managedComputeDeployments",
        "Managed compute deployments",
        "Models",
        "account",
        "managedComputeDeployments",
        create={
            "sku": {"name": "<SKU name>", "capacity": 1},
            "properties": {
                "model": "<model asset ID>",
                "acceleratorType": "<accelerator type>",
                "versionUpgradeOption": "NoAutoUpgrade",
            },
        },
        replace=True,
        update=_sku,
        delete=True,
        read_only=(
            "capabilities",
            "acceleratorsPerInstance",
            "totalAccelerators",
            "provisioningState",
            "provisioningDetails",
            "routes",
        ),
        warning="Managed compute is billed while the deployment exists.",
    ),
    Kind(
        "adapterDeployments",
        "Adapter deployments",
        "Models",
        "account",
        "adapterDeployments",
        create={
            "properties": {
                "sourceModelId": "<fine-tuned model ID>",
                "targetDeploymentName": "<base deployment name>",
            }
        },
        replace=True,
        delete=True,
        read_only=("activeTargetDeploymentName", "provisioningState", "lastOperation"),
    ),
    Kind(
        "arcDeployments",
        "Arc deployments",
        "Models",
        "account",
        "arcDeployments",
        create={
            "sku": {"name": "Arc"},
            "properties": {
                "model": {"assetId": "<model asset ID>"},
                "extensionId": "<Arc extension resource ID>",
                "replicas": 1,
                "resources": {"requests": {"cpu": "4", "memory": "16Gi"}, "limits": {"gpu": 1}},
            },
        },
        replace=True,
        update=_pick("replicas", "resources", "nodeSelector"),
        delete=True,
        force_option=True,
        read_only=(
            "runtime",
            "compute",
            "vllmParameters",
            "provisioningState",
            "provisioningDetails",
            "inferenceEndpoint",
            "capabilities",
        ),
    ),
    Kind("models", "Models this account can use", "Models", "account", "models", item=False),
    Kind(
        "computes",
        "Computes",
        "Compute",
        "account",
        "computes",
        create={
            "properties": {
                "computeType": "ContainerInstance",
                "location": "<region>",
                "imageLink": "<container image>",
                "idleTimeBeforeShutdown": "PT1H",
            }
        },
        replace=True,
        delete=True,
        verbs=(
            Verb("s", "Start", "start", warning="A running compute is billed."),
            Verb("x", "Stop", "stop"),
            Verb("t", "Restart", "restart"),
        ),
        read_only=("provisioningState", "errors", "creationTime", "connectivityEndpoints"),
        note="computeType is Cluster or ContainerInstance.",
    ),
    Kind(
        "attachedAksClusters",
        "Attached AKS clusters",
        "Compute",
        "account",
        "attachedAksClusters",
        create={
            "properties": {
                "clusterResourceId": "<AKS cluster resource ID>",
                "capabilities": ["foundryNative"],
            }
        },
        replace=True,
        delete=True,
        keep_option=True,
        read_only=("projectBindings", "status", "provisioningState"),
        note="capabilities: foundryNative, kuberay or aiManager.",
    ),
    _PROJECTS,
    _connections("account"),
    _capability_hosts("account"),
    Kind(
        "managedNetworks",
        "Managed network",
        "Connections and network",
        "account",
        "managedNetworks",
        create={"properties": {"managedNetwork": {"isolationMode": "AllowInternetOutbound"}}},
        replace=True,
        update=_pick("managedNetwork"),
        delete=True,
        fixed_name="default",
        verbs=(
            Verb("p", "Provision", "provision", warning="Provisioning creates network resources."),
            Verb(
                "a",
                "Add rules",
                "batchOutboundRules",
                template={
                    "properties": {
                        "isolationMode": "AllowOnlyApprovedOutbound",
                        "outboundRules": {
                            "<rule name>": {"type": "FQDN", "destination": "<host name>"}
                        },
                    }
                },
            ),
        ),
        children=(
            Kind(
                "outboundRules",
                "Outbound rules",
                "Connections and network",
                "item",
                "outboundRules",
                create={"properties": {"type": "FQDN", "destination": "<host name>"}},
                replace=True,
                delete=True,
                read_only=("errorInformation", "parentRuleNames", "status"),
                note="type is FQDN, PrivateEndpoint or ServiceTag.",
            ),
        ),
        read_only=("networkId", "firewallPublicIpAddress", "provisioningState"),
        warning="Isolation settings can be hard or impossible to reverse.",
    ),
    Kind(
        "privateEndpointConnections",
        "Private endpoint connections",
        "Connections and network",
        "account",
        "privateEndpointConnections",
        create={
            "properties": {
                "privateLinkServiceConnectionState": {
                    "status": "Approved",
                    "description": "<reason>",
                }
            }
        },
        replace=True,
        delete=True,
        read_only=("provisioningState",),
        note="To approve or reject, select a connection and press e.",
    ),
    Kind(
        "privateLinkResources",
        "Private link resources",
        "Connections and network",
        "account",
        "privateLinkResources",
        item=False,
    ),
    Kind(
        "networkSecurityPerimeterConfigurations",
        "Network security perimeter",
        "Connections and network",
        "account",
        "networkSecurityPerimeterConfigurations",
        verbs=(Verb("c", "Reconcile", "reconcile"),),
    ),
    Kind(
        "raiPolicies",
        "Content filter policies",
        "Safety",
        "account",
        "raiPolicies",
        create={
            "properties": {
                "basePolicyName": "Microsoft.DefaultV2",
                "mode": "Blocking",
                "contentFilters": [
                    {
                        "name": "Hate",
                        "enabled": True,
                        "blocking": True,
                        "severityThreshold": "Medium",
                        "source": "Prompt",
                    }
                ],
            }
        },
        replace=True,
        delete=True,
        read_only=("type",),
        warning="A looser policy lets more content through for every deployment that uses it.",
    ),
    Kind(
        "raiBlocklists",
        "Blocklists",
        "Safety",
        "account",
        "raiBlocklists",
        create={"properties": {"description": "<description>"}},
        replace=True,
        delete=True,
        verbs=(
            Verb(
                "a",
                "Add terms",
                "addRaiBlocklistItems",
                template=[
                    {"name": "term-1", "properties": {"pattern": "<term>", "isRegex": False}}
                ],
            ),
            Verb(
                "w",
                "Remove terms",
                "deleteRaiBlocklistItems",
                template=["<term name>"],
                warning="Removed terms are no longer blocked.",
            ),
        ),
        children=(
            Kind(
                "raiBlocklistItems",
                "Terms",
                "Safety",
                "item",
                "raiBlocklistItems",
                create={"properties": {"pattern": "<term>", "isRegex": False}},
                replace=True,
                delete=True,
            ),
        ),
    ),
    Kind(
        "raiBindings",
        "Policy bindings",
        "Safety",
        "account",
        "raiBindings",
        create={
            "properties": {
                "boundResourceId": "<resource ID to bind>",
                "targetPolicyName": "<policy name>",
            }
        },
        replace=True,
        delete=True,
    ),
    Kind(
        "raiRegos",
        "Rego policies",
        "Safety",
        "account",
        "raiRegos",
        create={"properties": {"rego": "<rego source>", "encoding": "None"}},
        replace=True,
        delete=True,
    ),
    Kind(
        "raitopics",
        "Custom topics",
        "Safety",
        "account",
        "raitopics",
        create={
            "properties": {
                "topicName": "<topic name>",
                "description": "<what the topic covers>",
                "sampleBlobUrl": "<blob URL of examples>",
            }
        },
        replace=True,
        delete=True,
        read_only=("topicId", "status", "failedReason", "createdAt", "lastModifiedAt"),
    ),
    Kind(
        "raiToolLabels",
        "Tool labels",
        "Safety",
        "account",
        "raiToolLabels",
        create={
            "properties": {
                "toolConnectionName": "<connection name>",
                "accountScope": {"labelValues": {"<label>": "<value>"}},
            }
        },
        replace=True,
        delete=True,
        note="The name is the tool connection name.",
    ),
    Kind(
        "defenderForAISettings",
        "Defender for AI",
        "Safety",
        "account",
        "defenderForAISettings",
        create={"properties": {"state": "Enabled"}},
        replace=True,
        update=_pick("state"),
        fixed_name="Default",
    ),
    Kind(
        "encryptionScopes",
        "Encryption scopes",
        "Safety",
        "account",
        "encryptionScopes",
        create={"properties": {"state": "Enabled", "keySource": "Microsoft.CognitiveServices"}},
        replace=True,
        delete=True,
        read_only=("provisioningState",),
    ),
    _cost_controls("account"),
    Kind(
        "commitmentPlans",
        "Account commitment plans",
        "Money",
        "account",
        "commitmentPlans",
        create={
            "properties": {
                "hostingModel": "Web",
                "planType": "<plan type>",
                "current": {"tier": "<tier>"},
                "autoRenew": False,
            }
        },
        replace=True,
        delete=True,
        read_only=("provisioningState", "last", "provisioningIssues"),
        warning="A commitment plan is a purchase. Check the price before you apply it.",
    ),
    # ---- resource group ---------------------------------------------------
    Kind(
        "groupAccounts",
        "Accounts in this resource group",
        "Resource group",
        "group",
        "accounts",
        item=False,
        create={
            "kind": "AIServices",
            "location": "<region>",
            "sku": {"name": "S0"},
            "identity": {"type": "SystemAssigned"},
            "properties": {
                "allowProjectManagement": True,
                "customSubDomainName": "<unique name>",
                "publicNetworkAccess": "Enabled",
                "disableLocalAuth": True,
            },
        },
        note="n creates an account. Open an account from the tree to manage it.",
    ),
    Kind(
        "groupPlans",
        "Commitment plans",
        "Resource group",
        "group",
        "commitmentPlans",
        create={
            "kind": "<account kind>",
            "location": "<region>",
            "sku": {"name": "S0"},
            "properties": {
                "hostingModel": "DisconnectedContainer",
                "planType": "<plan type>",
                "current": {"tier": "<tier>"},
                "autoRenew": False,
            },
        },
        replace=True,
        update=_tags,
        delete=True,
        children=(
            Kind(
                "accountAssociations",
                "Account associations",
                "Resource group",
                "item",
                "accountAssociations",
                create={"properties": {"accountId": "<account resource ID>"}},
                replace=True,
                delete=True,
            ),
        ),
        read_only=("provisioningState", "last", "provisioningIssues"),
        warning="A commitment plan is a purchase. Check the price before you apply it.",
    ),
    # ---- subscription -------------------------------------------------------
    Kind(
        "allAccounts",
        "All accounts",
        "Subscription",
        "subscription",
        "accounts",
        item=False,
    ),
    Kind(
        "deletedAccounts",
        "Deleted accounts",
        "Subscription",
        "subscription",
        "deletedAccounts",
        delete=True,
        item_path="locations/{location}/resourceGroups/{group}/deletedAccounts/{name}",
        warning="A purged account cannot be recovered.",
    ),
    Kind(
        "allPlans",
        "All commitment plans",
        "Subscription",
        "subscription",
        "commitmentPlans",
        item=False,
    ),
    Kind(
        "quotaTiers",
        "Quota tier",
        "Subscription",
        "subscription",
        "quotaTiers",
        create={"properties": {"tierUpgradePolicy": "NoAutoUpgrade"}},
        replace=True,
        update=_pick("tierUpgradePolicy"),
        fixed_name="default",
        read_only=("currentTierName", "assignmentDate", "tierUpgradeEligibilityInfo"),
    ),
    Kind(
        "raiExternalSafetyProviders",
        "External safety providers",
        "Subscription",
        "subscription",
        "raiExternalSafetyProviders",
        create={
            "properties": {
                "providerName": "<provider name>",
                "mode": "<mode>",
                "url": "<https://provider-address>",
                "secretName": "<Key Vault secret name>",
                "keyVaultUri": "<https://vault.vault.azure.net/>",
                "managedIdentity": "<identity client ID>",
            }
        },
        replace=True,
        delete=True,
        verbs=(
            Verb(
                "t",
                "Test on this account",
                "testRaiExternalSafetyProvider/{name}",
                method="PUT",
                from_account=True,
                template=lambda item: {"properties": item.get("properties") or {}},
            ),
        ),
        read_only=("createdAt", "lastModifiedAt", "providerId"),
    ),
    Kind(
        "raiPolicy",
        "Subscription safety policy",
        "Subscription",
        "subscription",
        "raiPolicy",
        shape="named",
        create={"properties": {"mode": "Blocking", "contentFilters": []}},
        replace=True,
        delete=True,
        read_only=("type",),
        note="The service cannot list these. Type a name to open one, or press n.",
    ),
    Kind("resourceSkus", "Resource SKUs", "Subscription", "subscription", "skus", item=False),
    # ---- region -------------------------------------------------------------
    Kind("locationModels", "Models in this region", "Region", "location", "models", item=False),
    Kind("locationUsages", "Quota in this region", "Region", "location", "usages", item=False),
    Kind(
        "commitmentTiers",
        "Commitment tiers",
        "Region",
        "location",
        "commitmentTiers",
        item=False,
    ),
    Kind(
        "managedComputeUsages",
        "Managed compute usage",
        "Region",
        "location",
        "managedComputeUsages",
        item=False,
    ),
    Kind(
        "raiContentFilters",
        "Content filter catalogue",
        "Region",
        "location",
        "raiContentFilters",
    ),
    Kind(
        "operations",
        "Provider operations",
        "Subscription",
        "tenant",
        "operations",
        item=False,
    ),
)


@dataclass(frozen=True)
class Query:
    """A read that needs input. The user edits the request, then runs it."""

    key: str
    title: str
    scope: str
    path: str
    method: str
    template: Callable[[dict[str, str]], dict]
    note: str = ""


def _model_query(_: dict[str, str]) -> dict:
    return {"modelFormat": "OpenAI", "modelName": "<model name>", "modelVersion": "<version>"}


QUERIES: tuple[Query, ...] = (
    Query(
        "modelCapacities",
        "Model capacity in every region",
        "subscription",
        "modelCapacities",
        "GET",
        _model_query,
    ),
    Query(
        "locationModelCapacities",
        "Model capacity in this region",
        "location",
        "modelCapacities",
        "GET",
        _model_query,
    ),
    Query(
        "managedComputeCapacities",
        "Managed compute capacity",
        "subscription",
        "managedComputeCapacities",
        "GET",
        lambda at: {"location": at.get("location", ""), "acceleratorType": ""},
        "Empty values are not sent. offer and deploymentId can be added.",
    ),
    Query(
        "calculateModelCapacity",
        "Calculate provisioned capacity",
        "subscription",
        "calculateModelCapacity",
        "POST",
        lambda _: {
            "model": {"format": "OpenAI", "name": "<model name>", "version": "<version>"},
            "skuName": "GlobalProvisionedManaged",
            "workloads": [
                {
                    "requestPerMinute": 60,
                    "requestParameters": {"avgPromptTokens": 1500, "avgGeneratedTokens": 400},
                }
            ],
        },
    ),
    Query(
        "checkSkuAvailability",
        "Check SKU availability",
        "location",
        "checkSkuAvailability",
        "POST",
        lambda _: {"skus": ["S0"], "kind": "AIServices"},
    ),
    Query(
        "checkDomainAvailability",
        "Check a subdomain name",
        "subscription",
        "checkDomainAvailability",
        "POST",
        lambda _: {
            "subdomainName": "<name>",
            "type": "Microsoft.CognitiveServices/accounts",
            "kind": "AIServices",
        },
    ),
    Query(
        "evaluateDeploymentPolicies",
        "Test deployments against Azure Policy",
        "account",
        "evaluateDeploymentPolicies",
        "POST",
        lambda _: {
            "deployments": [
                {
                    "name": "<deployment name>",
                    "properties": {
                        "model": {"format": "OpenAI", "name": "<model>", "version": "<version>"},
                        "raiPolicyName": "Microsoft.DefaultV2",
                    },
                }
            ]
        },
    ),
    Query(
        "raiPolicy",
        "Open a subscription safety policy",
        "subscription",
        "raiPolicy/{name}",
        "GET",
        lambda _: {"name": "<policy name>"},
    ),
    Query(
        "computeOperations",
        "Look up a compute operation",
        "location",
        "computeOperations/{operationId}",
        "GET",
        lambda _: {"operationId": "<operation ID>"},
    ),
)


def walk(kinds: tuple[Kind, ...], parent: str = "") -> Iterator[tuple[Kind, str]]:
    """Every kind with the path pattern of its collection."""
    for kind in kinds:
        base = parent if kind.scope == "item" else _BASES[kind.scope]
        collection = f"{base}/{kind.path}" if kind.path else base
        yield kind, collection
        item = collection if kind.shape == "one" else f"{collection}/{{}}"
        yield from walk(kind.children, item)


_ACCOUNT = f"/subscriptions/{{}}/resourceGroups/{{}}{PROVIDER}/accounts/{{}}"
_BASES = {
    "account": _ACCOUNT,
    "project": f"{_ACCOUNT}/projects/{{}}",
    "group": f"/subscriptions/{{}}/resourceGroups/{{}}{PROVIDER}",
    "subscription": f"/subscriptions/{{}}{PROVIDER}",
    "location": f"/subscriptions/{{}}{PROVIDER}/locations/{{}}",
    "tenant": PROVIDER,
}


def operations() -> set[tuple[str, str]]:
    """Every (method, path pattern) the catalogue can send."""
    found: set[tuple[str, str]] = set()
    for kind, collection in walk(ACCOUNT_KINDS + PROJECT_KINDS):
        if kind.shape == "query":
            found.add((kind.method, collection))
            continue
        if kind.shape == "one":
            item = collection
            found.add(("GET", item))
        else:
            item = f"{collection}/{{}}"
            if kind.item_path:
                base = _BASES[kind.scope]
                item = f"{base}/{_blank(kind.item_path)}"
            if kind.shape == "list":
                found.add(("GET", collection))
            if kind.item:
                found.add(("GET", item))
        if kind.create is not None or kind.replace:
            found.add(("PUT", item))
        if kind.update is not None:
            found.add(("PATCH", item))
        if kind.delete:
            found.add(("DELETE", item))
        for verb in kind.verbs:
            if verb.from_account:
                found.add((verb.method, f"{_ACCOUNT}/{_blank(verb.path)}"))
            else:
                found.add((verb.method, f"{item}/{verb.path}"))
    for query in QUERIES:
        found.add((query.method, f"{_BASES[query.scope]}/{_blank(query.path)}"))
    return found


def _blank(path: str) -> str:
    return "/".join("{}" if part.startswith("{") else part for part in path.split("/"))
