"""Foundry cost controls: budgets the service enforces, in dollars or tokens.

The rules checked here follow Microsoft Learn, "Cost controls" (preview).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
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
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig

from .catalogue import API
from .common import ARM, document, optional, seg, split_list
from .cost import today

NAME = re.compile(r"[A-Za-z0-9_\-]{1,63}")
CATEGORIES = ("Cost", "Tokens")
GRAINS = ("Monthly", "Weekly", "Daily")
SHARING = {"One budget for everything": "", "Each agent": "agent", "Each session": "sessionId"}
BY_PROJECT = "Each project"
UNITS = ("Percent of budget", "Absolute (dollars or tokens)")
TOKEN_TYPES = ("input and output", "input", "output")
MAX_SESSIONS = 20
MAX_PROJECTS = 20
OPERATOR = "GreaterThanOrEqualTo"

HOW = """\
A cost control is enforced by Foundry. A budget in Cost Management only alerts.

Limits are in US dollars or tokens, reset daily, weekly or monthly.
Over the block limit, calls get HTTP 429 with x-ms-budget-cause: budget_exceeded.
The call that crosses the limit can still finish.
Changes take up to 15 minutes. If a check cannot run in time, the call runs.

Alerts go through Event Grid, and repeat on every counted call.
The alert connection must be one that the Foundry portal created.

Not counted: provisioned deployments, agent tool charges, hosted agent compute,
and models from other providers. Spending is priced from a snapshot of your
prices and usually runs slightly above the bill. Check Cost Management.

Project controls count chat completions but do not block them. To block those,
use an account control with a deployment filter.
Public preview: no service level agreement."""


def months_after(day: date, months: int) -> date:
    """The first of a month, that many months later."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


def day_of(value: Any) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def clauses(properties: dict) -> dict[str, list[str]]:
    """The filter as {name: values}."""
    outer = properties.get("filter") or {}
    found = {}
    for clause in outer.get("and") or [outer]:
        info = clause.get("additionalInfo") or {}
        if info.get("name"):
            found[str(info["name"])] = [str(v) for v in info.get("values") or []]
    return found


def limits(properties: dict) -> tuple[dict | None, dict | None]:
    """The alert and the block, if set."""
    alert = next(
        (
            n
            for n in (properties.get("notifications") or {}).values()
            if n and n.get("enabled", True)
        ),
        None,
    )
    actions = dig(properties, "providerProperties.actions") or {}
    block = next((a for a in actions.values() if a and a.get("type") == "Block"), None)
    return alert, block


def limit_text(limit: dict | None, category: str) -> str:
    if not limit:
        return ""
    value = float(limit.get("threshold") or 0)
    if limit.get("thresholdType") == "Percentage":
        return f"{value:g}%"
    return amount_text(value, category)


def amount_text(value: float, category: str) -> str:
    return f"{value:,.0f} tokens" if category == "Tokens" else f"${value:,.2f}"


def period(properties: dict, now: date) -> Mark:
    """Where the control is in its dates. Usage cannot be read from here."""
    start = day_of(dig(properties, "timePeriod.startDate"))
    end = day_of(dig(properties, "timePeriod.endDate"))
    if end and end <= now:
        return Mark("expired", "bad")
    if start and start > now:
        return Mark("scheduled", "info")
    if end and (end - now).days <= 14:
        return Mark(f"ends in {(end - now).days} days", "warn")
    return Mark("in date", "ok")


def sharing(properties: dict) -> str:
    grouping = properties.get("grouping") or []
    names = {"agent": "per agent", "sessionId": "per session", "project": "per project"}
    return names.get(str(grouping[0].get("name")), "shared") if grouping else "shared"


def applies_to(properties: dict, project: str) -> bool:
    """Whether an account control can count this project's usage."""
    named = clauses(properties).get("project")
    return not named or project.lower() in [n.lower() for n in named]


# ---- building a request -----------------------------------------------------


