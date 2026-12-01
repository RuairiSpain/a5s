"""Small async client for ARM and Resource Graph."""

from __future__ import annotations

import asyncio
import json
import random
import re
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any

import httpx

from .api import Change, ServiceError
from .writes import ChangeResult, check_change

ARM = "https://management.azure.com"
SCOPE = f"{ARM}/.default"
TENANTS_API = "2022-12-01"
GRAPH_API = "2021-03-01"
PAGE_SIZE = 1000
SUBSCRIPTIONS_PER_QUERY = 1000
MAX_ATTEMPTS = 4


@dataclass(frozen=True)
class Audience:
    """Where a token may go, and what may be done with it."""

    scope: str
    hosts: tuple[str, ...]  # exact names, or suffixes starting with "."
    get_path: str = ".*"  # regex a GET path must match
    post_path: str = ""  # regex a POST path must match; empty means no POST
    hint: str = ""


# Plugins are read-only, so the only POSTs are queries and prompts.
AUDIENCES = {
    "foundry": Audience(
        "https://ai.azure.com/.default",
        (".services.ai.azure.com",),
        # Prompts, and listing the memories of one scope.
        post_path=r".*/openai(/v1)?/responses|/api/projects/[^/]+/memory_stores/[^/]+/items:list",
        hint="Check your Foundry role on the project (for example Foundry User).",
    ),
    "search": Audience(
        "https://search.azure.com/.default",
        (".search.windows.net",),
        post_path=r".*(/docs/search\.post\.search|/retrieve)",
        hint=(
            "Search needs role-based access enabled, plus a role such as Search Service "
            "Contributor (definitions) or Search Index Data Reader (queries)."
        ),
    ),
    "graph": Audience(
        "https://graph.microsoft.com/.default",
        ("graph.microsoft.com",),
        hint=(
            "Your directory role or the Azure CLI sign-in may not include the "
            "Microsoft Graph permission this view needs."
        ),
    ),
    "fabric": Audience(
        "https://api.fabric.microsoft.com/.default",
        ("api.fabric.microsoft.com",),
        hint="Check your Fabric workspace role. Some views need a Fabric administrator.",
    ),
    # Lists and versions only. Reading a secret value is not possible here.
    "keyvault": Audience(
        "https://vault.azure.net/.default",
        (".vault.azure.net",),
        get_path=(
            r"/(secrets|keys|certificates|deletedsecrets|deletedkeys|deletedcertificates)"
            r"(/[0-9A-Za-z-]+/versions)?/?|/keys/[0-9A-Za-z-]+/rotationpolicy"
        ),
        hint="Listing needs a data role such as Key Vault Reader, or an access policy.",
    ),
    "logs": Audience(
        "https://api.loganalytics.io/.default",
        ("api.loganalytics.io",),
        get_path="",
        post_path=r"/v1/workspaces/[^/]+/query",
        hint="You need a role such as Log Analytics Reader on the workspace.",
    ),
    "appinsights": Audience(
        "https://api.applicationinsights.io/.default",
        ("api.applicationinsights.io",),
        get_path="",
        post_path=r"/v1/apps/[^/]+/query",
        hint="You need Reader or Monitoring Reader on the component.",
    ),
    "acr": Audience(
        "https://containerregistry.azure.net/.default",
        (".azurecr.io",),
        get_path=r"/acr/v1/.+",
        hint=(
            "You need AcrPull. Registries using ABAC need Repository Reader, and "
            "Repository Catalog Lister to list repositories."
        ),
    ),
}


class AzureError(ServiceError):
    pass


