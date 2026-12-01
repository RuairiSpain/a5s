"""The only changes azpane can send, and the record of those it sent.

The rules live in the core, so a plugin cannot widen them. Anything not
listed here is refused, including every key or credential operation.
"""

from __future__ import annotations

import json
import os
import re
import shlex
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import httpx

from .api import Change, ServiceError
from .redact import redact

ARM_HOST = "management.azure.com"
FOUNDRY_HOST_SUFFIX = ".services.ai.azure.com"
FOUNDRY_RESOURCE = "https://ai.azure.com"

# One ARM name, and one data plane name (":" starts a verb there).
_N = r"[^/?#]+"
_D = r"[^/?#:]+"
_SUB = rf"/subscriptions/{_N}"
_RG = rf"{_SUB}/resourceGroups/{_N}"
_CS = r"/providers/Microsoft\.CognitiveServices"
_ACCOUNT = rf"{_RG}{_CS}/accounts/{_N}"
_PROJECT = rf"{_ACCOUNT}/projects/{_N}"
_PLAN = rf"{_RG}{_CS}/commitmentPlans/{_N}"
_EXPORT = rf"({_SUB}|{_RG})/providers/Microsoft\.CostManagement/exports/{_N}"
_ACCOUNT_ID = re.compile(rf"{_ACCOUNT}(/projects/{_N})?", re.IGNORECASE)

# Child resources of an account that can be created, replaced and deleted.
_ACCOUNT_CHILD = (
    "adapterDeployments|arcDeployments|attachedAksClusters|capabilityHosts|commitmentPlans|"
    "computes|connections|costControls|deployments|encryptionScopes|managedComputeDeployments|"
    "managedNetworks|privateEndpointConnections|projects|raiBindings|raiBlocklists|raiPolicies|"
    "raiRegos|raiToolLabels|raitopics"
)

# Every write in the Cognitive Services SDK, except the key operations.
ARM_RULES: tuple[tuple[str, str], ...] = (
    # account
    ("PUT PATCH DELETE", _ACCOUNT),
    ("PUT DELETE", rf"{_ACCOUNT}/({_ACCOUNT_CHILD})/{_N}"),
    (
        "PATCH",
        rf"{_ACCOUNT}/(arcDeployments|connections|costControls|defenderForAISettings|deployments|"
        rf"managedComputeDeployments|managedNetworks|projects)/{_N}",
    ),
    ("PUT", rf"{_ACCOUNT}/defenderForAISettings/{_N}"),
    ("PUT DELETE", rf"{_ACCOUNT}/raiBlocklists/{_N}/raiBlocklistItems/{_N}"),
    ("PUT DELETE", rf"{_ACCOUNT}/managedNetworks/{_N}/outboundRules/{_N}"),
    ("PUT", rf"{_ACCOUNT}/testRaiExternalSafetyProvider/{_N}"),
    ("POST", rf"{_ACCOUNT}/computes/{_N}/(start|stop|restart)"),
    ("POST", rf"{_ACCOUNT}/deployments/{_N}/(pause|resume)"),
    ("POST", rf"{_ACCOUNT}/managedNetworks/{_N}/(provision|batchOutboundRules)"),
    ("POST", rf"{_ACCOUNT}/networkSecurityPerimeterConfigurations/{_N}/reconcile"),
    ("POST", rf"{_ACCOUNT}/raiBlocklists/{_N}/(addRaiBlocklistItems|deleteRaiBlocklistItems)"),
    # project
    ("PUT DELETE", rf"{_PROJECT}/(applications|capabilityHosts|connections|costControls)/{_N}"),
    ("PUT DELETE", rf"{_PROJECT}/workbenches/{_N}"),
    ("PATCH", rf"{_PROJECT}/(connections|costControls|workbenches)/{_N}"),
    ("PUT DELETE", rf"{_PROJECT}/applications/{_N}/agentDeployments/{_N}"),
    ("POST", rf"{_PROJECT}/applications/{_N}/(enable|disable)"),
    ("POST", rf"{_PROJECT}/applications/{_N}/agentDeployments/{_N}/(start|stop)"),
    ("POST", rf"{_PROJECT}/workbenches/{_N}/(start|stop|restart)"),
    # resource group and subscription
    ("PUT PATCH DELETE", _PLAN),
    ("PUT DELETE", rf"{_PLAN}/accountAssociations/{_N}"),
    ("PUT PATCH", rf"{_SUB}{_CS}/quotaTiers/default"),
    ("PUT DELETE", rf"{_SUB}{_CS}/(raiExternalSafetyProviders|raiPolicy)/{_N}"),
    ("DELETE", rf"{_SUB}{_CS}/locations/{_N}/resourceGroups/{_N}/deletedAccounts/{_N}"),
    # money and monitoring
    ("PUT DELETE", rf"({_SUB}|{_RG})/providers/Microsoft\.Consumption/budgets/{_N}"),
    ("PUT DELETE", _EXPORT),
    ("POST", rf"{_EXPORT}/run"),
    ("PUT", rf"{_RG}/providers/Microsoft\.Insights/metricAlerts/{_N}"),
    (
        "PUT",
        rf"{_ACCOUNT}(/projects/{_N})?/providers/Microsoft\.Insights/diagnosticSettings/{_N}",
    ),
)

