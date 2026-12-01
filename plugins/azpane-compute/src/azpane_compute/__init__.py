"""Virtual machines, scale sets, disks, images and galleries."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from azpane.api import (
    API_VERSION,
    Action,
    Context,
    PluginError,
    Resource,
    Row,
    ScopeCommand,
    ServiceError,
    Tab,
    TableView,
    View,
)
from azpane.arm import Child, Fields, Inline, Part, Spec, categories, segment, tail
from azpane.helpers import Category, browser, dig, json_view, show, table
from azpane.metrics import Group, charts

from .demo import RESOURCES, respond
from .reports import reports

COMPUTE = "2026-04-01"
DISKS = "2026-03-02"
GALLERY = "2026-03-03"
VM = "microsoft.compute/virtualmachines"
VMSS = "microsoft.compute/virtualmachinescalesets"


def image(body: dict) -> str:
    ref = dig(body, "properties.storageProfile.imageReference") or {}
    if ref.get("id"):
        return tail(ref["id"])
    parts = [ref.get(k) for k in ("publisher", "offer", "sku", "version")]
    return ":".join(p for p in parts if p)


DATA_DISKS = (
    ("LUN", "lun"),
    ("Disk", "name"),
    ("Size (GiB)", "diskSizeGB"),
    ("Caching", "caching"),
    ("Type", "managedDisk.storageAccountType"),
)

VM_SPECS: tuple[Spec, ...] = (
    Fields(
        "Machine",
        (
            ("Size", "properties.hardwareProfile.vmSize"),
            ("Operating system", "properties.storageProfile.osDisk.osType"),
            ("Image", image),
            ("Computer name", "properties.osProfile.computerName"),
            ("Administrator", "properties.osProfile.adminUsername"),
            ("Zones", "zones"),
            ("Availability set", lambda b: tail(dig(b, "properties.availabilitySet.id"))),
            ("Scale set", lambda b: tail(dig(b, "properties.virtualMachineScaleSet.id"))),
            ("Priority", "properties.priority"),
            ("Licence type", "properties.licenseType"),
            ("Provisioning", "properties.provisioningState"),
        ),
    ),
    Part("OS disk", "properties.storageProfile.osDisk"),
    Inline("Data disks", "properties.storageProfile.dataDisks", DATA_DISKS),
    Inline(
        "Network interfaces",
        "properties.networkProfile.networkInterfaces",
        (("Interface", lambda i: tail(i.get("id"))), ("Primary", "properties.primary")),
    ),
    Fields(
        "Security",
        (
            ("Security type", "properties.securityProfile.securityType"),
            ("Secure boot", "properties.securityProfile.uefiSettings.secureBootEnabled"),
            ("vTPM", "properties.securityProfile.uefiSettings.vTpmEnabled"),
            ("Encryption at host", "properties.securityProfile.encryptionAtHost"),
            (
                "Password sign-in disabled",
                "properties.osProfile.linuxConfiguration.disablePasswordAuthentication",
            ),
        ),
    ),
    Part("Identity", "identity"),
    Part("Patch settings (Linux)", "properties.osProfile.linuxConfiguration.patchSettings"),
    Part("Patch settings (Windows)", "properties.osProfile.windowsConfiguration.patchSettings"),
    Part("Boot diagnostics", "properties.diagnosticsProfile"),
    Child(
        "Extensions",
        "extensions",
        (
            ("Extension", "name"),
            ("Publisher", "properties.publisher"),
            ("Type", "properties.type"),
            ("Version", "properties.typeHandlerVersion"),
            ("State", "properties.provisioningState"),
        ),
    ),
    Child("Run commands", "runCommands"),
)

VMSS_SPECS: tuple[Spec, ...] = (
    Fields(
        "Scale set",
        (
            ("Size", "sku.name"),
            ("Capacity", "sku.capacity"),
            ("Orchestration", "properties.orchestrationMode"),
            ("Upgrade mode", "properties.upgradePolicy.mode"),
            ("Zones", "zones"),
            ("Provisioning", "properties.provisioningState"),
        ),
    ),
    Child(
        "Instances",
        "virtualMachines",
        (
            ("Instance", "name"),
            ("Instance ID", "instanceId"),
            ("Latest model", "properties.latestModelApplied"),
            ("State", "properties.provisioningState"),
        ),
    ),
    Child("Extensions", "extensions"),
    Part("VM profile", "properties.virtualMachineProfile"),
    Part("Upgrade policy", "properties.upgradePolicy"),
    Part("Automatic repairs", "properties.automaticRepairsPolicy"),
    Part("Scale-in policy", "properties.scaleInPolicy"),
    Child("OS upgrade history", "osUpgradeHistory"),
    Child(
        "Available sizes",
        "skus",
        (("Size", "sku.name"), ("Minimum", "capacity.minimum"), ("Maximum", "capacity.maximum")),
    ),
)

# type -> API version, specs
SIMPLE: dict[str, tuple[str, tuple[Spec, ...]]] = {
    "microsoft.compute/disks": (
        DISKS,
        (
            Fields(
                "Disk",
                (
                    ("SKU", "sku.name"),
                    ("Size (GiB)", "properties.diskSizeGB"),
                    ("IOPS", "properties.diskIOPSReadWrite"),
                    ("MB per second", "properties.diskMBpsReadWrite"),
                    ("State", "properties.diskState"),
                    ("Attached to", lambda b: tail(dig(b, "managedBy"))),
                    ("OS type", "properties.osType"),
                    ("Network access", "properties.networkAccessPolicy"),
                    ("Public access", "properties.publicNetworkAccess"),
                ),
            ),
            Part("Encryption", "properties.encryption"),
            Part("Source", "properties.creationData"),
        ),
    ),
    "microsoft.compute/snapshots": (
        DISKS,
        (
            Fields(
                "Snapshot",
                (
                    ("Size (GiB)", "properties.diskSizeGB"),
                    ("Incremental", "properties.incremental"),
                    ("Created", "properties.timeCreated"),
                    ("Source", lambda b: tail(dig(b, "properties.creationData.sourceResourceId"))),
                ),
            ),
            Part("Encryption", "properties.encryption"),
        ),
    ),
    "microsoft.compute/diskencryptionsets": (DISKS, (Part("Properties", "properties"),)),
    "microsoft.compute/diskaccesses": (DISKS, (Part("Properties", "properties"),)),
    "microsoft.compute/availabilitysets": (
        COMPUTE,
        (
            Fields(
                "Set",
                (
                    ("Fault domains", "properties.platformFaultDomainCount"),
                    ("Update domains", "properties.platformUpdateDomainCount"),
                ),
            ),
            Inline("Virtual machines", "properties.virtualMachines", (("ID", "id"),)),
        ),
    ),
    "microsoft.compute/proximityplacementgroups": (COMPUTE, (Part("Properties", "properties"),)),
    "microsoft.compute/capacityreservationgroups": (
        COMPUTE,
        (Child("Reservations", "capacityReservations"),),
    ),
    "microsoft.compute/hostgroups": (COMPUTE, (Child("Hosts", "hosts"),)),
    "microsoft.compute/sshpublickeys": (COMPUTE, (Part("Public key", "properties"),)),
    "microsoft.compute/images": (COMPUTE, (Part("Image", "properties"),)),
    "microsoft.compute/restorepointcollections": (
        COMPUTE,
        (Part("Source", "properties.source"), Inline("Restore points", "properties.restorePoints")),
    ),
}

METRICS: tuple[Group, ...] = (
    ("CPU (%)", ("Percentage CPU",), "Average"),
    ("Network (bytes)", ("Network In Total", "Network Out Total"), "Total"),
    ("Disk (bytes)", ("Disk Read Bytes", "Disk Write Bytes"), "Total"),
)
GALLERY_TYPE = "microsoft.compute/galleries"


def _status_rows(body: dict, prefix: str = "") -> list[Row]:
    return [
        Row(
            [f"{prefix}{s.get('code', '').split('/')[0]}", show(s.get("displayStatus"))],
            data=s,
        )
        for s in body.get("statuses") or []
    ]


async def vm_status(ctx: Context, res: Resource) -> View:
    body = await ctx.arm_get(f"{res.id}/instanceView", COMPUTE)
    rows = _status_rows(body)
    agent = body.get("vmAgent") or {}
    if agent:
        rows.append(Row(["Agent version", show(agent.get("vmAgentVersion"))], data=agent))
        rows += _status_rows(agent, "Agent ")
    for kind, name in (("disks", "Disk"), ("extensions", "Extension")):
        for item in body.get(kind) or []:
            state = ", ".join(s.get("displayStatus", "") for s in item.get("statuses") or [])
            rows.append(Row([f"{name} {item.get('name', '')}", state], data=item))
    for key, label in (("osName", "OS"), ("osVersion", "OS version")):
        if body.get(key):
            rows.append(Row([label, show(body[key])], data=body))
    return TableView(["Item", "Status"], rows, note="" if rows else "No status reported")


async def vmss_status(ctx: Context, res: Resource) -> View:
    try:
        body = await ctx.arm_get(f"{res.id}/instanceView", COMPUTE)
    except ServiceError as error:
        if error.status != 400:  # not offered for flexible orchestration
            raise
        return TableView(["Item"], [], note="No summary for this orchestration mode")
    rows = _status_rows(body)
    for s in dig(body, "virtualMachine.statusesSummary") or []:
        rows.append(Row([f"Instances {s.get('code', '')}", show(s.get("count"))], data=s))
    return TableView(["Item", "Status"], rows, note="" if rows else "No status reported")


async def rolling_upgrade(ctx: Context, res: Resource) -> View:
    try:
        body = await ctx.arm_get(f"{res.id}/rollingUpgrades/latest", COMPUTE)
    except ServiceError as error:
        if error.status != 404:
            raise
        return TableView(["Upgrade"], [], note="No rolling upgrade has run")
    return json_view(body)


def gallery(ctx: Context, res: Resource) -> View:
    def under(name: str, kind: str) -> Category:
        async def load() -> View:
            rows: list[dict[str, Any]] = []
            for owner in await ctx.arm_get_all(f"{res.id}/{kind}", GALLERY):
                path = f"{res.id}/{kind}/{segment(owner['name'])}/versions"
                for item in await ctx.arm_get_all(path, GALLERY):
                    rows.append({**item, "parentName": owner["name"]})
            return table(
                rows,
                [
                    ("Definition", "parentName"),
                    ("Version", "name"),
                    ("Published", "properties.publishingProfile.publishedDate"),
                    ("State", "properties.provisioningState"),
                ],
                empty=f"No {name.lower()}",
            )

        return Category(name, load)

    return browser(
        [
            *categories(
                ctx,
                res,
                GALLERY,
                (
                    Child(
                        "Image definitions",
                        "images",
                        (
                            ("Image", "name"),
                            ("OS", "properties.osType"),
                            ("State", "properties.osState"),
                            ("Generation", "properties.hyperVGeneration"),
                        ),
                    ),
                    Child("Applications", "applications"),
                    Part("Sharing", "properties.sharingProfile"),
                ),
            ),
            under("Image versions", "images"),
            under("Application versions", "applications"),
        ]
    )


class ComputePlugin:
    api_version = API_VERSION
    name = "compute"
    resource_types = (VM, VMSS, GALLERY_TYPE, *SIMPLE)
    aliases = (
        ("vm", VM),
        ("vmss", VMSS),
        ("disk", "microsoft.compute/disks"),
        ("snapshot", "microsoft.compute/snapshots"),
        ("gallery", GALLERY_TYPE),
    )
    demo_resources = RESOURCES

    async def _scope(self, resources: Sequence[Resource], ctx: Context) -> View:
        return reports(ctx)

    @property
    def scope_commands(self) -> tuple[ScopeCommand, ...]:
        return (ScopeCommand("compute", "Compute overview", (), self._scope),)

    def tabs(self, res: Resource) -> list[Tab]:
        if res.type == VM:
            return [Tab("status", "Status"), Tab("explore", "Machine"), Tab("metrics", "Metrics")]
        if res.type == VMSS:
            return [
                Tab("status", "Status"),
                Tab("explore", "Scale set"),
                Tab("upgrade", "Rolling upgrade"),
                Tab("metrics", "Metrics"),
            ]
        return [Tab("explore", "Details")]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return respond(method, url, params, body)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "status" and res.type == VM:
            return await vm_status(ctx, res)
        if tab_id == "status" and res.type == VMSS:
            return await vmss_status(ctx, res)
        if tab_id == "upgrade" and res.type == VMSS:
            return await rolling_upgrade(ctx, res)
        if tab_id == "metrics" and res.type in (VM, VMSS):
            return charts(ctx, res.id, METRICS)
        if tab_id == "explore":
            if res.type == GALLERY_TYPE:
                return gallery(ctx, res)
            version, specs = {VM: (COMPUTE, VM_SPECS), VMSS: (COMPUTE, VMSS_SPECS), **SIMPLE}[
                res.type
            ]
            return browser(categories(ctx, res, version, specs))
        raise PluginError(f"Unknown tab: {tab_id}")
