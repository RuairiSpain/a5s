"""Microsoft Foundry: run, observe, secure and pay for agents and models."""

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
from azpane.helpers import browser

from . import (
    account,
    agents,
    billing,
    build,
    controls,
    cost,
    data,
    estate,
    evaluate,
    home,
    manage,
    monitor,
    readiness,
    safety,
    traces,
)
from .common import ARM_API, Project, endpoint_of
from .demo import RESOURCES, Demo

ACCOUNT = "microsoft.cognitiveservices/accounts"
PROJECT = "microsoft.cognitiveservices/accounts/projects"

ACCOUNT_TABS = (
    ("health", "Health"),
    ("cost", "Cost"),
    ("controls", "Controls"),
    ("prices", "Prices"),
    ("models", "Models"),
    ("projects", "Projects"),
    ("guardrails", "Guardrails"),
    ("quota", "Quota"),
    ("network", "Network"),
    ("resources", "Resources"),
    ("manage", "Manage"),
)
PROJECT_TABS = (
    ("home", "Home"),
    ("agents", "Agents"),
    ("sessions", "Sessions"),
    ("traces", "Traces"),
    ("evaluate", "Evaluate"),
    ("automate", "Automate"),
    ("monitor", "Monitor"),
    ("data", "Data"),
    ("safety", "Safety"),
    ("optimise", "Optimise"),
    ("build", "Build"),
    ("controls", "Controls"),
    ("manage", "Manage"),
)


class FoundryPlugin:
    api_version = API_VERSION
    name = "foundry"
    resource_types = (ACCOUNT, PROJECT)
    aliases = ("foundry", "ai")
    demo_resources = RESOURCES

    def __init__(self) -> None:
        # Cost results and Application Insights IDs, kept for this run.
        self._cache: dict = {}
        self._demo = Demo()
        self.scope_commands = (ScopeCommand("estate", "Foundry estate", (ACCOUNT,), self._estate),)

    def tabs(self, res: Resource) -> list[Tab]:
        chosen = PROJECT_TABS if res.type == PROJECT else ACCOUNT_TABS
        return [Tab(key, title) for key, title in chosen]

    def actions(self, res: Resource) -> list[Action]:
        return []

    def demo(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        return self._demo.respond(method, url, params, body)

    async def _estate(self, resources: Sequence[Resource], ctx: Context) -> View:
        return estate.estate_view(resources, ctx, self._cache)

    async def load(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if res.type == PROJECT:
            endpoint = endpoint_of({"properties": res.properties})
            if not endpoint:
                endpoint = endpoint_of(await ctx.arm_get(res.id, ARM_API))
            if not endpoint:
                raise PluginError("This project reports no Foundry API endpoint.")
            return await self._project(tab_id, Project(ctx, endpoint, res.id), ctx, res.location)
        return await self._account(tab_id, res, ctx)

    async def _project(
        self, tab_id: str, project: Project, ctx: Context, location: str = ""
    ) -> View:
        if tab_id == "controls":
            return controls.project_view(project.resource_id, ctx)
        if tab_id == "manage":
            return manage.project_view(project.resource_id, location, ctx)
        telemetry = traces.Telemetry(project, self._cache)
        if tab_id == "home":
            return home.home_view(project, telemetry, ctx)
        if tab_id == "traces":
            return await traces.traces_view(project, telemetry)
        if tab_id == "monitor":
            return await monitor.monitor_view(project, telemetry)
        views = {
            "agents": agents.agents_view,
            "sessions": agents.sessions_view,
            "evaluate": evaluate.evaluate_view,
            "automate": evaluate.automate_view,
            "data": data.data_view,
            "safety": safety.safety_view,
            "optimise": safety.optimise_view,
            "build": build.build_view,
        }
        if tab_id not in views:
            raise PluginError(f"Unknown tab: {tab_id}")
        return await views[tab_id](project)

    async def _account(self, tab_id: str, res: Resource, ctx: Context) -> View:
        if tab_id == "health":
            return readiness.health_view(res, ctx, self._cache)
        if tab_id == "cost":
            breakdown = billing.breakdown_panels(res, ctx, self._cache)
            return cost.cost_view(res, ctx, self._cache, breakdown)
        if tab_id == "controls":
            return controls.account_view(res.id, ctx)
        if tab_id == "prices":
            return billing.prices_view(res, ctx)
        if tab_id == "manage":
            return manage.account_view(res, ctx)
        if tab_id == "models":
            return await account.models_view(res, ctx)
        if tab_id == "projects":

            def open_project(item: dict):
                async def load() -> View:
                    endpoint = endpoint_of(item)
                    if not endpoint:
                        raise PluginError("This project reports no Foundry API endpoint.")
                    project = Project(ctx, endpoint, str(item.get("id", "")))
                    return self._project_menu(project, ctx, res.location)

                return load

            return await account.projects_view(res, ctx, open_project)
        if tab_id == "guardrails":
            return await account.guardrails_view(res, ctx)
        if tab_id == "quota":
            return await account.quota_view(res, ctx)
        if tab_id == "network":
            return await account.network_view(res, ctx)
        if tab_id == "resources":
            return browser(
                [
                    account.arm_category(res, ctx, "Connections", "connections"),
                    account.arm_category(res, ctx, "Capability hosts", "capabilityHosts"),
                    account.arm_category(res, ctx, "Available models", "models"),
                    account.arm_category(res, ctx, "Defender for AI", "defenderForAISettings"),
                ]
            )
        raise PluginError(f"Unknown tab: {tab_id}")

    def _project_menu(self, project: Project, ctx: Context, location: str) -> View:
        """A project opened from its account: pick a screen."""
        return _menu(
            [(title, key) for key, title in PROJECT_TABS],
            lambda key: self._project(key, project, ctx, location),
        )


def _menu(entries, load) -> View:
    from azpane.api import Row, TableView

    rows = [Row([title], open=(lambda k=key: load(k)), title=title) for title, key in entries]
    return TableView(["Screen (Enter opens)"], rows)
