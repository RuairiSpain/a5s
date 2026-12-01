"""The Manage tab: every Cognitive Services resource, drawn from the catalogue.

Pick a kind, then an item. Changes are written as JSON, checked here, then
checked, shown and confirmed by the core before anything is sent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from azpane.api import (
    Change,
    Context,
    Field,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Resource,
    Row,
    ServiceError,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig, json_view
from azpane.redact import HIDDEN, redact

from .catalogue import ACCOUNT_KINDS, API, PROJECT_KINDS, PROVIDER, QUERIES, Kind, Query, Verb
from .common import ARM, seg, status

_OWN = ("id", "name", "type", "systemData", "etag", "_kind", "_path")
_PLACEHOLDER = re.compile(r"<[^<>]*>")
_DELETED = re.compile(r"/locations/([^/]+)/resourceGroups/([^/]+)/deletedAccounts/([^/]+)$", re.I)


@dataclass(frozen=True)
class Scope:
    """Where the paths on one Manage screen start."""

    account: str  # resource ID of the account
    project: str = ""
    location: str = ""
    item: str = ""

    def base(self, scope: str) -> str:
        subscription = "/".join(self.account.split("/")[:3])
        group = "/".join(self.account.split("/")[:5])
        if scope == "account":
            return self.account
        if scope == "project":
            return self.project
        if scope == "item":
            return self.item
        if scope == "group":
            return f"{group}{PROVIDER}"
        if scope == "subscription":
            return f"{subscription}{PROVIDER}"
        if scope == "location":
            if not self.location:
                raise PluginError("The region of this account is not known")
            return f"{subscription}{PROVIDER}/locations/{seg(self.location)}"
        return PROVIDER

    def collection(self, kind: Kind) -> str:
        base = self.base(kind.scope)
        return f"{base}/{kind.path}" if kind.path else base

    def item_of(self, kind: Kind, item: dict) -> str:
        """The address of one listed item. Empty if it cannot be addressed."""
        if kind.shape == "one":
            return self.base(kind.scope)
        if kind.item_path:
            found = _DELETED.search(str(item.get("id", "")))
            if not found:
                return ""
            location, group, name = (seg(part) for part in found.groups())
            at = kind.item_path.format(location=location, group=group, name=name)
            return f"{self.base(kind.scope)}/{at}"
        if not (kind.item or kind.delete or kind.replace or kind.verbs):
            return ""
        name = item.get("name")
        if not isinstance(name, str) or not name:
            return ""
        return f"{self.collection(kind)}/{seg(name.rsplit('/', 1)[-1])}"


# ---- reading ----------------------------------------------------------------


def title_of(item: dict) -> str:
    name = item.get("name")
    if isinstance(name, dict):
        return str(name.get("value") or name.get("localizedValue") or "")
    if name:
        # ARM names a child "account/child": the last part is its own name.
        return str(name).rsplit("/", 1)[-1]
    model = item.get("model")
    if isinstance(model, dict):
        return f"{model.get('name', '')} {model.get('version', '')}".strip()
    return str(
        item.get("skuName") or dig(item, "sku.name") or item.get("resourceType") or item.get("kind")
    )


def about(item: dict) -> str:
    model = dig(item, "properties.model")
    if isinstance(model, dict):
        text = f"{model.get('name', '')} {model.get('version', '')}".strip()
        if text or model.get("assetId"):
            return text or str(model["assetId"])
    elif model:
        return str(model)
    for path in (
        "properties.category",
        "properties.computeType",
        "properties.authType",
        "properties.type",
        "properties.targetPolicyName",
        "properties.displayName",
        "properties.privateEndpoint.id",
        "display.operation",
        "sku.name",
        "model.format",
        "kind",
        "location",
    ):
        if found := dig(item, path):
            return str(found).rsplit("/", 1)[-1]
    return ""


def state_of(item: dict) -> Any:
    if "currentValue" in item and "limit" in item:
        return f"{item['currentValue']:,.0f} of {item['limit']:,.0f}"
    for path in (
        "properties.deploymentState",
        "properties.privateLinkServiceConnectionState.status",
        "properties.state",
        "properties.status",
        "properties.provisioningState",
    ):
        found = dig(item, path)
        if isinstance(found, str) and found:
            return status(found)
    return ""


# ---- writing ----------------------------------------------------------------


def writable(kind: Kind, item: dict) -> dict:
    """An item as a request body: without names, dates and other read-only fields."""
    body = {k: v for k, v in item.items() if k not in _OWN and v is not None}
    if isinstance(body.get("properties"), dict):
        body["properties"] = {
            k: v for k, v in body["properties"].items() if k not in kind.read_only and v is not None
        }
    return body


def editor(value: Any) -> str:
    return json.dumps(value, indent=2, default=str)


def _unfinished(value: Any) -> str:
    """The first placeholder or hidden secret left in a request, if any."""
    if isinstance(value, dict):
        return next(filter(None, (_unfinished(v) for pair in value.items() for v in pair)), "")
    if isinstance(value, list):
        return next(filter(None, map(_unfinished, value)), "")
    if isinstance(value, str) and (value == HIDDEN or _PLACEHOLDER.fullmatch(value)):
        return value
    return ""


def parse(text: str, expect: type = dict) -> Any:
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PluginError(f"Not valid JSON. Line {exc.lineno}: {exc.msg}") from exc
    if not isinstance(value, expect):
        raise PluginError(f"The request must be a JSON {'list' if expect is list else 'object'}")
    if left := _unfinished(value):
        if left == HIDDEN:
            raise PluginError("A hidden secret is still in the text. Type it again or remove it.")
        raise PluginError(f"Replace the placeholder {left}")
    return value


class Screen:
    """One Manage screen: the kinds, what was last read and the changes."""

    def __init__(self, ctx: Context, scope: Scope, kinds: Sequence[Kind]) -> None:
        self.ctx = ctx
        self.scope = scope
        self.kinds = {k.key: k for k in kinds}
        self.latest: dict[str, dict] = {}  # item path to the last full read
        self.seen: dict[str, set[str]] = {}  # collection path to the names in it

    def kind(self, key: str) -> Kind:
        return self.kinds[key]

    def template(self, value: Any, item: dict | None = None) -> Any:
        if callable(value):
            value = value(item or {})
        text = editor(value)
        if self.scope.location:
            for blank in ("<region of the account>", "<region>"):
                text = text.replace(f'"{blank}"', json.dumps(self.scope.location))
        return text

    def change(
        self,
        method: str,
        path: str,
        summary: str,
        body: Any = None,
        params: dict[str, str] | None = None,
    ) -> Change:
        query = {"api-version": API, **(params or {})}
        return Change(method, f"{ARM}{path}", "arm", summary, query, body)

    # ---- operations ---------------------------------------------------------

    def create(self, kind: Kind) -> Operation:
        """n: make a new item of this kind."""
        fields = []
        if not kind.fixed_name:
            fields.append(Field("name", "Name"))
        fields.append(
            Field("body", "Request (JSON)", "multiline", self.template(kind.create or {}))
        )

        def build(_: Any, v: dict) -> Change:
            name = kind.fixed_name or v["name"].strip()
            collection = self.scope.collection(kind)
            if name.lower() in self.seen.get(collection, set()):
                raise PluginError(f"{name} already exists. Select it, then press e or u.")
            body = parse(v["body"])
            return self.change(
                "PUT", f"{collection}/{seg(name)}", f"Create {kind.title.lower()}: {name}", body
            )

        return Operation("n", "New", build, fields, warning=kind.warning)

    def replace_item(self, kind: Kind) -> Operation:
        def fields(item: dict) -> list[Field]:
            current = self.latest.get(item["_path"], item)
            body = editor(redact(writable(kind, current)))
            return [Field("body", "Full definition (JSON)", "multiline", body)]

        def build(item: dict, v: dict) -> Change:
            name = title_of(item)
            return self.change("PUT", item["_path"], f"Replace {name}", parse(v["body"]))

        warning = f"{kind.warning} PUT replaces the whole definition.".strip()
        return Operation("e", "Replace", build, fields, warning=warning)

    def update_item(self, kind: Kind) -> Operation:
        def fields(item: dict) -> list[Field]:
            current = self.latest.get(item["_path"], item)
            body = self.template(kind.update, current)
            return [Field("body", "Fields to change (JSON)", "multiline", body)]

        def build(item: dict, v: dict) -> Change:
            name = title_of(item)
            return self.change("PATCH", item["_path"], f"Update {name}", parse(v["body"]))

        return Operation("u", "Update", build, fields, warning=kind.warning)

    def delete_item(self, kind: Kind) -> Operation:
        fields = []
        if kind.force_option:
            fields.append(Field("force", "Force deletion", "bool", False))
        if kind.keep_option:
            fields.append(Field("keep", "Keep the AKS resources", "bool", True))
        verb = "Purge" if kind.key == "deletedAccounts" else "Delete"

        def build(item: dict, v: dict) -> Change:
            params = {}
            if v.get("force"):
                params["force"] = "true"
            if v.get("keep"):
                params["clusterDisposition"] = "Keep"
            return self.change("DELETE", item["_path"], f"{verb} {title_of(item)}", params=params)

        warning = kind.warning or "This cannot be undone."
        return Operation("d", verb, build, fields, confirm_name=title_of, warning=warning)

    def delete_named(self, kind: Kind) -> Operation:
        """For kinds the service cannot list. The core asks for the name again."""

        def build(_: Any, v: dict) -> Change:
            path = f"{self.scope.collection(kind)}/{seg(v['name'].strip())}"
            return self.change("DELETE", path, f"Delete {kind.title.lower()}: {v['name']}")

        return Operation(
            "d", "Delete by name", build, [Field("name", "Name")], warning="This cannot be undone."
        )

    def verb(self, kind: Kind, verb: Verb) -> Operation:
        fields: Any = ()
        if verb.template is not None:

            def fields(item: dict) -> list[Field]:
                body = self.template(verb.template, self.latest.get(item["_path"], item))
                return [Field("body", "Request (JSON)", "multiline", body)]

        def build(item: dict, v: dict) -> Change:
            name = title_of(item)
            if verb.from_account:
                path = f"{self.scope.account}/{verb.path.replace('{name}', seg(name))}"
            else:
                path = f"{item['_path']}/{verb.path}"
            body = None
            if verb.template is not None:
                blank = verb.template({}) if callable(verb.template) else verb.template
                body = parse(v["body"], type(blank))
            return self.change(verb.method, path, f"{verb.label}: {name}", body)

        return Operation(verb.key, verb.label, build, fields, warning=verb.warning)

    def item_operations(self, kind: Kind) -> list[Operation]:
        found = []
        if kind.create is not None and kind.shape == "list":
            found.append(self.create(kind))
        if kind.replace:
            found.append(self.replace_item(kind))
        if kind.update is not None:
            found.append(self.update_item(kind))
        if kind.delete and kind.shape != "named":
            found.append(self.delete_item(kind))
        found += [self.verb(kind, v) for v in kind.verbs]
        return found

    def kind_operations(self, kind: Kind) -> list[Operation]:
        found = []
        if kind.create is not None and kind.shape != "one":
            found.append(self.create(kind))
        if kind.shape == "named" and kind.delete:
            found.append(self.delete_named(kind))
        return found

    # ---- panels -------------------------------------------------------------

    async def names(self, _: PanelInput) -> View:
        # The first word of the area is enough, and fits beside the name.
        rows = [
            Row([k.title, k.group.split()[0]], data=k.key, title=k.title)
            for k in self.kinds.values()
        ]
        return TableView(["Kind", "Area"], rows, note="Enter on an item opens what is inside it")

    async def items(self, request: PanelInput) -> View:
        kind = self.kind(request.selected)
        if kind.shape == "named":
            return TableView(["Name"], [], note=kind.note)
        collection = self.scope.collection(kind)
        if kind.shape == "one":
            listed = [await self.ctx.arm_get(collection, API)]
        elif kind.shape == "query":
            found = await self.ctx.arm_query(collection, API, {})
            listed = found.get("value") or []
        else:
            listed = await self.ctx.arm_get_all(collection, API)
        self.seen[collection] = {title_of(i).lower() for i in listed}
        rows = []
        for item in listed:
            path = self.scope.item_of(kind, item)
            data = {**item, "_kind": kind.key, "_path": path}
            opens = self._open(kind, path) if kind.children and path else None
            cells = [title_of(item), about(item), state_of(item)]
            rows.append(Row(cells, data=data, title=cells[0], open=opens))
        if rows:
            return TableView(["Name", "Detail", "State"], rows, note=kind.note)
        hint = " n creates one." if kind.create is not None else ""
        return TableView(["Name"], [], note=f"No {kind.title.lower()}.{hint}")

    def _open(self, kind: Kind, path: str):
        async def load() -> View:
            inner = replace(self.scope, item=path)
            if kind.key == "projects":
                inner = replace(inner, project=path)
            return view(self.ctx, inner, kind.children)

        return load

    async def detail(self, request: PanelInput) -> View:
        selected = request.selected
        kind = self.kind(selected["_kind"])
        shown = {k: v for k, v in selected.items() if k not in ("_kind", "_path")}
        path = selected["_path"]
        if path and kind.item and kind.shape == "list":
            try:
                shown = await self.ctx.arm_get(path, API)
                self.latest[path] = {**shown, "_kind": kind.key, "_path": path}
            except ServiceError as exc:
                shown = {"readProblem": str(exc).split("\n")[0], **shown}
        elif path:
            self.latest[path] = selected
        return json_view(shown)


def _only(match: Any, operation: Operation) -> Operation:
    return replace(operation, when=match)


def view(
    ctx: Context, scope: Scope, kinds: Sequence[Kind], queries: Sequence[Query] = ()
) -> PanelsView:
    screen = Screen(ctx, scope, kinds)
    item_operations = [
        _only(lambda d, key=k.key: bool(d) and d.get("_kind") == key and bool(d.get("_path")), o)
        for k in screen.kinds.values()
        for o in screen.item_operations(k)
    ]
    kind_operations = [
        _only(lambda d, key=k.key: d == key, o)
        for k in screen.kinds.values()
        for o in screen.kind_operations(k)
    ]
    left: Any = Panel("kinds", "Kinds", screen.names, size=4, operations=kind_operations)
    middle = Panel(
        "items", "Items", screen.items, follows="kinds", size=4, operations=item_operations
    )
    right: Any = Panel("detail", "Definition", screen.detail, follows="items", size=4)
    if queries:
        tools = {q.key: q for q in queries}

        async def listed(_: PanelInput) -> View:
            return TableView(["Tool"], [Row([q.title], data=q.key) for q in queries])

        async def run(request: PanelInput) -> View:
            return await run_query(ctx, scope, tools[request.selected], request.text)

        def fill(key: str) -> str:
            return editor(tools[key].template({"location": scope.location}))

        left = Split(
            [left, Panel("tools", "Tools (read only)", listed)], direction="column", size=4
        )
        left.children[0].size = 3
        right = Split(
            [
                right,
                Panel(
                    "query",
                    "Tool request",
                    run,
                    follows="tools",
                    multiline=True,
                    fill=fill,
                    prompt="Edit, then Ctrl+R sends it",
                    size=4,
                ),
            ],
            direction="column",
            size=4,
        )
    return PanelsView(Split([left, middle, right]))


async def run_query(ctx: Context, scope: Scope, query: Query, text: str) -> View:
    request = parse(text)
    path = query.path
    for name in re.findall(r"\{(\w+)\}", path):
        path = path.replace(f"{{{name}}}", seg(request.pop(name, "")))
    address = f"{scope.base(query.scope)}/{path}"
    if query.method == "POST":
        return json_view(await ctx.arm_query(address, API, request))
    params = {k: str(v) for k, v in request.items() if v not in (None, "")}
    if "{" in query.path:
        return json_view(await ctx.arm_get(address, API, params or None))
    return json_view(await ctx.arm_get_all(address, API, params or None))


def account_view(res: Resource, ctx: Context) -> PanelsView:
    scope = Scope(res.id, location=res.location)
    return view(ctx, scope, ACCOUNT_KINDS, QUERIES)


def project_view(project_id: str, location: str, ctx: Context) -> PanelsView:
    if not project_id:
        raise PluginError("This project has no resource ID, so it cannot be managed here")
    account = project_id.split("/projects/")[0]
    scope = Scope(account, project=project_id, location=location)
    return view(ctx, scope, PROJECT_KINDS)
