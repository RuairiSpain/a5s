"""Evaluations: runs, results, comparison, cluster analysis and automation."""

from __future__ import annotations

import re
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
    CLUSTERS,
    EVALUATIONS,
    ROUTINES,
    SCHEDULES,
    Project,
    document,
    enabled,
    model_field,
    named,
    percent,
    seg,
    split_list,
    status,
    when,
)

SCENARIOS = {
    "Agent on a set of questions": "dataset",
    "Traces": "traces",
    "Responses (continuous)": "responses",
}
DEFAULT_EVALUATORS = "builtin.task_adherence, builtin.intent_resolution, builtin.coherence"
# These look at the whole agent output, including tool calls.
AGENT_EVALUATORS = {
    "builtin.task_adherence",
    "builtin.intent_resolution",
    "builtin.task_completion",
    "builtin.tool_call_accuracy",
}
PASS_TARGET = 0.9
_NAME = re.compile(r"[A-Za-z0-9_\-]{1,64}")


def slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_\-]+", "-", text).strip("-")[:64]
    if not cleaned or not _NAME.fullmatch(cleaned):
        raise PluginError("Use letters, numbers, hyphens or underscores in the name")
    return cleaned


def criteria(evaluators: list[str], model: str, scenario: str) -> list[dict]:
    result = []
    for name in evaluators:
        if scenario == "dataset":
            output = "output_items" if name in AGENT_EVALUATORS else "output_text"
            mapping = {"query": "{{item.query}}", "response": f"{{{{sample.{output}}}}}"}
        else:
            mapping = {"query": "{{item.query}}", "response": "{{item.response}}"}
        result.append(
            {
                "type": "azure_ai_evaluator",
                "name": name.removeprefix("builtin."),
                "evaluator_name": name,
                "initialization_parameters": {"deployment_name": model},
                "data_mapping": mapping,
            }
        )
    return result


def counts(run: dict) -> tuple[int, int, int]:
    found = run.get("result_counts") or {}
    return found.get("passed", 0), found.get("total", 0), found.get("errored", 0)


def pass_rate(run: dict) -> float | None:
    passed, total, _ = counts(run)
    return passed / total if total else None


def rate_mark(passed: float, total: float) -> Mark:
    if not total:
        return Mark("", "")
    share = passed / total
    tone = "ok" if share >= PASS_TARGET else "warn" if share >= 0.75 else "bad"
    return Mark(percent(passed, total), tone)


def target_run(name: str, agent: str, version: str, queries: list[str], file_id: str) -> dict:
    """A run that sends questions to an agent and scores the answers."""
    if file_id:
        source: dict[str, Any] = {"type": "file_id", "id": file_id}
    elif queries:
        source = {"type": "file_content", "content": [{"item": {"query": q}} for q in queries]}
    else:
        raise PluginError("Give questions (one per line) or a dataset file ID")
    target = {"type": "azure_ai_agent", "name": agent}
    if version:
        target["version"] = version
    return {
        "name": name,
        "data_source": {
            "type": "azure_ai_target_completions",
            "source": source,
            "input_messages": {
                "type": "template",
                "template": [
                    {
                        "type": "message",
                        "role": "user",
                        "content": {"type": "input_text", "text": "{{item.query}}"},
                    }
                ],
            },
            "target": target,
        },
    }


def agent_field(agents: list[str]) -> Field:
    if not agents:
        return Field("agent", "Agent name")
    return Field("agent", "Agent", "choice", agents[0], agents)