def _limit(v: dict, key: str, label: str, amount: float) -> dict:
    threshold = v[f"{key}_at"]
    percent = v["unit"] == UNITS[0]
    top = 100 if percent else amount
    if not 0 < threshold <= top:
        raise PluginError(f"The {label} level must be above 0 and at most {top:g}")
    return {
        "operator": OPERATOR,
        "threshold": threshold,
        "thresholdType": "Percentage" if percent else "Absolute",
    }


def properties_of(v: dict, category: str, project: str = "") -> dict:
    """Check the form values and make the properties of a cost control.

    project is set for a control owned by a project.
    """
    amount = v["amount"]
    if amount <= 0:
        raise PluginError("The amount must be more than zero")
    if category == "Tokens" and amount != int(amount):
        raise PluginError("A token budget must be a whole number")
    start, end = day_of(v["start"]), day_of(v["end"])
    if not start or not end:
        raise PluginError("Give dates as YYYY-MM-DD")
    if end <= start or end <= today():
        raise PluginError("The end date must be after the start date and after today")

    names = {k: split_list(v.get(k) or "") for k in ("projects", "deployments", "agents")}
    names["sessions"] = split_list(v.get("sessions") or "")
    if len(names["sessions"]) > MAX_SESSIONS:
        raise PluginError(f"A control takes at most {MAX_SESSIONS} sessions")
    if project:
        names["projects"] = [project]
    elif names["agents"] and len(names["projects"]) != 1:
        raise PluginError("An agent filter needs a project filter with exactly one project")

    tokens = v.get("token_types") or TOKEN_TYPES[0]
    if tokens != TOKEN_TYPES[0] and category != "Tokens":
        raise PluginError("Token types apply only to token budgets")

    filters = [
        (name, values)
        for name, values in (
            ("project", names["projects"]),
            ("deployment", names["deployments"]),
            ("agent", names["agents"]),
            ("sessionId", names["sessions"]),
            ("tokenType", [tokens] if tokens != TOKEN_TYPES[0] else []),
        )
        if values
    ]
    if any("/" in value for _, values in filters for value in values):
        raise PluginError("Filters take names, not resource IDs")

    body: dict[str, Any] = {
        "category": category,
        "amount": int(amount) if amount == int(amount) else amount,
        "timeGrain": v["grain"],
        "timePeriod": {
            "startDate": f"{start.isoformat()}T00:00:00Z",
            "endDate": f"{end.isoformat()}T00:00:00Z",
        },
    }
    clause = [
        {"additionalInfo": {"name": name, "operator": "In", "values": values}}
        for name, values in filters
    ]
    if clause:
        body["filter"] = clause[0] if len(clause) == 1 else {"and": clause}

    per = v.get("per") or "One budget for everything"
    group = "project" if per == BY_PROJECT else SHARING.get(per, "")
    if group == "project" and project:
        raise PluginError("A project control cannot give each project a budget")
    if group:
        body["grouping"] = [{"name": group, "type": "AdditionalInfoKey"}]

    if not v["block"] and not v["alert"]:
        raise PluginError("Turn on an alert, a block or both")
    unit = "Percent" if v["unit"] == UNITS[0] else category
    block = _limit(v, "block", "block", amount) if v["block"] else None
    if v["alert"]:
        alert = _limit(v, "alert", "alert", amount)
        if block and alert["threshold"] > block["threshold"]:
            raise PluginError("The alert level must be at or below the block level")
        connection = v["connection"].strip()
        if "/providers/Microsoft.CognitiveServices/accounts/" not in connection or (
            "/connections/" not in connection
        ):
            raise PluginError("An alert needs the resource ID of an Event Grid connection")
        key = f"Actual_{OPERATOR}_{alert['threshold']:g}_{unit}"
        body["notifications"] = {
            key: {"enabled": True, **alert, "eventGridConnectionId": connection}
        }
    if block:
        key = f"Block_{OPERATOR}_{block['threshold']:g}_{unit}"
        body["providerProperties"] = {"actions": {key: {"type": "Block", **block}}}
    return body


