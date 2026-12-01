"""Foundry IQ: knowledge bases, knowledge sources and retrieval."""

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
    Split,
    Tab,
    TextView,
    View,
)
from azpane.helpers import detail, dig, json_view, table
from azpane.redact import redact

from .demo import respond

API = "2026-10-01"
SEARCH = "microsoft.search/searchservices"


def key(name: str) -> str:
    return "('" + quote(name.replace("'", "''"), safe="'") + "')"


async def call(ctx: Context, res: Resource, path: str, method: str = "GET", body: Any = None):
    return await ctx.request(
        method,
        f"https://{res.name}.search.windows.net{path}",
        audience="search",
        params={"api-version": API},
        json=body,
    )


class FoundryIQPlugin:
    api_version = API_VERSION
    name = "foundry-iq"
    resource_types = (SEARCH,)
    aliases = ("iq",)

    def tabs(self, res: Resource) -> list[Tab]:
        return [Tab("bases", "Knowledge bases"), Tab("sources", "Knowledge sources")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "bases":
            return bases_workspace(res, ctx)
        if tab_id == "sources":
            return sources_workspace(res, ctx)
        raise PluginError(f"Unknown tab: {tab_id}")


def retrieval_request(base: dict, question: str) -> dict:
    """Model-backed bases take messages. Others take a search intent."""
    effort = dig(base, "retrievalReasoningEffort.kind")
    if base.get("models") and effort != "minimal":
        content = [{"type": "text", "text": question}]
        return {"messages": [{"role": "user", "content": content}], "includeActivity": True}
    return {"intents": [{"type": "semantic", "search": question}], "includeActivity": True}


def render_retrieval(body: dict) -> str:
    lines = ["ANSWER OR GROUNDING DATA", ""]
    for item in body.get("response") or []:
        lines += [part.get("text", "") for part in item.get("content") or []]
    lines += ["", f"REFERENCES ({len(body.get('references') or [])})"]
    for ref in body.get("references") or []:
        score = ref.get("rerankerScore")
        source = redact(ref.get("sourceData") or {})
        title = source.get("title") or ref.get("docKey") or ref.get("blobUrl") or ""
        lines.append(
            f"  [{ref.get('id')}] {ref.get('type')} {title}"
            + (f"  score {score:.2f}" if score is not None else "")
        )
    lines += ["", "ACTIVITY"]
    for step in body.get("activity") or []:
        extra = [
            f"{step[k]:,} {label}"
            for k, label in (("inputTokens", "in"), ("outputTokens", "out"))
            if isinstance(step.get(k), int)
        ]
        problem = dig(step, "error.message") or dig(step, "warning.message")
        lines.append(
            f"  {step.get('type')}  {step.get('elapsedMs', '?')} ms  "
            f"{', '.join(extra)}  {problem}".rstrip()
        )
    return "\n".join(lines)


def bases_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def bases(_: PanelInput) -> View:
        items = (await call(ctx, res, "/knowledgebases")).get("value", [])
        return table(
            items,
            [
                ("Knowledge base", "name"),
                ("Sources", lambda b: len(b.get("knowledgeSources") or [])),
                ("Effort", "retrievalReasoningEffort.kind"),
                ("Output", "outputMode"),
                ("Description", "description"),
            ],
            empty="No knowledge bases",
        )

    async def sources(request: PanelInput) -> View:
        return table(
            request.selected.get("knowledgeSources") or [],
            [("Source", "name")],
            empty="No sources",
        )

    async def retrieve(request: PanelInput) -> View:
        name = request.selected["name"]
        body = await call(
            ctx,
            res,
            f"/knowledgebases{key(name)}/retrieve",
            "POST",
            retrieval_request(request.selected, request.text),
        )
        return TextView(render_retrieval(body))

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("bases", "Knowledge bases", bases, size=3),
                        Panel("sources", "Sources used", sources, follows="bases"),
                        Panel("definition", "Definition", detail, follows="bases", size=2),
                    ],
                    size=2,
                ),
                Panel(
                    "retrieve",
                    "Retrieve (may use tokens)",
                    retrieve,
                    follows="bases",
                    prompt="Ask the selected knowledge base, then press Enter",
                    size=3,
                ),
            ],
            direction="column",
        )
    )


def sources_workspace(res: Resource, ctx: Context) -> PanelsView:
    async def sources(_: PanelInput) -> View:
        items = (await call(ctx, res, "/knowledgesources")).get("value", [])
        return table(
            items,
            [("Source", "name"), ("Kind", "kind"), ("Description", "description")],
            empty="No knowledge sources",
        )

    async def status(request: PanelInput) -> View:
        name = request.selected["name"]
        return json_view(await call(ctx, res, f"/knowledgesources{key(name)}/status"))

    async def files(request: PanelInput) -> View:
        if request.selected.get("kind") != "file":
            return TextView("Only file knowledge sources list their files.")
        name = request.selected["name"]
        body = await call(ctx, res, f"/knowledgesources{key(name)}/files")
        return table(
            body.get("value", []),
            [
                ("File", lambda f: f.get("fileName") or f.get("name") or f.get("id")),
                ("Bytes", lambda f: f.get("sizeInBytes") or f.get("size")),
                ("Status", "status"),
            ],
            empty="No files",
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel("sources", "Knowledge sources", sources, size=3),
                        Panel("definition", "Definition", detail, follows="sources", size=2),
                    ]
                ),
                Split(
                    [
                        Panel("status", "Sync status", status, follows="sources"),
                        Panel("files", "Files", files, follows="sources"),
                    ]
                ),
            ],
            direction="column",
        )
    )
