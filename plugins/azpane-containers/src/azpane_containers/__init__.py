"""Azure Container Registry and Azure Container Apps."""

from .apps import ContainerAppsPlugin
from .registry import RegistryPlugin

__all__ = ["ContainerAppsPlugin", "RegistryPlugin"]
