"""Made-up data for the Manage, Controls and Prices tabs."""

from __future__ import annotations

from typing import Any

from .demo_data import LAB, RG_ID, SHOP, SUB, ago, in_days, iso

CS = "/providers/Microsoft.CognitiveServices"
SHOP_ID = SHOP["id"]


def item(name: str, **properties: Any) -> dict:
    return {"name": name, "properties": properties}


def _month_start(months_back: int = 0) -> str:
    now = ago(days=31 * months_back)
    return f"{now.year}-{now.month:02d}-01T00:00:00Z"


def _control(name: str, category: str, amount: int, **extra: Any) -> dict:
    return {
        "name": name,
        "etag": '"1"',
        "properties": {
            "category": category,
            "amount": amount,
            "timeGrain": "Monthly",
            "timePeriod": {"startDate": _month_start(1), "endDate": in_days(200)},
            **extra,
        },
    }


def _threshold(value: int, **extra: Any) -> dict:
    return {
        "operator": "GreaterThanOrEqualTo",
        "threshold": value,
        "thresholdType": "Percentage",
        **extra,
    }


def account_extras() -> dict[str, list[dict]]:
    """More child collections of aif-shop, keyed by path below the account."""
    connection = f"{SHOP_ID}/connections/budget-events"
    support = "projects/support"
    return {
        "skus": [{"resourceType": "accounts", "kind": "AIServices", "sku": {"name": "S0"}}],
        "usages": [
            {"name": {"value": "AccountDeployments"}, "currentValue": 3, "limit": 32},
        ],
        "deployments/chat/skus": [
            {"sku": {"name": "GlobalStandard"}, "model": {"name": "gpt-5-mini"}},
            {"sku": {"name": "DataZoneStandard"}, "model": {"name": "gpt-5-mini"}},
        ],
        "connections": [
            item(
                "search",
                category="CognitiveSearch",
                authType="AAD",
                target="https://srch-shop.search.windows.net",
            ),
            item(
                "appi",
                category="AppInsights",
                authType="AAD",
                target=f"{RG_ID}/providers/Microsoft.Insights/components/appi-foundry",
            ),
            item(
                "budget-events",
                category="AzureEventGrid",
                authType="AAD",
                target="https://evgt-budget.westeurope-1.eventgrid.azure.net/api/events",
            ),
        ],
        "managedComputeDeployments": [
            {
                **item(
                    "rerank",
                    model="azureml://registries/demo/models/rerank/versions/2",
                    acceleratorType="A100",
                    provisioningState="Succeeded",
                ),
                "sku": {"name": "GlobalManagedCompute", "capacity": 1},
            }
        ],
        "adapterDeployments": [
            item(
                "tone-adapter",
                sourceModelId="ft:gpt-5-mini:support-tone",
                targetDeploymentName="chat",
                provisioningState="Succeeded",
            )
        ],
        "arcDeployments": [
            {
                **item(
                    "edge-phi",
                    model={"assetId": "azureml://registries/demo/models/phi/versions/4"},
                    replicas=1,
                    provisioningState="Succeeded",
                ),
                "sku": {"name": "Arc"},
            }
        ],
        "computes": [
            item(
                "notebook-small",
                computeType="ContainerInstance",
                location="westeurope",
                imageLink="mcr.microsoft.com/demo/notebook:1",
                provisioningState="Succeeded",
                state="Stopped",
            )
        ],
        "attachedAksClusters": [
            item(
                "aks-gpu",
                clusterResourceId=f"{RG_ID}/providers/Microsoft.ContainerService/"
                "managedClusters/aks-gpu",
                capabilities=["foundryNative"],
                provisioningState="Succeeded",
            )
        ],
        "capabilityHosts": [
            item("agents", capabilityHostKind="Agents", provisioningState="Succeeded")
        ],
        "managedNetworks": [
            item(
                "default",
                managedNetwork={"isolationMode": "AllowOnlyApprovedOutbound"},
                provisioningState="Succeeded",
            )
        ],
        "managedNetworks/default/outboundRules": [
            item("pypi", type="FQDN", destination="pypi.org", status="Active"),
        ],
        "privateEndpointConnections": [
            item(
                "pe-apps",
                privateEndpoint={
                    "id": f"{RG_ID}/providers/Microsoft.Network/privateEndpoints/pe-apps"
                },
                privateLinkServiceConnectionState={"status": "Pending"},
            )
        ],
        "privateLinkResources": [item("account", groupId="account")],
        "networkSecurityPerimeterConfigurations": [
            item("nsp-default", provisioningState="Succeeded")
        ],
        "raiBindings": [
            item(
                "agent-binding",
                boundResourceId=f"{SHOP_ID}/projects/support",
                targetPolicyName="support-strict",
            )
        ],
        "raiRegos": [item("egress", rego="package egress\ndefault allow = false", encoding="None")],
        "raitopics": [
            item("legal-advice", topicName="Legal advice", description="Requests for legal advice")
        ],
        "raiToolLabels": [
            item(
                "search",
                toolConnectionName="search",
                accountScope={"labelValues": {"sensitivity": "internal"}},
            )
        ],
        "encryptionScopes": [
            item("default-scope", keySource="Microsoft.CognitiveServices", state="Enabled")
        ],
        "commitmentPlans": [
            item(
                "speech",
                hostingModel="Web",
                planType="STT",
                current={"tier": "T1"},
                autoRenew=False,
                provisioningState="Succeeded",
            )
        ],
        "costControls": [
            _control(
                "shop-spend",
                "Cost",
                600,
                grouping=[{"name": "agent", "type": "AdditionalInfoKey"}],
                filter={
                    "additionalInfo": {"name": "project", "operator": "In", "values": ["support"]}
                },
                notifications={
                    "Actual_GreaterThanOrEqualTo_80_Percent": _threshold(
                        80, enabled=True, eventGridConnectionId=connection
                    )
                },
                providerProperties={
                    "actions": {
                        "Block_GreaterThanOrEqualTo_100_Percent": {
                            "type": "Block",
                            **_threshold(100),
                        }
                    }
                },
            )
        ],
        f"{support}/applications": [
            item(
                "support-app",
                displayName="Support assistant",
                agents=[{"agentName": "triage"}],
                authorizationPolicy={"type": "Default"},
                provisioningState="Succeeded",
            )
        ],
        f"{support}/applications/support-app/agentDeployments": [
            item(
                "prod",
                deploymentType="Managed",
                displayName="Production",
                agents=[{"agentName": "triage", "agentVersion": "3"}],
                protocols=[{"protocol": "Responses", "version": "1.0"}],
                state="Running",
            )
        ],
        f"{support}/connections": [
            item(
                "orders-api",
                category="CustomKeys",
                authType="CustomKeys",
                target="https://orders.contoso.example",
            )
        ],
        f"{support}/capabilityHosts": [],
        f"{support}/workbenches": [
            item(
                "evals",
                targetClusterId=f"{SHOP_ID}/attachedAksClusters/aks-gpu",
                imageLink="mcr.microsoft.com/demo/workbench:1",
                provisioningState="Succeeded",
                status="Stopped",
            )
        ],
        f"{support}/costControls": [
            _control(
                "support-tokens",
                "Tokens",
                20_000_000,
                filter={
                    "additionalInfo": {"name": "project", "operator": "In", "values": ["support"]}
                },
                providerProperties={"actions": {"Block": {"type": "Block", **_threshold(100)}}},
            )
        ],
    }


