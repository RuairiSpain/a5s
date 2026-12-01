"""Compute views across the selected scope, built from Azure Resource Graph."""

from __future__ import annotations

from azpane.api import Context, View
from azpane.helpers import Category, browser
from azpane.kql import records_view

HEAD = "resources | where type =~ '{}' | "

QUERIES = (
    (
        "Virtual machines",
        HEAD.format("microsoft.compute/virtualmachines")
        + "project id, name, power = tostring(properties.extended.instanceView.powerState"
        ".displayStatus), size = tostring(properties.hardwareProfile.vmSize), "
        "os = tostring(properties.storageProfile.osDisk.osType), location, resourceGroup "
        "| order by id asc",
    ),
    (
        "Machines by size",
        HEAD.format("microsoft.compute/virtualmachines")
        + "summarize machines = count() by size = tostring(properties.hardwareProfile.vmSize) "
        "| order by machines desc",
    ),
    (
        "Stopped but still billed",
        HEAD.format("microsoft.compute/virtualmachines")
        + "where tostring(properties.extended.instanceView.powerState.code) =~ "
        "'PowerState/stopped' | project id, name, resourceGroup, location | order by id asc",
    ),
    (
        "Scale sets",
        HEAD.format("microsoft.compute/virtualmachinescalesets")
        + "project id, name, size = tostring(sku.name), capacity = toint(sku.capacity), "
        "location, resourceGroup | order by id asc",
    ),
    (
        "Unattached disks",
        HEAD.format("microsoft.compute/disks")
        + "where tostring(properties.diskState) =~ 'Unattached' "
        "| project id, name, sizeGb = toint(properties.diskSizeGB), sku = tostring(sku.name), "
        "resourceGroup | order by id asc",
    ),
    (
        "Disks without public access disabled",
        HEAD.format("microsoft.compute/disks")
        + "where tostring(properties.networkAccessPolicy) =~ 'AllowAll' "
        "| project id, name, resourceGroup | order by id asc",
    ),
)


def reports(ctx: Context) -> View:
    def report(name: str, query: str) -> Category:
        async def load() -> View:
            return records_view(*await ctx.graph(query))

        return Category(name, load)

    return browser([report(name, query) for name, query in QUERIES])
