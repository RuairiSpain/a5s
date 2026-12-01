"""Databases, containers and queries."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from azpane.api import (
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    ServiceError,
    Split,
    TableView,
    TextView,
    View,
)
from azpane.arm import segment
from azpane.helpers import detail, dig, json_view, show, table, unmarked_detail

API = "2026-07-15"
HOSTS = (".documents.azure.com",)
MAX_ITEMS = 100
STARTER = "SELECT TOP 20 * FROM c"


@dataclass(frozen=True)
class Model:
    """How one Cosmos DB API names its databases and containers."""

    name: str
    databases: str  # empty for the Table API, which has none
    containers: str


NOSQL = Model("NoSQL", "sqlDatabases", "containers")
MODELS = {
    "mongo": Model("MongoDB", "mongodbDatabases", "collections"),
    "EnableCassandra": Model("Cassandra", "cassandraKeyspaces", "tables"),
    "EnableGremlin": Model("Gremlin", "gremlinDatabases", "graphs"),
    "EnableTable": Model("Table", "", "tables"),
}


def model(res: Resource) -> Model:
    if res.kind.lower() == "mongodb":
        return MODELS["mongo"]
    for capability in res.properties.get("capabilities") or []:
        if capability.get("name") in MODELS:
            return MODELS[capability["name"]]
    return NOSQL


async def throughput(ctx: Context, path: str) -> View:
    try:
        return json_view(await ctx.arm_get(f"{path}/throughputSettings/default", API))
    except ServiceError as error:
        if error.status not in (400, 404):
            raise
        return TextView("No dedicated throughput here (shared or serverless).")


def data_workspace(res: Resource, ctx: Context) -> PanelsView:
    """Browse through Resource Manager: Reader on the account is enough."""
    kind = model(res)

    async def databases(_: PanelInput) -> View:
        items = await ctx.arm_get_all(f"{res.id}/{kind.databases}", API)
        return table(items, [("Database", "name")], empty="No databases")

    async def containers(request: PanelInput) -> View:
        parent = res.id
        if kind.databases:
            parent = f"{res.id}/{kind.databases}/{segment(request.selected['name'])}"
        items = await ctx.arm_get_all(f"{parent}/{kind.containers}", API)
        for item in items:
            item["_path"] = f"{parent}/{kind.containers}/{segment(item['name'])}"
        return table(
            items,
            [
                ("Name", "name"),
                (
                    "Partition key",
                    lambda i: dig(i, "properties.resource.partitionKey.paths"),
                ),
                ("Default TTL", "properties.resource.defaultTtl"),
                ("Analytical TTL", "properties.resource.analyticalStorageTtl"),
            ],
            empty="Nothing here",
        )

    async def dedicated(request: PanelInput) -> View:
        return await throughput(ctx, request.selected["_path"])

    async def code(request: PanelInput) -> View:
        if kind is not NOSQL:
            return TextView("Server-side code is listed for the NoSQL API only.")
        rows = []
        for label, path in (
            ("Stored procedure", "storedProcedures"),
            ("Trigger", "triggers"),
            ("Function", "userDefinedFunctions"),
        ):
            for item in await ctx.arm_get_all(f"{request.selected['_path']}/{path}", API):
                rows.append(Row([label, item.get("name", "")], data=item))
        return TableView(["Kind", "Name"], rows, note="" if rows else "None")

    lower = [
        Panel(
            "definition",
            "Definition and index policy",
            unmarked_detail,
            follows="containers",
            size=2,
        ),
        Panel("throughput", "Throughput", dedicated, follows="containers"),
        Panel("code", "Server-side code", code, follows="containers"),
    ]
    if kind.databases:
        top = [
            Panel("databases", "Databases", databases),
            Panel("containers", kind.containers.title(), containers, follows="databases", size=2),
        ]
    else:

        async def tables(_: PanelInput) -> View:
            return await containers(PanelInput())

        top = [Panel("containers", "Tables", tables)]
    return PanelsView(Split([Split(top), Split(lower)], direction="column"))


def endpoint(res: Resource, url: str) -> str:
    """The account URL, checked so the token only goes to Cosmos DB."""
    parts = urlsplit(url)
    if parts.scheme != "https" or not (parts.hostname or "").endswith(HOSTS):
        raise PluginError(f"No supported document endpoint for {res.name}")
    return url


async def run_query(
    res: Resource, ctx: Context, database: str, container: str, text: str
) -> tuple[list[Any], bool]:
    """Run a SELECT. The NoSQL query language cannot change data."""
    if ctx.demo:
        return [{"id": "o-1001", "total": 42.5}, {"id": "o-1002", "total": 12.0}], False

    from azure.core.exceptions import AzureError, HttpResponseError
    from azure.cosmos.aio import CosmosClient

    url = res.properties.get("documentEndpoint")
    if not url:
        url = dig(await ctx.arm_get(res.id, API), "properties.documentEndpoint")
    found: list[Any] = []
    try:
        async with CosmosClient(endpoint(res, url), credential=ctx.credential) as client:
            target = client.get_database_client(database).get_container_client(container)
            async for item in target.query_items(query=text, max_item_count=MAX_ITEMS):
                if len(found) == MAX_ITEMS:
                    return found, True
                found.append(item)
    except HttpResponseError as exc:
        if exc.status_code == 403:
            raise PluginError(
                "Access denied. Queries need the data role Cosmos DB Built-in Data Reader, "
                "and network access to the account."
            ) from exc
        raise PluginError(f"Cosmos DB error: {exc.message}") from exc
    except AzureError as exc:
        raise PluginError(f"Could not reach Cosmos DB: {exc.message}") from exc
    return found, False


def query_view(res: Resource, ctx: Context) -> PanelsView:
    async def containers(_: PanelInput) -> View:
        rows = []
        base = f"{res.id}/sqlDatabases"
        for database in await ctx.arm_get_all(base, API):
            path = f"{base}/{segment(database['name'])}/containers"
            for item in await ctx.arm_get_all(path, API):
                names = (database["name"], item["name"])
                rows.append(Row(list(names), data=names, title=item["name"]))
        return TableView(["Database", "Container"], rows, note="" if rows else "No containers")

    async def results(request: PanelInput) -> View:
        database, container = request.selected
        items, truncated = await run_query(res, ctx, database, container, request.text)
        rows = []
        columns: list[str] = []
        records = [i if isinstance(i, dict) else {"value": i} for i in items]
        for record in records:
            columns += [k for k in record if k not in columns and not k.startswith("_")]
        for record in records:
            rows.append(Row([show(record.get(c)) for c in columns[:12]], data=record))
        note = f"First {MAX_ITEMS} items" if truncated else ""
        return TableView(
            columns[:12] or ["Result"], rows, note=note or ("" if rows else "No items")
        )

    editors = [
        Panel(
            "results",
            "Query",
            results,
            follows="containers",
            prompt="Ctrl+R or F5 runs. Uses request units.",
            multiline=True,
            initial=STARTER,
            size=3,
        ),
        Panel("item", "Selected item", detail, follows="results", size=2),
    ]
    return PanelsView(
        Split(
            [
                Panel("containers", "Containers", containers),
                Split(editors, direction="column", size=3),
            ]
        )
    )
