"""Test data generation, datasets and the evaluator catalogue."""

from __future__ import annotations

from typing import Any

from azpane.api import (
    Change,
    Field,
    Operation,
    Panel,
    PanelInput,
    PanelsView,
    PluginError,
    Split,
    View,
)
from azpane.helpers import dig, table

from .agents import agent_rows
from .common import (
    DATA_JOBS,
    EVALUATIONS,
    Project,
    document,
    model_field,
    seg,
    status,
    when,
)

SOURCES = ("Agent definition", "Agent traces", "A description", "An uploaded file")
TYPES = ("simple_qna", "traces", "tool_use", "simulation_seed", "conversations")


def job_body(v: dict) -> dict:
    kind = v["source"]
    if kind == "Agent definition":
        if not v["agent"]:
            raise PluginError("Choose the agent")
        source: dict[str, Any] = {"type": "agent", "agent_name": v["agent"]}
    elif kind == "Agent traces":
        if not v["agent"]:
            raise PluginError("Choose the agent")
        source = {"type": "traces", "agent_name": v["agent"]}
    elif kind == "A description":
        if not v["prompt"].strip():
            raise PluginError("Describe the data you want")
        source = {"type": "prompt", "prompt": v["prompt"]}
    else:
        if not v["file_id"]:
            raise PluginError("Give the file ID")
        source = {"type": "file", "id": v["file_id"]}
    generation: dict[str, Any] = {
        "type": "traces" if kind == "Agent traces" else v["type"],
        "max_samples": v["samples"],
        "model_options": {"model": v["model"]},
    }
    if kind == "Agent traces":
        generation["redact_private_content"] = v["redact"]
    elif generation["type"] == "traces":
        raise PluginError("The traces type needs agent traces as the source")
    return {
        "name": v["name"],
        "scenario": "evaluation",
        "sources": [source],
        "generation_configuration": generation,
        "output_configuration": {"name": v["name"]},
    }


def job_operations(project: Project, agents: list[str], models: list[str]) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        return project.change(
            "POST",
            "/data_generation_jobs",
            f"Generate test data {v['name']}",
            job_body(v),
            DATA_JOBS,
        )

    def cancel(job: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"/data_generation_jobs/{seg(job['id'])}:cancel",
            f"Cancel {job.get('name') or job['id']}",
            feature=DATA_JOBS,
        )

    def delete(job: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/data_generation_jobs/{seg(job['id'])}",
            f"Delete job {job.get('name') or job['id']}",
            feature=DATA_JOBS,
        )

    return [
        Operation(
            "n",
            "Generate",
            new,
            fields=[
                Field("name", "Dataset name"),
                Field("source", "Generate from", "choice", SOURCES[0], SOURCES),
                Field(
                    "agent", "Agent", "choice", agents[0] if agents else "", agents, required=False
                )
                if agents
                else Field("agent", "Agent name", required=False),
                Field("prompt", "Description (for that source)", "multiline", required=False),
                Field("file_id", "File ID (for that source)", required=False),
                Field("type", "Kind of data", "choice", TYPES[0], TYPES),
                model_field(models),
                Field("samples", "Most samples", "int", 50),
                Field("redact", "Redact private content in traces", "bool", True),
            ],
            needs_row=False,
            warning="Generation calls a model and uses tokens. Review the data before use.",
        ),
        Operation(
            "x", "Cancel", cancel, when=lambda j: j.get("status") in ("queued", "in_progress")
        ),
        Operation("d", "Delete", delete, confirm_name=lambda j: str(j.get("name") or j["id"])),
    ]


def version_operations(project: Project) -> list[Operation]:
    def delete(item: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/datasets/{seg(item['name'])}/versions/{seg(item['version'])}",
            f"Delete dataset {item['name']} version {item['version']}",
        )

    return [Operation("d", "Delete", delete, confirm_name=lambda i: f"{i['name']}:{i['version']}")]


def job_name(job: dict) -> str:
    return str(job.get("name") or dig(job, "inputs.name") or job.get("id"))


def job_view(job: dict) -> View:
    inputs = job.get("inputs") or job
    summary = "\n".join(
        f"{label}: {value}"
        for label, value in (
            ("Job", job.get("id")),
            ("Status", job.get("status")),
            ("Created", when(job.get("created_at"))),
            ("Finished", when(job.get("finished_at"))),
            ("Samples generated", dig(job, "result.generated_samples")),
            ("Error", dig(job, "error.message")),
        )
        if value not in (None, "")
    )
    return document(
        [
            (job_name(job), summary),
            ("Sources", inputs.get("sources")),
            ("Generation", inputs.get("generation_configuration")),
            ("Result", job.get("result")),
            ("Next", "Use the dataset in an evaluation run on the Evaluate tab."),
        ]
    )


async def data_view(project: Project) -> PanelsView:
    agents = [a["name"] for a in await agent_rows(project)]
    models = await project.deployments()

    async def jobs(_: PanelInput) -> View:
        items = await project.list("/data_generation_jobs", DATA_JOBS)
        items = [{**j, "name": job_name(j)} for j in items]
        return table(
            items,
            [
                ("Job", "name"),
                ("Status", lambda j: status(j.get("status"))),
                ("Samples", "result.generated_samples"),
                ("Created", lambda j: when(j.get("created_at"))),
            ],
            empty="No generation jobs. Press n to generate test data.",
        )

    async def job(request: PanelInput) -> View:
        return job_view(request.selected)

    async def datasets(_: PanelInput) -> View:
        items = await project.list("/datasets")
        return table(
            items,
            [("Dataset", "name"), ("Latest", "version"), ("Type", "type")],
            empty="No datasets",
        )

    async def versions(request: PanelInput) -> View:
        name = request.selected["name"]
        items = await project.list(f"/datasets/{seg(name)}/versions")
        items = [{**i, "name": i.get("name") or name} for i in items]
        return table(
            items,
            [("Version", "version"), ("ID (use as file ID)", "id"), ("Description", "description")],
            empty="No versions",
        )

    async def evaluators(_: PanelInput) -> View:
        items = await project.list("/evaluators", EVALUATIONS)
        return table(
            items,
            [
                ("Evaluator", "name"),
                ("Kind", "evaluator_type"),
                ("Categories", "categories"),
                ("Version", "version"),
            ],
            empty="No evaluators listed",
        )

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "jobs",
                            "Test data generation",
                            jobs,
                            size=3,
                            operations=job_operations(project, agents, models),
                            refresh=30,
                        ),
                        Panel("job", "Job", job, follows="jobs", size=2),
                    ],
                    size=3,
                ),
                Split(
                    [
                        Panel("datasets", "Datasets", datasets, size=2),
                        Panel(
                            "versions",
                            "Dataset versions",
                            versions,
                            follows="datasets",
                            size=3,
                            operations=version_operations(project),
                        ),
                        Panel("evaluators", "Evaluator catalogue", evaluators, size=3),
                    ],
                    size=2,
                ),
            ],
            direction="column",
        )
    )