# The only ARM POSTs a plugin may make. They read data.
_NAME = r"[^/?#%]+"
_SUBSCRIPTION = rf"/subscriptions/{_NAME}"
_SERVICES = r"/providers/Microsoft\.CognitiveServices"
_ACCOUNT = rf"{_SUBSCRIPTION}/resourceGroups/{_NAME}{_SERVICES}/accounts/{_NAME}"
# POST requests that only read. Nothing else may be queried this way.
ARM_QUERY_PATHS = (
    rf"{_SUBSCRIPTION}(/resourceGroups/{_NAME})?/providers/Microsoft\.CostManagement/query",
    rf"{_SUBSCRIPTION}{_SERVICES}/(calculateModelCapacity|checkDomainAvailability)",
    rf"{_SUBSCRIPTION}{_SERVICES}/locations/{_NAME}/checkSkuAvailability",
    rf"{_ACCOUNT}/evaluateDeploymentPolicies",
    rf"{_ACCOUNT}/projects/{_NAME}/applications/{_NAME}/listAgents",
)
MAX_LINE = 4000


def check_arm_query(path: str) -> None:
    if not any(re.fullmatch(p, path) for p in ARM_QUERY_PATHS) or "/.." in path:
        raise AzureError("Plugins may not POST to this Resource Manager address")


def check_url(url: str, audience: str, method: str = "GET") -> str:
    """Return the token scope, or refuse. Stops tokens going to the wrong place."""
    if audience not in AUDIENCES:
        raise AzureError(f"Unknown audience: {audience}")
    rules = AUDIENCES[audience]
    try:
        parts = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise AzureError("Invalid service URL") from exc
    host_ok = any(
        parts.host.endswith(h) if h.startswith(".") else parts.host == h for h in rules.hosts
    )
    if parts.scheme != "https" or parts.userinfo or parts.port or not host_ok:
        raise AzureError(f"Refusing to send a {audience} token to this address")
    pattern = {"GET": rules.get_path, "POST": rules.post_path}.get(method, "")
    if not pattern or not re.fullmatch(pattern, parts.path):
        raise AzureError(f"Plugins may not {method} this {audience} address")
    return rules.scope


def acr_scope(path: str) -> str:
    """The registry permission needed for a catalogue or repository path."""
    rest = path.removeprefix("/acr/v1/").strip("/")
    if rest == "_catalog":
        return "registry:catalog:*"
    repository = re.split(r"/_(?:tags|manifests)(?:/|$)", rest)[0]
    return f"repository:{repository}:metadata_read"


@dataclass
class QueryResult:
    rows: list[dict[str, Any]]
    truncated: bool = False


def parse_timespan(value: str | None) -> float:
    """'hh:mm:ss' to seconds. Returns 0 if missing or malformed."""
    try:
        hours, minutes, seconds = (value or "").split(":")
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    except ValueError:
        return 0.0


def _retry_delay(response: httpx.Response, attempt: int) -> float:
    retry_after = response.headers.get("retry-after", "")
    if retry_after.isdigit():
        return float(retry_after)
    reset = parse_timespan(response.headers.get("x-ms-user-quota-resets-after"))
    return reset or float(2**attempt)


