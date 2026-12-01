"""Azure networking: every network resource type, plus reports across a scope."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    PluginError,
    Resource,
    ScopeCommand,
    Tab,
    View,
)
from azpane.arm import categories, explorer, segment
from azpane.helpers import Category, browser, table
from azpane.metrics import Group, charts

from .catalogue import CATALOGUE, CDN, CDN_PROFILES
from .demo import RESOURCES, respond
from .reports import reports

CDN_TYPE = "microsoft.cdn/profiles"

# type -> metric panels
METRICS: dict[str, tuple[Group, ...]] = {
    "loadbalancers": (
        ("Availability", ("VipAvailability", "DipAvailability"), "Average"),
        ("Traffic", ("ByteCount", "PacketCount"), "Total"),
    ),
    "applicationgateways": (
        ("Requests", ("TotalRequests", "FailedRequests"), "Total"),
        ("Hosts", ("HealthyHostCount", "UnhealthyHostCount"), "Average"),
    ),
    "azurefirewalls": (
        ("Health", ("FirewallHealth", "SNATPortUtilization"), "Average"),
        ("Traffic", ("DataProcessed",), "Total"),
    ),
    "publicipaddresses": (
        ("Availability", ("VipAvailability",), "Average"),
        ("Traffic", ("ByteCount", "PacketCount"), "Total"),
    ),
    "virtualnetworkgateways": (("Bandwidth", ("AverageBandwidth", "P2SBandwidth"), "Average"),),
    "natgateways": (("Traffic", ("ByteCount", "PacketCount"), "Total"),),
}


def _cdn_nested(ctx: Context, res: Resource, name: str, parent: str, child: str) -> Category:
    """Routes live under endpoints and origins under origin groups."""

    async def load() -> View:
        items: list[dict[str, Any]] = []
        for owner in await ctx.arm_get_all(f"{res.id}/{parent}", CDN):
            path = f"{res.id}/{parent}/{segment(owner['name'])}/{child}"
            for item in await ctx.arm_get_all(path, CDN):
                items.append({**item, "parentName": owner["name"]})
        return table(
            items,
            [
                ("Name", "name"),
                ("Under", "parentName"),
                ("Host", "properties.hostName"),
                ("Patterns", "properties.patternsToMatch"),
                ("Enabled", "properties.enabledState"),
            ],
            empty=f"No {name.lower()}",
        )

    return Category(name, load)


class NetworkPlugin:
    api_version = API_VERSION
    name = "network"
    resource_types = (*(f"microsoft.network/{t}" for t in CATALOGUE), CDN_TYPE)
    aliases = tuple(
        (word, f"microsoft.network/{rtype}")
        for word, rtype in (
            ("vnet", "virtualnetworks"),
            ("nsg", "networksecuritygroups"),
            ("nic", "networkinterfaces"),
            ("pip", "publicipaddresses"),
            ("lb", "loadbalancers"),
            ("appgw", "applicationgateways"),
            ("firewall", "azurefirewalls"),
            ("fwpolicy", "firewallpolicies"),
            ("routes", "routetables"),
            ("pe", "privateendpoints"),
            ("dns", "dnszones"),
            ("privatedns", "privatednszones"),
            ("vpn", "virtualnetworkgateways"),
            ("er", "expressroutecircuits"),
            ("vwan", "virtualwans"),
            ("tm", "trafficmanagerprofiles"),
            ("bastion", "bastionhosts"),
            ("natgw", "natgateways"),
        )
    ) + (("frontdoor", CDN_TYPE),)

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        return reports(ctx)

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("network", "Network overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        if res.type == CDN_TYPE:
            return [Tab("explore", "Front Door and CDN")]
        tabs = [Tab("explore", "Networking")]
        if res.type.removeprefix("microsoft.network/") in METRICS:
            tabs.append(Tab("metrics", "Metrics"))
        return tabs

    def actions(self, res: Resource) -> list[Action]:
        return []

    demo_resources = RESOURCES

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        kind = res.type.removeprefix("microsoft.network/")
        if tab_id == "explore" and res.type == CDN_TYPE:
            return browser(
                [
                    *categories(ctx, res, CDN, CDN_PROFILES),
                    _cdn_nested(ctx, res, "Routes", "afdEndpoints", "routes"),
                    _cdn_nested(ctx, res, "Origins", "originGroups", "origins"),
                ]
            )
        if tab_id == "explore" and kind in CATALOGUE:
            version, specs = CATALOGUE[kind]
            return explorer(ctx, res, version, specs)
        if tab_id == "metrics" and kind in METRICS:
            return charts(ctx, res.id, METRICS[kind])
        raise PluginError(f"Unknown tab: {tab_id}")