def form(current: dict | None, project: str = "") -> list[Field]:
    """Fields for a new control, or filled from an existing one."""
    now = today()
    props = current or {}
    alert, block = limits(props)
    named = clauses(props)
    absolute = any(x and x.get("thresholdType") == "Absolute" for x in (alert, block))
    grouping = sharing(props)
    per = {"shared": "One budget for everything", "per agent": "Each agent"}
    per.update({"per session": "Each session", "per project": BY_PROJECT})
    sharings = [*SHARING, *([] if project else [BY_PROJECT])]
    fields = [
        Field(
            "amount",
            "Budget: US dollars, or tokens",
            "number",
            props.get("amount", ""),
        ),
        Field("grain", "Resets", "choice", props.get("timeGrain", GRAINS[0]), GRAINS),
        Field("per", "Budget sharing", "choice", per[grouping], sharings),
        Field(
            "start",
            "Start date (YYYY-MM-DD)",
            default=str(dig(props, "timePeriod.startDate") or now.isoformat())[:10],
        ),
        Field(
            "end",
            "End date, not included",
            default=str(dig(props, "timePeriod.endDate") or months_after(now, 7).isoformat())[:10],
        ),
        Field("block", "Block calls at the block level", "bool", bool(block) or current is None),
        Field("block_at", "Block level", "number", (block or {}).get("threshold", 100)),
        Field("alert", "Send an Event Grid alert", "bool", bool(alert)),
        Field("alert_at", "Alert level", "number", (alert or {}).get("threshold", 80)),
        Field("unit", "Levels are", "choice", UNITS[1] if absolute else UNITS[0], UNITS),
        Field(
            "connection",
            "Event Grid connection ID, for alerts",
            default=(alert or {}).get("eventGridConnectionId", ""),
            required=False,
        ),
    ]
    if not project:
        fields.append(
            Field(
                "projects",
                "Only these projects (names, commas)",
                default=", ".join(named.get("project", [])),
                required=False,
            )
        )
    for key, name, label in (
        ("deployments", "deployment", "Only these model deployments"),
        ("agents", "agent", "Only these agents"),
        ("sessions", "sessionId", "Only these hosted sessions (up to 20)"),
    ):
        fields.append(Field(key, label, default=", ".join(named.get(name, [])), required=False))
    token = (named.get("tokenType") or [TOKEN_TYPES[0]])[0]
    if current is None:
        fields.insert(
            1,
            Field("token_types", "Token types (token budgets)", "choice", token, TOKEN_TYPES),
        )
    return fields


def path_of(owner: str, name: str) -> str:
    return f"{owner}/costControls/{seg(name)}"


def _change(
    method: str, path: str, summary: str, body: Any = None, headers: dict | None = None
) -> Change:
    return Change(
        method, f"{ARM}{path}", "arm", summary, {"api-version": API}, body, headers=headers
    )


def create(owner: str, project: str, v: dict) -> Change:
    name = v["name"].strip()
    if not NAME.fullmatch(name):
        raise PluginError("Names take 1 to 63 letters, numbers, hyphens or underscores")
    if (day_of(v["start"]) or today()) < today():
        raise PluginError("A new control starts today or later")
    properties = properties_of(v, v["category"], project)
    limit = amount_text(properties["amount"], v["category"])
    return _change(
        "PUT",
        path_of(owner, name),
        f"Create cost control {name}: {limit} {v['grain'].lower()}",
        {"properties": properties},
        # Refuse to replace a control that already has this name.
        {"If-None-Match": "*"},
    )


def edit(item: dict, v: dict) -> Change:
    old = item.get("properties") or {}
    category = str(old.get("category") or "Cost")
    token = (clauses(old).get("tokenType") or [TOKEN_TYPES[0]])[0]
    properties = properties_of({**v, "token_types": token}, category, item["_project"])
    if old.get("provider"):
        properties["provider"] = old["provider"]
    headers = {"If-Match": str(item["etag"])} if item.get("etag") else None
    return _change(
        "PUT",
        path_of(item["_owner"], item["name"]),
        f"Change cost control {item['name']}",
        {"properties": properties},
        headers,
    )


def remove(item: dict, _: dict) -> Change:
    return _change(
        "DELETE",
        path_of(item["_owner"], item["name"]),
        f"Delete cost control {item['name']}",
    )


