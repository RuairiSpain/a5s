"""What to show for each networking resource type."""

from __future__ import annotations

from azpane.arm import Child, Columns, Fields, Inline, Part, Spec, tail
from azpane.helpers import dig

NETWORK = "2026-05-01"
DNS = "2018-05-01"
PRIVATE_DNS = "2024-06-01"
FRONT_DOOR = "2025-10-01"
TRAFFIC = "2026-09-01"
CDN = "2026-10-01"
RESOLVER = "2025-05-01"


def last(path: str):
    """A column showing the resource name at the end of an ID."""
    return lambda item: tail(dig(item, path))


def ids(path: str):
    """A column listing the names of referenced resources."""
    return lambda item: ", ".join(tail(x.get("id")) for x in dig(item, path) or [])


def either(one: str, many: str):
    return lambda item: dig(item, one) or ", ".join(map(str, dig(item, many) or []))


NAMED: Columns = (("Name", "name"), ("State", "properties.provisioningState"))
REFS: Columns = (("Name", lambda i: tail(i.get("id") or i.get("name"))), ("ID", "id"))

SUBNETS: Columns = (
    ("Subnet", "name"),
    ("Prefix", either("properties.addressPrefix", "properties.addressPrefixes")),
    ("NSG", last("properties.networkSecurityGroup.id")),
    ("Route table", last("properties.routeTable.id")),
    ("NAT gateway", last("properties.natGateway.id")),
    (
        "Delegation",
        lambda s: ", ".join(
            dig(d, "properties.serviceName") for d in dig(s, "properties.delegations") or []
        ),
    ),
)
PEERINGS: Columns = (
    ("Peering", "name"),
    ("State", "properties.peeringState"),
    ("Sync", "properties.peeringSyncLevel"),
    ("Remote network", last("properties.remoteVirtualNetwork.id")),
    ("Forwarded traffic", "properties.allowForwardedTraffic"),
    ("Gateway transit", "properties.allowGatewayTransit"),
    ("Use remote gateway", "properties.useRemoteGateways"),
)
SECURITY_RULES: Columns = (
    ("Priority", "properties.priority"),
    ("Rule", "name"),
    ("Direction", "properties.direction"),
    ("Access", "properties.access"),
    ("Protocol", "properties.protocol"),
    ("Source", either("properties.sourceAddressPrefix", "properties.sourceAddressPrefixes")),
    (
        "Destination",
        either("properties.destinationAddressPrefix", "properties.destinationAddressPrefixes"),
    ),
    ("Ports", either("properties.destinationPortRange", "properties.destinationPortRanges")),
)
ROUTES: Columns = (
    ("Route", "name"),
    ("Prefix", "properties.addressPrefix"),
    ("Next hop", "properties.nextHopType"),
    ("Address", "properties.nextHopIpAddress"),
)
CONNECTIONS: Columns = (
    ("Connection", "name"),
    ("Type", "properties.connectionType"),
    ("Status", "properties.connectionStatus"),
    ("State", "properties.provisioningState"),
)
IP_CONFIGS: Columns = (
    ("Name", "name"),
    ("Private IP", "properties.privateIPAddress"),
    ("Allocation", "properties.privateIPAllocationMethod"),
    ("Subnet", last("properties.subnet.id")),
    ("Public IP", last("properties.publicIPAddress.id")),
)
LINKS: Columns = (
    ("Name", "name"),
    ("Target", last("properties.privateLinkServiceId")),
    ("Sub-resources", lambda i: ", ".join(dig(i, "properties.groupIds") or [])),
    ("Status", "properties.privateLinkServiceConnectionState.status"),
)
RULE_COLLECTIONS: Columns = (
    ("Collection", "name"),
    ("Priority", "properties.priority"),
    ("Action", "properties.action.type"),
    ("Rules", lambda c: len(dig(c, "properties.rules") or [])),
)
RECORDS: Columns = (
    ("Record", "name"),
    ("Type", lambda r: tail(r.get("type"))),
    ("TTL", lambda r: dig(r, "properties.TTL") or dig(r, "properties.ttl")),
    ("Alias", last("properties.targetResource.id")),
)


