"""Turn Resource Graph rows into the hierarchy tree."""

from __future__ import annotations

from typing import Any

from .models import Node, NodeKind, Tenant

MG_TYPE = "microsoft.management/managementgroups"
SUB_TYPE = "microsoft.resources/subscriptions"
RG_TYPE = "microsoft.resources/subscriptions/resourcegroups"

HIERARCHY_QUERY = f"""
resourcecontainers
| where type in~ ('{MG_TYPE}', '{SUB_TYPE}', '{RG_TYPE}')
| project id, name, type, tenantId, subscriptionId, properties
| order by id asc
""".strip()


def build_tree(tenant: Tenant, rows: list[dict[str, Any]]) -> Node:
    """Build tenant > management groups > subscriptions > resource groups.

    Ancestor chains list the direct parent first. Building from the chains
    keeps the tree usable when some management group rows are not visible.
    """
    root = Node(NodeKind.TENANT, tenant.id, tenant.name, tenant.id)
    groups: dict[str, Node] = {}
    parents: dict[str, str] = {}  # MG name -> parent MG name
    subs: dict[str, tuple[Node, str]] = {}

    def group(name: str, display: str = "") -> Node:
        key = name.lower()
        if key not in groups:
            groups[key] = Node(NodeKind.MANAGEMENT_GROUP, name, display or name, tenant.id)
        elif display:
            groups[key].name = display
        return groups[key]

    def follow(chain: list[dict[str, Any]], child: str | None = None) -> str:
        """Register a chain and return the direct parent's key."""
        names = []
        for entry in chain:
            if entry.get("name"):
                group(entry["name"], entry.get("displayName", ""))
                names.append(entry["name"].lower())
        path = ([child] if child else []) + names
        for lower, upper in zip(path, path[1:], strict=False):
            parents.setdefault(lower, upper)
        return names[0] if names else ""

    by_type: dict[str, list[dict[str, Any]]] = {MG_TYPE: [], SUB_TYPE: [], RG_TYPE: []}
    for row in rows:
        by_type.get(str(row.get("type", "")).lower(), []).append(row)

    for row in by_type[MG_TYPE]:
        props = row.get("properties") or {}
        node = group(row["name"], props.get("displayName", ""))
        details = props.get("details") or {}
        chain = details.get("managementGroupAncestorsChain") or []
        if not chain and (details.get("parent") or {}).get("name"):
            chain = [details["parent"]]
        follow(chain, node.id.lower())

    for row in by_type[SUB_TYPE]:
        sub_id = row.get("subscriptionId", "")
        parent = follow((row.get("properties") or {}).get("managementGroupAncestorsChain") or [])
        node = Node(
            NodeKind.SUBSCRIPTION,
            row.get("id", ""),
            row.get("name") or sub_id,
            tenant.id,
            subscription_id=sub_id,
        )
        subs[sub_id.lower()] = (node, parent)

    for row in by_type[RG_TYPE]:
        sub_id = row.get("subscriptionId", "")
        if sub_id.lower() not in subs:  # RG visible, subscription row not
            node = Node(
                NodeKind.SUBSCRIPTION,
                f"/subscriptions/{sub_id}",
                sub_id,
                tenant.id,
                subscription_id=sub_id,
            )
            subs[sub_id.lower()] = (node, "")
        subs[sub_id.lower()][0].children.append(
            Node(
                NodeKind.RESOURCE_GROUP,
                row.get("id", ""),
                row["name"],
                tenant.id,
                subscription_id=sub_id,
                resource_group=row["name"],
            )
        )

    for key, node in groups.items():
        parent = parents.get(key)
        (groups[parent] if parent and parent != key else root).children.append(node)
    for node, parent in subs.values():
        (groups[parent] if parent else root).children.append(node)

    order = {NodeKind.MANAGEMENT_GROUP: 0, NodeKind.SUBSCRIPTION: 1, NodeKind.RESOURCE_GROUP: 2}
    for node in root.walk():
        node.children.sort(key=lambda n: (order.get(n.kind, 3), n.name.lower()))
    return root
