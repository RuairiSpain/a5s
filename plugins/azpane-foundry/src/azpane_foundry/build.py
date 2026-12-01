"""What agents are built from: models, tools, memory, knowledge and jobs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

from azpane.api import (
    Change,
    Field,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import detail, dig, show, table

from .common import MEMORY, MODELS, SKILLS, Project, model_field, named, seg, status

GENERIC_COLUMNS = [
    (
        "Name",
        lambda i: (
            i.get("display_name")
            or i.get("displayName")
            or i.get("name")
            or i.get("filename")
            or i.get("id")
        ),
    ),
    (
        "Type",
        lambda i: (
            i.get("type")
            or i.get("kind")
            or i.get("purpose")
            or i.get("model")
            or i.get("modelName")
            or dig(i, "definition.kind")
        ),
    ),
    (
        "Status",
        lambda i: (
            status(i["status"])
            if i.get("status")
            else i.get("version") or i.get("default_version") or show(i.get("enabled"))
        ),
    ),
]


class Kind:
    """One kind of thing a project holds."""

    def __init__(
        self,
        name: str,
        path: str,
        feature: str = "",
        openai: bool = False,
        operations: Sequence[Operation] = (),
    ) -> None:
        self.name = name
        self.path = path
        self.feature = feature
        self.openai = openai
        self.operations = tuple(operations)


def delete_op(project: Project, kind: str, path: str, key: str = "name", **how: Any) -> Operation:
    def build(item: dict, _: dict) -> Change:
        return project.change(
            "DELETE", f"{path}/{seg(item[key])}", f"Delete {kind} {item[key]}", **how
        )

    return Operation("d", "Delete", build, confirm_name=named(key))


def cancel_op(project: Project, kind: str, path: str) -> Operation:
    def build(item: dict, _: dict) -> Change:
        return project.change(
            "POST", f"{path}/{seg(item['id'])}/cancel", f"Cancel {kind} {item['id']}", openai=True
        )

    return Operation(
        "x",
        "Cancel",
        build,
        when=lambda i: (
            i.get("status")
            in ("validating", "queued", "running", "in_progress", "validating_files", "finalizing")
        ),
    )


def memory_operations(project: Project, models: list[str]) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        body = {
            "name": v["name"],
            "description": v["description"],
            "definition": {
                "kind": "default",
                "chat_model": v["chat"],
                "embedding_model": v["embedding"],
            },
        }
        return project.change(
            "POST", "/memory_stores", f"Create memory store {v['name']}", body, MEMORY
        )

    def forget(item: dict, v: dict) -> Change:
        return project.change(
            "POST",
            f"/memory_stores/{seg(item['name'])}:delete_scope",
            f"Delete memories of scope {v['scope']} in {item['name']}",
            {"scope": v["scope"]},
            MEMORY,
        )

    return [
        Operation(
            "n",
            "New",
            new,
            fields=[
                Field("name", "Name"),
                model_field(models, "chat", "Chat model"),
                model_field(models, "embedding", "Embedding model"),
                Field("description", "Description", required=False),
            ],
            needs_row=False,
        ),
        Operation(
            "f",
            "Forget a scope",
            forget,
            fields=[Field("scope", "Scope, such as a user ID")],
            warning="Removes every memory stored for that scope. This cannot be undone.",
        ),
        delete_op(project, "memory store", "/memory_stores", feature=MEMORY),
    ]


def kinds(project: Project, models: list[str]) -> list[Kind]:
    return [
        Kind("Model deployments", "/deployments"),
        Kind("Connections", "/connections"),
        Kind(
            "Toolboxes",
            "/toolboxes",
            operations=[delete_op(project, "toolbox", "/toolboxes")],
        ),
        Kind(
            "Skills",
            "/skills",
            SKILLS,
            operations=[delete_op(project, "skill", "/skills", feature=SKILLS)],
        ),
        Kind(
            "Memory stores", "/memory_stores", MEMORY, operations=memory_operations(project, models)
        ),
        Kind("Search indexes", "/indexes"),
        Kind(
            "Files",
            "/files",
            openai=True,
            operations=[delete_op(project, "file", "/files", "id", openai=True)],
        ),
        Kind(
            "Vector stores",
            "/vector_stores",
            openai=True,
            operations=[delete_op(project, "vector store", "/vector_stores", "id", openai=True)],
        ),
        Kind("Custom models", "/models", MODELS),
        Kind(
            "Fine-tuning jobs",
            "/fine_tuning/jobs",
            openai=True,
            operations=[cancel_op(project, "fine-tuning job", "/fine_tuning/jobs")],
        ),
        Kind(
            "Batches",
            "/batches",
            openai=True,
            operations=[cancel_op(project, "batch", "/batches")],
        ),
    ]


async def build_view(project: Project) -> PanelsView:
    """Pick a kind, then an item. Change keys depend on the kind."""
    models = await project.deployments()
    found = kinds(project, models)

    def only(kind: str, operation: Operation) -> Operation:
        inner = operation.when

        def applies(item: Any) -> bool:
            if not item or item.get("_kind") != kind:
                return False
            return inner is None or inner(item)

        return replace(operation, when=applies)

    item_operations = [only(k.name, o) for k in found for o in k.operations if o.needs_row]
    list_operations = [
        replace(o, needs_row=True, when=lambda row, name=k.name: row == name)
        for k in found
        for o in k.operations
        if not o.needs_row
    ]

    async def names(_: PanelInput) -> View:
        return TableView(["Kind"], [Row([k.name], data=k.name) for k in found])

    async def items(request: PanelInput) -> View:
        kind = next(k for k in found if k.name == request.selected)
        listed = await project.list(kind.path, kind.feature, kind.openai)
        listed = [{**i, "_kind": kind.name} for i in listed]
        return table(listed, GENERIC_COLUMNS, empty=f"No {kind.name.lower()}")

    async def item(request: PanelInput) -> View:
        shown = {k: v for k, v in request.selected.items() if k != "_kind"}
        return await detail(PanelInput(selected=shown))

    async def memories(request: PanelInput) -> View:
        selected = request.selected
        if selected.get("_kind") != "Memory stores":
            return TableView(["Memory"], [], note="Select a memory store to search it")
        body = await project.ctx.request(
            "POST",
            project.url(f"/memory_stores/{seg(selected['name'])}/items:list"),
            audience="foundry",
            params={"api-version": "v1"},
            json={"scope": request.text},
            headers={"Foundry-Features": MEMORY},
        )
        listed = body.get("data") or body.get("value") or []
        return table(
            listed,
            [("Memory", "content"), ("Kind", "kind"), ("Updated", "updated_at")],
            empty="No memories for this scope",
        )

    return PanelsView(
        Split(
            [
                Panel("kinds", "Build", names, operations=list_operations),
                Panel(
                    "items",
                    "Items",
                    items,
                    follows="kinds",
                    size=3,
                    operations=item_operations,
                ),
                Split(
                    [
                        Panel("item", "Detail", item, follows="items", size=3),
                        Panel(
                            "memories",
                            "Memories in a scope",
                            memories,
                            follows="items",
                            prompt="Scope, such as a user ID, then Enter",
                            size=2,
                        ),
                    ],
                    direction="column",
                    size=2,
                ),
            ]
        )
    )