def operations(owner: str, project: str) -> list[Operation]:
    new_fields = [
        Field("name", "Name (cannot change later)"),
        Field("category", "Measure (cannot change later)", "choice", "Cost", CATEGORIES),
        *form(None, project),
    ]

    def new(_: Any, v: dict) -> Change:
        return create(owner, project, v)

    def own(item: Any) -> bool:
        return bool(item) and not item.get("_inherited")

    return [
        Operation("n", "New", new, new_fields, needs_row=False),
        Operation(
            "e",
            "Edit",
            edit,
            fields=lambda item: form(item.get("properties") or {}, item["_project"]),
            when=own,
            warning="Changing the reset period or sharing starts a new usage count.",
        ),
        Operation(
            "d",
            "Delete",
            remove,
            confirm_name=lambda item: str(item.get("name")),
            when=own,
            warning="Blocked calls start succeeding again once the control is gone.",
        ),
    ]


# ---- reading ----------------------------------------------------------------


async def list_controls(ctx: Context, owner: str) -> list[dict]:
    items = await ctx.arm_get_all(f"{owner}/costControls", API)
    project = owner.split("/projects/")[1] if "/projects/" in owner else ""
    return [
        {
            **i,
            "name": str(i.get("name", "")).rsplit("/", 1)[-1],
            "_owner": owner,
            "_project": project,
        }
        for i in items
    ]


async def account_and_projects(ctx: Context, account: str) -> tuple[list[dict], list[str]]:
    """Account controls and every project's controls, with any read problems."""
    found = await list_controls(ctx, account)
    projects, problem = await optional(ctx.arm_get_all(f"{account}/projects", API), [])
    problems = [problem] if problem else []
    gate = asyncio.Semaphore(4)

    async def of(item: dict) -> tuple[list[dict], str]:
        name = str(item.get("name", "")).split("/")[-1]
        async with gate:
            return await optional(list_controls(ctx, f"{account}/projects/{seg(name)}"), [])

    chosen = projects[:MAX_PROJECTS]
    if len(projects) > len(chosen):
        problems.append(f"Only the first {MAX_PROJECTS} projects were read")
    for items, problem in await asyncio.gather(*map(of, chosen)):
        found += items
        if problem:
            problems.append(problem)
    return found, problems


def rows(items: Sequence[dict], now: date) -> list[Row]:
    result = []
    for item in items:
        props = item.get("properties") or {}
        category = str(props.get("category") or "Cost")
        alert, block = limits(props)
        owner = f"project {item['_project']}" if item["_project"] else "account"
        result.append(
            Row(
                [
                    str(item.get("name")),
                    owner,
                    amount_text(float(props.get("amount") or 0), category),
                    f"{props.get('timeGrain', '')}, {sharing(props)}".lower(),
                    limit_text(block, category) or Mark("alert only", "warn"),
                    limit_text(alert, category) or Mark("none", "dim"),
                    period(props, now),
                ],
                data=item,
                title=str(item.get("name")),
            )
        )
    return result


COLUMNS = ("Control", "Owner", "Budget", "Resets", "Blocks at", "Alerts at", "Dates")


def explain(item: dict) -> str:
    """One control in plain sentences."""
    props = item.get("properties") or {}
    category = str(props.get("category") or "Cost")
    alert, block = limits(props)
    amount = amount_text(float(props.get("amount") or 0), category)
    grain = {"Daily": "day", "Weekly": "week", "Monthly": "month"}
    lines = [f"{amount} a {grain.get(props.get('timeGrain'), 'period')}, {sharing(props)}."]
    named = clauses(props)
    if named:
        parts = [f"{name} is {' or '.join(values)}" for name, values in named.items()]
        lines.append(f"Counts calls where {' and '.join(parts)}.")
    else:
        lines.append("Counts every call it can price.")
    if block:
        lines.append(f"Blocks at {limit_text(block, category)}.")
    else:
        lines.append("Does not block. Calls continue over budget.")
    if item.get("_project") and block:
        lines.append("As a project control it counts chat completions but does not block them.")
    if alert:
        lines.append(f"Sends an Event Grid alert at {limit_text(alert, category)}.")
    end = str(dig(props, "timePeriod.endDate"))[:10]
    lines.append(f"Runs from {str(dig(props, 'timePeriod.startDate'))[:10]} until before {end}.")
    return "\n".join(lines)