def eval_operations(project: Project, agents: list[str], models: list[str]) -> list[Operation]:
    def new(_: Any, v: dict) -> Change:
        scenario = SCENARIOS.get(v["scenario"], "dataset")
        if scenario == "dataset":
            source: dict[str, Any] = {
                "type": "custom",
                "item_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                },
                "include_sample_schema": True,
            }
        else:
            source = {"type": "azure_ai_source", "scenario": scenario}
        body = {
            "name": v["name"],
            "data_source_config": source,
            "testing_criteria": criteria(split_list(v["evaluators"]), v["model"], scenario),
        }
        return project.change("POST", "/evals", f"Create evaluation {v['name']}", body, openai=True)

    def run_agent(item: dict, v: dict) -> Change:
        body = target_run(
            v["name"],
            v["agent"],
            v["version"],
            [q.strip() for q in v["queries"].splitlines() if q.strip()],
            v["file_id"],
        )
        return project.change(
            "POST",
            f"/evals/{seg(item['id'])}/runs",
            f"Run {item.get('name')} on {v['agent']}",
            body,
            openai=True,
        )

    def run_traces(item: dict, v: dict) -> Change:
        body = {
            "name": v["name"],
            "data_source": {
                "type": "azure_ai_traces",
                "agent_name": v["agent"],
                "lookback_hours": v["hours"],
                "max_traces": v["max"],
            },
        }
        return project.change(
            "POST",
            f"/evals/{seg(item['id'])}/runs",
            f"Run {item.get('name')} on traces of {v['agent']}",
            body,
            openai=True,
        )

    def continuous(item: dict, v: dict) -> Change:
        rule = slug(v["rule"])
        body = {
            "displayName": v["rule"],
            "description": "Created in azpane",
            "action": {
                "type": "continuousEvaluation",
                "evalId": item["id"],
                "maxHourlyRuns": v["hourly"],
                "samplingRate": v["rate"],
            },
            "eventType": "responseCompleted",
            "filter": {"agentName": v["agent"]},
            "enabled": True,
        }
        return project.change(
            "PUT",
            f"/evaluationrules/{seg(rule)}",
            f"Evaluate {v['agent']} continuously",
            body,
            EVALUATIONS,
        )

    def schedule(item: dict, v: dict) -> Change:
        name = slug(v["schedule"])
        if not 0 <= v["hour"] <= 23:
            raise PluginError("Hour must be 0 to 23")
        run = target_run(
            name,
            v["agent"],
            "",
            [q.strip() for q in v["queries"].splitlines() if q.strip()],
            v["file_id"],
        )
        body = {
            "displayName": v["schedule"],
            "enabled": True,
            "trigger": {
                "type": "Recurrence",
                "interval": 1,
                "timeZone": "UTC",
                "schedule": {"type": "Daily", "hours": [v["hour"]]},
            },
            "task": {"type": "Evaluation", "evalId": item["id"], "evalRun": run},
        }
        return project.change(
            "PUT",
            f"/schedules/{seg(name)}",
            f"Run {item.get('name')} daily at {v['hour']:02d}:00 UTC",
            body,
            SCHEDULES,
        )

    def delete(item: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/evals/{seg(item['id'])}",
            f"Delete evaluation {item.get('name')}",
            openai=True,
        )

    questions = [
        Field("queries", "Questions, one per line", "multiline", required=False),
        Field("file_id", "Or a dataset file ID", required=False),
    ]
    return [
        Operation(
            "n",
            "New",
            new,
            fields=[
                Field("name", "Name"),
                Field(
                    "scenario",
                    "What it scores",
                    "choice",
                    next(iter(SCENARIOS)),
                    list(SCENARIOS),
                ),
                Field(
                    "evaluators",
                    "Evaluators",
                    default=DEFAULT_EVALUATORS,
                    help="Comma separated. The catalogue is on the Data tab.",
                ),
                model_field(models, label="Judge model deployment"),
            ],
            needs_row=False,
        ),
        Operation(
            "t",
            "Run on agent",
            run_agent,
            fields=lambda e: [
                Field("name", "Run name", default=f"{e.get('name', 'run')}-run"),
                agent_field(agents),
                Field("version", "Agent version (blank for live traffic)", required=False),
                *questions,
            ],
            warning="Calls the agent and the judge model. Agent tools may act.",
        ),
        Operation(
            "l",
            "Run on traces",
            run_traces,
            fields=lambda e: [
                Field("name", "Run name", default=f"{e.get('name', 'run')}-traces"),
                agent_field(agents),
                Field("hours", "Hours to look back", "int", 24),
                Field("max", "Most traces", "int", 50),
            ],
            warning="Evaluators call a model and use tokens.",
        ),
        Operation(
            "c",
            "Continuous",
            continuous,
            fields=lambda e: [
                Field("rule", "Rule name", default=f"continuous-{e.get('name', '')}"[:60]),
                agent_field(agents),
                Field("rate", "Sampling rate, percent", "number", 10),
                Field("hourly", "Most runs per hour", "int", 20),
            ],
            warning="Scores live responses. This uses tokens for as long as it is enabled. "
            "Use an evaluation made for responses.",
        ),
        Operation(
            "h",
            "Schedule",
            schedule,
            fields=lambda e: [
                Field("schedule", "Schedule name", default=f"daily-{e.get('name', '')}"[:60]),
                agent_field(agents),
                Field("hour", "Hour of the day, UTC", "int", 6),
                *questions,
            ],
            warning="Runs every day until disabled, and uses tokens each time.",
        ),
        Operation("d", "Delete", delete, confirm_name=named("name")),
    ]


