"""Plugin discovery through entry points, gated by an allow-list."""

from __future__ import annotations

import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path

from .api import SUPPORTED_API_VERSIONS, ScopeCommand, ServicePlugin, TenantService

GROUP = "azpane.plugins"
DEFAULT_ALLOWED = (
    "azpane-storage",
    "azpane-foundry",
    "azpane-search",
    "azpane-foundry-iq",
    "azpane-token-analytics",
    "azpane-apim",
    "azpane-network",
    "azpane-compute",
    "azpane-monitor",
    "azpane-sql",
    "azpane-cosmos",
    "azpane-containers",
    "azpane-keyvault",
    "azpane-entra",
    "azpane-fabric",
)
# The only packages that may offer changes. The write allow-list in writes.py
# limits what those changes can be.
WRITER_PACKAGES = frozenset({"azpane-foundry"})
# Keys the core uses. Plugin actions may not take them.
RESERVED_KEYS = frozenset(
    {
        "q",
        "r",
        "y",
        "j",
        "k",
        "colon",
        "slash",
        "escape",
        "enter",
        "tab",
        "left_square_bracket",
        "right_square_bracket",
        "b",
        "z",
        "m",
    }
)


def normalise(dist_name: str) -> str:
    return re.sub(r"[-_.]+", "-", dist_name).lower()


def allowed_from_config(path: Path) -> list[str]:
    """Read allowed_plugins from a TOML file. A missing file means the default."""
    if not path.exists():
        return list(DEFAULT_ALLOWED)
    with path.open("rb") as fh:
        value = tomllib.load(fh).get("allowed_plugins", list(DEFAULT_ALLOWED))
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ValueError(f"{path}: allowed_plugins must be a list of package names")
    return value


@dataclass
class Registry:
    plugins: list[ServicePlugin] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    scope_commands: dict[str, ScopeCommand] = field(default_factory=dict)
    tenant_services: dict[str, TenantService] = field(default_factory=dict)
    # Names of plugins that may offer changes, and who owns each scope command.
    writers: set[str] = field(default_factory=set)
    command_owners: dict[str, str] = field(default_factory=dict)
    _by_type: dict[str, list[ServicePlugin]] = field(default_factory=dict)
    # word -> (resource type, plugin name)
    _aliases: dict[str, tuple[str, str]] = field(
        default_factory=lambda: {
            "vm": ("microsoft.compute/virtualmachines", ""),
            "vnet": ("microsoft.network/virtualnetworks", ""),
            "kv": ("microsoft.keyvault/vaults", ""),
        }
    )

    def register(self, plugin: ServicePlugin, package: str = "") -> bool:
        """Several plugins may share a type. Each adds its own tabs."""
        if not isinstance(plugin, ServicePlugin):
            self.problems.append(f"{type(plugin).__name__}: does not match the plugin contract")
            return False
        if plugin.api_version not in SUPPORTED_API_VERSIONS:
            self.problems.append(
                f"{plugin.name}: needs plugin API {plugin.api_version}, "
                f"core supports {SUPPORTED_API_VERSIONS}"
            )
            return False
        if any(p.name == plugin.name for p in self.plugins):
            self.problems.append(f"{plugin.name}: a plugin with this name is already loaded")
            return False
        types = [t.lower() for t in plugin.resource_types]
        self.plugins.append(plugin)
        for rtype in types:
            self._by_type.setdefault(rtype, []).append(plugin)
        if types and types[0] != "*":
            for alias in plugin.aliases:
                # an exact alias such as ("nsg", type) may name another type
                word, rtype = alias if isinstance(alias, tuple) else (alias, types[0])
                self._aliases.setdefault(word.lower(), (rtype.lower(), plugin.name))
        if normalise(package) in WRITER_PACKAGES:
            self.writers.add(plugin.name)
        for command in getattr(plugin, "scope_commands", ()):
            if self.scope_commands.setdefault(command.word.lower(), command) is command:
                self.command_owners[command.word.lower()] = plugin.name
        for service in getattr(plugin, "tenant_services", ()):
            self.tenant_services.setdefault(service.word.lower(), service)
        return True

    def for_type(self, resource_type: str) -> list[ServicePlugin]:
        """Plugins for this type first, then those that apply to everything."""
        return [*self._by_type.get(resource_type.lower(), []), *self._by_type.get("*", [])]

    def has_plugin(self, resource_type: str) -> bool:
        """True if a plugin is specific to this type."""
        return resource_type.lower() in self._by_type

    def resolve_type(self, word: str) -> str | None:
        """Turn a command-bar word into a resource type."""
        word = word.strip().lower()
        if re.fullmatch(r"[a-z0-9.]+(/[a-z0-9.\-]+)+", word):
            return word
        found = self._aliases.get(word)
        return found[0] if found else None

    def preferred_plugin(self, word: str) -> str:
        return self._aliases.get(word.strip().lower(), ("", ""))[1]


def load_plugins(allowed: Iterable[str], entry_points=None) -> Registry:
    """Import allowed plugins only. Importing runs code, so check first."""
    allowed_names = {normalise(a) for a in allowed}
    if entry_points is None:
        entry_points = metadata.entry_points(group=GROUP)
    registry = Registry()
    for ep in sorted(entry_points, key=lambda e: e.name):
        dist = normalise(ep.dist.name) if ep.dist else ""
        if dist not in allowed_names:
            registry.problems.append(f"{ep.name}: package '{dist}' is not on the allow-list")
            continue
        try:
            registry.register(ep.load()(), dist)
        except Exception as exc:  # a broken plugin must not stop the app
            registry.problems.append(f"{ep.name}: failed to load ({exc})")
    return registry
