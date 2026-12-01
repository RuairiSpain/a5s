"""Draws plugin views. All text from Azure is treated as untrusted."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any

from rich.bar import Bar
from rich.table import Table
from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ItemGrid, Vertical, VerticalScroll
from textual.content import Content
from textual.markup import escape
from textual.message import Message
from textual.timer import Timer
from textual.widget import Widget
from textual.widgets import (
    DataTable,
    Input,
    Log,
    Sparkline,
    Static,
    TabbedContent,
    TabPane,
    Tabs,
    TextArea,
    Tree,
)

from . import generic
from .api import (
    Action,
    BarsView,
    LogView,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Row,
    Split,
    StatsView,
    Tab,
    TableView,
    TextView,
    TreeView,
    TrendView,
    View,
    WidgetView,
)
from .models import Resource

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def clean(value: object) -> str:
    """Strip control characters so names cannot drive the terminal."""
    return _CONTROL.sub("", str(value))


TONES = {
    "ok": ("● ", "green"),
    "warn": ("▲ ", "yellow"),
    "bad": ("✖ ", "bold red"),
    "info": ("◆ ", "cyan"),
    "dim": ("○ ", "dim"),
}


def cell(value: object) -> Text:
    text = clean(value).replace("\n", " ")
    if isinstance(value, Mark) and value.tone in TONES:
        symbol, style = TONES[value.tone]
        return Text(f"{symbol if value.symbol else ''}{text}", style=style)
    return Text(text)


def message(text: str, classes: str = "note") -> Static:
    return Static(clean(text), markup=False, classes=classes)


def row_key(row: Row) -> str:
    """Enough to find the same row again after a reload."""
    data = row.data
    if isinstance(data, dict):
        for name in ("id", "name", "agent_session_id", "candidate_id"):
            if data.get(name):
                return f"{name}={data[name]} {data.get('version', '')}"
    return str(row.cells[0]) if row.cells else ""


class ViewTable(DataTable):
    """A filterable table of Rows."""

    BINDINGS = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    class Highlighted(Message):
        def __init__(self, table: ViewTable, row: Row | None) -> None:
            super().__init__()
            self.table = table
            self.row = row

    class Open(Message):
        def __init__(self, table: ViewTable, row: Row) -> None:
            super().__init__()
            self.table = table
            self.row = row

    def __init__(self, view: TableView) -> None:
        super().__init__(cursor_type="row", zebra_stripes=True)
        self.view = view
        self.visible_rows: list[Row] = list(view.rows)

    def on_mount(self) -> None:
        self.add_columns(*[cell(c) for c in self.view.columns])
        self.apply_filter("")

    def move_to(self, key: str) -> None:
        """Put the cursor back on the row whose cells start with key."""
        for index, row in enumerate(self.visible_rows):
            if row_key(row) == key:
                self.move_cursor(row=index)
                return

    def apply_filter(self, needle: str) -> None:
        needle = needle.lower()
        self.clear()
        self.visible_rows = [
            r for r in self.view.rows if needle in " ".join(map(str, r.cells)).lower()
        ]
        for row in self.visible_rows:
            self.add_row(*[cell(c) for c in row.cells])
        if not self.visible_rows:
            self.post_message(self.Highlighted(self, None))

    @property
    def current(self) -> Row | None:
        if 0 <= self.cursor_row < len(self.visible_rows):
            return self.visible_rows[self.cursor_row]
        return None

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        self.post_message(self.Highlighted(self, self.current))

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        if self.current:
            self.post_message(self.Open(self, self.current))


def render_view(view: View) -> list[Widget]:
    if isinstance(view, TableView):
        note = [message(view.note)] if view.note else []
        return [*note, ViewTable(view)]
    if isinstance(view, TextView):
        return [VerticalScroll(message(view.text, "text"))]
    if isinstance(view, TreeView):
        tree: Tree = Tree(cell(view.label))
        stack = [(tree.root, item) for item in reversed(view.items)]
        while stack:
            parent, item = stack.pop()
            if item.children:
                node = parent.add(cell(item.label), expand=True)
                stack.extend((node, child) for child in reversed(item.children))
            else:
                parent.add_leaf(cell(item.label))
        tree.root.expand()
        return [tree]
    if isinstance(view, LogView):
        return [StreamLog(view)]
    if isinstance(view, WidgetView):
        return [view.factory()]
    if isinstance(view, PanelsView):
        return [Workspace(view)]
    if isinstance(view, (StatsView, BarsView, TrendView)):
        return render_chart(view)
    raise PluginError(f"Unknown view type: {type(view).__name__}")


class StreamLog(Log):
    def __init__(self, view: LogView) -> None:
        super().__init__(max_lines=5000)
        self._view = view

    def on_mount(self) -> None:
        self._follow()

    @work(exclusive=True)
    async def _follow(self) -> None:
        try:
            async for line in self._view.lines:
                self.write_line(clean(line))
        except Exception as exc:
            self.write_line(clean(f"Stream stopped: {exc}"))


def _number(value: float) -> str:
    return f"{value:,.0f}" if value == int(value) else f"{value:,.1f}"


def render_chart(view: StatsView | BarsView | TrendView) -> list[Widget]:
    note = [message(view.note)] if view.note else []
    if isinstance(view, StatsView):
        tiles = []
        for label, value in view.items:
            shown = cell(value)
            shown.stylize("bold")
            tiles.append(Static(Text.assemble(shown, "\n", (clean(label), "dim")), classes="tile"))
        return [*note, ItemGrid(*tiles, min_column_width=18, classes="stats")]
    if isinstance(view, BarsView):
        if not view.items:
            return note or [message("No data")]
        top = max(max(v for _, v in view.items), 0) or 1
        grid = Table.grid(padding=(0, 1), expand=True)
        grid.add_column(no_wrap=True, overflow="ellipsis", ratio=3)
        grid.add_column(ratio=4, no_wrap=True)
        grid.add_column(justify="right", no_wrap=True)
        for label, value in view.items:
            grid.add_row(
                cell(label),
                Bar(size=top, begin=0, end=max(value, 0), color="dodger_blue2"),
                cell(f"{_number(value)} {view.unit}".strip()),
            )
        return [*note, VerticalScroll(Static(grid, classes="text"))]
    widgets: list[Widget] = []
    for label, values in view.series:
        peak = _number(max(values)) if values else "no data"
        widgets.append(message(f"{label}  (peak {peak})"))
        widgets.append(Sparkline(list(values) or [0], summary_function=max))
    return [*note, VerticalScroll(*(widgets or [message("No data")]))]


class PanelBox(Vertical):
    """One panel of a workspace: optional prompt, then the loaded view."""

    BINDINGS = [
        Binding("ctrl+r", "submit", "Run query"),
        Binding("f5", "submit", "Run query", show=False),
        Binding("m", "menu", "Changes"),
    ]

    class Requested(Message):
        """The user pressed the key of an operation."""

        def __init__(self, box: PanelBox, operation: Operation, data: Any) -> None:
            super().__init__()
            self.box = box
            self.operation = operation
            self.data = data

    class Cleared(Message):
        """This panel's content is gone, so its followers are out of date."""

        def __init__(self, panel_id: str) -> None:
            super().__init__()
            self.panel_id = panel_id

    def __init__(self, panel: Panel) -> None:
        super().__init__(classes="panel")
        self.panel = panel
        self.selected: Any = None
        self.border_title = escape(clean(panel.title))

    def compose(self) -> ComposeResult:
        if self.panel.multiline:
            editor = TextArea(self.panel.initial, classes="editor", soft_wrap=True)
            editor.border_subtitle = escape(clean(self.panel.prompt or "Ctrl+R runs"))
            yield editor
        elif self.panel.prompt:
            yield Input(placeholder=clean(self.panel.prompt), classes="prompt")
        yield Vertical(classes="body")

    class Menu(Message):
        """The user asked what can be changed from this panel."""

        def __init__(self, box: PanelBox) -> None:
            super().__init__()
            self.box = box

    def check_action(self, action: str, parameters: tuple) -> bool:
        if action == "menu":
            return bool(self.panel.operations) and self._offered()
        return action != "submit" or self.panel.multiline

    def _offered(self) -> bool:
        return getattr(self.app, "offers_changes", lambda _: False)(self)

    def action_menu(self) -> None:
        self.post_message(self.Menu(self))

    def available(self) -> list[tuple[Operation, Any]]:
        """The operations that apply to the current row, one per key."""
        found = []
        for key in dict.fromkeys(o.key for o in self.panel.operations):
            operation, data = self.operation(key)
            if operation:
                found.append((operation, data))
        return found

    @property
    def _asks(self) -> str:
        """What the user must do before this panel loads, if anything."""
        if self.panel.multiline:
            return "Write a query and press Ctrl+R"
        return "Type above and press Enter" if self.panel.prompt else ""

    def on_mount(self) -> None:
        self.show_keys()
        if self.panel.follows:
            self._hint("Select a row to fill this panel")
        elif self._asks:
            self._hint(self._asks)
        else:
            self.run(PanelInput(), autofocus=False)
        if self.panel.refresh > 0:
            self.set_interval(max(self.panel.refresh, 10), self._tick)

    def show_keys(self) -> None:
        """List the operation keys on the border. Hidden if they are not offered."""
        if not (self.panel.operations and self._offered()):
            self.border_subtitle = ""
            return
        if not self.app.manage:
            self.border_subtitle = "read-only"
            return
        offered = self.panel.operations
        tables = self.query(ViewTable)
        if tables and tables.first().current:
            # Name only what applies to the highlighted row.
            offered = [operation for operation, _ in self.available()]
            if not offered:
                self.border_subtitle = "no changes for this row"
                return
        labels = dict((o.key, o.label) for o in reversed(offered))
        labels = {k: labels[k] for k in dict.fromkeys(o.key for o in offered)}
        text = "  ".join(f"{key} {label}" for key, label in labels.items())
        if self.size.width and len(text) > self.size.width - 4:
            text = f"m menu: {' '.join(labels)}"
        self.border_subtitle = escape(clean(text))

    def on_resize(self) -> None:
        self.show_keys()

    def current_data(self) -> Any:
        """The highlighted row's data, else the data this panel follows."""
        tables = self.query(ViewTable)
        if tables:
            row = tables.first().current
            return row.data if row else None
        return self.selected

    def operation(self, key: str) -> tuple[Operation | None, Any]:
        data = self.current_data()
        for item in self.panel.operations:
            if item.key != key:
                continue
            if item.needs_row and data is None:
                continue
            if item.when is not None:
                try:
                    if not item.when(data):
                        continue
                except Exception:
                    continue
            return item, data
        return None, data

    def on_key(self, event) -> None:
        if isinstance(self.screen.focused, (Input, TextArea)):
            return
        if not any(o.key == event.key for o in self.panel.operations):
            return
        event.stop()
        event.prevent_default()
        found, data = self.operation(event.key)
        if found is None:
            self.notify("That change does not apply to the selected row", severity="warning")
        else:
            self.post_message(self.Requested(self, found, data))

    def reload(self) -> None:
        """Load again with the same selection. Prompts are not resent."""
        if self._asks or (self.panel.follows and self.selected is None):
            return
        tables = self.query(ViewTable)
        keep = row_key(tables.first().current) if tables and tables.first().current else ""
        focused = bool(tables) and tables.first().has_focus
        self.run(PanelInput(selected=self.selected), autofocus=focused, keep=keep)

    def _tick(self) -> None:
        """Auto-refresh, only while on screen and not in the middle of something."""
        if len(self.app.screen_stack) > 1 or not self.region.height:
            return
        if isinstance(self.screen.focused, (Input, TextArea)):
            return
        if any(not pane.loaded for pane in self.query(Pane)):
            return
        self.reload()

    def _hint(self, text: str) -> None:
        body = self.query_one(".body")
        body.remove_children()
        body.mount(message(text))
        self.post_message(self.Cleared(self.panel.id))

    def select(self, data: Any) -> None:
        """The followed panel moved. Prompts are never sent automatically."""
        unchanged = data is not None and data == self.selected
        self.selected = data
        if unchanged:
            return
        self.app.workers.cancel_node(self.query_one(".body"))
        if data is None:
            self._hint("Select a row to fill this panel")
        elif self._asks:
            if self.panel.fill and self.panel.multiline:
                self.query_one(TextArea).load_text(clean(self.panel.fill(data)))
            self._hint(self._asks)
        else:
            self.run(PanelInput(selected=data), autofocus=False)

    def run(self, request: PanelInput, autofocus: bool, keep: str = "") -> None:
        body = self.query_one(".body")
        self.app.workers.cancel_node(body)
        body.remove_children()
        self.post_message(self.Cleared(self.panel.id))
        pane = Pane(lambda: self.panel.load(request), autofocus=autofocus, keep=keep)
        body.mount(pane)
        pane.call_after_refresh(pane.start)

    def action_submit(self) -> None:
        self._submit(self.query_one(TextArea).text)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        event.stop()
        self._submit(event.value)

    def _submit(self, value: str) -> None:
        text = value.strip()
        if not text:
            return
        if self.panel.follows and self.selected is None:
            self._hint("Select a row first")
            return
        self.run(PanelInput(selected=self.selected, text=text), autofocus=False)


