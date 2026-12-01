"""Load every panel of every tab without a terminal, as the UI would."""

from azpane.api import Panel, PanelInput, PanelsView, Split, TableView, TextView
from azpane.demo import CONTOSO, DemoBackend, demo_resources
from azpane.models import Resource

FOLLOWED_ROWS = 25


def panels_of(node):
    if isinstance(node, Panel):
        yield node
    elif isinstance(node, Split):
        for child in node.children:
            yield from panels_of(child)


async def walk(view, path, errors, seen):
    """Record failures in errors and what was drawn in seen[path]."""
    seen[path] = view
    if isinstance(view, TableView):
        for row in view.rows[:2]:
            if row.open:
                await attempt(row.open(), f"{path}>{row.cells[0]}", errors, seen)
        return
    if not isinstance(view, PanelsView):
        return
    panels = list(panels_of(view.root))
    loaded = {}

    async def fill(panel, selected, where):
        if panel.multiline:
            text = panel.fill(selected) if panel.fill and selected is not None else panel.initial
            request = PanelInput(selected=selected, text=text)
        elif panel.prompt:
            return
        else:
            request = PanelInput(selected=selected)
        try:
            child = await panel.load(request)
        except Exception as error:  # noqa: BLE001 - collected for the test report
            errors.append(f"{where}: {error}")
            return
        seen[where] = child
        loaded[panel.id] = True
        if isinstance(child, (PanelsView,)):
            await walk(child, where, errors, seen)
            return
        followers = [p for p in panels if p.follows == panel.id]
        if isinstance(child, TableView):
            for row in child.rows[:FOLLOWED_ROWS]:
                for follower in followers:
                    label = row.cells[0] if row.cells else ""
                    await fill(follower, row.data, f"{where}/{label}>{follower.id}")
        elif not isinstance(child, TextView):
            return

    for panel in panels:
        if not panel.follows:
            await fill(panel, None, f"{path}>{panel.id}")


async def walk_package(registry):
    """Walk every tab, command and service of the loaded plugins."""
    backend = DemoBackend(registry.plugins)
    ctx = backend.context(CONTOSO.id)
    rows = demo_resources(registry.plugins)
    resources = [Resource.from_row(r, CONTOSO.id) for r in rows]
    errors: list[str] = []
    seen: dict = {}
    for plugin in registry.plugins:
        wanted = [r for r in resources if r.type in plugin.resource_types]
        if "*" in plugin.resource_types:
            wanted = resources[:2]
        for res in wanted:
            for tab in plugin.tabs(res):
                await attempt(plugin.load(tab.id, res, ctx), f"{res.name}:{tab.id}", errors, seen)
        for command in getattr(plugin, "scope_commands", ()):
            found = [r for r in resources if matches(r.type, command.resource_types)]
            await attempt(command.load(found, ctx), f":{command.word}", errors, seen)
        for service in getattr(plugin, "tenant_services", ()):
            await attempt(service.load(ctx), f":{service.word}", errors, seen)
    return errors, seen


def matches(found, wanted):
    return any(t == found or (t.endswith("/*") and found.startswith(t[:-1])) for t in wanted)


async def attempt(awaitable, path, errors, seen):
    try:
        view = await awaitable
    except Exception as error:  # noqa: BLE001
        errors.append(f"{path}: {error}")
        return
    await walk(view, path, errors, seen)
