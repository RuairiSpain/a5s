"""The go-live scorecard for an account, and the fixes it can apply."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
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
    StatsView,
    TableView,
    View,
)
from azpane.helpers import dig

from .common import (
    ARM_API,
    EVALUATIONS,
    MONITORS,
    Project,
    arm_change,
    document,
    endpoint_of,
    optional,
    seg,
)
from .controls import create as create_control
from .controls import day_of, form, limits, list_controls
from .cost import budget_fields, budgets_of, create_budget, today, used

DIAGNOSTICS_API = "2021-05-01-preview"
ALERTS_API = "2018-03-01"
RETIRE_BAD_DAYS = 30
RETIRE_WARN_DAYS = 90
ORDER = {"bad": 0, "warn": 1, "dim": 2, "ok": 3}
RESULT = {"ok": "pass", "warn": "warn", "bad": "FAIL", "dim": "unknown"}


@dataclass
class Check:
    id: str
    area: str
    name: str
    tone: str  # ok, warn, bad, or dim when it could not be checked
    detail: str
    advice: str = ""
    open: Callable[[], Awaitable[View]] | None = None

    @property
    def mark(self) -> Mark:
        return Mark(RESULT[self.tone], self.tone)


def unknown(check_id: str, area: str, name: str, problem: str) -> Check:
    return Check(check_id, area, name, "dim", f"Could not check: {problem}")


# ---- model retirement ------------------------------------------------------


def retirement_of(catalogue: list[dict], deployment: dict) -> date | None:
    model = dig(deployment, "properties.model") or {}
    for entry in catalogue:
        item = entry.get("model") or entry
        if item.get("name") != model.get("name") or item.get("version") != model.get("version"):
            continue
        value = dig(item, "deprecation.inference")
        if value:
            try:
                return date.fromisoformat(str(value)[:10])
            except ValueError:
                return None
    return None


async def deployments_with_retirement(ctx: Context, account_id: str) -> list[dict]:
    """Deployments, each with _retires (a date or None) and _days left."""
    deployments = await ctx.arm_get_all(f"{account_id}/deployments", ARM_API)
    catalogue, problem = await optional(ctx.arm_get_all(f"{account_id}/models", ARM_API), [])
    result = []
    for item in deployments:
        retires = retirement_of(catalogue, item)
        days = (retires - today()).days if retires else None
        result.append({**item, "_retires": retires, "_days": days, "_unknown": bool(problem)})
    return result


def retirement_mark(deployment: dict) -> Mark:
    retires, days = deployment.get("_retires"), deployment.get("_days")
    if retires is None:
        return Mark("unknown" if deployment.get("_unknown") else "no date", "dim")
    tone = "bad" if days <= RETIRE_BAD_DAYS else "warn" if days <= RETIRE_WARN_DAYS else "ok"
    return Mark(f"{retires.isoformat()} ({days} days)", tone)


# ---- individual checks -----------------------------------------------------


def settings_checks(account: dict) -> list[Check]:
    props = account.get("properties") or {}
    public = str(props.get("publicNetworkAccess", "Enabled"))
    deny = dig(props, "networkAcls.defaultAction") == "Deny"
    private = public.lower() == "disabled"
    local = props.get("disableLocalAuth") is True
    identity = dig(account, "identity.type")
    return [
        Check(
            "network",
            "Security",
            "Public network access is closed or restricted",
            "ok" if private or deny else "warn",
            "Disabled"
            if private
            else "Enabled, default action Deny"
            if deny
            else "Open to all networks",
            "Use private endpoints, or set the default action to Deny with allowed ranges. "
            "Add the private endpoint before you disable public access.",
        ),
        Check(
            "localauth",
            "Security",
            "Key authentication is disabled",
            "ok" if local else "bad",
            "Entra ID only" if local else "API keys are accepted",
            "Move every client to Entra ID, then disable local authentication.",
        ),
        Check(
            "identity",
            "Security",
            "The account has a managed identity",
            "ok" if identity and identity != "None" else "warn",
            str(identity or "None"),
            "Turn on a managed identity so connections do not need secrets.",
        ),
    ]


def deployment_checks(deployments: list[dict], policies: list[dict]) -> list[Check]:
    if not deployments:
        return [Check("deployments", "Models", "Model deployments", "warn", "None found")]
    failed = [
        d["name"]
        for d in deployments
        if dig(d, "properties.provisioningState") not in ("", "Succeeded")
    ]
    soon = sorted(
        (d for d in deployments if d.get("_days") is not None and d["_days"] <= RETIRE_WARN_DAYS),
        key=lambda d: d["_days"],
    )
    worst = "ok"
    if soon:
        worst = "bad" if soon[0]["_days"] <= RETIRE_BAD_DAYS else "warn"
    elif all(d.get("_unknown") for d in deployments):
        worst = "dim"
    manual = [
        d["name"]
        for d in deployments
        if dig(d, "properties.versionUpgradeOption") == "NoAutoUpgrade"
    ]
    weak = {
        p.get("name")
        for p in policies
        if any(
            f.get("enabled") is False or f.get("blocking") is False
            for f in dig(p, "properties.contentFilters") or []
        )
    }
    unfiltered = [
        d["name"] for d in deployments if "nil" in str(dig(d, "properties.raiPolicyName")).lower()
    ]
    relaxed = [d["name"] for d in deployments if dig(d, "properties.raiPolicyName") in weak]
    return [
        Check(
            "deployments",
            "Models",
            "Deployments are healthy",
            "bad" if failed else "ok",
            f"Not succeeded: {', '.join(failed)}" if failed else f"{len(deployments)} succeeded",
        ),
        Check(
            "retirement",
            "Models",
            "No model retires within 90 days",
            worst,
            ", ".join(f"{d['name']} on {d['_retires']}" for d in soon)
            or ("Retirement dates unavailable" if worst == "dim" else "None within 90 days"),
            "Deploy the replacement model, evaluate it, then move traffic.",
        ),
        Check(
            "upgrade",
            "Models",
            "Version upgrades are not blocked",
            "warn" if manual else "ok",
            f"No automatic upgrade: {', '.join(manual)}" if manual else "Upgrades allowed",
            "A pinned model stops answering when it retires. Plan the move.",
        ),
        Check(
            "filters",
            "Safety",
            "Content filters are on and blocking",
            "bad" if unfiltered else "warn" if relaxed else "ok",
            f"No filter: {', '.join(unfiltered)}"
            if unfiltered
            else f"Some filters off or not blocking: {', '.join(relaxed)}"
            if relaxed
            else "All deployments filtered",
            "Review the policy on the Guardrails tab and assign it on the Models tab.",
        ),
    ]


def quota_check(usages: list[dict]) -> Check:
    busy = []
    for item in usages:
        limit = item.get("limit") or 0
        share = (item.get("currentValue") or 0) / limit if limit else 0
        if share >= 0.8:
            name = dig(item, "name.localizedValue") or dig(item, "name.value")
            busy.append((share, str(name)))
    busy.sort(reverse=True)
    tone = "ok" if not busy else "bad" if busy[0][0] >= 0.95 else "warn"
    return Check(
        "quota",
        "Capacity",
        "Quota has headroom",
        tone,
        ", ".join(f"{name} at {share:.0%}" for share, name in busy[:4]) or "All below 80%",
        "Request more quota, use another region or add a spillover deployment.",
    )


async def project_checks(ctx: Context, item: dict) -> list[Check]:
    name = str(item.get("name", "")).split("/")[-1]
    endpoint = endpoint_of(item)
    if not endpoint:
        return []
    project = Project(ctx, endpoint, str(item.get("id", "")))
    (connections, c_problem), (rules, r_problem), (monitors, m_problem) = await asyncio.gather(
        optional(project.list("/connections")),
        optional(project.list("/evaluationrules", EVALUATIONS)),
        optional(project.list("/agent_insight_monitors", MONITORS)),
    )
    area = f"Project {name}"
    checks = []
    if connections is None:
        checks.append(unknown(f"traces:{name}", area, "Tracing", c_problem))
    else:
        linked = any(str(c.get("type", "")).lower() == "appinsights" for c in connections)
        checks.append(
            Check(
                f"traces:{name}",
                area,
                "Application Insights is connected",
                "ok" if linked else "bad",
                "Connected" if linked else "No traces or run metrics",
                "Connect Application Insights in the Foundry portal.",
            )
        )
    if rules is None:
        checks.append(unknown(f"continuous:{name}", area, "Continuous evaluation", r_problem))
    else:
        on = [r for r in rules if r.get("enabled")]
        checks.append(
            Check(
                f"continuous:{name}",
                area,
                "Continuous evaluation is on",
                "ok" if on else "warn",
                f"{len(on)} enabled rule(s)" if on else "No enabled rule",
                "On the project's Evaluate tab, select an evaluation and press c.",
            )
        )
    if monitors is None:
        checks.append(unknown(f"monitor:{name}", area, "Insight monitor", m_problem))
    else:
        suspended = [m for m in monitors if m.get("suspension")]
        on = [m for m in monitors if m.get("enabled")]
        checks.append(
            Check(
                f"monitor:{name}",
                area,
                "An insight monitor is running (preview)",
                "bad" if suspended else "ok" if on else "warn",
                f"{len(suspended)} suspended"
                if suspended
                else f"{len(on)} enabled"
                if on
                else "None enabled",
                "On the project's Monitor tab, press n or fix the suspension.",
            )
        )
    return checks


async def assess(ctx: Context, resource: Resource) -> tuple[dict, list[Check]]:
    """Every check for one account. A refused read makes its check unknown."""
    base = resource.id
    account = await ctx.arm_get(base, ARM_API)
    subscription = f"/subscriptions/{resource.subscription_id}"
    results = await asyncio.gather(
        optional(deployments_with_retirement(ctx, base)),
        optional(ctx.arm_get_all(f"{base}/raiPolicies", ARM_API)),
        optional(
            ctx.arm_get_all(
                f"{base}/providers/Microsoft.Insights/diagnosticSettings", DIAGNOSTICS_API
            )
        ),
        optional(
            ctx.arm_get_all(f"{subscription}/providers/Microsoft.Insights/metricAlerts", ALERTS_API)
        ),
        optional(
            ctx.arm_get_all(
                f"{subscription}/providers/Microsoft.CognitiveServices/locations/"
                f"{seg(resource.location)}/usages",
                ARM_API,
            )
        ),
        optional(ctx.arm_get_all(f"{base}/projects", ARM_API)),
        optional(list_controls(ctx, base)),
    )
    deployments, policies, diagnostics, alerts, usages, projects, controls = results
    checks = settings_checks(account)

    settings, problem = diagnostics
    if settings is None:
        checks.append(unknown("diagnostics", "Operations", "Diagnostic settings", problem))
    else:
        checks.append(
            Check(
                "diagnostics",
                "Operations",
                "Logs and metrics are exported",
                "ok" if settings else "bad",
                ", ".join(str(s.get("name")) for s in settings) or "No diagnostic setting",
                "Send logs to a Log Analytics workspace.",
            )
        )
    rules, problem = alerts
    if rules is None:
        checks.append(unknown("alerts", "Operations", "Metric alerts", problem))
    else:
        mine = [
            a
            for a in rules
            if base.lower() in [str(s).lower() for s in dig(a, "properties.scopes") or []]
            and dig(a, "properties.enabled") is not False
        ]
        silent = [a for a in mine if not dig(a, "properties.actions")]
        checks.append(
            Check(
                "alerts",
                "Operations",
                "Alerts watch this account",
                "bad" if not mine else "warn" if len(silent) == len(mine) else "ok",
                f"{len(mine)} alert rule(s)" + (f", {len(silent)} notify nobody" if silent else "")
                if mine
                else "No metric alert has this account in scope",
                "Alert on availability, throttling, latency and token volume.",
            )
        )
    try:
        budgets = await budgets_of(ctx, resource)
    except PluginError as exc:
        checks.append(unknown("budget", "Cost", "Budget", str(exc).split("\n")[0]))
    else:
        over = [b for b in budgets if (used(b) or 0) >= 1]
        silent = budgets and not any(dig(b, "properties.notifications") for b in budgets)
        checks.append(
            Check(
                "budget",
                "Cost",
                "A budget with alerts covers this account",
                "bad" if over else "warn" if not budgets or silent else "ok",
                f"Over budget: {', '.join(b['name'] for b in over)}"
                if over
                else "No budget"
                if not budgets
                else "Budgets have no alerts"
                if silent
                else f"{len(budgets)} budget(s)",
                "Create a budget with alerts on the Cost tab, or press f here.",
            )
        )
    listed_controls, problem = controls
    checks.append(
        control_check(listed_controls)
        if listed_controls is not None
        else unknown("costcontrol", "Cost", "Cost controls", problem)
    )
    found, problem = deployments
    if found is None:
        checks.append(unknown("deployments", "Models", "Deployments", problem))
    else:
        checks.extend(deployment_checks(found, policies[0] or []))
    values, problem = usages
    checks.append(
        quota_check(values)
        if values is not None
        else unknown("quota", "Capacity", "Quota", problem)
    )
    listed, problem = projects
    if listed is None:
        checks.append(unknown("projects", "Projects", "Projects", problem))
    else:
        for group in await asyncio.gather(*(project_checks(ctx, p) for p in listed[:10])):
            checks.extend(group)
    checks.sort(key=lambda c: ORDER[c.tone])
    return account, checks


def control_check(controls: list[dict]) -> Check:
    """Whether something would stop runaway spend, and for how much longer."""
    now = today()
    blocking = []
    for item in controls:
        props = item.get("properties") or {}
        end = day_of(dig(props, "timePeriod.endDate"))
        start = day_of(dig(props, "timePeriod.startDate"))
        if limits(props)[1] and end and end > now and (not start or start <= now):
            blocking.append((str(item.get("name")), (end - now).days))
    ending = [name for name, days in blocking if days <= 14]
    if not blocking:
        tone, detail = "warn", "No account cost control is blocking"
    elif len(ending) == len(blocking):
        tone, detail = "warn", f"Ends within 14 days: {', '.join(ending)}"
    else:
        tone, detail = "ok", f"{len(blocking)} blocking cost control(s)"
    return Check(
        "costcontrol",
        "Cost",
        "A cost control limits runaway spend",
        tone,
        detail,
        "Create a blocking cost control (preview) on the Controls tab, or press f here.",
    )


def score(checks: list[Check]) -> Mark:
    """Checks passed out of those that could be run."""
    known = [c for c in checks if c.tone != "dim"]
    passed = sum(c.tone == "ok" for c in known)
    tone = "ok"
    if any(c.tone == "bad" for c in known):
        tone = "bad"
    elif passed < len(known):
        tone = "warn"
    elif not known:
        tone = "dim"
    return Mark(f"{passed}/{len(known)}", tone)


# ---- fixes -----------------------------------------------------------------

# label -> metric, operator, aggregation, default threshold, dimension filter
ALERTS: dict[str, tuple[str, str, str, float, tuple[str, str] | None]] = {
    "Availability below (percent)": (
        "ModelAvailabilityRate",
        "LessThan",
        "Average",
        99,
        None,
    ),
    "Throttled requests above (429)": (
        "ModelRequests",
        "GreaterThan",
        "Total",
        10,
        ("StatusCode", "429"),
    ),
    "Time to response above (ms)": (
        "AzureOpenAITimeToResponse",
        "GreaterThan",
        "Average",
        10000,
        None,
    ),
    "Tokens above (per window)": ("TokenTransaction", "GreaterThan", "Total", 1000000, None),
}


def alert_change(resource: Resource, v: dict) -> Change:
    metric, operator, aggregation, _, dimension = ALERTS[v["signal"]]
    criterion: dict[str, Any] = {
        "criterionType": "StaticThresholdCriterion",
        "name": "condition",
        "metricNamespace": "Microsoft.CognitiveServices/accounts",
        "metricName": metric,
        "operator": operator,
        "threshold": v["threshold"],
        "timeAggregation": aggregation,
    }
    if dimension:
        criterion["dimensions"] = [
            {"name": dimension[0], "operator": "Include", "values": [dimension[1]]}
        ]
    actions = []
    if v["action_group"]:
        if "/actiongroups/" not in v["action_group"].lower():
            raise PluginError("The action group must be a full resource ID")
        actions = [{"actionGroupId": v["action_group"]}]
    body = {
        "location": "global",
        "properties": {
            "description": f"{v['signal']} {v['threshold']:g}. Created in azpane.",
            "severity": int(v["severity"]),
            "enabled": True,
            "scopes": [resource.id],
            "evaluationFrequency": "PT5M",
            "windowSize": "PT15M",
            "criteria": {
                "odata.type": "Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria",
                "allOf": [criterion],
            },
            "actions": actions,
        },
    }
    path = (
        f"/subscriptions/{resource.subscription_id}/resourceGroups/{resource.resource_group}"
        f"/providers/Microsoft.Insights/metricAlerts/{seg(v['name'])}"
    )
    return arm_change("PUT", path, ALERTS_API, f"Create alert {v['name']}", body)


def diagnostics_change(resource: Resource, v: dict) -> Change:
    workspace = v["workspace"]
    if "/microsoft.operationalinsights/workspaces/" not in workspace.lower():
        raise PluginError("Give the full resource ID of a Log Analytics workspace")
    body = {
        "properties": {
            "workspaceId": workspace,
            "logs": [{"categoryGroup": "allLogs", "enabled": True}],
            "metrics": [{"category": "AllMetrics", "enabled": True}],
        }
    }
    path = f"{resource.id}/providers/Microsoft.Insights/diagnosticSettings/{seg(v['name'])}"
    return arm_change(
        "PUT", path, DIAGNOSTICS_API, f"Export logs and metrics of {resource.name}", body
    )


def account_patch(resource: Resource, summary: str, properties: dict) -> Change:
    return arm_change("PATCH", resource.id, ARM_API, summary, {"properties": properties})


def fix_operations(resource: Resource) -> list[Operation]:
    """One key, f, whose meaning depends on the selected check."""

    def on(check_id: str) -> Callable[[Any], bool]:
        return lambda c: isinstance(c, Check) and c.id == check_id and c.tone in ("bad", "warn")

    def local_auth(_: Any, v: dict) -> Change:
        return account_patch(
            resource, f"Disable key authentication on {resource.name}", {"disableLocalAuth": True}
        )

    def network(_: Any, v: dict) -> Change:
        return account_patch(
            resource,
            f"Set public network access of {resource.name} to {v['access']}",
            {"publicNetworkAccess": v["access"]},
        )

    def alert(_: Any, v: dict) -> Change:
        return alert_change(resource, v)

    def diagnostics(_: Any, v: dict) -> Change:
        return diagnostics_change(resource, v)

    def budget(_: Any, v: dict) -> Change:
        return create_budget(resource, v)

    def control(_: Any, v: dict) -> Change:
        return create_control(resource.id, "", {**v, "category": "Cost"})

    def control_fields(_: Any) -> list[Field]:
        return [Field("name", "Name", default=f"{resource.name}-spend"), *form(None)]

    signals = list(ALERTS)
    return [
        Operation(
            "f",
            "Fix",
            local_auth,
            when=on("localauth"),
            confirm_name=lambda _: resource.name,
            warning="Every client that uses an API key stops working immediately.",
        ),
        Operation(
            "f",
            "Fix",
            network,
            fields=[
                Field(
                    "access", "Public network access", "choice", "Disabled", ("Disabled", "Enabled")
                )
            ],
            when=on("network"),
            confirm_name=lambda _: resource.name,
            warning="Disabling blocks every caller that has no private endpoint.",
        ),
        Operation(
            "f",
            "Fix",
            alert,
            fields=[
                Field("signal", "Alert when", "choice", signals[0], signals),
                Field(
                    "threshold",
                    "Threshold",
                    "number",
                    99,
                    help="Defaults: availability 99, 429s 10, time 10000, tokens 1000000.",
                ),
                Field("name", "Alert name", default=f"{resource.name}-availability"),
                Field("severity", "Severity (0 is worst)", "choice", "2", ("0", "1", "2", "3")),
                Field(
                    "action_group",
                    "Action group resource ID",
                    required=False,
                    help="Without one, the alert notifies nobody.",
                ),
            ],
            when=on("alerts"),
            warning="An alert with the same name is replaced.",
        ),
        Operation(
            "f",
            "Fix",
            diagnostics,
            fields=[
                Field("name", "Setting name", default="azpane-all"),
                Field("workspace", "Log Analytics workspace resource ID"),
            ],
            when=on("diagnostics"),
            warning="Log ingestion is billed by the workspace.",
        ),
        Operation(
            "f",
            "Fix",
            budget,
            fields=budget_fields(resource),
            when=on("budget"),
            warning="A budget sends alerts. It does not stop spending.",
        ),
        Operation(
            "f",
            "Fix",
            control,
            fields=control_fields,
            when=on("costcontrol"),
            warning="Blocked calls fail with HTTP 429. Preview, with no service level.",
        ),
    ]


FIXABLE = ("localauth", "network", "alerts", "diagnostics", "budget", "costcontrol")


def check_view(check: Check) -> View:
    fixable = check.id in FIXABLE
    return document(
        [
            (check.name, f"{check.area}\nResult: {RESULT[check.tone]}"),
            ("Found", check.detail),
            ("What to do", check.advice if check.tone != "ok" else ""),
            (
                "Fix here",
                "Press f on the check (needs :manage)."
                if fixable and check.tone in ("bad", "warn")
                else "",
            ),
        ]
    )


def health_view(resource: Resource, ctx: Context, cache: dict) -> PanelsView:
    """Scorecard tiles, every check, and the selected check."""

    async def run() -> list[Check]:
        _, checks = await assess(ctx, resource)
        return checks

    shared: dict[str, asyncio.Task] = {}

    async def latest(refresh: bool) -> list[Check]:
        """The tiles and the table share one assessment."""
        task = shared.get("task")
        if refresh or task is None or task.done() and task.exception() is not None:
            task = shared["task"] = asyncio.ensure_future(run())
        return await asyncio.shield(task)

    async def tiles(_: PanelInput) -> View:
        checks = await latest(False)
        totals = {tone: sum(c.tone == tone for c in checks) for tone in ORDER}
        return StatsView(
            [
                ("Ready", score(checks)),
                ("Failing", Mark(str(totals["bad"]), "bad" if totals["bad"] else "ok")),
                ("Warnings", Mark(str(totals["warn"]), "warn" if totals["warn"] else "ok")),
                ("Could not check", str(totals["dim"])),
            ]
        )

    seen = {"table": False}

    async def table(_: PanelInput) -> View:
        refresh, seen["table"] = seen["table"], True
        checks = await latest(refresh)  # reloading the table assesses again
        return TableView(
            ["Result", "Area", "Check", "Found"],
            [Row([c.mark, c.area, c.name, c.detail], data=c) for c in checks],
        )

    async def selected(request: PanelInput) -> View:
        return check_view(request.selected)

    return PanelsView(
        Split(
            [
                Panel("tiles", "Go-live readiness", tiles, size=2),
                Split(
                    [
                        Panel(
                            "checks",
                            "Checks, failing first",
                            table,
                            size=3,
                            operations=fix_operations(resource),
                        ),
                        Panel("check", "Check", selected, follows="checks", size=2),
                    ],
                    size=7,
                ),
            ],
            direction="column",
        )
    )


__all__ = [
    "Check",
    "assess",
    "deployments_with_retirement",
    "health_view",
    "retirement_mark",
    "score",
]
