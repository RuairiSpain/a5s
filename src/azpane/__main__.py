from __future__ import annotations

import argparse
import os
from pathlib import Path

from .app import AzPane
from .plugins import allowed_from_config, load_plugins

DEFAULT_CONFIG = Path.home() / ".config" / "azpane" / "config.toml"


def build_app(args: argparse.Namespace) -> AzPane:
    config = Path(os.environ.get("AZPANE_CONFIG", DEFAULT_CONFIG))
    registry = load_plugins(allowed_from_config(config) + args.allow_plugin)
    if args.demo:
        from .demo import DemoBackend

        # Demo changes touch nothing, so they are on from the start.
        return AzPane(DemoBackend(registry.plugins), registry, manage=True)

    from azure.identity.aio import AzureCliCredential

    from .azure import AzureClient
    from .backend import LiveBackend

    def credential_for(tenant_id: str | None):
        return AzureCliCredential(tenant_id=tenant_id or "")

    backend = LiveBackend(AzureClient(credential_for), args.tenant)
    return AzPane(backend, registry, manage=args.manage)


def main() -> None:
    parser = argparse.ArgumentParser(prog="azpane", description="Browse Azure in the terminal")
    parser.add_argument("--demo", action="store_true", help="use made-up data, no sign-in")
    parser.add_argument("--tenant", default="", help="open one tenant (ID) only")
    parser.add_argument(
        "--manage",
        action="store_true",
        help="allow changes from the Foundry plugin (each one is confirmed)",
    )
    parser.add_argument(
        "--allow-plugin",
        action="append",
        default=[],
        metavar="PACKAGE",
        help="allow a plugin package for this run",
    )
    build_app(parser.parse_args()).run()


if __name__ == "__main__":
    main()