def run_operations(project: Project, models: list[str]) -> list[Operation]:
    def base(run: dict) -> str:
        return f"/evals/{seg(run['eval_id'])}/runs"

    def again(run: dict, v: dict) -> Change:
        body = {"name": v["name"], "data_source": run["data_source"]}
        return project.change("POST", base(run), f"Run {run.get('name')} again", body, openai=True)

    def cancel(run: dict, _: dict) -> Change:
        return project.change(
            "POST",
            f"{base(run)}/{seg(run['id'])}/cancel",
            f"Cancel run {run.get('name')}",
            openai=True,
        )

    def delete(run: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"{base(run)}/{seg(run['id'])}",
            f"Delete run {run.get('name')}",
            openai=True,
        )

    def cluster(run: dict, v: dict) -> Change:
        body = {
            "displayName": v["name"],
            "request": {
                "type": "EvaluationRunClusterInsight",
                "evalId": run["eval_id"],
                "runIds": [run["id"]],
                "modelConfiguration": {"modelDeploymentName": v["model"]},
            },
        }
        return project.change(
            "POST", "/insights", f"Analyse failures of {run.get('name')}", body, CLUSTERS
        )

    return [
        Operation(
            "a",
            "Run again",
            again,
            fields=lambda r: [Field("name", "Run name", default=f"{r.get('name', 'run')}-again")],
            when=lambda r: bool(r.get("data_source")),
            warning="Uses the same data and target, and uses tokens.",
        ),
        Operation(
            "g",
            "Group failures",
            cluster,
            fields=lambda r: [
                Field("name", "Analysis name", default=f"failures-{r.get('name', '')}"),
                model_field(models),
            ],
            when=lambda r: r.get("status") == "completed",
            warning="Cluster analysis is in preview and uses tokens.",
        ),
        Operation(
            "x",
            "Cancel",
            cancel,
            when=lambda r: r.get("status") in ("queued", "in_progress", "running"),
        ),
        Operation("d", "Delete", delete, confirm_name=named("name")),
    ]


async def eval_runs(project: Project, eval_id: str) -> list[dict]:
    runs = await project.list(f"/evals/{seg(eval_id)}/runs", openai=True, pages=3)
    runs.sort(key=lambda r: r.get("created_at") or 0, reverse=True)
    return [{**r, "eval_id": r.get("eval_id") or eval_id} for r in runs]


