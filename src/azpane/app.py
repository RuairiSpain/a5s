"""The fixed frame: context bar, hierarchy tree, main panel and command bar."""

from __future__ import annotations

from dataclasses import dataclass

from textual import work
from textual.app import App, ComposeResult
from textual.containers import Horizontal, Vertical
from textual.widget import Widget
from textual.widgets import Footer, Input, Static, TabbedContent, Tabs, TextArea, Tree
from textual.widgets.tree import TreeNode

from .api import (
    Operation,
    PluginError,
    Row,
    ScopeCommand,
    ServicePlugin,
    TableView,
    TenantService,
    View,
)
from .backend import Backend
from .forms import ConfirmScreen, FormScreen, MenuScreen
from .models import Node, NodeKind, Resource, Tenant
from .plugins import RESERVED_KEYS, Registry
from .widgets import (
    Pane,
    PanelBox,
    ResourceDetail,
    ViewTable,
    Workspace,
    cell,
    clean,
    source_of,
)
from .writes import ChangeRefused, check_change, name_to_confirm

HELP = """:st :vm :vnet :nsg :kv :sql :cosmos :acr :aca :law :appi   list a type
:foundry :search :iq :apim :capacity   more types
:entra :entrasearch :fabric   tenant services
:network :compute :containers :alerts :tokens   views of the selected scope
:kql (Resource Graph)   :logs (workspaces and App Insights)
:microsoft.web/sites   any full resource type
:commands   every command   :plugins   loaded and rejected plugins
/text   filter the current table
Enter open    Esc back    [ ] switch tab    Tab next panel    Ctrl+R run query
z zoom panel    b show or hide tree    r refresh    y copy resource ID    q quit
:manage allow or stop changes. m lists the changes for a panel."""


def plugin_summary(plugin: ServicePlugin) -> str:
    types = list(getattr(plugin, "resource_types", ()))
    if types == ["*"]:
        return f"{plugin.name}: every resource"
    if not types:
        return f"{plugin.name}: tenant services"
    more = f" and {len(types) - 2} more" if len(types) > 2 else ""
    return f"{plugin.name}: {', '.join(types[:2])}{more}"


@dataclass(frozen=True)
class TenantEntry:
    """A tree leaf for a tenant service."""

    node: Node
    service: TenantService


class ResourceRow(Row):
    def __init__(self, cells, resource: Resource, **kwargs) -> None:
        super().__init__(cells, **kwargs)
        self.resource = resource