class Workspace(Vertical):
    """Lays out panels and passes selections between them."""

    NARROW = 90
    STACKED = 12  # panel height when stacked

    def __init__(self, view: PanelsView) -> None:
        super().__init__(classes="workspace")
        self.view = view
        self.zoomed: PanelBox | None = None
        self.boxes: dict[str, PanelBox] = {}
        self._splits: list[tuple[Vertical | Horizontal, list[tuple[Widget, int]], bool]] = []
        self._follow_timers: dict[str, Timer] = {}

    def compose(self) -> ComposeResult:
        yield self._build(self.view.root)

    def _build(self, node: Split | Panel) -> Widget:
        if isinstance(node, Panel):
            if node.id in self.boxes:
                raise PluginError(f"Duplicate panel id: {node.id}")
            box = self.boxes[node.id] = PanelBox(node)
            return box
        children = [self._build(child) for child in node.children]
        container = (Horizontal if node.direction == "row" else Vertical)(
            *children, classes="split"
        )
        sized = [(w, max(n.size, 1)) for w, n in zip(children, node.children, strict=True)]
        self._splits.append((container, sized, node.direction == "row"))
        return container

    def on_mount(self) -> None:
        self._arrange()

    def on_resize(self) -> None:
        self._arrange()

    def _arrange(self) -> None:
        """Share space by size. When narrow, stack every panel and scroll."""
        narrow = 0 < self.size.width < self.NARROW and self.zoomed is None
        self.styles.overflow_y = "auto" if narrow else "hidden"
        for root in self.children:
            root.styles.height = "auto" if narrow else "1fr"
        for container, sized, row in self._splits:
            across = row and self.size.width >= self.NARROW
            container.styles.layout = "horizontal" if across else "vertical"
            for widget, size in sized:
                widget.styles.width = f"{size if across else 1}fr"
                if narrow:
                    widget.styles.height = self.STACKED if isinstance(widget, PanelBox) else "auto"
                else:
                    # sizes apply along the split; the other direction fills it
                    widget.styles.height = f"{1 if across else size}fr"

    def primary_table(self) -> ViewTable | None:
        for box in self.boxes.values():
            tables = box.query(ViewTable)
            if tables and box.display:
                return tables.first()
        return None

    def on_panel_box_cleared(self, event: PanelBox.Cleared) -> None:
        event.stop()
        if event.panel_id in self._follow_timers:
            self._follow_timers[event.panel_id].stop()
        for box in self.boxes.values():
            if box.panel.follows == event.panel_id and box.is_mounted:
                box.select(None)

    def on_view_table_highlighted(self, event: ViewTable.Highlighted) -> None:
        event.stop()
        source = next((b for b in event.table.ancestors if isinstance(b, PanelBox)), None)
        if source is None:
            return
        source.show_keys()
        key = source.panel.id
        data = event.row.data if event.row else None
        if key in self._follow_timers:
            self._follow_timers[key].stop()

        def apply() -> None:
            for box in self.boxes.values():
                if box.panel.follows == key and box.is_mounted:
                    box.select(data)

        # Wait for the cursor to settle before calling the service.
        self._follow_timers[key] = self.set_timer(0.2, apply)

    def toggle_zoom(self, box: PanelBox | None) -> None:
        """Show one panel alone, or restore the layout."""
        target = None if self.zoomed else box
        self.zoomed = target
        keep: set[Widget] = set()
        if target:
            keep = {target, *target.ancestors}
        for node in self.query(".panel, .split"):
            node.display = target is None or node in keep
        self._arrange()


