"""Agents, their versions and traffic, and hosted agent sessions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from azpane.api import (
    Change,
    Field,
    LogView,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Row,
    Split,
    TableView,
    TextView,
    View,
)
from azpane.helpers import dig, table
from azpane.redact import redact

from .common import (
    AGENTS,
    Project,
    document,
    model_field,
    named,
    seg,
    status,
    when,
)

CPUS = ("0.25", "0.5", "1", "2")
MEMORY = ("0.5Gi", "1Gi", "2Gi", "4Gi")
PROTOCOLS = ("responses", "invocations", "activity", "a2a")


def latest(agent: dict, path: str) -> Any:
    return dig(agent, f"versions.latest.{path}")


def kind_of(agent: dict) -> str:
    return str(latest(agent, "definition.kind"))


def traffic(agent: dict) -> str:
    """How requests are split between versions."""
    rules = dig(agent, "agent_endpoint.version_selector.version_selection_rules") or []
    parts = [
        f"v{r.get('agent_version', '?')} {r.get('traffic_percentage', 100)}%"
        for r in rules
        if isinstance(r, dict)
    ]
    return ", ".join(parts) or "latest"


# ---- changes ---------------------------------------------------------------


def create_version(project: Project, name: str, body: dict, summary: str) -> Change:
    return project.change("POST", f"/agents/{seg(name)}/versions", summary, body, AGENTS)


def agent_operations(project: Project, models: list[str]) -> list[Operation]:
    def new_prompt(_: Any, v: dict) -> Change:
        body = {
            "definition": {
                "kind": "prompt",
                "model": v["model"],
                "instructions": v["instructions"],
            },
            "description": v["description"],
        }
        return create_version(project, v["name"], body, f"Create prompt agent {v['name']}")

    def new_hosted(_: Any, v: dict) -> Change:
        definition = {
            "kind": "hosted",
            "cpu": v["cpu"],
            "memory": v["memory"],
            "container_configuration": {"image": v["image"]},
            "protocol_versions": [{"protocol": v["protocol"], "version": v["protocol_version"]}],
        }
        body = {"definition": definition, "description": v["description"]}
        return create_version(project, v["name"], body, f"Create hosted agent {v['name']}")

    def toggle(verb: str):
        def build(agent: dict, _: dict) -> Change:
            return project.change(
                "POST",
                f"/agents/{seg(agent['name'])}:{verb}",
                f"{verb.title()} agent {agent['name']}",
                feature=AGENTS,
            )

        return build

    def session(agent: dict, v: dict) -> Change:
        body: dict[str, Any] = {
            "version_indicator": {"type": "version_ref", "agent_version": v["version"]}
        }
        if v["session_id"]:
            body["agent_session_id"] = v["session_id"]
        return project.change(
            "POST",
            f"/agents/{seg(agent['name'])}/endpoint/sessions",
            f"Start a session of {agent['name']} version {v['version']}",
            body,
            AGENTS,
        )

    def delete(agent: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/agents/{seg(agent['name'])}",
            f"Delete agent {agent['name']}",
            feature=AGENTS,
        )

    return [
        Operation(
            "n",
            "New prompt agent",
            new_prompt,
            fields=[
                Field("name", "Agent name"),
                model_field(models),
                Field("instructions", "Instructions", "multiline"),
                Field("description", "Description", required=False),
            ],
            needs_row=False,
            warning="If an agent with this name exists, this adds a new version to it.",
        ),
        Operation(
            "h",
            "New hosted",
            new_hosted,
            fields=[
                Field("name", "Agent name"),
                Field("image", "Container image", help="registry.azurecr.io/name:tag"),
                Field("cpu", "CPU", "choice", "0.5", CPUS),
                Field("memory", "Memory", "choice", "1Gi", MEMORY),
                Field("protocol", "Protocol", "choice", "responses", PROTOCOLS),
                Field("protocol_version", "Protocol version", default="1.0.0"),
                Field("description", "Description", required=False),
            ],
            needs_row=False,
            warning="Hosted agents are billed while their sessions run.",
        ),
        Operation(
            "s",
            "Session",
            session,
            fields=lambda a: [
                Field("version", "Agent version", default=latest(a, "version")),
                Field("session_id", "Session ID", required=False),
            ],
            when=lambda a: kind_of(a) == "hosted",
            warning="A running session is billed until it is stopped or expires.",
        ),
        Operation("e", "Enable", toggle("enable"), when=lambda a: a.get("state") == "disabled"),
        Operation(
            "x",
            "Disable",
            toggle("disable"),
            when=lambda a: a.get("state") != "disabled",
            warning="Callers of this agent will get errors until it is enabled again.",
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=named(),
            warning="Deletes the agent and every version.",
        ),
    ]


def version_operations(project: Project, models: list[str]) -> list[Operation]:
    def fields(version: dict) -> list[Field]:
        definition = version.get("definition") or {}
        if definition.get("kind") == "prompt":
            temperature = definition.get("temperature")
            return [
                model_field(models, default=definition.get("model", "")),
                Field(
                    "instructions",
                    "Instructions",
                    "multiline",
                    definition.get("instructions", ""),
                ),
                Field(
                    "temperature",
                    "Temperature",
                    "number",
                    "" if temperature is None else temperature,
                    required=False,
                ),
                Field("description", "What changed", required=False),
            ]
        if definition.get("kind") == "hosted":
            return [
                Field(
                    "image",
                    "Container image",
                    default=dig(definition, "container_configuration.image"),
                    required=bool(definition.get("container_configuration")),
                ),
                Field("cpu", "CPU", "choice", definition.get("cpu", "0.5"), CPUS),
                Field("memory", "Memory", "choice", definition.get("memory", "1Gi"), MEMORY),
                Field("description", "What changed", required=False),
            ]
        raise PluginError("New versions can be made here for prompt and hosted agents only.")

    def new_version(version: dict, v: dict) -> Change:
        definition = dict(version.get("definition") or {})
        if definition.get("kind") == "prompt":
            definition.update(model=v["model"], instructions=v["instructions"])
            if v["temperature"] is not None:
                definition["temperature"] = v["temperature"]
        else:
            definition.update(cpu=v["cpu"], memory=v["memory"])
            if v["image"]:
                container = dict(definition.get("container_configuration") or {})
                container["image"] = v["image"]
                definition["container_configuration"] = container
                definition.pop("code_configuration", None)
        body: dict[str, Any] = {"definition": definition, "description": v["description"]}
        if version.get("metadata"):
            body["metadata"] = version["metadata"]
        return create_version(
            project, version["name"], body, f"Create a new version of {version['name']}"
        )

    def split(version: dict, v: dict) -> Change:
        share, other = v["percent"], v["other"]
        mine = str(version["version"])
        if not 0 < share <= 100:
            raise PluginError("Percent must be between 1 and 100")
        if share < 100 and (not other or other == mine):
            raise PluginError("Choose another version for the rest of the traffic")
        rules = [{"type": "FixedRatio", "agent_version": mine, "traffic_percentage": share}]
        if share < 100:
            rules.append(
                {"type": "FixedRatio", "agent_version": other, "traffic_percentage": 100 - share}
            )
        return project.change(
            "PATCH",
            f"/agents/{seg(version['name'])}",
            f"Send {share}% of {version['name']} traffic to version {mine}",
            {"agent_endpoint": {"version_selector": {"version_selection_rules": rules}}},
            AGENTS,
            merge=True,
        )

    def delete(version: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/agents/{seg(version['name'])}/versions/{seg(version['version'])}",
            f"Delete {version['name']} version {version['version']}",
            feature=AGENTS,
        )

    def split_fields(version: dict) -> list[Field]:
        mine = str(version["version"])
        others = [v for v in version.get("_siblings", []) if v != mine]
        return [
            Field("percent", f"Percent to version {mine}", "int", 100),
            Field(
                "other",
                "Version for the rest",
                "choice" if others else "text",
                others[0] if others else "",
                others,
                required=False,
            ),
        ]

    return [
        Operation("v", "New version", new_version, fields=fields),
        Operation(
            "t",
            "Traffic",
            split,
            fields=split_fields,
            warning="Changes which version answers live requests.",
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=lambda v: f"{v['name']}:{v['version']}",
        ),
    ]


# ---- views -----------------------------------------------------------------


async def agent_rows(project: Project) -> list[dict]:
    return await project.list("/agents", AGENTS)


async def definition_view(request: PanelInput) -> View:
    version = request.selected
    definition = dict(version.get("definition") or {})
    summary = "\n".join(
        f"{label}: {value}"
        for label, value in (
            ("Agent", version.get("name")),
            ("Version", version.get("version")),
            ("Status", version.get("status")),
            ("Created", when(version.get("created_at"))),
            ("Kind", definition.get("kind")),
            ("Model", definition.get("model")),
            ("Image", dig(definition, "container_configuration.image")),
            ("CPU", definition.get("cpu")),
            ("Memory", definition.get("memory")),
            ("Description", version.get("description")),
        )
        if value
    )
    instructions = definition.pop("instructions", "")
    tools = definition.pop("tools", None)
    return document(
        [
            ("", summary),
            ("Instructions", str(redact(instructions))),
            ("Tools", tools),
            ("Definition", definition),
        ]
    )


def chat_loader(project: Project):
    async def chat(request: PanelInput) -> View:
        agent = request.selected
        name = agent["name"]
        if kind_of(agent) == "hosted":
            return await respond_to(
                project,
                f"{project.endpoint}/agents/{seg(name)}/endpoint/protocols/openai",
                {"input": request.text},
                params={"api-version": "v1"},
                headers={"Foundry-Features": AGENTS},
            )
        reference = {"type": "agent_reference", "name": name}
        return await respond_to(
            project,
            f"{project.endpoint}/openai/v1",
            {"agent_reference": reference, "input": request.text},
        )

    return chat


async def agents_view(project: Project, only: str = "") -> PanelsView:
    models = await project.deployments()

    async def agents(_: PanelInput) -> View:
        items = await agent_rows(project)
        if only:
            items = [a for a in items if a.get("name") == only]
        return table(
            items,
            [
                ("Agent", "name"),
                ("Kind", kind_of),
                ("State", lambda a: status(a.get("state") or "enabled")),
                ("Version", lambda a: latest(a, "version")),
                ("Traffic", traffic),
            ],
            empty="No agents. Press n to create one.",
        )

    async def versions(request: PanelInput) -> View:
        name = request.selected["name"]
        items = await project.list(f"/agents/{seg(name)}/versions", AGENTS)
        siblings = [str(v.get("version")) for v in items]
        items = [{**v, "name": v.get("name") or name, "_siblings": siblings} for v in items]
        return table(
            items,
            [
                ("Version", "version"),
                (
                    "Model or image",
                    lambda v: (
                        dig(v, "definition.model")
                        or dig(v, "definition.container_configuration.image")
                    ),
                ),
                ("Status", lambda v: status(v.get("status") or "active")),
                ("Created", lambda v: when(v.get("created_at"))),
                ("Change", "description"),
            ],
            empty="No versions",
        )

    async def definition(request: PanelInput) -> View:
        item = {k: v for k, v in request.selected.items() if k != "_siblings"}
        return await definition_view(PanelInput(selected=item))

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "agents",
                            "Agents",
                            agents,
                            size=2,
                            operations=agent_operations(project, models),
                        ),
                        Panel(
                            "versions",
                            "Versions",
                            versions,
                            follows="agents",
                            size=2,
                            operations=version_operations(project, models),
                        ),
                        Panel("definition", "Definition", definition, follows="versions", size=3),
                    ],
                    size=3,
                ),
                Panel(
                    "chat",
                    "Try the agent (uses tokens; tools may act)",
                    chat_loader(project),
                    follows="agents",
                    prompt="Message the selected agent, then press Enter",
                    size=2,
                ),
            ],
            direction="column",
        )
    )


# ---- hosted sessions -------------------------------------------------------


def session_operations(project: Project) -> list[Operation]:
    def path(session: dict) -> str:
        return (
            f"/agents/{seg(session['_agent'])}/endpoint/sessions/{seg(session['agent_session_id'])}"
        )

    def stop(session: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"{path(session)}:stop",
            f"Stop session {session['agent_session_id']}",
            feature=AGENTS,
        )

    def delete(session: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            path(session),
            f"Delete session {session['agent_session_id']}",
            feature=AGENTS,
        )

    return [
        Operation(
            "s",
            "Stop",
            stop,
            when=lambda s: s.get("status") in ("creating", "active", "idle", "updating"),
            warning="Work in progress in this session is interrupted.",
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=lambda s: s["agent_session_id"],
            warning="Deletes the session and its files.",
        ),
    ]


def log_line(raw: str) -> str:
    """One event from the log stream. Its layout is not guaranteed."""
    try:
        event = json.loads(raw)
        text = str(redact(str(event["message"])))
        moment = str(event.get("timestamp", ""))[11:19]
        return f"{moment} {event.get('stream', '')!s:<6} {text}".strip()
    except (ValueError, KeyError, TypeError):
        return str(redact(raw))


async def session_log(project: Project, session: dict) -> AsyncIterator[str]:
    name, sid = session["_agent"], session["agent_session_id"]
    version = dig(session, "version_indicator.agent_version") or session["_latest"]
    url = project.url(f"/agents/{seg(name)}/versions/{seg(version)}/sessions/{seg(sid)}:logstream")
    yield f"Following {name} version {version}, session {sid}"
    async for line in project.ctx.stream(
        url,
        audience="foundry",
        params={"api-version": "v1"},
        headers={"Foundry-Features": AGENTS, "Accept": "text/event-stream"},
    ):
        if line.startswith("data:"):
            yield log_line(line[5:].strip())
    yield "The service closed the stream. Press r to reconnect."


async def sessions_view(project: Project) -> PanelsView:
    async def hosted(_: PanelInput) -> View:
        items = [a for a in await agent_rows(project) if kind_of(a) == "hosted"]
        return table(
            items,
            [("Hosted agent", "name"), ("State", lambda a: status(a.get("state") or "enabled"))],
            empty="No hosted agents in this project",
        )

    async def sessions(request: PanelInput) -> View:
        agent = request.selected
        name = agent["name"]
        items = await project.list(f"/agents/{seg(name)}/endpoint/sessions", AGENTS)
        # Failed sessions first, then the most recently used.
        items.sort(key=lambda s: str(s.get("last_accessed_at") or ""), reverse=True)
        items.sort(key=lambda s: s.get("status") != "failed")
        items = [{**s, "_agent": name, "_latest": latest(agent, "version")} for s in items]
        return table(
            items,
            [
                ("Session", "agent_session_id"),
                ("Status", lambda s: status(s.get("status"))),
                ("Version", "version_indicator.agent_version"),
                ("Last used", lambda s: when(s.get("last_accessed_at"))),
                ("Expires", lambda s: when(s.get("expires_at"))),
            ],
            empty="No sessions. Press s on a hosted agent in Agents to start one.",
        )

    async def log(request: PanelInput) -> View:
        return LogView(session_log(project, request.selected))

    async def files(request: PanelInput) -> View:
        session = request.selected
        items = await project.list(
            f"/agents/{seg(session['_agent'])}/endpoint/sessions/"
            f"{seg(session['agent_session_id'])}/files",
            AGENTS,
        )
        rows = [
            Row(
                [
                    str(i.get("name", "")),
                    "folder" if i.get("is_directory") else f"{i.get('size', 0):,}",
                    when(i.get("modified_time")),
                ],
                data=i,
            )
            for i in items
        ]
        return TableView(["File", "Bytes", "Modified"], rows, note="" if rows else "No files")

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("agents", "Hosted agents", hosted),
                        Panel(
                            "sessions",
                            "Sessions",
                            sessions,
                            follows="agents",
                            size=3,
                            operations=session_operations(project),
                        ),
                        Panel("files", "Files", files, follows="sessions", size=2),
                    ],
                    size=2,
                ),
                Panel("log", "Live log", log, follows="sessions", size=3),
            ],
            direction="column",
        )
    )


# ---- responses -------------------------------------------------------------


async def respond_to(
    project: Project,
    base: str,
    payload: dict,
    params: dict | None = None,
    headers: dict | None = None,
) -> TextView:
    """One call to the Responses API, asking the service not to store it."""
    body = await project.ctx.request(
        "POST",
        f"{base}/responses",
        audience="foundry",
        params=params,
        json={**payload, "store": False},
        headers=headers,
    )
    return TextView(render_response(body))


def render_response(body: dict) -> str:
    lines: list[str] = []
    for item in body.get("output") or []:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                lines.append(part.get("text") or part.get("refusal") or "")
        else:
            name = item.get("name") or item.get("server_label") or ""
            lines.append(f"[{item.get('type')} {name}]".replace(" ]", "]"))
    if body.get("error"):
        lines.append(f"Error: {dig(body, 'error.message')}")
    usage = body.get("usage") or {}
    footer = (
        f"Status: {body.get('status', 'unknown')}. "
        f"Tokens: {usage.get('input_tokens', '?')} in, {usage.get('output_tokens', '?')} out."
    )
    return "\n".join([*lines, "", footer])
