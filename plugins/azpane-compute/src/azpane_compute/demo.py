"""Made-up responses for --demo and tests."""

from __future__ import annotations

from typing import Any

from azpane.demo import arm_children, demo_resource

PROVIDER = "Microsoft.Compute"

RESOURCES = [
    demo_resource(
        "sub-apps",
        "rg-data",
        "Microsoft.Compute/virtualMachines",
        "vm-etl",
        zones=["1"],
        properties={
            "hardwareProfile": {"vmSize": "Standard_D4ds_v5"},
            "provisioningState": "Succeeded",
            "osProfile": {
                "computerName": "vm-etl",
                "adminUsername": "azureuser",
                "linuxConfiguration": {"disablePasswordAuthentication": True},
            },
            "storageProfile": {
                "imageReference": {
                    "publisher": "Canonical",
                    "offer": "ubuntu-24_04-lts",
                    "sku": "server",
                    "version": "latest",
                },
                "osDisk": {"name": "vm-etl-os", "osType": "Linux", "diskSizeGB": 64},
                "dataDisks": [
                    {
                        "lun": lun,
                        "name": name,
                        "diskSizeGB": size,
                        "caching": caching,
                        "managedDisk": {"storageAccountType": kind},
                    }
                    for lun, name, size, caching, kind in (
                        (0, "vm-etl-data", 512, "ReadOnly", "Premium_LRS"),
                        (1, "vm-etl-logs", 256, "None", "PremiumV2_LRS"),
                        (2, "vm-etl-staging", 1024, "ReadWrite", "StandardSSD_LRS"),
                    )
                ],
            },
            "networkProfile": {"networkInterfaces": [{"id": "/x/networkInterfaces/vm-etl-nic"}]},
            "securityProfile": {
                "securityType": "TrustedLaunch",
                "uefiSettings": {"secureBootEnabled": True, "vTpmEnabled": True},
            },
        },
    ),
    demo_resource(
        "sub-apps",
        "rg-data",
        "Microsoft.Compute/disks",
        "disk-orphan",
        sku={"name": "Premium_LRS"},
        properties={"diskSizeGB": 256, "diskState": "Unattached"},
    ),
]

_CHILDREN: dict[str, Any] = {
    "virtualMachines/instanceView": {
        "osName": "ubuntu",
        "osVersion": "24.04",
        "vmAgent": {"vmAgentVersion": "2.12.0.4"},
        "statuses": [
            {"code": "ProvisioningState/succeeded", "displayStatus": "Provisioning succeeded"},
            {"code": "PowerState/running", "displayStatus": "VM running"},
        ],
        "disks": [{"name": "vm-etl-os", "statuses": [{"displayStatus": "Succeeded"}]}],
    },
    "virtualMachines/extensions": [
        {
            "name": "AzureMonitorLinuxAgent",
            "properties": {
                "publisher": "Microsoft.Azure.Monitor",
                "type": "AzureMonitorLinuxAgent",
                "typeHandlerVersion": "1.33",
                "provisioningState": "Succeeded",
            },
        }
    ],
}


def respond(method: str, url: str, params: dict, body: Any) -> dict | None:
    if method == "GRAPH":
        query = str(body)
        if "microsoft.compute/" not in query:
            return None
        if "summarize machines" in query:
            return {"data": [{"size": "Standard_D4ds_v5", "machines": 1}]}
        if "'microsoft.compute/virtualmachines'" in query and "power =" in query:
            row = {"id": RESOURCES[0]["id"], "name": "vm-etl", "power": "VM running"}
            return {"data": [{**row, "size": "Standard_D4ds_v5", "os": "Linux"}]}
        if "'microsoft.compute/disks'" in query and "Unattached" in query:
            return {"data": [{"id": RESOURCES[1]["id"], "name": "disk-orphan", "sizeGb": 256}]}
        return {"data": []}
    return arm_children(url, PROVIDER, _CHILDREN)
