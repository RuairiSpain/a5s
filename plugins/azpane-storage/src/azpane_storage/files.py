"""Azure Files: shares and their folders."""

from __future__ import annotations

from urllib.parse import urlsplit

from azpane.api import Context, PluginError, Resource, Row, TableView, View
from azpane.helpers import dig, json_view, show

API = "2026-09-01"
LIMIT = 200
HOSTS = (".file.core.windows.net", ".file.storage.azure.net")


def file_endpoint(res: Resource) -> str:
    """The account URL, checked so the token only goes to Azure Files."""
    url = (res.properties.get("primaryEndpoints") or {}).get("file", "")
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(HOSTS):
        raise PluginError(f"No supported file endpoint for {res.name}")
    return url


async def file_shares(res: Resource, ctx: Context) -> TableView:
    """Listed through ARM, so Reader on the account is enough."""
    items = await ctx.arm_get_all(f"{res.id}/fileServices/default/shares", API)
    rows = []
    for item in items:
        name = item["name"]
        rows.append(
            Row(
                [
                    name,
                    show(dig(item, "properties.shareQuota")),
                    show(dig(item, "properties.accessTier")),
                    show(dig(item, "properties.enabledProtocols")),
                    show(dig(item, "properties.lastModifiedTime")),
                ],
                open=_opener(res, ctx, name, "", dig(item, "properties.enabledProtocols")),
                data=item,
                title=name,
            )
        )
    return TableView(
        ["Share", "Quota (GiB)", "Tier", "Protocol", "Last modified"],
        rows,
        note="Enter lists files" if rows else "No file shares",
    )


def _opener(res: Resource, ctx: Context, share: str, folder: str, protocol: str):
    async def open_folder() -> View:
        if str(protocol).upper() == "NFS":
            raise PluginError("NFS shares cannot be listed over the REST API.")
        return await files(res, ctx, share, folder)

    return open_folder


async def _list(res: Resource, ctx: Context, share: str, folder: str):
    """Return (entries, truncated). An entry is (name, is_folder, size, modified)."""
    if ctx.demo:
        if not folder:
            return [("reports", True, None, None), ("notes.txt", False, 214, "2026-11-28")], False
        return [("november.csv", False, 90_112, "2026-11-30")], False

    from azure.core.exceptions import AzureError, HttpResponseError
    from azure.storage.fileshare.aio import ShareClient

    entries = []
    try:
        # "backup" intent lets a data role read, in place of an account key.
        async with ShareClient(
            file_endpoint(res), share, credential=ctx.credential, token_intent="backup"
        ) as client:
            directory = client.get_directory_client(folder)
            async for item in directory.list_directories_and_files(include=["timestamps"]):
                if len(entries) == LIMIT:
                    return entries, True
                is_folder = bool(item["is_directory"])
                entries.append(
                    (
                        item["name"],
                        is_folder,
                        None if is_folder else item.get("size"),
                        item.get("last_modified"),
                    )
                )
    except HttpResponseError as exc:
        if exc.status_code == 403:
            raise PluginError(
                "Access denied. Listing files needs a role such as Storage File Data "
                "Privileged Reader, and network access to the account."
            ) from exc
        raise PluginError(f"Storage error: {exc.message}") from exc
    except AzureError as exc:
        raise PluginError(f"Could not reach storage: {exc.message}") from exc
    return entries, False


async def files(res: Resource, ctx: Context, share: str, folder: str) -> TableView:
    entries, truncated = await _list(res, ctx, share, folder)
    rows = []
    for name, is_folder, size, modified in entries:
        path = f"{folder}/{name}".strip("/")
        detail = {"path": path, "bytes": size, "last_modified": modified}
        rows.append(
            Row(
                [name + ("/" if is_folder else ""), show(size), str(modified or "")],
                open=_opener(res, ctx, share, path, "") if is_folder else _info(detail),
                data=detail,
                title=name,
            )
        )
    note = f"Showing the first {LIMIT} entries" if truncated else ""
    return TableView(
        ["Name", "Bytes", "Last modified"], rows, note=note or ("" if rows else "Empty")
    )


def _info(detail: dict):
    async def open_info() -> View:
        return json_view(detail)

    return open_info