def n(path: str, columns: Columns = NAMED, name: str = "", version: str = "") -> Child:
    return Child(name, path, columns, version)


# resource type (after "microsoft.network/") -> API version, specs
CATALOGUE: dict[str, tuple[str, tuple[Spec, ...]]] = {
    "virtualnetworks": (
        NETWORK,
        (
            Child("Subnets", "subnets", SUBNETS),
            Child("Peerings", "virtualNetworkPeerings", PEERINGS),
            Part("Address space", "properties.addressSpace"),
            Part("DNS servers", "properties.dhcpOptions"),
            Child(
                "IP usage",
                "usages",
                (("Subnet", last("id")), ("Used", "currentValue"), ("Limit", "limit")),
            ),
            Fields(
                "Protection",
                (
                    ("DDoS protection", "properties.enableDdosProtection"),
                    ("VM protection", "properties.enableVmProtection"),
                    ("Encryption", "properties.encryption.enabled"),
                    ("Flow timeout (minutes)", "properties.flowTimeoutInMinutes"),
                ),
            ),
            Inline("Flow logs", "properties.flowLogs", REFS),
        ),
    ),
    "networksecuritygroups": (
        NETWORK,
        (
            Child("Rules", "securityRules", SECURITY_RULES),
            Child("Default rules", "defaultSecurityRules", SECURITY_RULES),
            Inline("Subnets", "properties.subnets", REFS),
            Inline("Network interfaces", "properties.networkInterfaces", REFS),
            Inline("Flow logs", "properties.flowLogs", REFS),
        ),
    ),
    "applicationsecuritygroups": (NETWORK, (Part("Properties", "properties"),)),
    "routetables": (
        NETWORK,
        (
            Child("Routes", "routes", ROUTES),
            Inline("Subnets", "properties.subnets", REFS),
            Fields(
                "Settings",
                (("BGP propagation disabled", "properties.disableBgpRoutePropagation"),),
            ),
        ),
    ),
    "networkinterfaces": (
        NETWORK,
        (
            Inline("IP configurations", "properties.ipConfigurations", IP_CONFIGS),
            Fields(
                "Settings",
                (
                    ("Virtual machine", last("properties.virtualMachine.id")),
                    ("NSG", last("properties.networkSecurityGroup.id")),
                    ("IP forwarding", "properties.enableIPForwarding"),
                    ("Accelerated networking", "properties.enableAcceleratedNetworking"),
                    ("MAC address", "properties.macAddress"),
                ),
            ),
            Part("DNS settings", "properties.dnsSettings"),
        ),
    ),
    "publicipaddresses": (
        NETWORK,
        (
            Fields(
                "Address",
                (
                    ("IP address", "properties.ipAddress"),
                    ("Allocation", "properties.publicIPAllocationMethod"),
                    ("Version", "properties.publicIPAddressVersion"),
                    ("SKU", "sku.name"),
                    ("FQDN", "properties.dnsSettings.fqdn"),
                    ("Attached to", "properties.ipConfiguration.id"),
                    ("NAT gateway", last("properties.natGateway.id")),
                    ("Zones", "zones"),
                ),
            ),
            Part("DDoS settings", "properties.ddosSettings"),
        ),
    ),
    "publicipprefixes": (
        NETWORK,
        (
            Fields(
                "Prefix",
                (("Prefix", "properties.ipPrefix"), ("Length", "properties.prefixLength")),
            ),
            Inline("Addresses", "properties.publicIPAddresses", REFS),
        ),
    ),
    "loadbalancers": (
        NETWORK,
        (
            Inline("Frontends", "properties.frontendIPConfigurations", IP_CONFIGS),
            Inline("Backend pools", "properties.backendAddressPools"),
            Inline(
                "Load balancing rules",
                "properties.loadBalancingRules",
                (
                    ("Rule", "name"),
                    ("Protocol", "properties.protocol"),
                    ("Frontend port", "properties.frontendPort"),
                    ("Backend port", "properties.backendPort"),
                    ("Probe", last("properties.probe.id")),
                ),
            ),
            Inline(
                "Health probes",
                "properties.probes",
                (
                    ("Probe", "name"),
                    ("Protocol", "properties.protocol"),
                    ("Port", "properties.port"),
                    ("Path", "properties.requestPath"),
                    ("Interval", "properties.intervalInSeconds"),
                ),
            ),
            Inline("Inbound NAT rules", "properties.inboundNatRules"),
            Inline("Outbound rules", "properties.outboundRules"),
        ),
    ),
    "applicationgateways": (
        NETWORK,
        (
            Inline(
                "Listeners",
                "properties.httpListeners",
                (
                    ("Listener", "name"),
                    ("Protocol", "properties.protocol"),
                    ("Host", either("properties.hostName", "properties.hostNames")),
                    ("Port", last("properties.frontendPort.id")),
                ),
            ),
            Inline(
                "Routing rules",
                "properties.requestRoutingRules",
                (
                    ("Rule", "name"),
                    ("Type", "properties.ruleType"),
                    ("Priority", "properties.priority"),
                    ("Listener", last("properties.httpListener.id")),
                    ("Backend", last("properties.backendAddressPool.id")),
                ),
            ),
            Inline("Backend pools", "properties.backendAddressPools"),
            Inline("Backend settings", "properties.backendHttpSettingsCollection"),
            Inline("Health probes", "properties.probes"),
            Inline("URL path maps", "properties.urlPathMaps"),
            Inline("Certificates", "properties.sslCertificates"),
            Part("TLS policy", "properties.sslPolicy"),
            Part("WAF configuration", "properties.webApplicationFirewallConfiguration"),
            Part("WAF policy", "properties.firewallPolicy"),
        ),
    ),
    "applicationgatewaywebapplicationfirewallpolicies": (
        NETWORK,
        (
            Part("Policy settings", "properties.policySettings"),
            Inline(
                "Custom rules",
                "properties.customRules",
                (
                    ("Priority", "priority"),
                    ("Rule", "name"),
                    ("Type", "ruleType"),
                    ("Action", "action"),
                ),
            ),
            Part("Managed rules", "properties.managedRules"),
        ),
    ),
    "azurefirewalls": (
        NETWORK,
        (
            Fields(
                "Settings",
                (
                    ("Tier", "properties.sku.tier"),
                    ("Threat intelligence", "properties.threatIntelMode"),
                    ("Firewall policy", last("properties.firewallPolicy.id")),
                    ("Virtual hub", last("properties.virtualHub.id")),
                    ("Zones", "zones"),
                ),
            ),
            Inline("IP configurations", "properties.ipConfigurations", IP_CONFIGS),
            Inline("Network rules", "properties.networkRuleCollections", RULE_COLLECTIONS),
            Inline("Application rules", "properties.applicationRuleCollections", RULE_COLLECTIONS),
            Inline("NAT rules", "properties.natRuleCollections", RULE_COLLECTIONS),
        ),
    ),
    "firewallpolicies": (
        NETWORK,
        (
            Child(
                "Rule collection groups",
                "ruleCollectionGroups",
                (
                    ("Group", "name"),
                    ("Priority", "properties.priority"),
                    (
                        "Collections",
                        lambda g: ", ".join(
                            c.get("name", "") for c in dig(g, "properties.ruleCollections") or []
                        ),
                    ),
                ),
            ),
            Fields(
                "Settings",
                (
                    ("Tier", "properties.sku.tier"),
                    ("Threat intelligence", "properties.threatIntelMode"),
                    ("Base policy", last("properties.basePolicy.id")),
                ),
            ),
            Part("DNS settings", "properties.dnsSettings"),
            Part("Intrusion detection", "properties.intrusionDetection"),
            Inline("Used by firewalls", "properties.firewalls", REFS),
        ),
    ),
    "ipgroups": (
        NETWORK,
        (Inline("Addresses", "properties.ipAddresses", (("Address", "name"),)),),
    ),
    "natgateways": (
        NETWORK,
        (
            Inline("Subnets", "properties.subnets", REFS),
            Inline("Public IPs", "properties.publicIpAddresses", REFS),
            Inline("Public prefixes", "properties.publicIpPrefixes", REFS),
            Fields("Settings", (("Idle timeout", "properties.idleTimeoutInMinutes"),)),
        ),
    ),
    "bastionhosts": (
        NETWORK,
        (
            Fields(
                "Settings",
                (
                    ("SKU", "sku.name"),
                    ("DNS name", "properties.dnsName"),
                    ("Scale units", "properties.scaleUnits"),
                    ("Tunnelling", "properties.enableTunneling"),
                    ("Shareable links", "properties.enableShareableLink"),
                ),
            ),
            Inline("IP configurations", "properties.ipConfigurations", IP_CONFIGS),
        ),
    ),
    "privateendpoints": (
        NETWORK,
        (
            Inline("Connections", "properties.privateLinkServiceConnections", LINKS),
            Inline("Manual connections", "properties.manualPrivateLinkServiceConnections", LINKS),
            Child("DNS zone groups", "privateDnsZoneGroups"),
            Inline("Network interfaces", "properties.networkInterfaces", REFS),
            Part("Custom DNS", "properties.customDnsConfigs"),
        ),
    ),
    "privatelinkservices": (
        NETWORK,
        (
            Inline("Endpoint connections", "properties.privateEndpointConnections"),
            Inline("IP configurations", "properties.ipConfigurations", IP_CONFIGS),
            Part("Visibility", "properties.visibility"),
            Part("Auto approval", "properties.autoApproval"),
        ),
    ),
    "virtualnetworkgateways": (
        NETWORK,
        (
            Fields(
                "Settings",
                (
                    ("Type", "properties.gatewayType"),
                    ("VPN type", "properties.vpnType"),
                    ("SKU", "properties.sku.name"),
                    ("Active-active", "properties.activeActive"),
                    ("BGP", "properties.enableBgp"),
                ),
            ),
            Child("Connections", "connections", CONNECTIONS),
            Inline("IP configurations", "properties.ipConfigurations", IP_CONFIGS),
            Part("BGP settings", "properties.bgpSettings"),
            Part("Point-to-site", "properties.vpnClientConfiguration"),
            Inline("NAT rules", "properties.natRules"),
        ),
    ),
    "localnetworkgateways": (NETWORK, (Part("Properties", "properties"),)),
    "connections": (
        NETWORK,
        (
            Fields(
                "Connection",
                (
                    ("Type", "properties.connectionType"),
                    ("Status", "properties.connectionStatus"),
                    ("Protocol", "properties.connectionProtocol"),
                    ("Gateway 1", last("properties.virtualNetworkGateway1.id")),
                    ("Gateway 2", last("properties.virtualNetworkGateway2.id")),
                    ("Local gateway", last("properties.localNetworkGateway2.id")),
                    ("Circuit", last("properties.peer.id")),
                    ("Bytes in", "properties.ingressBytesTransferred"),
                    ("Bytes out", "properties.egressBytesTransferred"),
                ),
            ),
            Part("IPsec policies", "properties.ipsecPolicies"),
        ),
    ),
    "expressroutecircuits": (
        NETWORK,
        (
            Fields(
                "Circuit",
                (
                    ("SKU", "sku.name"),
                    ("Provider", "properties.serviceProviderProperties.serviceProviderName"),
                    ("Location", "properties.serviceProviderProperties.peeringLocation"),
                    ("Bandwidth (Mbps)", "properties.serviceProviderProperties.bandwidthInMbps"),
                    ("Circuit state", "properties.circuitProvisioningState"),
                    ("Provider state", "properties.serviceProviderProvisioningState"),
                    ("Global reach", "properties.globalReachEnabled"),
                ),
            ),
            Child(
                "Peerings",
                "peerings",
                (
                    ("Peering", "name"),
                    ("State", "properties.state"),
                    ("Peer ASN", "properties.peerASN"),
                    ("VLAN", "properties.vlanId"),
                    ("Primary prefix", "properties.primaryPeerAddressPrefix"),
                ),
            ),
            Child(
                "Authorisations",
                "authorizations",
                (("Name", "name"), ("Use", "properties.authorizationUseStatus")),
            ),
        ),
    ),
    "expressroutegateways": (
        NETWORK,
        (
            Child("Connections", "expressRouteConnections"),
            Part("Scaling", "properties.autoScaleConfiguration"),
            Part("Virtual hub", "properties.virtualHub"),
        ),
    ),
    "expressrouteports": (
        NETWORK,
        (
            Inline("Links", "properties.links"),
            Inline("Circuits", "properties.circuits", REFS),
            Part("Properties", "properties"),
        ),
    ),
    "virtualwans": (
        NETWORK,
        (
            Inline("Virtual hubs", "properties.virtualHubs", REFS),
            Inline("VPN sites", "properties.vpnSites", REFS),
            Fields(
                "Settings",
                (
                    ("Type", "properties.type"),
                    ("Branch to branch", "properties.allowBranchToBranchTraffic"),
                ),
            ),
        ),
    ),
    "virtualhubs": (
        NETWORK,
        (
            Fields(
                "Hub",
                (
                    ("Address prefix", "properties.addressPrefix"),
                    ("Routing state", "properties.routingState"),
                    ("Routing preference", "properties.hubRoutingPreference"),
                    ("VPN gateway", last("properties.vpnGateway.id")),
                    ("ExpressRoute gateway", last("properties.expressRouteGateway.id")),
                    ("Firewall", last("properties.azureFirewall.id")),
                ),
            ),
            Child(
                "Network connections",
                "hubVirtualNetworkConnections",
                (
                    ("Connection", "name"),
                    ("Network", last("properties.remoteVirtualNetwork.id")),
                    ("State", "properties.provisioningState"),
                ),
            ),
            Child("Route tables", "hubRouteTables"),
            Child("Routing intent", "routingIntent"),
        ),
    ),
    "vpngateways": (
        NETWORK,
        (
            Child("Connections", "vpnConnections", CONNECTIONS),
            Part("BGP settings", "properties.bgpSettings"),
            Inline("NAT rules", "properties.natRules"),
        ),
    ),
    "vpnsites": (NETWORK, (Inline("Links", "properties.vpnSiteLinks"), Part("All", "properties"))),
    "p2svpngateways": (NETWORK, (Part("Properties", "properties"),)),
    "networkwatchers": (
        NETWORK,
        (
            Child(
                "Flow logs",
                "flowLogs",
                (
                    ("Flow log", "name"),
                    ("Enabled", "properties.enabled"),
                    ("Target", last("properties.targetResourceId")),
                    ("Storage", last("properties.storageId")),
                ),
            ),
            Child("Connection monitors", "connectionMonitors"),
            Child("Packet captures", "packetCaptures"),
        ),
    ),
    "ddosprotectionplans": (
        NETWORK,
        (Inline("Protected networks", "properties.virtualNetworks", REFS),),
    ),
    "networkmanagers": (
        NETWORK,
        (
            Child("Network groups", "networkGroups"),
            Child("Connectivity configurations", "connectivityConfigurations"),
            Child("Security admin configurations", "securityAdminConfigurations"),
            Child("Routing configurations", "routingConfigurations"),
            Part("Scope", "properties.networkManagerScopes"),
        ),
    ),
    "serviceendpointpolicies": (
        NETWORK,
        (Inline("Definitions", "properties.serviceEndpointPolicyDefinitions"),),
    ),
    "dnsresolvers": (
        RESOLVER,
        (
            Child("Inbound endpoints", "inboundEndpoints"),
            Child("Outbound endpoints", "outboundEndpoints"),
            Part("Network", "properties.virtualNetwork"),
        ),
    ),
    "dnsforwardingrulesets": (
        RESOLVER,
        (
            Child(
                "Forwarding rules",
                "forwardingRules",
                (
                    ("Rule", "name"),
                    ("Domain", "properties.domainName"),
                    ("State", "properties.forwardingRuleState"),
                    (
                        "Targets",
                        lambda r: ", ".join(
                            t.get("ipAddress", "")
                            for t in dig(r, "properties.targetDnsServers") or []
                        ),
                    ),
                ),
            ),
            Child("Network links", "virtualNetworkLinks"),
        ),
    ),
    "dnsresolverpolicies": (
        RESOLVER,
        (
            Child("Security rules", "dnsSecurityRules"),
            Child("Network links", "virtualNetworkLinks"),
        ),
    ),
    "dnszones": (
        DNS,
        (
            Child("Records", "all", RECORDS),
            Fields(
                "Zone",
                (
                    ("Record sets", "properties.numberOfRecordSets"),
                    ("Name servers", "properties.nameServers"),
                    ("Type", "properties.zoneType"),
                ),
            ),
        ),
    ),
    "privatednszones": (
        PRIVATE_DNS,
        (
            Child("Records", "ALL", RECORDS),
            Child(
                "Network links",
                "virtualNetworkLinks",
                (
                    ("Link", "name"),
                    ("Network", last("properties.virtualNetwork.id")),
                    ("Auto registration", "properties.registrationEnabled"),
                    ("State", "properties.virtualNetworkLinkState"),
                ),
            ),
        ),
    ),
    "frontdoors": (
        FRONT_DOOR,
        (
            Inline("Frontends", "properties.frontendEndpoints"),
            Inline("Routing rules", "properties.routingRules"),
            Inline("Backend pools", "properties.backendPools"),
            Inline("Health probes", "properties.healthProbeSettings"),
        ),
    ),
    "frontdoorwebapplicationfirewallpolicies": (
        FRONT_DOOR,
        (
            Part("Policy settings", "properties.policySettings"),
            Part("Custom rules", "properties.customRules"),
            Part("Managed rules", "properties.managedRules"),
        ),
    ),
    "trafficmanagerprofiles": (
        TRAFFIC,
        (
            Inline(
                "Endpoints",
                "properties.endpoints",
                (
                    ("Endpoint", "name"),
                    ("Target", "properties.target"),
                    ("Status", "properties.endpointStatus"),
                    ("Monitor", "properties.endpointMonitorStatus"),
                    ("Priority", "properties.priority"),
                    ("Weight", "properties.weight"),
                ),
            ),
            Fields(
                "Routing",
                (
                    ("Method", "properties.trafficRoutingMethod"),
                    ("DNS name", "properties.dnsConfig.fqdn"),
                    ("Status", "properties.profileStatus"),
                ),
            ),
            Part("Health monitoring", "properties.monitorConfig"),
        ),
    ),
}

# Types under other providers
CDN_PROFILES: tuple[Spec, ...] = (
    Child(
        "Endpoints",
        "afdEndpoints",
        (
            ("Endpoint", "name"),
            ("Host", "properties.hostName"),
            ("Enabled", "properties.enabledState"),
        ),
    ),
    Child("Origin groups", "originGroups"),
    Child(
        "Custom domains",
        "customDomains",
        (
            ("Domain", "properties.hostName"),
            ("Validation", "properties.domainValidationState"),
        ),
    ),
    Child("Security policies", "securityPolicies"),
    Child("Rule sets", "ruleSets"),
    Child("Classic CDN endpoints", "endpoints"),
)