class AzureClient:
    def __init__(
        self,
        credential_for: Callable[[str | None], Any],
        http: httpx.AsyncClient | None = None,
        sleep=asyncio.sleep,
    ) -> None:
        self._credential_for = credential_for
        self._credentials: dict[str | None, Any] = {}
        self._http = http or httpx.AsyncClient(timeout=60)
        self._sleep = sleep
        self._graph_wait: dict[str, float] = {}  # tenant -> resume time

    def credential(self, tenant_id: str | None) -> Any:
        if tenant_id not in self._credentials:
            self._credentials[tenant_id] = self._credential_for(tenant_id)
        return self._credentials[tenant_id]

    async def close(self) -> None:
        await self._http.aclose()
        for cred in self._credentials.values():
            await cred.close()

    async def data_request(
        self,
        method: str,
        url: str,
        tenant_id: str,
        audience: str,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        scope = check_url(url, audience, method)
        token = None
        if audience == "acr":
            token = await self._acr_token(url, tenant_id, scope)
        # Only retry reads. A repeated prompt would be billed twice.
        response = await self._send(
            method,
            url,
            tenant_id,
            scope,
            attempts=MAX_ATTEMPTS if method == "GET" else 1,
            extra_headers=headers,
            params=params,
            json=json,
            hint=AUDIENCES[audience].hint,
            bearer=token,
        )
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise AzureError("The service did not return JSON", response.status_code) from exc

    async def _request(
        self, method: str, url: str, tenant_id: str | None, **kwargs: Any
    ) -> httpx.Response:
        # Never send the token anywhere but ARM, including via nextLink.
        if not url.startswith(f"{ARM}/"):
            raise AzureError("Refusing to send a token outside Azure Resource Manager")
        return await self._send(method, url, tenant_id, SCOPE, **kwargs)

    async def _send(
        self,
        method: str,
        url: str,
        tenant_id: str | None,
        scope: str,
        attempts: int = MAX_ATTEMPTS,
        extra_headers: dict[str, str] | None = None,
        hint: str = "",
        bearer: str | None = None,
        json_body: bool = False,
        **kwargs: Any,
    ) -> httpx.Response:
        if bearer is None:
            bearer = await self._token(tenant_id, scope)
        headers = {**(extra_headers or {}), "Authorization": f"Bearer {bearer}"}
        if json_body:  # a change may name its own type, such as a merge patch
            headers.setdefault("Content-Type", "application/json")
        for attempt in range(1, attempts + 1):
            try:
                response = await self._http.request(method, url, headers=headers, **kwargs)
            except httpx.HTTPError as exc:
                raise AzureError(f"Network error: {exc}") from exc
            if response.status_code in (429, 503) and attempt < attempts:
                await self._sleep(_retry_delay(response, attempt) + random.random())
                continue
            break
        if response.is_error:
            self._raise(response, hint)
        return response

    @staticmethod
    def _raise(response: httpx.Response, hint: str) -> None:
        try:
            error = response.json()["error"]
            detail = f"{error.get('code')}: {error.get('message')}"
        except (ValueError, KeyError, TypeError, AttributeError):
            detail = response.reason_phrase
        if hint and response.status_code in (401, 403):
            detail = f"{detail}\n{hint}"
        raise AzureError(f"HTTP {response.status_code}. {detail}", response.status_code)

    async def _token(self, tenant_id: str | None, scope: str) -> str:
        try:
            return (await self.credential(tenant_id).get_token(scope)).token
        except Exception as exc:
            hint = f"az login --tenant {tenant_id}" if tenant_id else "az login"
            raise AzureError(f"Sign-in failed. Try: {hint}\n{exc}", 401) from exc

    async def _acr_token(self, url: str, tenant_id: str, scope: str) -> str:
        """Exchange the Entra token for one limited to this registry and action."""
        parts = httpx.URL(url)
        base = f"https://{parts.host}/oauth2"
        form = {
            "grant_type": "access_token",
            "service": parts.host,
            "tenant": tenant_id,
            "access_token": await self._token(tenant_id, scope),
        }
        refresh = await self._form(f"{base}/exchange", form, "refresh_token")
        form = {
            "grant_type": "refresh_token",
            "service": parts.host,
            "scope": acr_scope(parts.path),
            "refresh_token": refresh,
        }
        return await self._form(f"{base}/token", form, "access_token")

    async def _form(self, url: str, form: dict[str, str], field: str) -> str:
        try:
            response = await self._http.post(url, data=form)
            response.raise_for_status()
            return response.json()[field]
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            hint = AUDIENCES["acr"].hint
            raise AzureError(f"HTTP {status}. Registry sign-in failed.\n{hint}", status) from exc
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            raise AzureError(f"Registry sign-in failed: {type(exc).__name__}") from exc

    async def get(
        self,
        path: str,
        api_version: str,
        tenant_id: str | None,
        params: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if not path.startswith("/"):
            raise AzureError("ARM paths must start with '/'")
        query = {**(params or {}), "api-version": api_version}
        return (await self._request("GET", f"{ARM}{path}", tenant_id, params=query)).json()

    async def get_all(
        self,
        path: str,
        api_version: str,
        tenant_id: str | None,
        params: dict[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        """GET an ARM collection, following nextLink."""
        body = await self.get(path, api_version, tenant_id, params)
        items = list(body.get("value", []))
        while url := body.get("nextLink"):
            body = (await self._request("GET", url, tenant_id)).json()
            items.extend(body.get("value", []))
        return items

    async def arm_query(
        self, path: str, api_version: str, tenant_id: str, body: Any
    ) -> dict[str, Any]:
        check_arm_query(path)
        response = await self._request(
            "POST",
            f"{ARM}{path}",
            tenant_id,
            attempts=1,
            params={"api-version": api_version},
            json=body,
            hint="Cost data needs a role such as Cost Management Reader.",
        )
        return response.json() if response.content else {}

    async def stream(
        self,
        url: str,
        tenant_id: str,
        audience: str,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        """GET a text stream. It ends when the service closes it."""
        scope = check_url(url, audience, "GET")
        sent = {
            **(headers or {}),
            "Authorization": f"Bearer {await self._token(tenant_id, scope)}",
        }
        timeout = httpx.Timeout(60, read=None)
        try:
            async with self._http.stream(
                "GET", url, headers=sent, params=params, timeout=timeout
            ) as response:
                if response.status_code != 200:
                    await response.aread()
                    self._raise(response, AUDIENCES[audience].hint)
                async for line in response.aiter_lines():
                    yield line[:MAX_LINE]
        except httpx.HTTPError as exc:
            raise AzureError(f"Network error: {exc}") from exc

    async def change(self, change: Change, tenant_id: str) -> ChangeResult:
        """Send one change, once. The write allow-list is checked again here."""
        check_change(change)
        if change.audience == "arm":
            scope, hint = SCOPE, "You need a role that can change this resource."
        else:
            scope = AUDIENCES[change.audience].scope
            hint = AUDIENCES[change.audience].hint
        response = await self._send(
            change.method,
            change.url,
            tenant_id,
            scope,
            attempts=1,
            extra_headers=change.headers,
            params=change.params,
            content=None if change.body is None else json.dumps(change.body).encode(),
            json_body=change.body is not None,
            hint=hint,
        )
        try:
            body = response.json() if response.content else {}
        except ValueError:
            body = {}
        return ChangeResult(response.status_code, body)

    async def graph(
        self,
        query: str,
        tenant_id: str,
        subscriptions: list[str] | None = None,
        max_rows: int = 20_000,
    ) -> QueryResult:
        """Run a Resource Graph query with paging and quota back-off.

        Queries need an ordered, non-dynamic column (such as id) to page.
        """
        if subscriptions is not None and not subscriptions:
            return QueryResult([])  # an empty list would otherwise mean "all"
        batches: list[list[str] | None] = [None]
        if subscriptions:
            size = SUBSCRIPTIONS_PER_QUERY
            batches = [subscriptions[i : i + size] for i in range(0, len(subscriptions), size)]
        result = QueryResult([])
        for batch in batches:
            skip_token: str | None = None
            while True:
                if len(result.rows) >= max_rows:
                    result.truncated = True
                    return result
                options: dict[str, Any] = {"$top": PAGE_SIZE, "resultFormat": "objectArray"}
                if skip_token:
                    options["$skipToken"] = skip_token
                payload: dict[str, Any] = {"query": query, "options": options}
                if batch:
                    payload["subscriptions"] = batch
                body = await self._graph_page(tenant_id, payload)
                result.rows.extend(body.get("data", []))
                skip_token = body.get("$skipToken")
                if str(body.get("resultTruncated", "")).lower() == "true" and not skip_token:
                    result.truncated = True
                if not skip_token:
                    break
        if len(result.rows) > max_rows:
            del result.rows[max_rows:]
            result.truncated = True
        return result

    async def _graph_page(self, tenant_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        loop = asyncio.get_running_loop()
        wait = self._graph_wait.get(tenant_id, 0) - loop.time()
        if wait > 0:
            await self._sleep(wait)
        response = await self._request(
            "POST",
            f"{ARM}/providers/Microsoft.ResourceGraph/resources",
            tenant_id,
            params={"api-version": GRAPH_API},
            json=payload,
        )
        if response.headers.get("x-ms-user-quota-remaining") == "0":
            reset = parse_timespan(response.headers.get("x-ms-user-quota-resets-after"))
            self._graph_wait[tenant_id] = loop.time() + reset
        return response.json()
