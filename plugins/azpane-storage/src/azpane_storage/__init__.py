"""Storage accounts: blobs, files, queues, tables, settings and metrics.

Listing uses Azure Resource Manager or the data plane with your Entra sign-in.
Account keys are never read, and file or blob contents are never downloaded.
"""

from __future__ import annotations

from urllib.parse import urlsplit

from azpane.api import (
    API_VERSION,
    Action,
    ActionResult,
    Context,
    PluginError,
    Resource,
    Row,
    Tab,
    TableView,
    View,
)
from azpane.arm import categories
from azpane.helpers import browser, json_view
from azpane.metrics import charts

from .demo import RESOURCES, respond
from .files import file_shares
from .management import METRICS, SPECS, network

ARM_API = "2026-09-01"
BLOB_LIMIT = 200
BLOB_HOSTS = (".blob.core.windows.net", ".blob.storage.azure.net")


class StoragePlugin:
    api_version = API_VERSION
    name = "storage"
    resource_types = ("microsoft.storage/storageaccounts",)
    aliases = ("st", "storage")
    demo_resources = RESOURCES

    def tabs(self, res: Resource) -> list[Tab]:
        return [
            Tab("containers", "Blobs"),
            Tab("files", "Files"),
            Tab("manage", "Capabilities"),
            Tab("metrics", "Metrics"),
            Tab("network", "Network"),
            Tab("endpoints", "Endpoints"),
        ]

    def actions(self, res: Resource) -> list[Action]:
        return [Action("e", "Copy blob endpoint", copy_endpoint)]

    def demo(self, method: str, url: str, params: dict, body: object) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "containers":
            return await containers(res, ctx)
        if tab_id == "files":
            return await file_shares(res, ctx)
        if tab_id == "manage":
            return browser(categories(ctx, res, ARM_API, SPECS))
        if tab_id == "metrics":
            return charts(ctx, res.id, METRICS)
        if tab_id == "network":
            return network(res)
        if tab_id == "endpoints":
            endpoints = res.properties.get("primaryEndpoints") or {}
            return TableView(
                ["Service", "Endpoint"],
                [Row([k, v]) for k, v in sorted(endpoints.items())],
                note="" if endpoints else "No endpoints reported",
            )
        raise PluginError(f"Unknown tab: {tab_id}")


async def copy_endpoint(res: Resource, ctx: Context) -> ActionResult:
    url = (res.properties.get("primaryEndpoints") or {}).get("blob")
    if not url:
        return ActionResult("This account has no blob endpoint")
    return ActionResult(f"Copied {url}", clipboard=url)


async def containers(res: Resource, ctx: Context) -> TableView:
    """Listed through ARM, so Reader on the account is enough."""
    items = await ctx.arm_get_all(f"{res.id}/blobServices/default/containers", ARM_API)
    rows = []
    for item in items:
        name, props = item["name"], item.get("properties") or {}
        rows.append(
            Row(
                [
                    name,
                    props.get("publicAccess", ""),
                    props.get("leaseState", ""),
                    props.get("lastModifiedTime", ""),
                ],
                open=_opener(res, ctx, name, ""),
                title=name,
            )
        )
    return TableView(
        ["Container", "Public access", "Lease", "Last modified"],
        rows,
        note="Enter lists blobs" if rows else "No containers",
    )


def _opener(res: Resource, ctx: Context, container: str, prefix: str):
    async def open_folder() -> View:
        return await blobs(res, ctx, container, prefix)

    return open_folder


def blob_endpoint(res: Resource) -> str:
    """The account URL, checked so the token only goes to Azure Storage."""
    url = (res.properties.get("primaryEndpoints") or {}).get("blob", "")
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(BLOB_HOSTS):
        raise PluginError(f"No supported blob endpoint for {res.name}")
    return url


async def _list(res: Resource, ctx: Context, container: str, prefix: str):
    """Return (entries, truncated). An entry is (name, is_folder, size, modified, tier)."""
    if ctx.demo:
        if not prefix:
            return [
                ("2026/", True, None, None, ""),
                ("readme.md", False, 812, "2026-11-20", "Hot"),
            ], False
        return [(f"{prefix}orders.parquet", False, 4_812_331, "2026-11-30", "Cool")], False

    from azure.core.exceptions import AzureError, HttpResponseError
    from azure.storage.blob.aio import BlobPrefix, ContainerClient

    entries = []
    try:
        async with ContainerClient(
            blob_endpoint(res), container, credential=ctx.credential
        ) as client:
            async for item in client.walk_blobs(name_starts_with=prefix or None, delimiter="/"):
                if len(entries) == BLOB_LIMIT:
                    return entries, True
                if isinstance(item, BlobPrefix):
                    entries.append((item.name, True, None, None, ""))
                else:
                    tier = str(getattr(item, "blob_tier", None) or "")
                    entries.append((item.name, False, item.size, item.last_modified, tier))
    except HttpResponseError as exc:
        if exc.status_code == 403:
            raise PluginError(
                "Access denied. Listing blobs needs a data role such as "
                "Storage Blob Data Reader, and network access to the account."
            ) from exc
        raise PluginError(f"Storage error: {exc.message}") from exc
    except AzureError as exc:
        raise PluginError(f"Could not reach storage: {exc.message}") from exc
    return entries, False


async def blob_properties(res: Resource, ctx: Context, container: str, name: str) -> View:
    """Properties and metadata only. The content is never read."""
    if ctx.demo:
        return json_view({"name": name, "content_type": "text/markdown", "metadata": {}})

    from azure.core.exceptions import AzureError
    from azure.storage.blob.aio import BlobClient

    try:
        async with BlobClient(
            blob_endpoint(res), container, name, credential=ctx.credential
        ) as client:
            found = await client.get_blob_properties()
    except AzureError as exc:
        raise PluginError(f"Storage error: {exc.message}") from exc
    settings = found.content_settings
    return json_view(
        {
            "name": found.name,
            "size": found.size,
            "type": str(found.blob_type),
            "tier": str(found.blob_tier or ""),
            "content_type": settings.content_type if settings else None,
            "created": found.creation_time,
            "last_modified": found.last_modified,
            "lease": found.lease.state if found.lease else None,
            "version_id": found.version_id,
            "metadata": found.metadata,
        }
    )


def _file_opener(res: Resource, ctx: Context, container: str, name: str):
    async def open_file() -> View:
        return await blob_properties(res, ctx, container, name)

    return open_file


async def blobs(res: Resource, ctx: Context, container: str, prefix: str) -> TableView:
    entries, truncated = await _list(res, ctx, container, prefix)
    rows = []
    for name, is_folder, size, modified, tier in entries:
        label = name[len(prefix) :]
        make = _opener if is_folder else _file_opener
        rows.append(
            Row(
                [label, "" if is_folder else f"{size:,}", str(modified or ""), tier],
                open=make(res, ctx, container, name),
                title=label,
            )
        )
    note = f"Showing the first {BLOB_LIMIT} entries" if truncated else ""
    return TableView(
        ["Name", "Bytes", "Last modified", "Tier"],
        rows,
        note=note or ("" if rows else "Empty"),
    )
