"""The made-up estate behind --demo and tests: two accounts and one busy project."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from azpane.demo import demo_resource

SUB = "sub-apps"
GROUP = "rg-ai"
ENDPOINT = "https://aif-shop.services.ai.azure.com/api/projects/support"
APP_ID = "app-foundry-demo"
RG_ID = f"/subscriptions/{SUB}/resourceGroups/{GROUP}"
APPI_ID = f"{RG_ID}/providers/Microsoft.Insights/components/appi-foundry"
WORKSPACE_ID = f"{RG_ID}/providers/Microsoft.OperationalInsights/workspaces/log-shop"
ACTION_GROUP = f"{RG_ID}/providers/Microsoft.Insights/actionGroups/ag-oncall"


def _account(name: str, location: str, identity: str, **properties: Any) -> dict:
    row = demo_resource(
        SUB,
        GROUP,
        "Microsoft.CognitiveServices/accounts",
        name,
        kind="AIServices",
        sku={"name": "S0"},
        properties={
            "customSubDomainName": name,
            "allowProjectManagement": True,
            "networkAcls": {"defaultAction": "Allow", "ipRules": []},
            **properties,
        },
    )
    row["location"] = location
    if identity:
        row["identity"] = {"type": identity}
    return row


SHOP = _account(
    "aif-shop",
    "westeurope",
    "SystemAssigned",
    publicNetworkAccess="Enabled",
    disableLocalAuth=True,
)
LAB = _account(
    "aif-lab", "swedencentral", "", publicNetworkAccess="Enabled", disableLocalAuth=False
)

RESOURCES = [
    SHOP,
    LAB,
    demo_resource(
        SUB,
        GROUP,
        "Microsoft.CognitiveServices/accounts/projects",
        "aif-shop/projects/support",
        properties={"endpoints": {"AI Foundry API": ENDPOINT}},
    ),
]


def ago(**delta: float) -> datetime:
    return datetime.now(UTC) - timedelta(**delta)


def iso(**delta: float) -> str:
    return ago(**delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(**delta: float) -> int:
    return int(ago(**delta).timestamp())


def in_days(days: int) -> str:
    return (datetime.now(UTC) + timedelta(days=days)).strftime("%Y-%m-%dT00:00:00Z")


# ---- management plane ------------------------------------------------------


def deployment(
    name: str, model: str, version: str, capacity: int, policy: str, upgrade: str = ""
) -> dict:
    return {
        "name": name,
        "sku": {"name": "GlobalStandard", "capacity": capacity},
        "properties": {
            "model": {"format": "OpenAI", "name": model, "version": version},
            "provisioningState": "Succeeded",
            "raiPolicyName": policy,
            "versionUpgradeOption": upgrade or "OnceNewDefaultVersionAvailable",
        },
    }


def catalogue(name: str, version: str, retires_in: int) -> dict:
    return {
        "name": name,
        "format": "OpenAI",
        "version": version,
        "lifecycleStatus": "GenerallyAvailable",
        "deprecation": {"inference": in_days(retires_in)},
    }


def policy(name: str, kind: str, blocking: bool = True) -> dict:
    filters = [
        {
            "name": category,
            "source": source,
            "enabled": True,
            "blocking": blocking,
            "severityThreshold": "Medium",
        }
        for source in ("Prompt", "Completion")
        for category in ("Hate", "Sexual", "Violence", "Selfharm")
    ]
    return {
        "name": name,
        "properties": {"type": kind, "mode": "Default", "contentFilters": filters},
    }


def project_row(account: str, name: str, display: str, default: bool = False) -> dict:
    return {
        "id": f"{RG_ID}/providers/Microsoft.CognitiveServices/accounts/{account}/projects/{name}",
        "name": f"{account}/{name}",
        "location": "westeurope",
        "properties": {
            "displayName": display,
            "isDefault": default,
            "provisioningState": "Succeeded",
            "endpoints": {
                "AI Foundry API": f"https://{account}.services.ai.azure.com/api/projects/{name}"
            },
        },
    }


def account_lists() -> dict[str, dict[str, list[dict]]]:
    """Child collections of each account, keyed by lower-case account name."""
    default = policy("Microsoft.DefaultV2", "SystemManaged")
    shared = {
        "defenderForAISettings": [{"name": "Default", "properties": {"state": "Enabled"}}],
        "privateEndpointConnections": [],
        "capabilityHosts": [],
        "connections": [
            {
                "name": "search",
                "properties": {
                    "category": "CognitiveSearch",
                    "authType": "AAD",
                    "target": "https://srch-shop.search.windows.net",
                },
            }
        ],
    }
    return {
        "aif-shop": {
            **shared,
            "deployments": [
                deployment("chat", "gpt-5-mini", "2025-08-07", 250, "support-strict"),
                deployment("embed", "text-embedding-3-large", "1", 120, "Microsoft.DefaultV2"),
                deployment("reason", "gpt-5", "2025-08-07", 80, "Microsoft.DefaultV2"),
            ],
            "models": [
                catalogue("gpt-5-mini", "2025-08-07", 410),
                catalogue("text-embedding-3-large", "1", 500),
                catalogue("gpt-5", "2025-08-07", 74),
            ],
            "raiPolicies": [default, policy("support-strict", "UserManaged")],
            "raiBlocklists": [
                {"name": "competitors", "properties": {"description": "Names not to mention"}}
            ],
            "raiBlocklists/competitors/raiBlocklistItems": [
                {"name": "term-1", "properties": {"pattern": "Fabrikam", "isRegex": False}}
            ],
            "projects": [project_row("aif-shop", "support", "Support", True)],
        },
        "aif-lab": {
            **shared,
            "connections": [],
            "deployments": [
                deployment(
                    "legacy-chat", "gpt-4o-mini", "2024-07-18", 30, "relaxed", "NoAutoUpgrade"
                )
            ],
            "models": [catalogue("gpt-4o-mini", "2024-07-18", 21)],
            "raiPolicies": [default, policy("relaxed", "UserManaged", blocking=False)],
            "raiBlocklists": [],
            "projects": [],
        },
    }


USAGES = [
    {"name": {"value": "OpenAI.GlobalStandard.gpt-5-mini"}, "currentValue": 250, "limit": 1000},
    {"name": {"value": "OpenAI.GlobalStandard.gpt-5"}, "currentValue": 85, "limit": 100},
    {
        "name": {"value": "OpenAI.GlobalStandard.text-embedding-3-large"},
        "currentValue": 120,
        "limit": 350,
    },
]


def budgets() -> dict[str, list[dict]]:
    """Budgets by lower-case scope."""

    def budget(name: str, amount: float, spent: float, filtered: str = "") -> dict:
        properties: dict[str, Any] = {
            "category": "Cost",
            "amount": amount,
            "timeGrain": "Monthly",
            "timePeriod": {"startDate": "2026-01-01T00:00:00Z"},
            "currentSpend": {"amount": spent, "unit": "EUR"},
            "notifications": {
                f"actual_{t}": {
                    "enabled": True,
                    "operator": "GreaterThan",
                    "threshold": t,
                    "contactEmails": ["oncall@example.com"],
                }
                for t in (50, 80, 100)
            },
        }
        if filtered:
            properties["filter"] = {
                "dimensions": {"name": "ResourceId", "operator": "In", "values": [filtered]}
            }
        return {"name": name, "eTag": '"1"', "properties": properties}

    day = datetime.now(UTC).day
    return {
        RG_ID.lower(): [budget("aif-shop-monthly", 600, round(19.4 * day, 2), SHOP["id"])],
        f"/subscriptions/{SUB}".lower(): [budget("apps-production", 5000, round(96 * day, 2))],
    }


ALERT_RULES = [
    {
        "name": "aif-shop-availability",
        "properties": {
            "enabled": True,
            "scopes": [SHOP["id"]],
            "actions": [{"actionGroupId": ACTION_GROUP}],
        },
    }
]
DIAGNOSTICS = {
    "aif-shop": [{"name": "to-workspace", "properties": {"workspaceId": WORKSPACE_ID}}],
    "aif-lab": [],
}

METERS = {
    "aif-shop": (
        ("gpt-5 Inp glbl Tokens", 7.9),
        ("gpt-5 Outp glbl Tokens", 6.3),
        ("gpt-5-mini Inp glbl Tokens", 2.6),
        ("gpt-5-mini Outp glbl Tokens", 2.1),
        ("text-embedding-3-large Tokens", 0.5),
    ),
    "aif-lab": (("gpt-4o-mini Inp Tokens", 1.9), ("gpt-4o-mini Outp Tokens", 1.2)),
}


def cost_rows(body: dict) -> dict:
    """Daily rows since the start of last month, in the shape of the query API."""
    dataset = body["dataset"]
    group = dataset["grouping"][0]["name"]
    wanted = [v.lower() for v in dataset["filter"]["dimensions"]["values"]]
    start = datetime.fromisoformat(body["timePeriod"]["from"].replace("Z", "+00:00"))
    now = datetime.now(UTC)
    rows = []
    for name, meters in METERS.items():
        resource = (SHOP if name == "aif-shop" else LAB)["id"]
        if resource.lower() not in wanted:
            continue
        day = start
        while day <= now:
            wave = 0.75 + ((day.day * 7) % 11) / 20
            stamp = int(day.strftime("%Y%m%d"))
            if group == "ResourceId":
                total = sum(c for _, c in meters) * wave
                rows.append([round(total, 4), stamp, resource.lower(), "EUR"])
            else:
                rows += [[round(c * wave, 4), stamp, meter, "EUR"] for meter, c in meters]
            day += timedelta(days=1)
    names = ("Cost", "UsageDate", group, "Currency")
    return {"properties": {"columns": [{"name": n} for n in names], "rows": rows}}


# ---- telemetry -------------------------------------------------------------


def runs() -> list[dict]:
    """Forty agent runs over the last day, some failing or slow."""
    found = []
    for index in range(40):
        agent = "refunds" if index % 3 == 0 else "triage"
        failed = agent == "refunds" and index in (0, 9) or index == 20
        slow = agent == "refunds" and index % 6 == 0
        found.append(
            {
                "operation_Id": f"{index:02d}f3a9c1d4b7e80215ac6e9d1f4b7c20",
                "start": iso(minutes=14 + index * 34),
                "ms": 14_200 + index * 20 if slow else 1_150 + (index * 173) % 3_900,
                "errors": 1 if failed else 0,
                "agent": agent,
                "tokens": 1_400 + (index * 389) % 6_100,
                "spans": 4,
            }
        )
    return found


def spans(operation: str) -> list[list]:
    run = next((r for r in runs() if r["operation_Id"] == operation), runs()[0])
    total, failed = run["ms"], bool(run["errors"])
    begin = datetime.fromisoformat(run["start"].replace("Z", "+00:00"))

    def span(sid: str, parent: str, name: str, at: float, share: float, ok: bool, extra: dict):
        stamp = begin + timedelta(milliseconds=total * at)
        return [
            stamp.isoformat(),
            sid,
            parent,
            name,
            round(total * share),
            "True" if ok else "False",
            "0" if ok else "500",
            json.dumps(extra),
        ]

    agent = run["agent"]
    chat = {
        "gen_ai.operation.name": "chat",
        "gen_ai.request.model": "gpt-5-mini",
        "gen_ai.usage.input_tokens": run["tokens"] * 3 // 8,
        "gen_ai.usage.output_tokens": run["tokens"] // 8,
        "gen_ai.input.messages": json.dumps(
            [{"role": "user", "content": "Where is my refund for order 1042?"}]
        ),
        "gen_ai.output.messages": json.dumps(
            [{"role": "assistant", "content": "I will check the order."}]
        ),
    }
    tool = {
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": "lookup_order",
        "gen_ai.tool.call.arguments": '{"order": 1042}',
    }
    if failed:
        tool["error.type"] = "TimeoutError"
    return [
        span(
            "a1",
            operation,
            f"invoke_agent {agent}",
            0,
            1,
            not failed,
            {
                "gen_ai.operation.name": "invoke_agent",
                "gen_ai.agent.name": agent,
                "gen_ai.conversation.id": "conv_demo_1042",
            },
        ),
        span("b1", "a1", "chat gpt-5-mini", 0.02, 0.22, True, chat),
        span("c1", "a1", "execute_tool lookup_order", 0.26, 0.5, not failed, tool),
        span("d1", "a1", "chat gpt-5-mini", 0.78, 0.2, True, chat),
    ]


# ---- project (data plane) --------------------------------------------------


def agent(name: str, version: str, kind: str, state: str = "enabled", **extra: Any) -> dict:
    return {
        "name": name,
        "state": state,
        "versions": {"latest": {"version": version, "definition": {"kind": kind}}},
        **extra,
    }


def prompt_version(name: str, version: str, instructions: str, change: str, days: int) -> dict:
    return {
        "name": name,
        "version": version,
        "status": "active",
        "description": change,
        "created_at": epoch(days=days),
        "definition": {
            "kind": "prompt",
            "model": "chat",
            "instructions": instructions,
            "tools": [{"type": "azure_ai_search", "index": "products"}],
        },
    }


def hosted_version(version: str, change: str, days: int) -> dict:
    return {
        "name": "refunds",
        "version": version,
        "status": "active",
        "description": change,
        "created_at": epoch(days=days),
        "definition": {
            "kind": "hosted",
            "cpu": "1",
            "memory": "2Gi",
            "container_configuration": {"image": f"acrshop.azurecr.io/refunds:{version}"},
            "protocol_versions": [{"protocol": "responses", "version": "1.0.0"}],
            "environment_variables": {"ORDERS_URL": "https://orders.example.com"},
        },
    }


def session(sid: str, state: str, hours: float) -> dict:
    return {
        "agent_session_id": sid,
        "status": state,
        "version_indicator": {"type": "version_ref", "agent_version": "2"},
        "created_at": epoch(hours=hours + 2),
        "last_accessed_at": epoch(hours=hours),
        "expires_at": epoch(days=-29),
    }


def eval_run(rid: str, name: str, days: float, passed: int, total: int, target: str) -> dict:
    failed = total - passed
    return {
        "id": rid,
        "name": name,
        "status": "completed",
        "created_at": epoch(days=days),
        "result_counts": {"passed": passed, "failed": failed, "errored": 0, "total": total},
        "per_testing_criteria_results": [
            {"testing_criteria": "task_adherence", "passed": passed, "failed": failed},
            {"testing_criteria": "coherence", "passed": total - 1, "failed": 1},
        ],
        "data_source": {
            "type": "azure_ai_target_completions",
            "source": {"type": "file_id", "id": "file-golden"},
            "target": {"type": "azure_ai_agent", "name": target},
        },
    }


def output_item(index: int, question: str, ok: bool, reason: str) -> dict:
    return {
        "id": f"item-{index}",
        "status": "completed",
        "datasource_item": {"query": question},
        "results": [
            {"name": "task_adherence", "passed": ok, "score": 5 if ok else 2, "reason": reason},
            {"name": "coherence", "passed": True, "score": 5, "reason": "Clear and ordered."},
        ],
        "sample": {"output": [{"role": "assistant", "content": "Your refund is on its way."}]},
    }


def insight(iid: str, level: str, state: str, title: str, text: str, traces: int) -> dict:
    ids = [r["operation_Id"] for r in runs() if r["errors"]]
    return {
        "id": iid,
        "severity": level,
        "status": state,
        "title": title,
        "description": text,
        "category": "tool_use" if level == "high" else "quality",
        "agent_version": "2",
        "trace_count": traces,
        "created_at": epoch(days=3),
        "updated_at": epoch(hours=5),
        "details": {
            "recommended_actions": {
                "proposed_fix": {
                    "text": "Retry the order lookup once and tell the customer if it still fails.",
                    "changes": [
                        {
                            "path": "instructions",
                            "diff": "  Check the order before you answer.\n"
                            "+ If lookup_order times out, retry once.\n"
                            "+ If it fails again, say so. Do not guess the refund date.",
                        }
                    ],
                }
            },
            "highlighted_traces": [
                {"trace_id": i, "summary": "lookup_order timed out, the agent guessed a date"}
                for i in ids[:2]
            ],
            "linked_traces": [{"trace_id": i} for i in ids],
        },
    }


def project_data() -> dict[str, list[dict]]:
    """Every project collection, keyed by its path under the project endpoint."""
    triage = "Sort the customer's request and answer, or hand it to the right team."
    refund_runs = [
        eval_run("run-7", "nightly refunds v2", 0.4, 42, 50, "refunds"),
        eval_run("run-6", "nightly refunds v2", 1.4, 47, 50, "refunds"),
        eval_run("run-5", "release refunds v1", 6, 45, 50, "refunds"),
    ]
    return {
        "agents": [
            agent("triage", "4", "prompt"),
            agent(
                "refunds",
                "2",
                "hosted",
                agent_endpoint={
                    "version_selector": {
                        "version_selection_rules": [
                            {"agent_version": "2", "traffic_percentage": 90},
                            {"agent_version": "1", "traffic_percentage": 10},
                        ]
                    }
                },
            ),
            agent("faq-draft", "1", "prompt", "disabled"),
        ],
        "agents/triage/versions": [
            prompt_version("triage", "4", triage, "Shorter hand-over notes", 2),
            prompt_version("triage", "3", triage, "Add the search tool", 20),
        ],
        "agents/faq-draft/versions": [
            prompt_version("faq-draft", "1", "Answer from the FAQ.", "First draft", 40)
        ],
        "agents/refunds/versions": [
            hosted_version("2", "Parallel tool calls", 3),
            hosted_version("1", "First release", 30),
        ],
        "agents/refunds/endpoint/sessions": [
            session("sess-7c2a", "active", 0.2),
            session("sess-1f90", "idle", 6),
            session("sess-d481", "failed", 2),
        ],
        "agents/refunds/endpoint/sessions/sess-7c2a/files": [
            {"name": "order-1042.json", "size": 2_480, "modified_time": epoch(minutes=14)},
            {"name": "attachments", "is_directory": True, "modified_time": epoch(hours=1)},
        ],
        "connections": [
            {"name": "search", "type": "CognitiveSearch", "authType": "AAD"},
            {"name": "appi", "type": "AppInsights", "target": APPI_ID},
        ],
        "deployments": [
            {"name": "chat", "type": "ModelDeployment", "modelName": "gpt-5-mini"},
            {"name": "reason", "type": "ModelDeployment", "modelName": "gpt-5"},
            {"name": "embed", "type": "ModelDeployment", "modelName": "text-embedding-3-large"},
        ],
        "evals": [
            {
                "id": "eval-1",
                "name": "refund-quality",
                "data_source_config": {"type": "custom"},
                "testing_criteria": [{"name": "task_adherence"}, {"name": "coherence"}],
            },
            {
                "id": "eval-2",
                "name": "live-responses",
                "data_source_config": {"type": "azure_ai_source", "scenario": "responses"},
                "testing_criteria": [{"name": "coherence"}],
            },
        ],
        "evals/eval-1/runs": refund_runs,
        "evals/eval-2/runs": [],
        "evals/eval-1/runs/run-7/output_items": [
            output_item(1, "Where is my refund for order 1042?", False, "Guessed a refund date."),
            output_item(2, "Can I return opened headphones?", True, "Followed the policy."),
            output_item(3, "Refund to a different card?", False, "Promised what policy forbids."),
            output_item(4, "How long do refunds take?", True, "Correct and complete."),
        ],
        "evaluationrules": [
            {
                "id": "triage-live",
                "displayName": "Triage, live responses",
                "enabled": True,
                "filter": {"agentName": "triage"},
                "action": {
                    "type": "continuousEvaluation",
                    "evalId": "eval-2",
                    "samplingRate": 10,
                    "maxHourlyRuns": 20,
                },
                "eventType": "responseCompleted",
            }
        ],
        "schedules": [
            {
                "id": "nightly-refunds",
                "displayName": "Nightly refunds",
                "enabled": True,
                "task": {"type": "Evaluation", "evalId": "eval-1"},
                "trigger": {
                    "type": "Recurrence",
                    "interval": 1,
                    "schedule": {"type": "Daily", "hours": [2]},
                },
            }
        ],
        "schedules/nightly-refunds/runs": [
            {"id": "s2", "success": True, "triggerTime": iso(hours=10)},
            {"id": "s1", "success": False, "triggerTime": iso(hours=34), "error": "429 from judge"},
        ],
        "routines": [
            {
                "name": "weekly-summary",
                "enabled": False,
                "action": {"type": "invoke_agent_responses_api"},
                "triggers": {"weekly": {"type": "schedule", "cron_expression": "0 7 * * 1"}},
            }
        ],
        "routines/weekly-summary/runs": [
            {"id": "rr1", "status": "completed", "triggered_at": iso(days=8)}
        ],
        "agent_insight_monitors": [
            {
                "id": "mon-refunds",
                "agent_name": "refunds",
                "enabled": True,
                "model_deployment_name": "reason",
                "run_interval_hours": 24,
                "next_scheduled_run_at": epoch(hours=-9),
                "estimated_cost": {"amount": 0.84, "currency": "USD"},
            }
        ],
        "agent_insight_monitors/mon-refunds/insights": [
            insight(
                "ins-1",
                "high",
                "active",
                "Order lookup times out and the agent guesses",
                "When lookup_order fails, the agent states a refund date it cannot know.",
                11,
            ),
            insight(
                "ins-2",
                "medium",
                "active",
                "Policy is quoted at too great a length",
                "Answers repeat the whole returns policy.",
                23,
            ),
            insight("ins-3", "low", "resolved", "Greeting repeats", "Fixed in version 2.", 4),
        ],
        "agent_insight_monitors/mon-refunds/runs": [
            {
                "id": "mrun-2",
                "status": "completed",
                "created_at": epoch(hours=15),
                "trigger": "scheduled",
                "result": {
                    "traces_analyzed": 312,
                    "insights_created": 1,
                    "insights_reopened": 0,
                    "token_usage": {"total_tokens": 184_220},
                },
            }
        ],
        "data_generation_jobs": [
            {
                "id": "job-1",
                "name": "refund-edge-cases",
                "status": "succeeded",
                "created_at": epoch(days=4),
                "finished_at": epoch(days=4, hours=-0.2),
                "sources": [{"type": "traces", "agent_name": "refunds"}],
                "generation_configuration": {"type": "traces", "max_samples": 50},
                "result": {"generated_samples": 48},
            }
        ],
        "datasets": [{"name": "golden-questions", "type": "uri_file", "version": "2"}],
        "datasets/golden-questions/versions": [
            {"version": "2", "id": "file-golden", "description": "50 reviewed questions"},
            {"version": "1", "id": "file-golden-1", "description": "First set"},
        ],
        "evaluators": [
            {
                "name": f"builtin.{name}",
                "evaluator_type": "builtin",
                "categories": [category],
                "version": "1",
            }
            for name, category in (
                ("task_adherence", "agents"),
                ("intent_resolution", "agents"),
                ("tool_call_accuracy", "agents"),
                ("coherence", "quality"),
                ("groundedness", "quality"),
                ("violence", "safety"),
            )
        ],
        "redTeams/runs": [
            {
                "id": "rt-1",
                "displayName": "pre-release scan",
                "status": "completed",
                "numTurns": 1,
                "riskCategories": ["Violence", "HateUnfairness"],
                "attackStrategies": ["easy", "jailbreak"],
                "target": {"type": "AzureOpenAIModel", "modelDeploymentName": "chat"},
            }
        ],
        "insights": [
            {
                "id": "cl-1",
                "displayName": "failures of nightly refunds",
                "state": "Succeeded",
                "request": {"type": "EvaluationRunClusterInsight"},
                "metadata": {"createdAt": iso(hours=8)},
                "result": {
                    "summary": {"sampleCount": 8, "uniqueClusterCount": 2},
                    "clusters": [
                        {
                            "label": "Invented refund dates",
                            "weight": 5,
                            "description": "The agent answered without data from the tool.",
                            "suggestionTitle": "Require the tool result",
                            "suggestion": "Tell the agent to say when the lookup failed.",
                        },
                        {
                            "label": "Out of policy promises",
                            "weight": 3,
                            "description": "Offers that the returns policy does not allow.",
                            "suggestionTitle": "Ground on the policy",
                            "suggestion": "Add the policy index as a tool.",
                        },
                    ],
                },
            }
        ],
        "agent_optimization_jobs": [
            {
                "id": "opt-1",
                "display_name": "triage-tighten",
                "status": "completed",
                "created_at": epoch(days=2),
                "target_configuration": {"name": "triage"},
            }
        ],
        "agent_optimization_jobs/opt-1/candidates": [
            {
                "candidate_id": "cand-b",
                "name": "shorter instructions",
                "status": "completed",
                "rationale": "Same pass rate with fewer tokens.",
                "evaluation": {"score": 0.93, "avg_tokens": 1_210, "avg_latency_ms": 1_480},
            },
            {
                "candidate_id": "cand-a",
                "name": "baseline",
                "status": "completed",
                "evaluation": {"score": 0.88, "avg_tokens": 1_900, "avg_latency_ms": 1_900},
            },
        ],
        "toolboxes": [{"name": "support-tools", "default_version": "3"}],
        "skills": [{"name": "refund-policy", "default_version": "1"}],
        "memory_stores": [{"name": "customers", "definition": {"kind": "default"}}],
        "indexes": [{"name": "products", "type": "AzureSearch", "version": "1"}],
        "files": [{"id": "file-golden", "filename": "golden.jsonl", "purpose": "evals"}],
        "vector_stores": [{"id": "vs-1", "name": "faq", "status": "completed"}],
        "models": [],
        "fine_tuning/jobs": [{"id": "ftjob-1", "model": "gpt-5-mini", "status": "running"}],
        "batches": [],
    }


LOG = (
    ("stdout", "Server listening on :8088"),
    ("stdout", "POST /responses conversation=conv_demo_1042"),
    ("stdout", "tool lookup_order order=1042"),
    ("stderr", "WARNING lookup_order slow: 9.8 s"),
    ("stderr", "ERROR lookup_order failed: TimeoutError"),
    ("stdout", "response completed in 14.2 s"),
)


def log_lines() -> list[str]:
    found = []
    for index, (stream, message) in enumerate(LOG):
        event = {"timestamp": iso(seconds=60 - index * 7), "stream": stream, "message": message}
        found += ["event: log", f"data: {json.dumps(event)}", ""]
    return found
