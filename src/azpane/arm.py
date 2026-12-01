"""Helpers for plugins that mostly list Azure Resource Manager objects."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from .api import Context, PanelsView, Row, ServiceError, TableView, TextView, View
from .helpers import Category, browser, dig, json_view, settings, table
from .models import Resource

Columns = Sequence[tuple[str, str | Callable[[dict], Any]]]

DEFAULT: Columns = (("Name", "name"), ("State", "properties.provisioningState"))


@dataclass(frozen=True)
class Child:
    """A child collection at {resource}/{path}."""

    name: str
    path: str
    columns: Columns = DEFAULT
    version: str = ""
    params: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class Single:
    """One child object, such as {resource}/auditingSettings/default."""

    name: str
    path: str
    version: str = ""


@dataclass(frozen=True)
class Inline:
    """A list inside the resource, such as properties.probes."""

    name: str
    path: str
    columns: Columns = DEFAULT


@dataclass(frozen=True)
class Part:
    """Any other value inside the resource."""

    name: str
    path: str


@dataclass(frozen=True)
class Fields:
    """Chosen settings of the resource."""

    name: str
    pairs: tuple[tuple[str, str | Callable[[dict], Any]], ...]


Spec = Child | Single | Inline | Part | Fields


def segment(name: str) -> str:
    """One URL path segment."""
    return quote(str(name), safe=";=-_.()$")


def tail(resource_id: Any) -> str:
    """The last part of a resource ID."""
    return str(resource_id or "").rstrip("/").rsplit("/", 1)[-1]


def children(
    ctx: Context,
    name: str,
    parent: str,
    path: str,
    version: str,
    columns: Columns = DEFAULT,
    params: dict[str, str] | None = None,
) -> Category:
    """A category listing the child collection at parent/path."""

    async def load() -> View:
        items = await ctx.arm_get_all(f"{parent}/{path}", version, params)
        return table(items, columns, empty=f"No {name.lower()}")

    return Category(name, load)


def single(ctx: Context, name: str, parent: str, path: str, version: str) -> Category:
    """A category showing one object, such as a settings resource."""

    async def load() -> View:
        try:
            body = await ctx.arm_get(f"{parent}/{path}".rstrip("/"), version)
        except ServiceError as error:
            if error.status == 404:
                return TextView("Not configured")
            raise
        return json_view(body)

    return Category(name, load)


def inline(name: str, items: Sequence[Any] | None, columns: Columns = DEFAULT) -> Category:
    """A category built from a list already inside a resource's properties."""

    async def load() -> View:
        found = [i if isinstance(i, dict) else {"name": str(i)} for i in items or []]
        return table(found, columns, empty=f"No {name.lower()}")

    return Category(name, load)


def value(name: str, body: Any) -> Category:
    """A category showing a value that is already loaded."""

    async def load() -> View:
        if body in (None, "", [], {}):
            return TextView("Not configured")
        return json_view(body)

    return Category(name, load)


def inventory(resources: Sequence[Any], columns: Sequence[tuple[str, Callable]]) -> TableView:
    """One row per resource, for scope commands. Enter shows the JSON."""

    def opener(res: Any) -> Callable:
        async def load() -> View:
            return json_view(vars(res))

        return load

    rows = [
        Row(
            [str(read(r) if read(r) is not None else "") for _, read in columns],
            title=r.name,
            data=vars(r),
            open=opener(r),
        )
        for r in resources
    ]
    return TableView([n for n, _ in columns], rows, note="" if rows else "Nothing in this scope")


def _category(ctx: Context, res: Resource, version: str, spec: Spec) -> Category:
    if isinstance(spec, Child):
        return children(
            ctx,
            spec.name,
            res.id,
            spec.path,
            spec.version or version,
            spec.columns,
            dict(spec.params) or None,
        )
    if isinstance(spec, Single):
        return single(ctx, spec.name, res.id, spec.path, spec.version or version)

    async def load() -> View:
        # Resource Graph can lag and trims large objects, so read the resource itself.
        body = await ctx.arm_get(res.id, version)
        if isinstance(spec, Inline):
            return await inline(spec.name, dig(body, spec.path) or [], spec.columns).load()
        if isinstance(spec, Part):
            return await value(spec.name, dig(body, spec.path)).load()
        return settings([(n, p(body) if callable(p) else dig(body, p)) for n, p in spec.pairs])

    return Category(spec.name, load)


def categories(ctx: Context, res: Resource, version: str, specs: Sequence[Spec]) -> list[Category]:
    return [_category(ctx, res, version, spec) for spec in specs]


def explorer(ctx: Context, res: Resource, version: str, specs: Sequence[Spec]) -> PanelsView:
    """Browse a resource: capabilities, their items, and the selected item."""
    return browser(categories(ctx, res, version, specs))
