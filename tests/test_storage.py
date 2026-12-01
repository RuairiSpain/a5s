import pytest

from azpane.api import PluginError
from azpane.demo import DemoContext
from azpane.models import Resource
from azpane_storage import StoragePlugin, blob_endpoint
from azpane_storage.files import file_endpoint, files


def account(url="https://acc.blob.core.windows.net/", **props):
    return Resource(
        "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Storage/storageAccounts/acc",
        "acc",
        "microsoft.storage/storageaccounts",
        "t",
        "s",
        "rg",
        properties={"primaryEndpoints": {"blob": url}, **props},
    )


async def test_every_tab_loads_and_containers_drill_down():
    plugin, res = StoragePlugin(), account()
    ctx = DemoContext("t", [plugin])
    views = {t.id: await plugin.load(t.id, res, ctx) for t in plugin.tabs(res)}
    folder = await views["containers"].rows[0].open()
    files = await folder.rows[0].open()
    assert files.rows[0].cells[0] == "orders.parquet"
    assert ["Public network access", "not reported"] in [r.cells for r in views["network"].rows]


@pytest.mark.parametrize(
    "url",
    [
        "http://acc.blob.core.windows.net/",
        "https://acc.blob.core.windows.net.evil.test/",
        "https://evil.test/",
        "",
    ],
)
def test_token_only_goes_to_storage_hosts(url):
    with pytest.raises(PluginError):
        blob_endpoint(account(url))


async def test_blob_403_gives_a_helpful_message(monkeypatch):
    from azure.core.exceptions import HttpResponseError
    from azure.storage.blob.aio import ContainerClient

    from azpane_storage import blobs

    def denied(self, **kwargs):
        error = HttpResponseError(message="denied")
        error.status_code = 403
        raise error

    monkeypatch.setattr(ContainerClient, "walk_blobs", denied)

    class Cred:
        async def get_token(self, *scopes, **kwargs):
            raise AssertionError("not needed")

    ctx = type("Ctx", (), {"demo": False, "credential": Cred()})()
    with pytest.raises(PluginError, match="Storage Blob Data Reader"):
        await blobs(account(), ctx, "c", "")


@pytest.mark.parametrize(
    "url",
    ["https://acc.file.core.windows.net.evil.test/", "http://acc.file.core.windows.net/", ""],
)
def test_token_only_goes_to_file_hosts(url):
    res = account()
    res.properties["primaryEndpoints"]["file"] = url
    with pytest.raises(PluginError):
        file_endpoint(res)


async def test_file_listing_uses_entra_backup_intent(monkeypatch):
    from azure.core.exceptions import HttpResponseError
    from azure.storage.fileshare.aio import ShareClient

    seen = {}

    def client(self, directory_path=None):
        seen["intent"] = self.file_request_intent
        error = HttpResponseError(message="denied")
        error.status_code = 403
        raise error

    monkeypatch.setattr(ShareClient, "get_directory_client", client)

    class Cred:
        async def get_token(self, *scopes, **kwargs):
            raise AssertionError("not needed")

    res = account()
    res.properties["primaryEndpoints"]["file"] = "https://acc.file.core.windows.net/"
    ctx = type("Ctx", (), {"demo": False, "credential": Cred()})()
    with pytest.raises(PluginError, match="Storage File Data"):
        await files(res, ctx, "share", "")
    assert seen == {"intent": "backup"}
