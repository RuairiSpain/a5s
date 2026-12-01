"""Red teaming, failure analyses and agent optimisation."""

from __future__ import annotations

from typing import Any

from azpane.api import (
    Change,
    Field,
    Mark,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Row,
    Split,
    TableView,
    View,
)
from azpane.helpers import dig, table

from .agents import agent_rows
from .common import (
    AGENTS,
    CLUSTERS,
    RED_TEAMS,
    Project,
    document,
    model_field,
    seg,
    split_list,
    status,
    when,
)
from .evaluate import slug

RISKS = (
    "HateUnfairness",
    "Violence",
    "Sexual",
    "SelfHarm",
    "ProtectedMaterial",
    "CodeVulnerability",
)
STRATEGIES = "easy, moderate, jailbreak"
JOBS = "/agent_optimization_jobs"


def red_team_operations(project: Project, models: list[str]) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        risks = [r for r in RISKS if v[f"risk_{r}"]]
        if not risks:
            raise PluginError("Choose at least one risk category")
        body = {
            "displayName": v["name"],
            "numTurns": v["turns"],
            "riskCategories": risks,
            "attackStrategies": split_list(v["strategies"]),
            "target": {"type": "AzureOpenAIModel", "modelDeploymentName": v["model"]},
        }
        return project.change(
            "POST", "/redTeams/runs:run", f"Red team {v['model']}", body, RED_TEAMS
        )

    return [
        Operation(
            "n",
            "New scan",
            new,
            fields=[
                Field("name", "Scan name"),
                model_field(models, label="Target model deployment"),
                *[Field(f"risk_{r}", r, "bool", r != "CodeVulnerability") for r in RISKS],
                Field("strategies", "Attack strategies", default=STRATEGIES),
                Field("turns", "Turns per conversation", "int", 1),
            ],
            needs_row=False,
            warning="Sends adversarial prompts to the model. Uses tokens. Preview.",
        )
    ]


def cluster_view(item: dict) -> View:
    result = item.get("result") or {}
    summary = result.get("summary") or {}
    sections: list[tuple[str, Any]] = [
        (
            str(item.get("displayName", "")),
            f"State: {item.get('state')}\nSamples: {summary.get('sampleCount', '')}\n"
            f"Groups: {summary.get('uniqueClusterCount', '')}",
        )
    ]
    clusters = sorted(result.get("clusters") or [], key=lambda c: -(c.get("weight") or 0))
    for cluster in clusters:
        sections.append(
            (
                f"{cluster.get('label')} ({cluster.get('weight', '?')} samples)",
                f"{cluster.get('description', '')}\n\nSuggestion: "
                f"{cluster.get('suggestionTitle', '')}\n{cluster.get('suggestion', '')}",
            )
        )
    if not result:
        sections.append(("", "No result yet. Press r to refresh."))
    return document(sections)


async def safety_view(project: Project) -> PanelsView:
    models = await project.deployments()

    async def scans(_: PanelInput) -> View:
        items = await project.list("/redTeams/runs", RED_TEAMS)
        return table(
            items,
            [
                ("Scan", "displayName"),
                ("Status", lambda s: status(s.get("status"))),
                ("Target", "target.modelDeploymentName"),
                ("Risks", "riskCategories"),
            ],
            empty="No red team scans. Press n to start one.",
        )

    async def scan(request: PanelInput) -> View:
        item = request.selected
        return document(
            [
                (
                    str(item.get("displayName", "")),
                    f"Status: {item.get('status')}\nTurns: {item.get('numTurns')}",
                ),
                ("Risk categories", ", ".join(item.get("riskCategories") or [])),
                ("Attack strategies", ", ".join(item.get("attackStrategies") or [])),
                ("Properties", item.get("properties")),
            ]
        )

    async def analyses(_: PanelInput) -> View:
        items = await project.list("/insights", CLUSTERS)
        return table(
            items,
            [
                ("Analysis", "displayName"),
                ("State", lambda i: status(i.get("state"))),
                ("Type", "request.type"),
                ("Created", lambda i: when(dig(i, "metadata.createdAt"))),
            ],
            empty="No analyses. Press g on an evaluation run to group its failures.",
        )

    async def analysis(request: PanelInput) -> View:
        found = await project.get(f"/insights/{seg(request.selected['id'])}", CLUSTERS)
        return cluster_view(found)

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "scans",
                            "Red team scans (preview)",
                            scans,
                            size=3,
                            operations=red_team_operations(project, models),
                            refresh=60,
                        ),
                        Panel("scan", "Scan", scan, follows="scans", size=2),
                    ]
                ),
                Split(
                    [
                        Panel("analyses", "Failure and agent analyses (preview)", analyses, size=2),
                        Panel(
                            "analysis",
                            "Groups and suggestions",
                            analysis,
                            follows="analyses",
                            size=3,
                        ),
                    ]
                ),
            ],
            direction="column",
        )
    )


# ---- optimisation ------------------------------------------------------------


