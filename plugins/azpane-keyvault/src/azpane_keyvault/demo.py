"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-web",
        "Microsoft.KeyVault/vaults",
        "kv-shop",
        properties={
            "vaultUri": "https://kv-shop.vault.azure.net/",
            "sku": {"name": "standard"},
            "enableRbacAuthorization": True,
            "enableSoftDelete": True,
            "enablePurgeProtection": True,
            "publicNetworkAccess": "Disabled",
        },
    )
]
_BASE = "https://kv-shop.vault.azure.net"
_CREATED = 1_790_000_000  # September 2026


def _item(kind: str, name: str, expires: int | None = None, version: str = "") -> dict:
    attributes: dict[str, Any] = {"enabled": True, "created": _CREATED, "updated": _CREATED}
    if expires:
        attributes["exp"] = expires
    key = "kid" if kind == "keys" else "id"
    path = f"{_BASE}/{kind}/{name}" + (f"/{version}" if version else "")
    return {key: path, "attributes": attributes}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        if "'microsoft.keyvault/vaults'" not in str(body):
            return None
        return {"data": [{"id": RESOURCES[0]["id"], "name": "kv-shop"}]}
    if url.startswith(f"{_BASE}/"):
        path = url.removeprefix(f"{_BASE}/").split("/")
        kind = path[0]
        if path[-1] == "versions":
            return {"value": [_item(kind, path[1], version="4f2a91c0")]}
        if path[-1] == "rotationpolicy":
            return {"lifetimeActions": [{"action": {"type": "Notify"}}]}
        if kind == "secrets":
            return {
                "value": [
                    _item(kind, "db-password", expires=1_796_300_000),
                    _item(kind, "api-token"),
                ]
            }
        if kind == "keys":
            return {"value": [_item(kind, "data-key", expires=1_830_000_000)]}
        return {"value": []}
    return arm_children(url, "Microsoft.KeyVault", {})