def detail_panel() -> Panel:
    async def load(request: PanelInput) -> View:
        item = request.selected
        note = ""
        if item.get("_inherited"):
            note = "Owned by the account. Change it on the account's Controls tab."
        return document(
            [
                (str(item.get("name")), explain(item)),
                ("", note),
                ("Definition", item.get("properties")),
            ]
        )

    return Panel("control", "What it does", load, follows="controls", size=3)


def account_view(account: str, ctx: Context) -> PanelsView:
    async def listed(_: PanelInput) -> View:
        items, problems = await account_and_projects(ctx, account)
        note = "Usage against each limit is shown in the Foundry portal, not here."
        if problems:
            note = f"Partial list. {problems[0]}"
        if not items:
            note = "No cost controls. Press n to create one." if not problems else note
        return TableView(COLUMNS, rows(items, today()), note=note)

    async def setup(_: PanelInput) -> View:
        found = await ctx.arm_get(account, API)
        connection = dig(found, "properties.costControlConnections.appInsightsConnectionId")
        value: Any = str(connection).rsplit("/", 1)[-1] if connection else Mark("not set", "warn")
        return TableView(
            ["Setting", "Value"],
            [Row(["Usage data (Application Insights)", value], data={"current": connection})],
            note="Without it, the portal cannot show usage. Alerts and blocks still work.",
        )

    def connect(_: Any, v: dict) -> Change:
        connection = v["connection"].strip()
        if not connection.lower().startswith(f"{account}/connections/".lower()):
            raise PluginError("Give the ID of an Application Insights connection of this account")
        body = {"properties": {"costControlConnections": {"appInsightsConnectionId": connection}}}
        return _change("PATCH", account, "Set the usage data connection", body)

    set_connection = Operation(
        "i",
        "Set usage data",
        connect,
        fields=lambda row: [
            Field(
                "connection",
                "Application Insights connection ID",
                default=row.get("current") or f"{account}/connections/",
            )
        ],
    )

    async def how(_: PanelInput) -> View:
        return document([("How cost controls work", HOW)])

    return PanelsView(
        Split(
            [
                Panel(
                    "controls",
                    "Cost controls",
                    listed,
                    size=3,
                    operations=operations(account, ""),
                ),
                Split(
                    [
                        detail_panel(),
                        Split(
                            [
                                Panel("setup", "Setup", setup, operations=[set_connection]),
                                Panel("how", "How they work", how, size=3),
                            ],
                            direction="column",
                            size=3,
                        ),
                    ],
                    size=4,
                ),
            ],
            direction="column",
        )
    )


def project_view(project_id: str, ctx: Context) -> PanelsView:
    if not project_id:
        raise PluginError("This project has no resource ID, so its cost controls cannot be read")
    account, name = project_id.split("/projects/")

    async def listed(_: PanelInput) -> View:
        own = await list_controls(ctx, project_id)
        inherited, problem = await optional(list_controls(ctx, account), [])
        inherited = [
            {**i, "_inherited": True}
            for i in inherited
            if applies_to(i.get("properties") or {}, name)
        ]
        items = own + inherited
        note = "Account controls that can count this project are listed too."
        if problem:
            note = f"Account controls could not be read. {problem}"
        if not items:
            note = "No cost control covers this project. Press n to create one."
        return TableView(COLUMNS, rows(items, today()), note=note)

    async def how(_: PanelInput) -> View:
        return document([("How cost controls work", HOW)])

    return PanelsView(
        Split(
            [
                Panel(
                    "controls",
                    "Cost controls",
                    listed,
                    size=3,
                    operations=operations(project_id, name),
                ),
                Split([detail_panel(), Panel("how", "How they work", how, size=2)], size=4),
            ],
            direction="column",
        )
    )