def _plan(name: str) -> dict:
    return {
        "name": name,
        "location": "westeurope",
        "kind": "TextAnalytics",
        "sku": {"name": "S0"},
        "properties": {
            "hostingModel": "DisconnectedContainer",
            "planType": "TA",
            "current": {"tier": "T1"},
            "autoRenew": False,
        },
    }


def shared() -> dict[str, list[dict]]:
    """Resource group, subscription, region and tenant collections."""
    deleted = f"/subscriptions/{SUB}{CS}/locations/westeurope/resourceGroups/rg-ai"
    model = {"format": "OpenAI", "name": "gpt-5-mini", "version": "2025-08-07"}
    return {
        "group/accounts": [SHOP, LAB],
        "group/commitmentPlans": [_plan("text-offline")],
        "group/commitmentPlans/text-offline/accountAssociations": [item("shop", accountId=SHOP_ID)],
        "sub/accounts": [SHOP, LAB],
        "sub/commitmentPlans": [_plan("text-offline")],
        "sub/deletedAccounts": [
            {
                "id": f"{deleted}/deletedAccounts/aif-old",
                "name": "aif-old",
                "location": "westeurope",
            }
        ],
        "sub/quotaTiers": [
            item("default", currentTierName="Tier 3", tierUpgradePolicy="NoAutoUpgrade")
        ],
        "sub/raiExternalSafetyProviders": [
            item(
                "vendor-guard",
                providerName="vendor-guard",
                mode="Blocking",
                url="https://guard.contoso.example",
                secretName="guard-key",
                keyVaultUri="https://kv-ai.vault.azure.net/",
            )
        ],
        "sub/raiPolicy": [item("org-baseline", mode="Blocking", contentFilters=[])],
        "sub/skus": [{"resourceType": "accounts", "name": "S0", "kind": "AIServices"}],
        "location/models": [{"kind": "AIServices", "skuName": "S0", "model": model}],
        "location/usages": [
            {"name": {"value": "OpenAI.GlobalStandard.gpt-5"}, "currentValue": 85, "limit": 100}
        ],
        "location/commitmentTiers": [{"kind": "TextAnalytics", "tier": "T1"}],
        "location/managedComputeUsages": [
            {"name": {"value": "A100"}, "currentValue": 1, "limit": 8}
        ],
        "location/raiContentFilters": [item("Hate", isMultiLevelFilter=True, source="Prompt")],
        "tenant/operations": [
            {
                "name": "Microsoft.CognitiveServices/accounts/read",
                "display": {"operation": "Read account"},
            }
        ],
    }


