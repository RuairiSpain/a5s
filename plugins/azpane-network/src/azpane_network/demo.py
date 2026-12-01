"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

PROVIDER = "Microsoft.Network"


def _id(rtype: str, name: str, group: str = "rg-network", sub: str = "sub-conn") -> str:
    return f"/subscriptions/{sub}/resourceGroups/{group}/providers/{PROVIDER}/{rtype}/{name}"


def _subnet(vnet: str, name: str, prefix: str, nsg: str = "") -> dict:
    properties: dict[str, Any] = {"addressPrefix": prefix, "provisioningState": "Succeeded"}
    if nsg:
        properties["networkSecurityGroup"] = {"id": _id("networkSecurityGroups", nsg)}
    return {
        "id": f"{_id('virtualNetworks', vnet)}/subnets/{name}",
        "name": name,
        "properties": properties,
    }


def _peering(name: str, remote: str, state: str) -> dict:
    return {
        "name": name,
        "properties": {
            "peeringState": state,
            "peeringSyncLevel": "FullyInSync",
            "remoteVirtualNetwork": {"id": _id("virtualNetworks", remote)},
            "allowForwardedTraffic": True,
        },
    }


def _rule(name: str, priority: int, source: str, port: str, access: str = "Allow") -> dict:
    return {
        "name": name,
        "properties": {
            "priority": priority,
            "direction": "Inbound",
            "access": access,
            "protocol": "Tcp",
            "sourceAddressPrefix": source,
            "destinationAddressPrefix": "*",
            "destinationPortRange": port,
        },
    }


_HUB_SUBNETS = [
    _subnet("vnet-hub", "AzureFirewallSubnet", "10.0.0.0/26"),
    _subnet("vnet-hub", "snet-shared", "10.0.1.0/24", "nsg-web"),
]
_PEERINGS = [_peering("hub-to-spoke", "vnet-spoke", "Connected")]
_RULES = [
    _rule("allow-https", 100, "Internet", "443"),
    _rule("allow-rdp-any", 200, "*", "3389"),
    _rule("allow-sql-app", 300, "10.0.1.0/24", "1433"),
]

RESOURCES = [
    demo_resource(
        "sub-conn",
        "rg-network",
        "Microsoft.Network/virtualNetworks",
        "vnet-hub",
        properties={
            "addressSpace": {"addressPrefixes": ["10.0.0.0/16"]},
            "dhcpOptions": {"dnsServers": ["10.0.1.4"]},
            "enableDdosProtection": False,
        },
    ),
    demo_resource(
        "sub-conn",
        "rg-network",
        "Microsoft.Network/networkSecurityGroups",
        "nsg-web",
        properties={"subnets": [{"id": _HUB_SUBNETS[1]["id"]}]},
    ),
    demo_resource(
        "sub-conn",
        "rg-network",
        "Microsoft.Network/publicIPAddresses",
        "pip-old",
        sku={"name": "Standard"},
        properties={"ipAddress": "20.0.0.10", "publicIPAllocationMethod": "Static"},
    ),
]

_CHILDREN: dict[str, Any] = {
    "virtualNetworks/subnets": _HUB_SUBNETS,
    "virtualNetworks/virtualNetworkPeerings": _PEERINGS,
    "virtualNetworks/usages": [{"id": _HUB_SUBNETS[1]["id"], "currentValue": 12, "limit": 251}],
    "networkSecurityGroups/securityRules": _RULES,
    "networkSecurityGroups/defaultSecurityRules": [
        _rule("DenyAllInBound", 65500, "*", "*", "Deny")
    ],
}


def _graph(query: str) -> dict | None:
    vnet = {"resourceGroup": "rg-network", "subscriptionId": "sub-conn", "location": "westeurope"}
    if "microsoft.network/virtualnetworks'" in query:
        return {
            "data": [
                {
                    **vnet,
                    "id": _id("virtualNetworks", "vnet-hub"),
                    "name": "vnet-hub",
                    "prefixes": ["10.0.0.0/16"],
                    "subnets": _HUB_SUBNETS,
                    "peerings": _PEERINGS,
                },
                {
                    **vnet,
                    "id": _id("virtualNetworks", "vnet-spoke"),
                    "name": "vnet-spoke",
                    "prefixes": ["10.0.128.0/20"],
                    "subnets": [],
                    "peerings": [],
                },
            ]
        }
    if "microsoft.network/networksecuritygroups'" in query:
        return {
            "data": [
                {
                    **vnet,
                    "id": _id("networkSecurityGroups", "nsg-web"),
                    "name": "nsg-web",
                    "rules": _RULES,
                    "subnets": [{"id": "x"}],
                    "nics": [],
                }
            ]
        }
    if "microsoft.network/publicipaddresses'" in query:
        return {
            "data": [
                {
                    **vnet,
                    "id": _id("publicIPAddresses", "pip-old"),
                    "name": "pip-old",
                    "ip": "20.0.0.10",
                    "allocation": "Static",
                    "sku": "Standard",
                }
            ]
        }
    if "microsoft.network/privateendpoints'" in query:
        return {
            "data": [
                {
                    **vnet,
                    "id": _id("privateEndpoints", "pe-storage"),
                    "name": "pe-storage",
                    "subnet": _HUB_SUBNETS[1]["id"],
                    "links": [
                        {
                            "properties": {
                                "privateLinkServiceId": "/x/storageAccounts/stshopdata",
                                "groupIds": ["blob"],
                                "privateLinkServiceConnectionState": {"status": "Approved"},
                            }
                        }
                    ],
                }
            ]
        }
    if "microsoft.network/networkinterfaces'" in query:
        return {"data": []}
    if "startswith 'microsoft.network/'" in query and "summarize" in query:
        return {
            "data": [
                {"type": "microsoft.network/networksecuritygroups", "count_": 1},
                {"type": "microsoft.network/virtualnetworks", "count_": 2},
            ]
        }
    return None


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        return _graph(str(body))
    return arm_children(url, PROVIDER, _CHILDREN)
