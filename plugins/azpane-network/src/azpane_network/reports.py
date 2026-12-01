"""Views across the selected scope, built from Azure Resource Graph."""

from __future__ import annotations

import ipaddress
from itertools import combinations
from typing import Any

from azpane.api import Context, Row, TableView, View
from azpane.arm import tail
from azpane.helpers import Category, browser, dig, show

OPEN_SOURCES = {"*", "0.0.0.0/0", "::/0", "internet", "any"}
MAX_OVERLAP_PREFIXES = 3000


def query(resource_type: str, project: str) -> str:
    return (
        f"resources | where type =~ '{resource_type}' "
        f"| project id, name, resourceGroup, subscriptionId, location, {project} "
        "| order by id asc"
    )


VNETS = query(
    "microsoft.network/virtualnetworks",
    "prefixes = properties.addressSpace.addressPrefixes, subnets = properties.subnets, "
    "peerings = properties.virtualNetworkPeerings",
)
NSGS = query(
    "microsoft.network/networksecuritygroups",
    "rules = properties.securityRules, subnets = properties.subnets, "
    "nics = properties.networkInterfaces",
)
PUBLIC_IPS = query(
    "microsoft.network/publicipaddresses",
    "ip = properties.ipAddress, allocation = properties.publicIPAllocationMethod, "
    "sku = sku.name, config = properties.ipConfiguration.id, "
    "nat = properties.natGateway.id",
)
ENDPOINTS = query(
    "microsoft.network/privateendpoints",
    "links = properties.privateLinkServiceConnections, "
    "manual = properties.manualPrivateLinkServiceConnections, subnet = properties.subnet.id",
)
NICS = query(
    "microsoft.network/networkinterfaces",
    "vm = properties.virtualMachine.id, endpoint = properties.privateEndpoint.id",
)
INVENTORY = (
    "resources | where type startswith 'microsoft.network/' "
    "| summarize count_ = count() by type | order by type asc"
)


def _view(
    columns: list[str], found: list[tuple[list[Any], Any]], truncated: bool, empty: str
) -> TableView:
    rows = [Row([show(c) for c in cells], data=data) for cells, data in found]
    note = "Results were cut off. Select a smaller scope." if truncated else ""
    return TableView(columns, rows, note=note or ("" if rows else empty))


def prefixes_of(subnet: dict) -> list[str]:
    one = dig(subnet, "properties.addressPrefix")
    return [one] if one else list(dig(subnet, "properties.addressPrefixes") or [])


def overlaps(vnets: list[dict]) -> list[tuple[dict, str, dict, str]]:
    """Pairs of address prefixes in different networks that overlap."""
    spaces = []
    for vnet in vnets:
        for prefix in vnet.get("prefixes") or []:
            try:
                spaces.append((ipaddress.ip_network(prefix, strict=False), prefix, vnet))
            except ValueError:
                continue
    return [
        (a[2], a[1], b[2], b[1])
        for a, b in combinations(spaces[:MAX_OVERLAP_PREFIXES], 2)
        if a[2]["id"] != b[2]["id"] and a[0].version == b[0].version and a[0].overlaps(b[0])
    ]


def open_rules(nsgs: list[dict]) -> list[tuple[dict, dict, list[str]]]:
    """Inbound allow rules whose source is the whole Internet."""
    found = []
    for nsg in nsgs:
        for rule in nsg.get("rules") or []:
            p = rule.get("properties") or {}
            if str(p.get("direction")).lower() != "inbound":
                continue
            if str(p.get("access")).lower() != "allow":
                continue
            sources = [p.get("sourceAddressPrefix"), *(p.get("sourceAddressPrefixes") or [])]
            if not any(str(s).lower() in OPEN_SOURCES for s in sources if s):
                continue
            one = p.get("destinationPortRange")
            ports = [one] if one else list(p.get("destinationPortRanges") or [])
            found.append((nsg, rule, ports))
    return sorted(found, key=lambda f: dig(f[1], "properties.priority") or 0)