def runs_table(runs: list[dict]) -> TableView:
    def rate(run: dict) -> Any:
        passed, total, _ = counts(run)
        return rate_mark(passed, total)

    return table(
        runs,
        [
            ("Run", "name"),
            ("Status", lambda r: status(r.get("status"))),
            ("Passed", rate),
            ("Items", lambda r: "{}/{}".format(*counts(r)[:2])),
            ("Errors", lambda r: counts(r)[2] or ""),
            ("Target", lambda r: target_text(r)),
            ("Created", lambda r: when(r.get("created_at"))),
        ],
        empty="No runs yet",
    )


def target_text(run: dict) -> str:
    source = run.get("data_source") or {}
    target = source.get("target") or {}
    if target.get("name"):
        version = target.get("version")
        return f"{target['name']}{f' v{version}' if version else ''}"
    return source.get("agent_name") or str(source.get("type", "")).removeprefix("azure_ai_")


def comparison(runs: list[dict], limit: int = 4) -> TableView:
    """Pass rate per evaluator across recent finished runs, newest first."""
    done = [r for r in runs if r.get("status") == "completed"][:limit]
    if not done:
        return TableView(["Evaluator"], [], note="No completed runs to compare")
    scores: dict[str, dict[str, tuple[int, int]]] = {}
    for run in done:
        for item in run.get("per_testing_criteria_results") or []:
            passed, failed = item.get("passed", 0), item.get("failed", 0)
            scores.setdefault(item.get("testing_criteria", ""), {})[run["id"]] = (
                passed,
                passed + failed,
            )
    rows = []
    for name, found in [("All items", {r["id"]: counts(r)[:2] for r in done}), *scores.items()]:
        cells: list[Any] = [name]
        values = []
        for run in done:
            passed, total = found.get(run["id"], (0, 0))
            cells.append(rate_mark(passed, total))
            values.append(passed / total if total else None)
        change = ""
        if len(values) > 1 and values[0] is not None and values[1] is not None:
            points = round((values[0] - values[1]) * 100)
            tone = "bad" if points <= -5 else "ok" if points >= 5 else ""
            change = Mark(f"{points:+d} pts", tone, symbol=False)
        rows.append(Row([*cells, change]))
    columns = ["Evaluator", *[f"{r.get('name', '')}"[:18] for r in done], "Change"]
    return TableView(columns, rows, note="Newest run first. Change is against the run before.")


def result_rows(items: list[dict]) -> TableView:
    def failed(item: dict) -> list[str]:
        return [str(r.get("name")) for r in item.get("results") or [] if r.get("passed") is False]

    ordered = sorted(items, key=lambda i: (i.get("status") != "error", not failed(i)))
    rows = []
    for item in ordered:
        bad = failed(item)
        errored = item.get("status") in ("error", "errored")
        mark = (
            Mark("error", "bad") if errored else Mark("fail", "bad") if bad else Mark("pass", "ok")
        )
        question = dig(item, "datasource_item.query") or str(item.get("datasource_item", ""))
        rows.append(Row([mark, str(question)[:90], ", ".join(bad)], data=item))
    return TableView(
        ["Result", "Input", "Failed evaluators"], rows, note="" if rows else "No result items"
    )


def result_view(item: dict) -> View:
    sections: list[tuple[str, Any]] = []
    for result in item.get("results") or []:
        verdict = {True: "pass", False: "FAIL", None: "no verdict"}[result.get("passed")]
        reason = result.get("reason") or dig(result, "sample.reason") or ""
        sections.append(
            (
                str(result.get("name")),
                f"{verdict}. Score {result.get('score', '')}\n{reason}".strip(),
            )
        )
    sections.append(("Input", item.get("datasource_item")))
    output = dig(item, "sample.output")
    if output:
        sections.append(("Output", output))
    error = dig(item, "sample.error.message")
    if error:
        sections.append(("Error", error))
    return document(sections)


