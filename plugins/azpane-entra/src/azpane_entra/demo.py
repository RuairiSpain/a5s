"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

_BASE = "https://graph.microsoft.com/v1.0/"

_DATA: dict[str, list[dict[str, Any]]] = {
    "organization": [{"id": "demo-tenant", "displayName": "Contoso", "tenantType": "AAD"}],
    "users": [
        {
            "id": "u1",
            "displayName": "Ada Demo",
            "userPrincipalName": "ada@contoso.example",
            "userType": "Member",
            "accountEnabled": True,
        },
        {
            "id": "u2",
            "displayName": "Guest Demo",
            "userPrincipalName": "guest@example.com",
            "userType": "Guest",
            "accountEnabled": True,
        },
    ],
    "groups": [{"id": "g1", "displayName": "Platform engineers", "securityEnabled": True}],
    "applications": [
        {
            "id": "a1",
            "appId": "11111111-0000-0000-0000-000000000001",
            "displayName": "orders-api",
            "signInAudience": "AzureADMyOrg",
            "passwordCredentials": [
                {"displayName": "ci", "endDateTime": "2026-12-10T00:00:00Z", "hint": "abc"}
            ],
            "keyCredentials": [],
        }
    ],
    "servicePrincipals": [
        {
            "id": "s1",
            "displayName": "orders-api",
            "servicePrincipalType": "Application",
            "accountEnabled": True,
        }
    ],
    "directoryRoles": [{"id": "r1", "displayName": "Global Reader"}],
    "identity/conditionalAccess/policies": [
        {"id": "p1", "displayName": "Require MFA for admins", "state": "enabled"}
    ],
    "domains": [{"id": "contoso.example", "isDefault": True, "isVerified": True}],
    "servicePrincipals/microsoft.graph.agentIdentity": [
        {"id": "ag1", "displayName": "support-agent", "accountEnabled": True}
    ],
}
_RELATED: dict[str, list[dict[str, Any]]] = {
    "memberOf": [{"@odata.type": "#microsoft.graph.group", "displayName": "Platform engineers"}],
    "members": [{"@odata.type": "#microsoft.graph.user", "displayName": "Ada Demo"}],
    "owners": [{"@odata.type": "#microsoft.graph.user", "displayName": "Ada Demo"}],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if not url.startswith(_BASE):
        return None
    path = url.removeprefix(_BASE)
    if path in _DATA:
        return {"value": _DATA[path]}
    return {"value": _RELATED.get(path.rsplit("/", 1)[-1], [])}