# Paths below a project endpoint, /api/projects/{project}.
FOUNDRY_RULES: tuple[tuple[str, str], ...] = (
    # agents and hosted sessions
    ("POST", rf"/agents/{_D}/versions"),
    ("DELETE PATCH", rf"/agents/{_D}"),
    ("DELETE", rf"/agents/{_D}/versions/{_D}"),
    ("POST", rf"/agents/{_D}:(enable|disable)"),
    ("POST", rf"/agents/{_D}/endpoint/sessions"),
    ("DELETE", rf"/agents/{_D}/endpoint/sessions/{_D}"),
    ("POST", rf"/agents/{_D}/endpoint/sessions/{_D}:stop"),
    # evaluation
    ("POST", r"/openai/v1/evals"),
    ("DELETE", rf"/openai/v1/evals/{_D}"),
    ("POST", rf"/openai/v1/evals/{_D}/runs"),
    ("DELETE", rf"/openai/v1/evals/{_D}/runs/{_D}"),
    ("POST", rf"/openai/v1/evals/{_D}/runs/{_D}/cancel"),
    ("PUT DELETE", rf"/evaluationrules/{_D}"),
    ("PUT DELETE", rf"/schedules/{_D}"),
    ("POST", r"/insights"),
    # insight monitors
    ("POST", r"/agent_insight_monitors"),
    ("PATCH DELETE", rf"/agent_insight_monitors/{_D}"),
    ("POST", rf"/agent_insight_monitors/{_D}:reset"),
    ("POST", rf"/agent_insight_monitors/{_D}/runs"),
    ("POST", rf"/agent_insight_monitors/{_D}/runs/{_D}:cancel"),
    ("PATCH", rf"/agent_insight_monitors/{_D}/insights/{_D}"),
    # data
    ("POST", r"/data_generation_jobs"),
    ("DELETE", rf"/data_generation_jobs/{_D}"),
    ("POST", rf"/data_generation_jobs/{_D}:cancel"),
    ("DELETE", rf"/datasets/{_D}/versions/{_D}"),
    # safety and optimisation
    ("POST", r"/redTeams/runs:run"),
    ("POST", r"/agent_optimization_jobs"),
    ("DELETE", rf"/agent_optimization_jobs/{_D}"),
    ("POST", rf"/agent_optimization_jobs/{_D}:cancel"),
    ("POST", rf"/agent_optimization_jobs/{_D}/candidates/{_D}:promote"),
    # build
    ("PUT DELETE", rf"/routines/{_D}"),
    ("POST", rf"/routines/{_D}:(enable|disable|dispatch_async)"),
    ("POST", r"/memory_stores"),
    ("DELETE", rf"/memory_stores/{_D}"),
    ("POST", rf"/memory_stores/{_D}:delete_scope"),
    ("DELETE", rf"/toolboxes/{_D}"),
    ("DELETE", rf"/skills/{_D}"),
    ("DELETE", rf"/openai/v1/(files|vector_stores)/{_D}"),
    ("POST", rf"/openai/v1/(fine_tuning/jobs|batches)/{_D}/cancel"),
)

_NEVER = re.compile(
    r"listkeys|listsecrets|regeneratekey|getconnectionwithcredentials|/credentials",
    re.IGNORECASE,
)
_TRICKS = re.compile(r"%2e|%2f|%5c|%23|%3f|\\", re.IGNORECASE)
_HEADERS = {"foundry-features", "content-type", "if-match", "if-none-match", "operation-id"}
_PARAMS = {"api-version", "force", "clusterdisposition"}


class ChangeRefused(ServiceError):
    pass