async def evaluate_view(project: Project) -> PanelsView:
    models = await project.deployments()
    agents = [a["name"] for a in await agent_rows(project)]

    async def evals(_: PanelInput) -> View:
        items = await project.list("/evals", openai=True, pages=3)
        return table(
            items,
            [
                ("Evaluation", "name"),
                ("Scores", lambda e: dig(e, "data_source_config.scenario") or "dataset"),
                ("Evaluators", lambda e: len(e.get("testing_criteria") or [])),
            ],
            empty="No evaluations. Press n to create one.",
        )

    async def runs(request: PanelInput) -> View:
        return runs_table(await eval_runs(project, request.selected["id"]))

    async def compare(request: PanelInput) -> View:
        return comparison(await eval_runs(project, request.selected["id"]))

    async def results(request: PanelInput) -> View:
        run = request.selected
        items = await project.list(
            f"/evals/{seg(run['eval_id'])}/runs/{seg(run['id'])}/output_items",
            openai=True,
            pages=3,
        )
        return result_rows(items)

    async def result(request: PanelInput) -> View:
        return result_view(request.selected)

    return PanelsView(
        Split(
            [
                Split(
                    [
                        Panel(
                            "evals",
                            "Evaluations",
                            evals,
                            size=2,
                            operations=eval_operations(project, agents, models),
                        ),
                        Panel(
                            "runs",
                            "Runs",
                            runs,
                            follows="evals",
                            size=3,
                            operations=run_operations(project, models),
                        ),
                    ],
                    size=2,
                ),
                Panel("compare", "Compare recent runs", compare, follows="evals", size=2),
                Split(
                    [
                        Panel(
                            "results", "Results, failures first", results, follows="runs", size=3
                        ),
                        Panel("result", "Why", result, follows="results", size=2),
                    ],
                    size=3,
                ),
            ],
            direction="column",
        )
    )


# ---- automation ------------------------------------------------------------

# Fields the service sets itself.
_READ_ONLY = ("id", "systemData", "provisioningStatus", "error", "created_at", "updated_at", "name")


def writable(item: dict) -> dict:
    return {k: v for k, v in item.items() if k not in _READ_ONLY and not k.startswith("_")}


def toggle_operations(project: Project, kind: str, feature: str) -> list[Operation]:
    """Enable, disable and delete for evaluation rules and schedules."""

    def set_enabled(value: bool):
        def build(item: dict, _: dict) -> Change:
            verb = "Enable" if value else "Disable"
            return project.change(
                "PUT",
                f"/{kind}/{seg(item['id'])}",
                f"{verb} {item.get('displayName') or item['id']}",
                {**writable(item), "enabled": value},
                feature,
            )

        return build

    def delete(item: dict, _: dict) -> Change:
        return project.change(
            "DELETE", f"/{kind}/{seg(item['id'])}", f"Delete {item['id']}", feature=feature
        )

    return [
        Operation(
            "e",
            "Enable",
            set_enabled(True),
            when=lambda i: not i.get("enabled"),
            warning="Enabled automation uses tokens.",
        ),
        Operation("x", "Disable", set_enabled(False), when=lambda i: bool(i.get("enabled"))),
        Operation("d", "Delete", delete, confirm_name=named("id")),
    ]


def routine_operations(project: Project) -> list[Operation]:
    def act(verb: str, label: str):
        def build(item: dict, _: dict) -> Change:
            return project.change(
                "POST",
                f"/routines/{seg(item['name'])}:{verb}",
                f"{label} routine {item['name']}",
                feature=ROUTINES,
            )

        return build

    def delete(item: dict, _: dict) -> Change:
        return project.change(
            "DELETE",
            f"/routines/{seg(item['name'])}",
            f"Delete routine {item['name']}",
            feature=ROUTINES,
        )

    return [
        Operation("e", "Enable", act("enable", "Enable"), when=lambda i: not i.get("enabled")),
        Operation("x", "Disable", act("disable", "Disable"), when=lambda i: bool(i.get("enabled"))),
        Operation(
            "n",
            "Run now",
            act("dispatch_async", "Run"),
            warning="The routine's action runs now. It may use tokens and call tools.",
        ),
        Operation("d", "Delete", delete, confirm_name=named()),
    ]