def query_answer(path: str, body: Any) -> dict | None:
    """Replies to the read-only tools."""
    leaf = path.rsplit("/", 1)[-1].lower()
    if leaf == "calculatemodelcapacity":
        return {"estimatedCapacity": {"value": 150, "deployableValue": 200}, "demo": True}
    if leaf == "checkdomainavailability":
        name = (body or {}).get("subdomainName", "")
        return {"subdomainName": name, "isSubdomainAvailable": name != "aif-shop"}
    if leaf == "checkskuavailability":
        return {"value": [{"skuName": "S0", "skuAvailable": True, "kind": "AIServices"}]}
    if leaf == "evaluatedeploymentpolicies":
        return {
            "results": [
                {"name": d.get("name"), "isCompliant": True}
                for d in (body or {}).get("deployments", [])
            ]
        }
    if leaf == "listagents":
        return {"value": [{"agentName": "triage", "agentId": "triage:3"}]}
    return None


def capacities() -> list[dict]:
    return [
        item(
            "GlobalStandard",
            skuName="GlobalStandard",
            availableCapacity=capacity,
            location=region,
        )
        for region, capacity in (("swedencentral", 450), ("westeurope", 120))
    ]


PRICES = (
    ("gpt-5 Inp glbl 1M Tokens", "gpt-5", "1M", 1.08),
    ("gpt-5 cached Inp glbl 1M Tokens", "gpt-5", "1M", 0.11),
    ("gpt-5 Outp glbl 1M Tokens", "gpt-5", "1M", 8.64),
    ("gpt-5-mini Inp glbl 1M Tokens", "gpt-5", "1M", 0.22),
    ("gpt-5-mini Outp glbl 1M Tokens", "gpt-5", "1M", 1.73),
    ("text-embedding-3-large 1K Tokens", "Embeddings", "1K", 0.00011),
)


def price_sheet() -> dict:
    return {
        "properties": {
            "pricesheets": [
                {
                    "meterId": f"demo-meter-{index}",
                    "unitOfMeasure": unit,
                    "unitPrice": price,
                    "currencyCode": "EUR",
                    "meterDetails": {
                        "meterName": name,
                        "meterCategory": "Foundry Models",
                        "meterSubCategory": group,
                    },
                }
                for index, (name, group, unit, price) in enumerate(PRICES)
            ]
        }
    }


def exports() -> dict[str, list[dict]]:
    """Exports by lower-case scope."""
    return {
        RG_ID.lower(): [
            item(
                "foundry-daily",
                format="Csv",
                schedule={"status": "Active", "recurrence": "Daily"},
                deliveryInfo={"destination": {"container": "cost-exports"}},
            )
        ],
        f"/subscriptions/{SUB}": [],
    }


def run_history() -> dict:
    return {
        "value": [
            {
                "properties": {
                    "submittedTime": iso(days=day),
                    "status": "Completed" if day != 3 else "Failed",
                    "executionType": "Scheduled",
                    "fileName": f"foundry/foundry-daily/run-{day}.csv" if day != 3 else "",
                }
            }
            for day in (1, 2, 3)
        ]
    }


def tag_rows(body: dict) -> dict:
    """Cost grouped by a tag, a meter or a resource, over the whole period."""
    group = body["dataset"]["grouping"][0]
    name = group["name"]
    split = {
        "deployment": (("chat", 142.3), ("reason", 318.9), ("embed", 14.2)),
        "project": (("support", 401.7), ("", 73.7)),
        "agent.name": (("triage", 188.4), ("refunds", 142.6), ("", 144.4)),
        "Meter": (("gpt-5 Inp glbl Tokens", 214.6), ("gpt-5 Outp glbl Tokens", 171.2)),
        "ResourceId": (
            (SHOP_ID.lower(), 475.4),
            (LAB["id"].lower(), 84.1),
            (f"{RG_ID}/providers/Microsoft.SaaS/resources/partner-model".lower(), 61.5),
        ),
    }.get(name, ())
    if group["type"] == "TagKey":
        columns = ("Cost", "TagKey", "TagValue", "Currency")
        rows = [[cost, name, value, "EUR"] for value, cost in split]
    else:
        columns = ("Cost", name, "Currency")
        rows = [[cost, value, "EUR"] for value, cost in split]
    return {"properties": {"columns": [{"name": c} for c in columns], "rows": rows}}
