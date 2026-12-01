"""Data types shared by the core and plugins."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class NodeKind(str, Enum):
    TENANT = "tenant"
    MANAGEMENT_GROUP = "management group"
    SUBSCRIPTION = "subscription"
    RESOURCE_GROUP = "resource group"


@dataclass(frozen=True)
class Tenant:
    id: str
    name: str


@dataclass
class Node:
    """One entry in the fixed hierarchy: tenant, MG, subscription or RG."""

    kind: NodeKind
    id: str
    name: str
    tenant_id: str
    subscription_id: str = ""
    resource_group: str = ""
    children: list[Node] = field(default_factory=list)

    def walk(self) -> Iterator[Node]:
        yield self
        for child in self.children:
            yield from child.walk()

    def subscription_ids(self) -> list[str]:
        """Subscriptions in scope for this node."""
        if self.subscription_id:
            return [self.subscription_id]
        return [n.subscription_id for n in self.walk() if n.kind is NodeKind.SUBSCRIPTION]


@dataclass(frozen=True)
class Resource:
    id: str
    name: str
    type: str  # always lower case
    tenant_id: str
    subscription_id: str
    resource_group: str
    location: str = ""
    kind: str = ""
    sku: dict[str, Any] = field(default_factory=dict)
    tags: dict[str, str] = field(default_factory=dict)
    properties: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: dict[str, Any], tenant_id: str) -> Resource:
        return cls(
            id=row.get("id") or "",
            name=row.get("name") or "",
            type=(row.get("type") or "").lower(),
            tenant_id=row.get("tenantId") or tenant_id,
            subscription_id=row.get("subscriptionId") or "",
            resource_group=row.get("resourceGroup") or "",
            location=row.get("location") or "",
            kind=row.get("kind") or "",
            sku=row.get("sku") or {},
            tags=row.get("tags") or {},
            properties=row.get("properties") or {},
        )