def trigger_text(trigger: Any) -> str:
    if not isinstance(trigger, dict):
        return ""
    kind = trigger.get("type", "")
    if kind in ("Cron", "schedule"):
        return str(trigger.get("expression") or trigger.get("cron_expression") or kind)
    inner = trigger.get("schedule") or {}
    if inner:
        hours = ", ".join(f"{h:02d}:00" for h in inner.get("hours") or [])
        return f"{inner.get('type', kind)} {hours}".strip()
    return str(kind)


async def automate_view(project: Project) -> PanelsView:
    async def rules(_: PanelInput) -> View:
        items = await project.list("/evaluationrules", EVALUATIONS)
        return table(
            items,
            [
                ("Rule", lambda r: r.get("displayName") or r.get("id")),
                ("State", lambda r: enabled(r.get("enabled"))),
                ("Agent", "filter.agentName"),
                ("Action", "action.type"),
                ("Sampling %", "action.samplingRate"),
                ("Max/hour", "action.maxHourlyRuns"),
            ],
            empty="No evaluation rules. Press c on an evaluation to add one.",
        )

    async def schedules(_: PanelInput) -> View:
        items = await project.list("/schedules", SCHEDULES)
        return table(
            items,
            [
                ("Schedule", lambda s: s.get("displayName") or s.get("id")),
                ("State", lambda s: enabled(s.get("enabled"))),
                ("Task", "task.type"),
                ("When", lambda s: trigger_text(s.get("trigger"))),
            ],
            empty="No schedules. Press h on an evaluation to add one.",
        )

    async def schedule_runs(request: PanelInput) -> View:
        items = await project.list(f"/schedules/{seg(request.selected['id'])}/runs", SCHEDULES)
        return table(
            items,
            [
                (
                    "Result",
                    lambda r: Mark("ok", "ok") if r.get("success") else Mark("failed", "bad"),
                ),
                ("Started", lambda r: when(r.get("triggerTime") or r.get("created_at"))),
                ("Error", "error"),
            ],
            empty="No runs yet",
        )

    async def routines(_: PanelInput) -> View:
        items = await project.list("/routines", ROUTINES)
        return table(
            items,
            [
                ("Routine", "name"),
                ("State", lambda r: enabled(r.get("enabled"))),
                ("Action", "action.type"),
                (
                    "When",
                    lambda r: ", ".join(
                        trigger_text(t) for t in (r.get("triggers") or {}).values()
                    ),
                ),
            ],
            empty="No routines",
        )

    async def routine_runs(request: PanelInput) -> View:
        items = await project.list(f"/routines/{seg(request.selected['name'])}/runs", ROUTINES)
        return table(
            items,
            [
                ("Status", lambda r: status(r.get("status"))),
                ("Triggered", lambda r: when(r.get("triggered_at"))),
                ("Error", lambda r: r.get("error_message") or r.get("error_type") or ""),
            ],
            empty="No runs yet",
        )

    return PanelsView(
        Split(
            [
                Panel(
                    "rules",
                    "Continuous evaluation rules",
                    rules,
                    operations=toggle_operations(project, "evaluationrules", EVALUATIONS),
                ),
                Split(
                    [
                        Panel(
                            "schedules",
                            "Schedules",
                            schedules,
                            size=3,
                            operations=toggle_operations(project, "schedules", SCHEDULES),
                        ),
                        Panel(
                            "schedule-runs",
                            "Schedule runs",
                            schedule_runs,
                            follows="schedules",
                            size=2,
                        ),
                    ]
                ),
                Split(
                    [
                        Panel(
                            "routines",
                            "Routines",
                            routines,
                            size=3,
                            operations=routine_operations(project),
                        ),
                        Panel(
                            "routine-runs",
                            "Routine runs",
                            routine_runs,
                            follows="routines",
                            size=2,
                        ),
                    ]
                ),
            ],
            direction="column",
        )
    )