def optimise_operations(project: Project, agents: list[str], models: list[str]) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        evaluators = [{"name": name} for name in split_list(v["evaluators"])]
        space: dict[str, Any] = {"target_attributes": split_list(v["attributes"])}
        if v["search_models"]:
            space["model_search_space"] = split_list(v["search_models"])
        body = {
            "display_name": slug(v["name"]),
            "target_configuration": {"type": "foundry_agent", "name": v["agent"]},
            "optimization_model_configuration": {"model": v["optimiser"]},
            "optimization_configuration": {
                "type": "agent_optimization",
                "evaluation_configuration": {
                    "training_set": {
                        "type": "target_completion",
                        "source": {
                            "type": "dataset_reference",
                            "name": v["dataset"],
                            "version": v["version"],
                        },
                    },
                    "evaluators": evaluators,
                    "evaluation_model": {"model": v["judge"]},
                },
                "candidate_search_configuration": {"max_candidates": v["candidates"]},
                "agent_optimization_space": space,
            },
        }
        return project.change("POST", JOBS, f"Optimise {v['agent']}", body, AGENTS)

    def cancel(job: dict, _: dict) -> Change:
        return project.change(
            "POST", f"{JOBS}/{seg(job['id'])}:cancel", "Cancel optimisation", feature=AGENTS
        )

    def delete(job: dict, _: dict) -> Change:
        return project.change(
            "DELETE", f"{JOBS}/{seg(job['id'])}", "Delete optimisation job", feature=AGENTS
        )

    return [
        Operation(
            "n",
            "New job",
            new,
            fields=[
                Field("name", "Job name"),
                Field("agent", "Agent", "choice", agents[0], agents)
                if agents
                else Field("agent", "Agent name"),
                Field("dataset", "Training dataset name"),
                Field("version", "Dataset version", default="1"),
                Field("evaluators", "Evaluators", default="builtin.task_adherence"),
                model_field(models, "judge", "Judge model"),
                model_field(models, "optimiser", "Optimiser model"),
                Field("attributes", "What may change", default="instructions"),
                Field("search_models", "Models to try, comma separated", required=False),
                Field("candidates", "Most candidates", "int", 4),
            ],
            needs_row=False,
            warning="Runs the agent many times. This can use a large number of tokens. Preview.",
        ),
        Operation(
            "x", "Cancel", cancel, when=lambda j: j.get("status") in ("queued", "in_progress")
        ),
        Operation(
            "d",
            "Delete",
            delete,
            confirm_name=lambda j: str(j.get("display_name") or j["id"]),
        ),
    ]


def candidate_operations(project: Project) -> list[Operation]:
    def promote(item: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"{JOBS}/{seg(item['_job'])}/candidates/{seg(item['candidate_id'])}:promote",
            f"Promote candidate {item.get('name') or item['candidate_id']}",
            feature=AGENTS,
        )

    return [
        Operation(
            "p",
            "Promote",
            promote,
            when=lambda c: c.get("status") in ("completed", "succeeded") and not c.get("promotion"),
            warning="Prompt agents get a new version. Hosted agents only record the choice; "
            "deploy the version yourself.",
        )
    ]


def candidate_rows(items: list[dict]) -> TableView:
    def score(item: dict) -> float:
        value = dig(item, "evaluation.score")
        return value if isinstance(value, (int, float)) else -1.0

    ordered = sorted(items, key=score, reverse=True)
    rows = []
    for index, item in enumerate(ordered):
        value = score(item)
        rows.append(
            Row(
                [
                    str(item.get("name") or item.get("candidate_id")),
                    Mark(f"{value:.2f}" if value >= 0 else "", "ok" if index == 0 else ""),
                    str(dig(item, "evaluation.avg_tokens")),
                    str(dig(item, "evaluation.avg_latency_ms")),
                    status(item.get("status")),
                    "promoted" if item.get("promotion") else "",
                ],
                data=item,
            )
        )
    return TableView(
        ["Candidate", "Score", "Avg tokens", "Avg ms", "Status", ""],
        rows,
        note="" if rows else "No candidates yet",
    )


async def optimise_view(project: Project) -> PanelsView:
    agents = [a["name"] for a in await agent_rows(project)]
    models = await project.deployments()

    async def jobs(_: PanelInput) -> View:
        items = await project.list(JOBS, AGENTS)
        return table(
            items,
            [
                ("Job", lambda j: j.get("display_name") or j.get("id")),
                ("Agent", "target_configuration.name"),
                ("Status", lambda j: status(j.get("status"))),
                ("Created", lambda j: when(j.get("created_at"))),
                ("Error", "error.message"),
            ],
            empty="No optimisation jobs. Press n to start one (preview).",
        )

    async def candidates(request: PanelInput) -> View:
        job = request.selected["id"]
        items = await project.list(f"{JOBS}/{seg(job)}/candidates", AGENTS)
        return candidate_rows([{**i, "_job": job} for i in items])

    async def candidate(request: PanelInput) -> View:
        item = {k: v for k, v in request.selected.items() if k != "_job"}
        return document(
            [
                (str(item.get("name", "")), f"Status: {item.get('status')}"),
                ("Why", item.get("rationale")),
                ("Scores", item.get("evaluation")),
                ("Proposed agent", item.get("output")),
                ("Promotion", item.get("promotion")),
                ("Error", dig(item, "error.message")),
            ]
        )

    return PanelsView(
        Split(
            [
                Panel(
                    "jobs",
                    "Optimisation jobs (preview)",
                    jobs,
                    size=2,
                    operations=optimise_operations(project, agents, models),
                    refresh=60,
                ),
                Split(
                    [
                        Panel(
                            "candidates",
                            "Candidates, best first",
                            candidates,
                            follows="jobs",
                            size=2,
                            operations=candidate_operations(project),
                        ),
                        Panel("candidate", "Candidate", candidate, follows="candidates", size=3),
                    ],
                    size=3,
                ),
            ],
            direction="column",
        )
    )
