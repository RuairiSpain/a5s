"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children

# The accounts themselves come from the core's demo data.
RESOURCES: list[dict] = []

_CHILDREN: dict[str, Any] = {
    "storageAccounts/fileServices/default/shares": [
        {
            "name": "finance",
            "properties": {
                "shareQuota": 1024,
                "accessTier": "TransactionOptimized",
                "enabledProtocols": "SMB",
            },
        }
    ],
    "storageAccounts/encryptionScopes": [
        {"name": name, "properties": {"state": state, "source": source}}
        for name, state, source in (
            ("finance", "Enabled", "Microsoft.KeyVault"),
            ("analytics", "Enabled", "Microsoft.Storage"),
            ("legacy", "Disabled", "Microsoft.Storage"),
        )
    ],
    "storageAccounts/queueServices/default/queues": [{"name": "orders"}],
    "storageAccounts/tableServices/default/tables": [{"name": "audit"}],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if url.endswith("/blobServices/default/containers"):
        return None  # the core provides these
    return arm_children(url, "Microsoft.Storage", _CHILDREN)