@dataclass(frozen=True)
class ChangeResult:
    status: int
    body: Any = None

    @property
    def message(self) -> str:
        if self.status == 202 or (isinstance(self.body, dict) and _pending(self.body)):
            return "Accepted. The service is still working on it. Press r to refresh."
        return "Done"


def _pending(body: dict) -> bool:
    state = body.get("status") or (body.get("properties") or {}).get("provisioningState")
    return str(state).lower() in ("queued", "creating", "accepted", "updating", "in_progress")


def _matches(rules: tuple[tuple[str, str], ...], method: str, path: str) -> bool:
    return any(
        method in methods.split() and re.fullmatch(pattern, path, re.IGNORECASE)
        for methods, pattern in rules
    )


def check_change(change: Change) -> None:
    """Raise unless this exact kind of change is allowed."""
    method = change.method
    refusal = ChangeRefused(f"azpane does not allow this change: {method} {change.url}")
    try:
        url = httpx.URL(change.url)
    except httpx.InvalidURL as exc:
        raise refusal from exc
    raw = change.url.split("://", 1)[-1]
    if url.scheme != "https" or url.userinfo or url.port or url.query or url.fragment:
        raise refusal
    # The address must reach the service exactly as written.
    if "?" in raw or "#" in raw or _TRICKS.search(raw) or _NEVER.search(url.path):
        raise refusal
    if any(part in (".", "..") for part in raw.split("/")) or "//" in raw:
        raise refusal
    if any(name.lower() not in _HEADERS for name in change.headers or {}):
        raise refusal
    if any(k.lower() not in _PARAMS for k in change.params or {}):
        raise refusal

    if change.audience == "arm":
        if url.host != ARM_HOST or not _matches(ARM_RULES, method, url.path):
            raise refusal
        _check_arm_body(change, url.path, refusal)
        return
    if change.audience != "foundry" or not url.host.endswith(FOUNDRY_HOST_SUFFIX):
        raise refusal
    found = re.fullmatch(rf"/api/projects/{_D}(/.+)", url.path)
    if not found or not _matches(FOUNDRY_RULES, method, found.group(1)):
        raise refusal


def _check_arm_body(change: Change, path: str, refusal: ChangeRefused) -> None:
    body = change.body
    if change.method == "PATCH" and not (isinstance(body, dict) and body):
        raise refusal
    if "/metricalerts/" in path.lower():
        scopes = ((body or {}).get("properties") or {}).get("scopes") or []
        if not scopes or not all(_ACCOUNT_ID.fullmatch(str(s)) for s in scopes):
            raise refusal


def name_to_confirm(change: Change) -> str:
    """What the user must type before something is removed. Empty for other changes."""
    parts = unquote(httpx.URL(change.url).path).rstrip("/").split("/")
    if change.method == "DELETE":
        return parts[-1]
    if parts[-1].lower() == "deleteraiblocklistitems":
        return parts[-2]
    return ""


def az_command(change: Change) -> str:
    """The same request as an az rest command, with secrets hidden."""
    url = str(httpx.URL(change.url, params=change.params or None))
    parts = ["az", "rest", "--method", change.method.lower(), "--url", url]
    if change.audience == "foundry":
        parts += ["--resource", FOUNDRY_RESOURCE]
    if change.headers:
        parts += ["--headers", *[f"{k}={v}" for k, v in change.headers.items()]]
    if change.body is not None:
        parts += ["--body", json.dumps(redact(change.body))]
    return " ".join(shlex.quote(p) for p in parts)


def default_audit_path() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "azpane" / "audit.log"


def record(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


async def audited(
    path: Path, tenant_id: str, change: Change, send: Callable[[], Awaitable[ChangeResult]]
) -> ChangeResult:
    """Log before and after sending. No log, no change. Bodies are not logged."""
    check_change(change)
    entry = {"tenant": tenant_id, "method": change.method, "url": change.url}

    def now(result: str) -> dict[str, Any]:
        return {"time": datetime.now(UTC).isoformat(timespec="seconds"), **entry, "result": result}

    try:
        record(path, now("sending"))
    except OSError as exc:
        raise ChangeRefused(f"Cannot write the audit log {path}: {exc}") from exc
    result = "unknown"
    try:
        outcome = await send()
        result = str(outcome.status)
        return outcome
    except ServiceError as exc:
        result = str(exc.status or "failed")
        raise
    finally:
        try:
            record(path, now(result))
        except OSError:
            pass  # the "sending" line is already there