def reports(ctx: Context) -> View:
    async def inventory() -> View:
        data, cut = await ctx.graph(INVENTORY)
        return _view(
            ["Resource type", "Count"],
            [([r["type"], r["count_"]], r) for r in data],
            cut,
            "No networking resources",
        )

    async def spaces() -> View:
        data, cut = await ctx.graph(VNETS)
        return _view(
            ["Network", "Address space", "Subnets", "Location", "Resource group"],
            [
                (
                    [
                        v["name"],
                        v.get("prefixes") or [],
                        len(v.get("subnets") or []),
                        v.get("location"),
                        v.get("resourceGroup"),
                    ],
                    v,
                )
                for v in data
            ],
            cut,
            "No virtual networks",
        )

    async def clashes() -> View:
        data, cut = await ctx.graph(VNETS)
        return _view(
            ["Network", "Prefix", "Overlaps network", "Prefix "],
            [([a["name"], x, b["name"], y], [a, b]) for a, x, b, y in overlaps(data)],
            cut,
            "No overlapping address spaces in this scope",
        )

    async def subnets() -> View:
        data, cut = await ctx.graph(VNETS)
        found = [
            (
                [
                    v["name"],
                    s.get("name"),
                    prefixes_of(s),
                    tail(dig(s, "properties.networkSecurityGroup.id")) or "none",
                    tail(dig(s, "properties.routeTable.id")),
                    [
                        dig(d, "properties.serviceName")
                        for d in dig(s, "properties.delegations") or []
                    ],
                ],
                s,
            )
            for v in data
            for s in v.get("subnets") or []
        ]
        return _view(
            ["Network", "Subnet", "Prefix", "NSG", "Route table", "Delegation"],
            found,
            cut,
            "No subnets",
        )

    async def peerings() -> View:
        data, cut = await ctx.graph(VNETS)
        found = [
            (
                [
                    v["name"],
                    tail(dig(p, "properties.remoteVirtualNetwork.id")),
                    dig(p, "properties.peeringState"),
                    dig(p, "properties.peeringSyncLevel"),
                    dig(p, "properties.allowForwardedTraffic"),
                    dig(p, "properties.allowGatewayTransit"),
                    dig(p, "properties.useRemoteGateways"),
                ],
                p,
            )
            for v in data
            for p in v.get("peerings") or []
        ]
        return _view(
            ["Network", "Peer", "State", "Sync", "Forwarded", "Gateway transit", "Remote gateway"],
            found,
            cut,
            "No peerings",
        )

    async def exposed() -> View:
        data, cut = await ctx.graph(NSGS)
        found = [
            (
                [
                    nsg["name"],
                    rule.get("name"),
                    dig(rule, "properties.priority"),
                    dig(rule, "properties.protocol"),
                    ports,
                    len(nsg.get("subnets") or []),
                    len(nsg.get("nics") or []),
                ],
                rule,
            )
            for nsg, rule, ports in open_rules(data)
        ]
        view = _view(
            ["NSG", "Rule", "Priority", "Protocol", "Ports", "Subnets", "NICs"],
            found,
            cut,
            "No inbound allow rules open to the Internet",
        )
        if found:
            view = TableView(
                view.columns,
                view.rows,
                note="Custom rules only. Higher priority deny rules are not evaluated.",
            )
        return view

    async def public() -> View:
        data, cut = await ctx.graph(PUBLIC_IPS)
        found = []
        for ip in data:
            config = str(ip.get("config") or "")
            parts = config.split("/")
            owner = parts[8] if len(parts) > 8 else tail(ip.get("nat"))
            found.append(
                (
                    [
                        ip["name"],
                        ip.get("ip"),
                        ip.get("allocation"),
                        ip.get("sku"),
                        owner or "not attached",
                        ip.get("resourceGroup"),
                    ],
                    ip,
                )
            )
        return _view(
            ["Public IP", "Address", "Allocation", "SKU", "Attached to", "Resource group"],
            found,
            cut,
            "No public IP addresses",
        )

    async def endpoints() -> View:
        data, cut = await ctx.graph(ENDPOINTS)
        found = [
            (
                [
                    e["name"],
                    tail(dig(link, "properties.privateLinkServiceId")),
                    dig(link, "properties.groupIds"),
                    dig(link, "properties.privateLinkServiceConnectionState.status"),
                    tail(e.get("subnet")),
                ],
                e,
            )
            for e in data
            for link in [*(e.get("links") or []), *(e.get("manual") or [])]
        ]
        return _view(
            ["Endpoint", "Target", "Sub-resource", "Status", "Subnet"],
            found,
            cut,
            "No private endpoints",
        )

    async def unused() -> View:
        ips, cut_ips = await ctx.graph(PUBLIC_IPS)
        nics, cut_nics = await ctx.graph(NICS)
        nsgs, cut_nsgs = await ctx.graph(NSGS)
        found = [
            (["Public IP", i["name"], i.get("resourceGroup")], i)
            for i in ips
            if not i.get("config") and not i.get("nat")
        ]
        found += [
            (["Network interface", n["name"], n.get("resourceGroup")], n)
            for n in nics
            if not n.get("vm") and not n.get("endpoint")
        ]
        found += [
            (["Network security group", n["name"], n.get("resourceGroup")], n)
            for n in nsgs
            if not n.get("subnets") and not n.get("nics")
        ]
        return _view(
            ["Kind", "Name", "Resource group"],
            found,
            cut_ips or cut_nics or cut_nsgs,
            "Nothing obviously unattached",
        )

    return browser(
        [
            Category("Inventory", inventory),
            Category("Address spaces", spaces),
            Category("Address overlaps", clashes),
            Category("Subnets", subnets),
            Category("Peerings", peerings),
            Category("Open to the Internet", exposed),
            Category("Public IP addresses", public),
            Category("Private endpoints", endpoints),
            Category("Unattached", unused),
        ]
    )
