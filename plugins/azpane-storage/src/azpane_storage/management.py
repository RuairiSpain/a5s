"""Account settings and the other storage services."""

from __future__ import annotations

from azpane.api import Resource, Row, TableView
from azpane.arm import Child, Fields, Part, Single, Spec
from azpane.metrics import Group

METRICS: tuple[Group, ...] = (
    ("Transactions", ("Transactions",), "Total"),
    ("Traffic (bytes)", ("Ingress", "Egress"), "Total"),
    ("Availability (%)", ("Availability",), "Average"),
)

SPECS: tuple[Spec, ...] = (
    Fields(
        "Account",
        (
            ("Kind", "kind"),
            ("SKU", "sku.name"),
            ("Access tier", "properties.accessTier"),
            ("Hierarchical namespace", "properties.isHnsEnabled"),
            ("SFTP", "properties.isSftpEnabled"),
            ("NFS 3.0", "properties.isNfsV3Enabled"),
            ("Primary location", "properties.primaryLocation"),
            ("Secondary location", "properties.secondaryLocation"),
        ),
    ),
    Single("Blob service", "blobServices/default"),
    Single("File service", "fileServices/default"),
    Child(
        "Queues",
        "queueServices/default/queues",
        (("Queue", "name"),),
    ),
    Child("Tables", "tableServices/default/tables", (("Table", "name"),)),
    Single("Lifecycle rules", "managementPolicies/default"),
    Child(
        "Encryption scopes",
        "encryptionScopes",
        (("Scope", "name"), ("State", "properties.state"), ("Source", "properties.source")),
    ),
    Part("Encryption", "properties.encryption"),
    Child("Inventory policies", "inventoryPolicies"),
    Child("Object replication", "objectReplicationPolicies"),
    Child(
        "Local users (SFTP)",
        "localUsers",
        (("User", "name"), ("Home directory", "properties.homeDirectory")),
    ),
    Child(
        "Private endpoints",
        "privateEndpointConnections",
        (
            ("Connection", "name"),
            ("Status", "properties.privateLinkServiceConnectionState.status"),
        ),
    ),
    Part("Network rules", "properties.networkAcls"),
    Part("Identity-based file access", "properties.azureFilesIdentityBasedAuthentication"),
)


def network(res: Resource) -> TableView:
    props = res.properties
    acls = props.get("networkAcls") or {}

    def show(value: object) -> str:
        return "not reported" if value is None else str(value)

    def count(value: list | None) -> str:
        return "not reported" if value is None else str(len(value))

    settings = [
        ("Public network access", show(props.get("publicNetworkAccess"))),
        ("Default network action", show(acls.get("defaultAction"))),
        ("IP rules", count(acls.get("ipRules"))),
        ("Virtual network rules", count(acls.get("virtualNetworkRules"))),
        ("Private endpoint connections", count(props.get("privateEndpointConnections"))),
        ("Minimum TLS version", show(props.get("minimumTlsVersion"))),
        ("HTTPS only", show(props.get("supportsHttpsTrafficOnly"))),
        ("Anonymous blob access allowed", show(props.get("allowBlobPublicAccess"))),
        ("Shared key access allowed", show(props.get("allowSharedKeyAccess"))),
    ]
    return TableView(["Setting", "Value"], [Row(list(s)) for s in settings])