class AzPane(App):
    TITLE = "azpane"
    CSS = """
    #context { height: 1; background: $primary; color: $text; padding: 0 1; }
    #hierarchy { width: 34%; max-width: 48; border-right: solid $primary; }
    #crumbs { height: 1; padding: 0 1; text-style: bold; }
    #command { display: none; dock: bottom; }
    #command.open { display: block; }
    .error { color: $error; padding: 1; }
    .note { color: $text-muted; padding: 0 1; }
    .actions { color: $accent; padding: 0 1; }
    .text { padding: 0 1; }
    .workspace, .split, .body { width: 1fr; height: 1fr; }
    .panel {
        border: round $panel-lighten-2; border-title-color: $text-muted; min-height: 5;
    }
    .panel:focus-within { border: round $accent; border-title-color: $accent; }
    .prompt { height: 3; }
    .editor { height: 8; max-height: 60%; }
    .stats { height: auto; grid-gutter: 0 1; }
    .tile { height: 4; border: tall $panel-lighten-1; padding: 0 1; }
    Sparkline { height: 3; margin: 0 1 1 1; }
    #context.manage { background: $warning-darken-2; text-style: bold; }
    FormScreen, ConfirmScreen, MenuScreen { align: center middle; }
    .menu { width: 56; }
    .menu OptionList { height: auto; max-height: 16; border: none; }
    .dialog {
        width: 92; max-width: 96%; height: auto; max-height: 94%;
        border: round $accent; background: $surface; padding: 0 1;
    }
    .dialog-title { text-style: bold; padding: 0 1; }
    .dialog-body { height: auto; max-height: 24; }
    .field-label { padding: 0 1; text-style: bold; }
    .field-text { height: 7; }
    .warning { color: $warning; padding: 0 1; }
    .form-error { height: auto; padding: 0 1; }
    .buttons { height: 3; align-horizontal: right; }
    .buttons Button { margin-left: 1; }
    """
    BINDINGS = [
        ("q", "quit", "Quit"),
        ("colon", "command(':')", "Command"),
        ("slash", "command('/')", "Filter"),
        ("escape", "back", "Back"),
        ("r", "refresh", "Refresh"),
        ("y", "copy_id", "Copy ID"),
        ("b", "toggle_tree", "Tree"),
        ("z", "zoom", "Zoom"),
    ]

    def __init__(self, backend: Backend, registry: Registry, manage: bool = False) -> None:
        super().__init__()
        self.manage = manage
        self._context_text = "Not signed in"
        self.backend = backend
        self.registry = registry
        self.scope: Node | None = None
        self._stack: list[Widget] = []
        self._tree_choice: bool | None = None  # set by "b" until the view changes
        self._filter_target: ViewTable | None = None
        self._preferred = ""
        self._roots: dict[str, Node] = {}  # tenant id -> loaded hierarchy

    # ---- layout -------------------------------------------------------

    def compose(self) -> ComposeResult:
        yield Static("Not signed in", id="context", markup=False)
        with Horizontal():
            yield Tree("Azure", id="hierarchy")
            with Vertical():
                yield Static("", id="crumbs", markup=False)
                yield Vertical(id="main")
        yield Input(id="command", select_on_focus=False)
        yield Footer()

    def on_mount(self) -> None:
        self._show_context()
        tree = self.query_one("#hierarchy", Tree)
        tree.root.expand()
        tree.focus()
        self._load_tenants()
        if self.registry.problems:
            self.notify(
                "Some plugins were not loaded. Type :plugins", severity="warning", markup=False
            )

    # ---- tree visibility ------------------------------------------------

    def _workspace(self) -> Workspace | None:
        """The workspace currently on screen, if any."""
        if not self._stack:
            return None
        top: Widget = self._stack[-1]
        if isinstance(top, ResourceDetail):
            pane = top.query_one(TabbedContent).active_pane
            if pane is None:
                return None
            top = pane
        found = top.query(Workspace)
        return found.first() if found else None

    def sync_tree(self) -> None:
        workspace = self._workspace()
        hide = bool(workspace and workspace.view.hide_tree)
        if self._tree_choice is not None:
            hide = not self._tree_choice
        tree = self.query_one("#hierarchy", Tree)
        if hide and tree.has_focus:
            table = self._table()
            if table:
                table.focus()
        tree.display = not hide

    def on_pane_loaded(self) -> None:
        self.sync_tree()

    def on_tabbed_content_tab_activated(self) -> None:
        self._tree_choice = None
        self.sync_tree()

    def action_toggle_tree(self) -> None:
        tree = self.query_one("#hierarchy", Tree)
        self._tree_choice = not tree.display
        tree.display = self._tree_choice
        if tree.display:
            tree.focus()
        elif table := self._table():
            table.focus()

    def action_zoom(self) -> None:
        workspace = self._workspace()
        if not workspace:
            return
        focused = self.focused
        box = None
        if focused:
            box = next((n for n in focused.ancestors_with_self if isinstance(n, PanelBox)), None)
        if box or workspace.zoomed:
            workspace.toggle_zoom(box)

    async def on_unmount(self) -> None:
        await self.backend.close()

    def report(self, error: Exception) -> None:
        self.notify(clean(error), severity="error", timeout=12, markup=False)

    # ---- hierarchy tree -----------------------------------------------

    @work(group="tenants", exclusive=True)
    async def _load_tenants(self) -> None:
        tree = self.query_one("#hierarchy", Tree)
        tree.loading = True
        try:
            tenants = await self.backend.tenants()
        except Exception as exc:
            self.report(exc)
            return
        finally:
            tree.loading = False
        tree.root.remove_children()
        if not tenants:
            self.notify("No tenants found for this account", severity="warning")
        added = [tree.root.add(cell(t.name), data=t) for t in tenants]
        if added:  # only the first, so we do not sign in to every tenant at once
            added[0].expand()

    def on_tree_node_expanded(self, event: Tree.NodeExpanded) -> None:
        if event.control.id != "hierarchy":
            return
        node = event.node
        if isinstance(node.data, Tenant) and not node.children:
            self._load_tenant(node)
        elif (
            isinstance(node.data, Node)
            and node.data.kind is NodeKind.RESOURCE_GROUP
            and not node.children
        ):
            self._load_services(node)

    @work(group="hierarchy")
    async def _load_tenant(self, node: TreeNode) -> None:
        node.set_label(cell(f"{node.data.name} (loading)"))
        tenant: Tenant = node.data
        try:
            root, truncated = await self.backend.hierarchy(tenant)
        except Exception as exc:
            node.set_label(cell(f"{tenant.name} (error)"))
            node.collapse()
            self.report(exc)
            return
        node.set_label(cell(tenant.name))
        node.data = root
        self._roots[tenant.id] = root
        if node.children:  # a second expand raced with this one
            return
        for service in self.registry.tenant_services.values():
            node.add_leaf(cell(f"{service.title} *"), data=TenantEntry(root, service))
        stack = [(node, child) for child in reversed(root.children)]
        while stack:
            parent, item = stack.pop()
            added = parent.add(
                cell(item.name), data=item, expand=item.kind is NodeKind.MANAGEMENT_GROUP
            )
            stack.extend((added, child) for child in reversed(item.children))
        if truncated:
            self.notify("Hierarchy is incomplete: result limit reached", severity="warning")
        if not root.children:
            self.notify(f"Nothing visible in {clean(tenant.name)}", markup=False)

    @work(group="services")
    async def _load_services(self, node: TreeNode) -> None:
        group: Node = node.data
        try:
            resources, _ = await self.backend.resources(group)
        except Exception as exc:
            node.collapse()
            self.report(exc)
            return
        if node.children:
            return
        counts: dict[str, int] = {}
        for res in resources:
            counts[res.type] = counts.get(res.type, 0) + 1
        for rtype, total in sorted(counts.items()):
            marker = " *" if self.registry.has_plugin(rtype) else ""
            node.add_leaf(
                cell(f"{rtype.removeprefix('microsoft.')} ({total}){marker}"), data=(group, rtype)
            )
        if not counts:
            node.add_leaf("(empty)")

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.control.id != "hierarchy":
            return
        data = event.node.data
        if isinstance(data, TenantEntry):
            self.show_service(data.node, data.service)
        elif isinstance(data, Node):
            self.show_scope(data)
        elif isinstance(data, tuple):
            self.show_type(*data)

    # ---- main panel ---------------------------------------------------

    def _set_context(self, node: Node) -> None:
        self.scope = node
        parts = [f"Tenant: {self._tenant_name(node.tenant_id)}"]
        if node.kind is NodeKind.MANAGEMENT_GROUP:
            parts.append(f"Management group: {node.name}")
        if node.subscription_id:
            parts.append(f"Subscription: {self._sub_name(node)}")
        if node.resource_group:
            parts.append(f"Resource group: {node.resource_group}")
        self._context_text = "  |  ".join(parts)
        self._show_context()

    def _show_context(self) -> None:
        bar = self.query_one("#context", Static)
        bar.set_class(self.manage, "manage")
        prefix = "MANAGE: changes allowed  |  " if self.manage else ""
        bar.update(clean(prefix + self._context_text))

    def _tree_nodes(self):
        stack = [self.query_one("#hierarchy", Tree).root]
        while stack:
            node = stack.pop()
            yield node
            stack.extend(node.children)

    def _tenant_name(self, tenant_id: str) -> str:
        for item in self._tree_nodes():
            data = item.data
            if isinstance(data, Node) and data.kind is NodeKind.TENANT and data.id == tenant_id:
                return data.name
        return tenant_id

    def _sub_name(self, node: Node) -> str:
        for item in self._tree_nodes():
            data = item.data
            if (
                isinstance(data, Node)
                and data.kind is NodeKind.SUBSCRIPTION
                and data.subscription_id == node.subscription_id
            ):
                return data.name
        return node.subscription_id

    async def _show_root(self, widget: Widget) -> None:
        main = self.query_one("#main")
        self._stack = [widget]
        await main.remove_children()
        await main.mount(widget)
        self._started(widget)

    async def push(self, widget: Widget) -> None:
        if self._stack:
            self._stack[-1].display = False
        self._stack.append(widget)
        await self.query_one("#main").mount(widget)
        self._started(widget)

    def _started(self, widget: Widget) -> None:
        if isinstance(widget, Pane):
            widget.start()
        elif isinstance(widget, ResourceDetail):
            widget.query_one(TabbedContent).query_one(Tabs).focus()
        self._update_crumbs()

    def _update_crumbs(self) -> None:
        self._tree_choice = None
        self.sync_tree()
        trail = " > ".join(w.title_text for w in self._stack)
        self.query_one("#crumbs", Static).update(clean(trail))

    def show_scope(self, node: Node) -> None:
        self._set_context(node)
        self._preferred = ""

        async def load() -> View:
            if node.kind in (NodeKind.TENANT, NodeKind.MANAGEMENT_GROUP):
                rows = [
                    Row([c.kind.value, c.name], open=self._child_opener(c)) for c in node.children
                ]
                return TableView(["Kind", "Name"], rows, note="" if rows else "Empty")
            if node.kind is NodeKind.SUBSCRIPTION:
                summary = await self.backend.type_summary(node)
                rows = [
                    Row(
                        [t, str(n), "yes" if self.registry.has_plugin(t) else ""],
                        open=self._type_opener(node, t),
                        title=t,
                    )
                    for t, n in summary
                ]
                return TableView(
                    ["Resource type", "Count", "Plugin"], rows, note="" if rows else "No resources"
                )
            return await self._resource_table(node)

        self.run_worker(self._show_root(Pane(load, title=node.name)), group="show", exclusive=True)

    def show_type(self, node: Node, resource_type: str, preferred: str = "") -> None:
        self._set_context(node)
        self._preferred = preferred

        async def load() -> View:
            return await self._resource_table(node, resource_type)

        pane = Pane(load, title=f"{node.name}: {resource_type}")
        self.run_worker(self._show_root(pane), group="show", exclusive=True)

    def show_command(self, node: Node, command: ScopeCommand) -> None:
        """Run a plugin command over every matching resource in scope."""
        self._set_context(node)

        async def load() -> View:
            resources: list[Resource] = []
            for rtype in command.resource_types:
                found, truncated = await self.backend.resources(node, rtype)
                if truncated:
                    raise PluginError("Too many resources. Select a smaller scope.")
                resources.extend(found)
            context = self.backend.context(
                node.tenant_id, node.subscription_ids(), node.resource_group
            )
            return await command.load(resources, context)

        owner = self.registry.command_owners.get(command.word.lower(), "")
        pane = Pane(load, title=f"{node.name}: {command.title}", source=(owner, node.tenant_id))
        self.run_worker(self._show_root(pane), group="show", exclusive=True)

    def show_service(self, node: Node, service: TenantService) -> None:
        self._set_context(node)

        async def load() -> View:
            return await service.load(self.backend.context(node.tenant_id))

        pane = Pane(load, title=f"{node.name}: {service.title}")
        self.run_worker(self._show_root(pane), group="show", exclusive=True)

    def _current_tenant(self) -> Node | None:
        if self.scope and self.scope.tenant_id in self._roots:
            return self._roots[self.scope.tenant_id]
        return next(iter(self._roots.values()), None)

    def _child_opener(self, node: Node):
        async def open_child() -> View:
            if node.children and node.kind is NodeKind.MANAGEMENT_GROUP:
                rows = [
                    Row([c.kind.value, c.name], open=self._child_opener(c)) for c in node.children
                ]
                return TableView(["Kind", "Name"], rows)
            if node.kind is NodeKind.SUBSCRIPTION:
                summary = await self.backend.type_summary(node)
                return TableView(
                    ["Resource type", "Count"],
                    [
                        Row([t, str(n)], open=self._type_opener(node, t), title=t)
                        for t, n in summary
                    ],
                )
            return await self._resource_table(node)

        return open_child

    def _type_opener(self, node: Node, resource_type: str):
        async def open_type() -> View:
            return await self._resource_table(node, resource_type)

        return open_type

    async def _resource_table(self, node: Node, resource_type: str = "") -> TableView:
        resources, truncated = await self.backend.resources(node, resource_type)
        rows = [
            ResourceRow([r.name, r.type, r.resource_group, r.location], r, title=r.name)
            for r in resources
        ]
        note = "" if rows else "No resources"
        if truncated:
            note = f"Showing the first {len(rows)} resources. Narrow the scope."
        return TableView(["Name", "Type", "Resource group", "Location"], rows, note=note)

    async def on_view_table_open(self, event: ViewTable.Open) -> None:
        row = event.row
        if isinstance(row, ResourceRow):
            res = row.resource
            detail = ResourceDetail(
                res,
                self.registry.for_type(res.type),
                self.backend.context(res.tenant_id),
                self._preferred,
            )
            await self.push(detail)
        elif row.open:
            title = row.title or str(row.cells[0])
            await self.push(Pane(row.open, title=title, source=source_of(event.table)))

    # ---- changes --------------------------------------------------------

    def offers_changes(self, box: PanelBox) -> bool:
        """True if the panel belongs to a plugin that may make changes."""
        source = source_of(box)
        return bool(source and source[0] in self.registry.writers and box.panel.operations)

    def set_manage(self, allow: bool) -> None:
        self.manage = allow
        self._show_context()
        for box in self.query(PanelBox):
            box.show_keys()
        self.notify(
            "Changes allowed. Each one is shown and confirmed before it is sent."
            if allow
            else "Read-only. No changes can be sent.",
            markup=False,
        )

    def on_panel_box_menu(self, event: PanelBox.Menu) -> None:
        box = event.box
        found = box.available()
        if not found:
            self.notify("No changes apply to the selected row", severity="warning")
            return
        entries = [(o.key, o.label) for o, _ in found]
        note = "" if self.manage else "Read-only. Type :manage to allow changes."

        def chosen(key: str | None) -> None:
            if key and box.is_mounted:
                operation, data = box.operation(key)
                if operation:
                    self.post_message(PanelBox.Requested(box, operation, data))

        self.push_screen(MenuScreen(box.panel.title, entries, note), chosen)

    def on_panel_box_requested(self, event: PanelBox.Requested) -> None:
        source = source_of(event.box)
        if not self.offers_changes(event.box):
            self.notify("This plugin is read-only", severity="warning")
        elif not self.manage:
            self.notify("Read-only. Type :manage to allow changes.", severity="warning")
        else:
            self._change(event.operation, event.data, source[1], event.box)

    @work(group="change", exclusive=True)
    async def _change(
        self, operation: Operation, data: object, tenant_id: str, box: PanelBox
    ) -> None:
        """Form, then preview and confirmation, then one request."""
        try:
            fields = operation.fields(data) if callable(operation.fields) else operation.fields
        except Exception as exc:
            self.report(exc)
            return
        values: dict = {}
        while True:
            if fields:
                screen = FormScreen(operation.label, fields, operation.warning, values)
                answer = await self.push_screen_wait(screen)
                if answer is None:
                    return
                values = answer
            try:
                change = operation.build(data, values)
                check_change(change)
                name = operation.confirm_name(data) if operation.confirm_name else ""
                # Every removal needs a typed name, whatever the plugin asked for.
                name = name or name_to_confirm(change)
            except Exception as exc:
                self.report(exc)
                if fields and isinstance(exc, PluginError) and not isinstance(exc, ChangeRefused):
                    continue
                return
            confirm = ConfirmScreen(change, clean(name), operation.warning, can_edit=bool(fields))
            choice = await self.push_screen_wait(confirm)
            if choice == "back":
                continue
            if choice != "apply" or not self.manage:
                return
            break
        try:
            result = await self.backend.change(tenant_id, change)
        except Exception as exc:
            self.report(exc)
            return
        self.notify(clean(f"{change.summary}: {result.message}"), timeout=10, markup=False)
        if box.is_mounted:
            box.reload()

    # ---- keys and commands --------------------------------------------

    def _table(self) -> ViewTable | None:
        """The focused table, else the first one on screen."""
        if not self._stack:
            return None
        top: Widget = self._stack[-1]
        if isinstance(top, ResourceDetail):
            active = top.query_one(TabbedContent).active_pane
            if active is None:
                return None
            top = active
        tables = list(top.query(ViewTable))
        if self.focused in tables:
            return self.focused
        return tables[0] if tables else None

    def _resource(self) -> Resource | None:
        if self._stack and isinstance(self._stack[-1], ResourceDetail):
            return self._stack[-1].resource
        table = self._table()
        row = table.current if table else None
        return row.resource if isinstance(row, ResourceRow) else None

    def action_command(self, prefix: str) -> None:
        self._filter_target = self._table()
        box = self.query_one("#command", Input)
        box.add_class("open")
        box.value = prefix
        box.focus()
        box.cursor_position = len(prefix)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "command":
            return
        table = self._filter_target
        if event.value.startswith("/") and table and table.is_mounted:
            table.apply_filter(event.value[1:])

    def _close_command(self) -> None:
        box = self.query_one("#command", Input)
        box.remove_class("open")
        table = self._filter_target
        if not table or not table.is_mounted:
            table = self._table()
        (table or self.query_one("#hierarchy")).focus()

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "command":
            return
        text = event.value.strip()
        self._close_command()
        if not text.startswith(":"):
            return
        word = text[1:].strip().lower()
        if word in ("q", "quit"):
            self.exit()
        elif word == "help":
            self.notify(HELP, timeout=15, markup=False)
        elif word == "manage":
            self.set_manage(not self.manage)
        elif word == "plugins":
            lines = [plugin_summary(p) for p in self.registry.plugins]
            lines += self.registry.problems
            self.notify(clean("\n".join(lines) or "No plugins installed"), timeout=15, markup=False)
        elif word == "commands":
            words = [f":{w}  {s.title}" for w, s in self.registry.tenant_services.items()]
            words += [f":{w}  {c.title}" for w, c in self.registry.scope_commands.items()]
            self.notify("\n".join(sorted(words)) or "No commands", timeout=20, markup=False)
        elif service := self.registry.tenant_services.get(word):
            tenant = self._current_tenant()
            if tenant is None:
                self.notify("Wait for a tenant to load first", severity="warning")
            else:
                self.show_service(tenant, service)
        elif command := self.registry.scope_commands.get(word):
            if self.scope is None:
                self.notify("Select a scope in the tree first", severity="warning")
            else:
                self.show_command(self.scope, command)
        elif rtype := self.registry.resolve_type(word):
            if self.scope is None:
                self.notify("Select a scope in the tree first", severity="warning")
            else:
                self.show_type(self.scope, rtype, self.registry.preferred_plugin(word))
        else:
            self.notify(
                clean(f"Unknown command: {word}. Try :help"), severity="warning", markup=False
            )

    async def action_back(self) -> None:
        box = self.query_one("#command", Input)
        table = self._table()
        workspace = self._workspace()
        if box.has_class("open"):
            target = self._filter_target
            if box.value.startswith("/") and target and target.is_mounted:
                target.apply_filter("")
            self._close_command()
        elif isinstance(self.focused, (Input, TextArea)):  # leave a panel prompt
            (table or self.query_one("#hierarchy")).focus()
        elif workspace and workspace.zoomed:
            workspace.toggle_zoom(None)
        elif table and len(table.visible_rows) != len(table.view.rows):
            table.apply_filter("")
        elif len(self._stack) > 1:
            await self._stack.pop().remove()
            self._stack[-1].display = True
            self._update_crumbs()
            (self._table() or self.query_one("#hierarchy")).focus()
        else:
            self.query_one("#hierarchy").focus()

    def action_refresh(self) -> None:
        if not self._stack:
            self._load_tenants()
        elif isinstance(self._stack[-1], Pane):
            self._stack[-1].reload()
        else:  # resource properties come from the list, so only reload live tabs
            active = self._stack[-1].query_one(TabbedContent).active_pane
            for pane in active.query_children(Pane):
                pane.reload()

    def action_copy_id(self) -> None:
        res = self._resource()
        if res:
            self.copy_to_clipboard(res.id)
            self.notify(clean(f"Copied ID of {res.name}"), markup=False)

    async def on_key(self, event) -> None:
        """Run plugin actions on the resource being viewed."""
        if not self._stack or not isinstance(self._stack[-1], ResourceDetail):
            return
        if isinstance(self.focused, (Input, TextArea)) or event.key in RESERVED_KEYS:
            return
        detail = self._stack[-1]
        for action in detail.actions:
            if action.key == event.key:
                event.stop()
                try:
                    result = await action.run(detail.resource, detail.ctx)
                except Exception as exc:
                    self.report(exc)
                    return
                if result.clipboard is not None:
                    self.copy_to_clipboard(result.clipboard)
                self.notify(clean(result.message), markup=False)
                return
