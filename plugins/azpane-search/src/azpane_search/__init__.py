"""Azure AI Search: indexes, queries, indexers and service limits."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    Split,
    Tab,
    TableView,
    View,
)
from azpane.helpers import Category, browser, detail, dig, json_view, settings, show, table

from .demo import respond

API = "2026-10-01"
SEARCH = "microsoft.search/searchservices"
TOP = 20


def endpoint(res: Resource) -> str:
    return f"https://{res.name}.search.windows.net"


def key(name: str) -> str:
    """An OData key segment such as ('my-index')."""
    return "('" + quote(name.replace("'", "''"), safe="'") + "')"


async def call(ctx: Context, res: Resource, path: str, method: str = "GET", body: Any = None):
    return await ctx.request(
        method,
        f"{endpoint(res)}{path}",
        audience="search",
        params={"api-version": API},
        json=body,
    )


async def listing(ctx: Context, res: Resource, path: str) -> list[dict]:
    return list((await call(ctx, res, path)).get("value", []))


def size(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:,.0f} {unit}" if unit == "B" else f"{value:,.1f} {unit}"
        value /= 1024
    return f"{value:,.1f} TB"


class SearchPlugin:
    api_version = API_VERSION
    name = "search"
    resource_types = (SEARCH,)
    aliases = ("search", "srch")

    def tabs(self, res: Resource) -> list[Tab]:
        return [
            Tab("indexes", "Indexes"),
            Tab("indexers", "Indexers"),
            Tab("objects", "Objects"),
            Tab("service", "Service"),
        ]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "indexes":
            return indexes_workspace(res, ctx)
        if tab_id == "indexers":
            return indexers_workspace(res, ctx)
        if tab_id == "objects":
            return browser(
                [
                    objects(res, ctx, "Data sources", "/datasources", "type"),
                    objects(res, ctx, "Skillsets", "/skillsets", "description"),
                    objects(res, ctx, "Synonym maps", "/synonymmaps", "format"),
                    objects(res, ctx, "Aliases", "/aliases", "indexes"),
                ]
            )
        if tab_id == "service":
            return await service(res, ctx)
        raise PluginError(f"Unknown tab: {tab_id}")


def objects(res: Resource, ctx: Context, name: str, path: str, second: str) -> Category:
    async def load() -> View:
        items = await listing(ctx, res, path)
        return table(
            items, [("Name", "name"), (second.title(), second)], empty=f"No {name.lower()}"
        )

    return Category(name, load)


def indexes_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def indexes(_: PanelInput) -> View:
        items = await listing(ctx, res, "/indexes")
        try:
            stats = {s["name"]: s for s in await listing(ctx, res, "/indexstats")}
        except PluginError:
            stats = {}

        def stat(field: str):
            return lambda i: stats.get(i["name"], {}).get(field)

        return table(
            items,
            [
                ("Index", "name"),
                ("Documents", stat("documentCount")),
                ("Size", lambda i: size(stat("storageSize")(i))),
                ("Vectors", lambda i: size(stat("vectorIndexSize")(i))),
            ],
            empty="No indexes",
        )

    async def fields(request: PanelInput) -> View:
        def flags(field: dict) -> str:
            names = ("key", "searchable", "filterable", "sortable", "facetable", "retrievable")
            return " ".join(n for n in names if field.get(n))

        return table(
            request.selected.get("fields", []),
            [("Field", "name"), ("Type", "type"), ("Dims", "dimensions"), ("Attributes", flags)],
            empty="No fields",
        )

    async def query(request: PanelInput) -> View:
        name = request.selected["name"]
        body = await call(
            ctx,
            res,
            f"/indexes{key(name)}/docs/search.post.search",
            "POST",
            {"search": request.text, "top": TOP, "count": True},
        )
        return results(request.selected, body)

    async def document(request: PanelInput) -> View:
        return json_view(shorten(request.selected))

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("indexes", "Indexes", indexes, size=2),
                        Panel("fields", "Fields", fields, follows="indexes", size=3),
                        Panel("definition", "Definition", detail, follows="indexes", size=2),
                    ],
                    size=1,
                ),
                Split(
                    [
                        Panel(
                            "query",
                            "Query",
                            query,
                            follows="indexes",
                            prompt="Search the selected index (* for all)",
                            size=3,
                        ),
                        Panel("document", "Document", document, follows="query", size=2),
                    ],
                    size=1,
                ),
            ],
            direction="column",
        )
    )


def results(index: dict, body: dict) -> TableView:
    documents = body.get("value", [])
    columns = [
        f["name"]
        for f in index.get("fields", [])
        if f.get("retrievable", True) and not f.get("dimensions")
    ][:4]
    if not columns and documents:
        columns = [k for k in documents[0] if not k.startswith("@")][:4]
    rows = [
        Row(
            [f"{d.get('@search.score', 0):.3f}", *[show(d.get(c))[:80] for c in columns]],
            data=d,
        )
        for d in documents
    ]
    total = body.get("@odata.count")
    note = f"{total:,} matches, showing {len(rows)}" if total is not None else ""
    return TableView(["Score", *columns], rows, note=note or ("" if rows else "No matches"))


def shorten(value: Any) -> Any:
    """Replace embeddings with their length."""
    if isinstance(value, dict):
        return {k: shorten(v) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) > 8 and all(isinstance(v, (int, float)) for v in value):
            return f"[{len(value)} numbers]"
        return [shorten(v) for v in value]
    return value


def indexers_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def indexers(_: PanelInput) -> View:
        return table(
            await listing(ctx, res, "/indexers"),
            [
                ("Indexer", "name"),
                ("Data source", "dataSourceName"),
                ("Target", "targetIndexName"),
                ("Schedule", "schedule.interval"),
                ("Disabled", "disabled"),
            ],
            empty="No indexers",
        )

    async def history(request: PanelInput) -> View:
        name = request.selected["name"]
        status = await call(ctx, res, f"/indexers{key(name)}/search.status")
        runs = status.get("executionHistory") or []
        return table(
            runs,
            [
                ("Status", "status"),
                ("Started", "startTime"),
                ("Ended", "endTime"),
                ("Processed", "itemsProcessed"),
                ("Failed", "itemsFailed"),
                ("Error", "errorMessage"),
            ],
            empty="No runs",
            note=f"Indexer status: {dig(status, 'status')}",
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("indexers", "Indexers", indexers, size=3),
                        Panel("definition", "Definition", detail, follows="indexers", size=2),
                    ]
                ),
                Split(
                    [
                        Panel("history", "Run history", history, follows="indexers", size=3),
                        Panel("run", "Run detail", detail, follows="history", size=2),
                    ]
                ),
            ],
            direction="column",
        )
    )


async def service(res: Resource, ctx: Context) -> PanelsView:
    async def usage(_: PanelInput) -> View:
        counters = (await call(ctx, res, "/servicestats")).get("counters", {})
        rows = []
        for name, value in counters.items():
            used, quota = value.get("usage") or 0, value.get("quota")
            share = used / quota if quota else 0
            amount = size if name.lower().endswith("size") else "{:,}".format
            rows.append(
                Row(
                    [
                        name,
                        amount(used),
                        amount(quota) if quota else "none",
                        "█" * round(min(share, 1) * 20),
                    ]
                )
            )
        return TableView(["Counter", "Used", "Limit", ""], rows)

    async def configuration(_: PanelInput) -> View:
        props = res.properties
        return settings(
            [
                ("SKU", res.sku.get("name")),
                ("Replicas", props.get("replicaCount")),
                ("Partitions", props.get("partitionCount")),
                ("Semantic ranker", props.get("semanticSearch")),
                ("Public network access", props.get("publicNetworkAccess")),
                ("Key auth disabled", props.get("disableLocalAuth")),
            ]
        )

    return PanelsView(
        Split(
            [
                Panel("usage", "Usage and limits", usage, size=3),
                Panel("config", "Configuration", configuration, size=2),
            ]
        )
    )
