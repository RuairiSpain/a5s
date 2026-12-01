"""Shared pieces: calling a project, describing changes and showing status."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from azpane.api import Change, Context, Field, Mark, PluginError, ServiceError, TextView
from azpane.helpers import dig
from azpane.redact import redact

ARM = "https://management.azure.com"
ARM_API = "2025-06-01"
MAX_PAGES = 10

# Preview operation groups need an opt-in header.
AGENTS = ",".join(
    f"{name}=V1Preview"
    for name in (
        "A2AAgents",
        "WorkflowAgents",
        "DraftAgents",
        "VoiceAgents",
        "DigitalWorker",
        "GitHubCopilot",
        "Skills",
    )
)
EVALUATIONS = "Evaluations=V1Preview"
CLUSTERS = "Insights=V1Preview"
MONITORS = "AgentInsights=V1Preview"
DATA_JOBS = "DataGenerationJobs=V1Preview"
RED_TEAMS = "RedTeams=V1Preview"
ROUTINES = "Routines=V2Preview"
SCHEDULES = "Schedules=V1Preview"
SKILLS = "Skills=V1Preview"
MEMORY = "MemoryStores=V1Preview"
MODELS = "Models=V1Preview"
MERGE_PATCH = "application/merge-patch+json"

_TONES = {
    "ok": "succeeded completed active enabled running_ok passed healthy available ready",
    "bad": "failed error errored expired unhealthy",
    "info": "queued in_progress running creating updating notstarted accepted provisioning",
    "dim": "cancelled canceled disabled idle skipped stopped deleted deleting ignored resolved",
    "warn": "suspended degraded",
}
_TONE_OF = {word: tone for tone, words in _TONES.items() for word in words.split()}


def seg(value: Any) -> str:
    """One path segment, safely encoded."""
    text = str(value or "")
    if text in ("", ".", ".."):
        raise PluginError("A name is missing")
    return quote(text, safe="")


def status(value: Any) -> Mark:
    """A service status with the matching symbol."""
    text = str(value if value not in (None, "") else "unknown")
    return Mark(text, _TONE_OF.get(text.lower().replace(" ", "_"), ""))


def enabled(value: Any) -> Mark:
    return Mark("enabled", "ok") if value else Mark("disabled", "dim")


def level(value: float, warn: float, bad: float, text: str) -> Mark:
    """Colour a number where higher is worse."""
    return Mark(text, "bad" if value >= bad else "warn" if value >= warn else "ok")


def moment(value: Any) -> datetime | None:
    """Parse the two time styles the APIs use: epoch seconds and ISO text."""
    if isinstance(value, (int, float)) and value > 0:
        return datetime.fromtimestamp(value, UTC)
    if isinstance(value, str) and value:
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def when(value: Any) -> str:
    """Short UTC time, for tables."""
    found = moment(value)
    return found.strftime("%d %b %H:%M") if found else ""


def count(value: Any) -> str:
    return f"{value:,.0f}" if isinstance(value, (int, float)) else ""


def percent(part: float, whole: float) -> str:
    return f"{part / whole:.0%}" if whole else ""


def pretty(value: Any) -> str:
    return json.dumps(redact(value), indent=2, default=str)


def document(sections: Iterable[tuple[str, Any]]) -> TextView:
    """A readable detail page: a heading, then text, per section. Empty ones are skipped."""
    lines: list[str] = []
    for heading, body in sections:
        if body in (None, "", [], {}):
            continue
        text = body if isinstance(body, str) else pretty(body)
        if lines:
            lines.append("")
        if heading:
            lines.append(heading.upper())
        lines.append(text.rstrip())
    return TextView("\n".join(lines) or "Nothing to show")


def split_list(text: str) -> list[str]:
    """Comma or newline separated values."""
    return [part.strip() for part in text.replace("\n", ",").split(",") if part.strip()]


async def optional(call, default: Any = None) -> tuple[Any, str]:
    """Run a read that may be refused. Returns (result, problem)."""
    try:
        return await call, ""
    except ServiceError as exc:
        return default, str(exc).split("\n")[0]


# ---- management plane ------------------------------------------------------


def arm_change(method: str, path: str, api_version: str, summary: str, body: Any = None) -> Change:
    return Change(method, f"{ARM}{path}", "arm", summary, {"api-version": api_version}, body)


# ---- project (data plane) --------------------------------------------------


def endpoint_of(project: dict) -> str:
    for url in (dig(project, "properties.endpoints") or {}).values():
        if "/api/projects/" in str(url):
            return str(url).rstrip("/")
    return ""


class Project:
    """One Foundry project endpoint."""

    def __init__(self, ctx: Context, endpoint: str, resource_id: str = "") -> None:
        self.ctx = ctx
        self.endpoint = endpoint
        self.resource_id = resource_id

    @property
    def account_id(self) -> str:
        return self.resource_id.split("/projects/")[0]

    def url(self, path: str, openai: bool = False) -> str:
        return f"{self.endpoint}{'/openai/v1' if openai else ''}{path}"

    async def get(
        self,
        path: str,
        feature: str = "",
        params: dict[str, str] | None = None,
        openai: bool = False,
    ) -> dict:
        query = params or {}
        if not openai:
            query = {"api-version": "v1", **query}
        headers = {"Foundry-Features": feature} if feature else None
        return await self.ctx.request(
            "GET", self.url(path, openai), audience="foundry", params=query, headers=headers
        )

    async def list(
        self,
        path: str,
        feature: str = "",
        openai: bool = False,
        params: dict[str, str] | None = None,
        pages: int = MAX_PAGES,
    ) -> list[dict]:
        """Follow either paging style: data/last_id or value/nextLink."""
        url = self.url(path, openai)
        query: dict[str, str] | None = dict(params or {})
        if not openai:
            query = {"api-version": "v1", **query}
        headers = {"Foundry-Features": feature} if feature else None
        items: list[dict] = []
        for _ in range(pages):
            body = await self.ctx.request(
                "GET", url, audience="foundry", params=query, headers=headers
            )
            items.extend(body.get("data") or body.get("value") or body.get("entries") or [])
            if body.get("has_more") and body.get("last_id"):
                query = {**(query or {}), "after": body["last_id"]}
            elif body.get("nextLink"):
                url, query = body["nextLink"], None
                if not openai and "api-version=" not in url:
                    url += ("&" if "?" in url else "?") + "api-version=v1"
            else:
                break
        return items

    def change(
        self,
        method: str,
        path: str,
        summary: str,
        body: Any = None,
        feature: str = "",
        openai: bool = False,
        merge: bool = False,
        params: dict[str, str] | None = None,
    ) -> Change:
        query = dict(params or {})
        if not openai:
            query = {"api-version": "v1", **query}
        headers: dict[str, str] = {}
        if feature:
            headers["Foundry-Features"] = feature
        if merge:
            headers["Content-Type"] = MERGE_PATCH
        return Change(
            method,
            self.url(path, openai),
            "foundry",
            summary,
            query or None,
            body,
            headers or None,
        )

    async def deployments(self) -> list[str]:
        """Names of the model deployments, for form choices."""
        found, _ = await optional(self.list("/deployments"), [])
        return [d["name"] for d in found if d.get("name")]


def model_field(
    models: list[str], field_id: str = "model", label: str = "Model deployment", default: str = ""
) -> Field:
    """A choice of deployments, or free text if none could be listed."""
    if not models:
        return Field(field_id, label, default=default)
    return Field(field_id, label, "choice", default or models[0], models)


def named(key: str = "name") -> Callable[[Any], str]:
    """confirm_name for deletes."""
    return lambda item: str(item.get(key) or item.get("id") or "")