def source_of(widget: Widget) -> tuple[str, str] | None:
    """The plugin and tenant behind a widget, from the nearest view that knows."""
    for node in widget.ancestors_with_self:
        if isinstance(node, Pane) and node.source:
            return node.source
    return None


class Pane(Vertical):
    """Loads a view in the background and shows it, or the error."""

    class Loaded(Message):
        pass

    def __init__(
        self,
        loader: Callable[[], Awaitable[View]],
        title: str = "",
        autofocus: bool = True,
        keep: str = "",
        source: tuple[str, str] | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.autofocus = autofocus
        self.keep = keep
        # (plugin name, tenant id) this view came from. Nested views inherit it.
        self.source = source
        self.loader = loader
        self.title_text = title
        self._started = False
        self.loaded = False
        self._focus_timer: Timer | None = None

    def start(self) -> None:
        if not self._started:
            self._started = True
            self._load()

    @work(exclusive=True)
    async def _load(self) -> None:
        if not self.is_attached:  # removed before its turn came
            return
        self.loading = True
        try:
            widgets = render_view(await self.loader())
        except PluginError as exc:
            widgets = [message(str(exc), "error")]
        except Exception as exc:  # show it; never crash the app
            widgets = [message(f"{type(exc).__name__}: {exc}", "error")]
        if not self.is_attached:
            return
        self.loading = False
        await self.mount_all(widgets)
        if self.keep:
            for table in self.query(ViewTable):
                self.call_after_refresh(table.move_to, self.keep)
                break
        self.loaded = True
        self.post_message(self.Loaded())
        if self.autofocus:
            self.call_after_refresh(self.focus_table)

    def focus_table(self) -> None:
        """Focus the new table, unless hidden or the user is typing."""
        self._stop_focus()
        if isinstance(self.screen.focused, (Input, TextArea)):
            return
        if self.query(Workspace):
            # Panels load later; focus the first table once it exists.
            self._focus_workspace(0)
            return
        tables = self.query(ViewTable)
        if tables and tables.first().region.height:
            tables.first().focus()

    def _focus_workspace(self, attempt: int) -> None:
        if not self.is_mounted or isinstance(self.screen.focused, (Input, TextArea)):
            return
        workspaces = self.query(Workspace)
        if not workspaces:
            return
        table = workspaces.first().primary_table()
        if table and table.region.height:
            table.focus()
        elif attempt < 40:
            self._focus_timer = self.set_timer(0.05, lambda: self._focus_workspace(attempt + 1))

    def _stop_focus(self) -> None:
        if self._focus_timer is not None:
            self._focus_timer.stop()
            self._focus_timer = None

    def on_unmount(self) -> None:
        self._stop_focus()

    def reload(self) -> None:
        self._stop_focus()
        self.remove_children()
        self._started = False
        self.loaded = False
        self.start()


class ResourceDetail(Vertical):
    """Plugin tabs first, then the generic ones."""

    BINDINGS = [
        Binding("left_square_bracket", "step_tab(-1)", "Previous tab", key_display="["),
        Binding("right_square_bracket", "step_tab(1)", "Next tab", key_display="]"),
    ]

    def __init__(self, res: Resource, plugins, ctx, preferred: str = "") -> None:
        super().__init__()
        self._owners: list[str] = []
        self.resource = res
        self.ctx = ctx
        self.title_text = res.name
        self.actions: list[Action] = []
        self.problem = ""
        self.initial = 0
        self._specs: list[tuple[str, Callable[[], Awaitable[View]]]] = []
        # Plugins for every resource ("*") come after the generic tabs.
        everywhere = [p for p in plugins if "*" in getattr(p, "resource_types", ())]
        own = [p for p in plugins if p not in everywhere]
        for plugin in [*own, None, *everywhere]:
            if plugin is None:
                self._specs.extend((t.title, self._generic_loader(t)) for t in generic.TABS)
                self._owners.extend("" for _ in generic.TABS)
                continue
            try:
                tabs = [(t.title, self._plugin_loader(plugin, t)) for t in plugin.tabs(res)]
                actions = list(plugin.actions(res))
            except Exception as exc:
                self.problem = f"Plugin {plugin.name} failed: {exc}"
                continue
            if plugin.name == preferred:
                self.initial = len(self._specs)
            self._specs.extend(tabs)
            self._owners.extend(plugin.name for _ in tabs)
            used = {a.key for a in self.actions}
            self.actions.extend(a for a in actions if a.key not in used)

    def _plugin_loader(self, plugin, tab: Tab):
        async def load() -> View:
            return await plugin.load(tab.id, self.resource, self.ctx)

        return load

    def _generic_loader(self, tab: Tab):
        async def load() -> View:
            return generic.load(tab.id, self.resource)

        return load

    def compose(self) -> ComposeResult:
        if self.problem:
            yield message(self.problem, "error")
        if self.actions:
            keys = "   ".join(f"[{a.key}] {a.label}" for a in self.actions)
            yield message(keys, "actions")
        with TabbedContent(initial=f"tab-{self.initial}"):
            for index, (title, loader) in enumerate(self._specs):
                with TabPane(Content(clean(title)), id=f"tab-{index}"):
                    owner = self._owners[index]
                    source = (owner, self.resource.tenant_id) if owner else None
                    yield Pane(loader, source=source)

    def action_step_tab(self, step: int) -> None:
        tabs = self.query_one(TabbedContent)
        current = int(tabs.active.removeprefix("tab-"))
        # Focus the tab strip first, or the focused table pulls its tab back.
        tabs.query_one(Tabs).focus()
        tabs.active = f"tab-{(current + step) % len(self._specs)}"

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        for pane in event.pane.query(Pane):
            if pane.loaded:
                pane.call_after_refresh(pane.focus_table)
            else:
                pane.start()
