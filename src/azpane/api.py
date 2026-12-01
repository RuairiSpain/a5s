"""The public plugin contract. Plugins should import only from here and models.

Plugins describe what to show. The core decides how to draw it, so keys and
behaviour stay the same across services. WidgetView is the escape hatch.

API version 2 adds panel layouts, charts, row data, scope commands and
audience-limited data plane requests. Version 3 adds tenant services,
wildcard resource types, multi-line prompts and Resource Graph queries.
Version 4 adds status marks, panel operations (changes that the core
confirms and sends), auto-refresh, log streams and read-only ARM queries.
Older plugins still load.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from .models import Resource

API_VERSION = 4
SUPPORTED_API_VERSIONS = (1, 2, 3, 4)

__all__ = [
    "API_VERSION",
    "Action",
    "ActionResult",
    "BarsView",
    "Change",
    "Context",
    "Field",
    "LogView",
    "Mark",
    "Operation",
    "Panel",
    "PanelInput",
    "PanelsView",
    "PluginError",
    "Resource",
    "Row",
    "ScopeCommand",
    "ServiceError",
    "ServicePlugin",
    "Split",
    "StatsView",
    "Tab",
    "TableView",
    "TenantService",
    "TextView",
    "TreeItem",
    "TreeView",
    "TrendView",
    "View",
    "WidgetView",
]


class PluginError(Exception):
    """An expected failure. The message is shown to the user as it is."""


class ServiceError(PluginError):
    """An Azure request failed. status is the HTTP status, or 0."""

    def __init__(self, message: str, status: int = 0) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Mark:
    """A cell or tile value with a status: ok, warn, bad, info or dim.

    The core draws a symbol as well as a colour.
    """

    text: str
    tone: str = ""
    symbol: bool = True

    def __str__(self) -> str:
        return self.text


@dataclass
class Row:
    cells: Sequence[str | Mark]
    # Set to make the row open a child view (Enter). Esc goes back.
    open: Callable[[], Awaitable[View]] | None = None
    title: str = ""
    # Passed to panels that follow this table when the row is highlighted.
    data: Any = None


@dataclass
class TableView:
    columns: Sequence[str]
    rows: Sequence[Row]
    note: str = ""


@dataclass
class TextView:
    text: str


@dataclass
class TreeItem:
    label: str
    children: list[TreeItem] = field(default_factory=list)


@dataclass
class TreeView:
    label: str
    items: list[TreeItem]


@dataclass
class LogView:
    lines: AsyncIterator[str]


@dataclass
class WidgetView:
    """A custom Textual widget. The plugin owns its keys and escaping."""

    factory: Callable[[], Any]


@dataclass
class StatsView:
    """A few headline values, drawn as tiles."""

    items: Sequence[tuple[str, str | Mark]]
    note: str = ""


@dataclass
class BarsView:
    """Horizontal bars for comparing values."""

    items: Sequence[tuple[str, float]]
    unit: str = ""
    note: str = ""


@dataclass
class TrendView:
    """One sparkline per named series, oldest value first."""

    series: Sequence[tuple[str, Sequence[float]]]
    note: str = ""


@dataclass(frozen=True)
class PanelInput:
    selected: Any = None  # data of the highlighted row in the followed panel
    text: str = ""  # submitted prompt text


@dataclass(frozen=True)
class Field:
    """One input of an operation form.

    kind: text, int, number, bool, choice or multiline.
    """

    id: str
    label: str
    kind: str = "text"
    default: Any = ""
    choices: Sequence[str] = ()
    required: bool = True
    help: str = ""


@dataclass(frozen=True)
class Change:
    """One request that changes Azure.

    A plugin only describes it. The core checks it against its allow-list,
    shows it, asks the user and sends it once.
    audience: "arm" or a data plane audience such as "foundry".
    """

    method: str
    url: str
    audience: str
    summary: str
    params: dict[str, str] | None = None
    body: Any = None
    headers: dict[str, str] | None = None


@dataclass(frozen=True)
class Operation:
    """A key on a panel that makes a change.

    build gets the highlighted row's data (None if needs_row is False and
    nothing is selected) and the form values. It raises PluginError for
    input it cannot use.
    confirm_name: for deletes, returns the text the user must type.
    when: hides the operation from rows it does not apply to.
    """

    key: str
    label: str
    build: Callable[[Any, dict[str, Any]], Change]
    fields: Sequence[Field] | Callable[[Any], Sequence[Field]] = ()
    needs_row: bool = True
    confirm_name: Callable[[Any], str] | None = None
    warning: str = ""
    when: Callable[[Any], bool] | None = None


@dataclass
class Panel:
    """One pane in a layout.

    follows: id of a panel whose highlighted row feeds this one.
    prompt: placeholder for an input box. load only runs when the user submits.
    size: relative width or height within its Split.
    multiline: the prompt is an editor, submitted with Ctrl+R or F5.
    fill: replaces the editor text when the followed selection changes.
    initial: starting editor text.
    operations: changes offered while this panel has focus.
    refresh: reload every so many seconds while visible. 0 means never.
    """

    id: str
    title: str
    load: Callable[[PanelInput], Awaitable[View]]
    follows: str = ""
    prompt: str = ""
    size: int = 1
    multiline: bool = False
    fill: Callable[[Any], str] | None = None
    initial: str = ""
    operations: Sequence[Operation] = ()
    refresh: int = 0


@dataclass
class Split:
    children: Sequence[Panel | Split]
    direction: str = "row"  # "row" (side by side) or "column" (stacked)
    size: int = 1


@dataclass
class PanelsView:
    """A multi-panel workspace. By default the core hides the hierarchy tree."""

    root: Split
    hide_tree: bool = True


View = (
    TableView
    | TextView
    | TreeView
    | LogView
    | WidgetView
    | StatsView
    | BarsView
    | TrendView
    | PanelsView
)


@dataclass(frozen=True)
class Tab:
    id: str
    title: str


@dataclass(frozen=True)
class ActionResult:
    message: str
    clipboard: str | None = None


@dataclass(frozen=True)
class Action:
    """A key binding on a resource. v1 has no permission or confirm step,
    so actions must be read-only."""

    key: str
    label: str
    run: Callable[[Resource, Context], Awaitable[ActionResult]]


@dataclass(frozen=True)
class ScopeCommand:
    """A command bar word that works across the selected scope.

    resource_types may end in "/*" to match a provider, or be empty when the
    command only needs ctx.graph.
    """

    word: str
    title: str
    resource_types: tuple[str, ...]
    load: Callable[[Sequence[Resource], Context], Awaitable[View]]


@dataclass(frozen=True)
class TenantService:
    """A service that belongs to a tenant, shown under it in the tree."""

    word: str  # command bar word
    title: str
    load: Callable[[Context], Awaitable[View]]


class Context(Protocol):
    """What the core hands to a plugin."""

    tenant_id: str
    demo: bool
    credential: Any  # azure.core AsyncTokenCredential, or None in demo mode

    async def arm_get(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> dict[str, Any]:
        """GET one ARM object."""
        ...

    async def arm_get_all(
        self, path: str, api_version: str, params: dict[str, str] | None = None
    ) -> list[dict[str, Any]]:
        """GET an ARM collection, following nextLink."""
        ...

    async def request(
        self,
        method: str,
        url: str,
        *,
        audience: str,
        params: dict[str, str] | None = None,
        json: Any = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Call a data plane API.

        audience: foundry, search, graph, fabric, keyvault, logs, appinsights
        or acr. The core checks the host, method and, for some, the path.
        """
        ...

    async def arm_query(self, path: str, api_version: str, body: Any) -> dict[str, Any]:
        """POST a read-only ARM query, such as a Cost Management query."""
        ...

    def stream(
        self,
        url: str,
        *,
        audience: str,
        params: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> AsyncIterator[str]:
        """GET a text stream, such as server-sent events, line by line."""
        ...

    async def graph(self, query: str) -> tuple[list[dict[str, Any]], bool]:
        """Run a Resource Graph query over the current scope.

        Resource-group scopes filter the source table before report operators.
        Queries using joins, unions or bindings need a broader scope.
        Returns the rows and whether they were cut off.
        """
        ...


@runtime_checkable
class ServicePlugin(Protocol):
    # Optional attributes:
    #   scope_commands: tuple[ScopeCommand, ...]
    #   tenant_services: tuple[TenantService, ...]
    #   demo(method, url, params, body) -> dict | None   made-up responses
    # resource_types may be ("*",) to add tabs to every resource.

    api_version: int
    name: str
    resource_types: tuple[str, ...]  # lower case
    aliases: tuple[str, ...]  # for the command bar, e.g. ":st"

    def tabs(self, res: Resource) -> list[Tab]: ...

    def actions(self, res: Resource) -> list[Action]: ...

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View: ...
