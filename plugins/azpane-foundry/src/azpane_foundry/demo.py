"""Answers requests for --demo and tests. Changes update this in-memory copy only."""

from __future__ import annotations

import copy
from typing import Any
from urllib.parse import unquote

from . import demo_catalogue as extra
from . import demo_data as data
from .catalogue import ACCOUNT_KINDS, PROJECT_KINDS, walk
from .demo_data import RESOURCES

ARM = "https://management.azure.com"
COGNITIVE = "/providers/microsoft.cognitiveservices/accounts/"
PROJECT_MARK = ".services.ai.azure.com/api/projects/"
KEYS = ("name", "id", "agent_session_id", "candidate_id")
PROVIDER = "/providers/microsoft.cognitiveservices"
# POST verbs and the state they leave behind
STATES = {
    "start": "Running",
    "stop": "Stopped",
    "restart": "Running",
    "pause": "Paused",
    "resume": "Running",
    "enable": "Enabled",
    "disable": "Disabled",
    "provision": "Provisioned",
    "reconcile": "Reconciled",
}


def listed(items: list) -> dict:
    return {"value": copy.deepcopy(items)}


def find(items: list[dict], value: str) -> dict | None:
    return next((i for i in items if any(str(i.get(k)) == value for k in KEYS)), None)


def reply(target: str, body: dict) -> dict:
    return {
        "status": "completed",
        "output": [
            {
                "type": "message",
                "content": [
                    {"type": "output_text", "text": f"Demo reply from {target}: {body['input']}"}
                ],
            }
        ],
        "usage": {"input_tokens": 12, "output_tokens": 18},
    }


_KINDS = frozenset(kind.path for kind, _ in walk(ACCOUNT_KINDS + PROJECT_KINDS) if kind.path)


class Demo:
    """One copy of the demo estate. Each plugin instance has its own."""

    def __init__(self) -> None:
        self.accounts = {r["name"]: copy.deepcopy(r) for r in (data.SHOP, data.LAB)}
        self.lists = data.account_lists()
        self.budgets = data.budgets()
        self.alerts = copy.deepcopy(data.ALERT_RULES)
        self.diagnostics = copy.deepcopy(data.DIAGNOSTICS)
        self.project = data.project_data()
        self.added = 0
        self.lists["aif-shop"].update(extra.account_extras())
        shop = self.accounts["aif-shop"]["properties"]
        shop["costControlConnections"] = {
            "appInsightsConnectionId": f"{extra.SHOP_ID}/connections/appi"
        }
        self.shared = copy.deepcopy(extra.shared())
        self.exports = extra.exports()

    def respond(self, method: str, url: str, params: dict, body: Any) -> dict | None:
        if PROJECT_MARK in url:
            return self._project(method, url, body)
        if url.startswith(f"https://api.applicationinsights.io/v1/apps/{data.APP_ID}/"):
            return self._telemetry(body["query"])
        if url.startswith(ARM):
            return self._arm(method, url.removeprefix(ARM), body)
        return None

    # ---- management plane ----------------------------------------------

    def _arm(self, method: str, path: str, body: Any) -> dict | None:
        lower = path.lower()
        if lower == data.APPI_ID.lower():
            return {"properties": {"AppId": data.APP_ID}}
        if lower.endswith("/providers/microsoft.costmanagement/query"):
            return self._cost(lower, body)
        if "/providers/microsoft.costmanagement/exports" in lower:
            return self._export(method, lower, path, body)
        if lower.endswith("/providers/microsoft.consumption/pricesheets/default"):
            return extra.price_sheet() if data.SUB in lower else None
        if "/providers/microsoft.consumption/budgets" in lower:
            return self._budget(method, lower, path, body)
        if "/providers/microsoft.insights/metricalerts" in lower:
            return self._alert(method, lower, path, body)
        if COGNITIVE not in lower:
            return self._wider(method, lower, path, body)
        rest = path[lower.index(COGNITIVE) + len(COGNITIVE) :].split("/")
        name, child = rest[0], [unquote(p) for p in rest[1:]]
        if name not in self.accounts:
            return self._wider(method, lower, path, body)
        account = self.accounts[name]
        if not child:
            if method == "PATCH":
                _merge(account, body)
            elif method == "PUT":
                account.update(copy.deepcopy(body))
            elif method == "DELETE":
                return {"deleted": name}
            return copy.deepcopy(account)
        if child[:3] == ["providers", "Microsoft.Insights", "diagnosticSettings"]:
            settings = self.diagnostics.setdefault(name, [])
            if method == "PUT":
                return self._upsert(settings, child[3], body)
            return listed(settings)
        if child[0] == "providers":
            return None  # metrics and other monitor data
        return self._child(method, name, child, body)

    def _child(self, method: str, account: str, child: list[str], body: Any) -> dict | None:
        lists = self.lists[account]
        collection = "/".join(child)
        parent, leaf = "/".join(child[:-1]), child[-1]
        if method == "GET":
            if collection in lists:
                return listed(lists[collection])
            if child[0] == "projects" and len(child) == 2:
                found = find(lists["projects"], f"{account}/{child[1]}")
                return copy.deepcopy(found)
            if (found := find(lists.get(parent, []), leaf)) is not None:
                return copy.deepcopy(found)
            # a real kind of child with nothing in it yet
            return {"value": []} if leaf in _KINDS else None
        if method == "POST":
            return extra.query_answer(collection, body) or self._verb(lists, child, body)
        if child[0] == "testRaiExternalSafetyProvider":
            return {"name": leaf, "status": "Succeeded"}
        items = lists.setdefault(parent, [])
        if parent == "projects":
            leaf = f"{account}/{leaf}"
            if method == "PUT":
                display = body["properties"].get("displayName", child[-1])
                row = data.project_row(account, child[-1], display)
                return self._upsert(items, leaf, row)
        if method == "PUT":
            new = copy.deepcopy(body)
            if parent in ("deployments", "projects"):
                new.setdefault("properties", {})["provisioningState"] = "Succeeded"
            if parent == "raiPolicies":
                new.setdefault("properties", {})["type"] = "UserManaged"
            return self._upsert(items, leaf, new)
        if method == "PATCH":
            found = find(items, leaf)
            if found is None:
                return None
            _merge(found, body)
            return copy.deepcopy(found)
        if method == "DELETE":
            return self._remove(items, leaf)
        return None

    def _verb(self, lists: dict, child: list[str], body: Any) -> dict | None:
        verb, target = child[-1], child[:-1]
        if verb == "addRaiBlocklistItems":
            items = lists.setdefault(f"{'/'.join(target)}/raiBlocklistItems", [])
            for new in body:
                self._upsert(items, new["name"], new)
            return {"added": len(body)}
        if verb == "deleteRaiBlocklistItems":
            items = lists.setdefault(f"{'/'.join(target)}/raiBlocklistItems", [])
            for name in body:
                self._remove(items, name)
            return {"deleted": len(body)}
        if verb == "batchOutboundRules":
            items = lists.setdefault(f"{'/'.join(target)}/outboundRules", [])
            rules = body["properties"].get("outboundRules") or {}
            for name, rule in rules.items():
                self._upsert(items, name, {"properties": rule})
            return {"added": len(rules)}
        found = find(lists.get("/".join(target[:-1]), []), target[-1])
        if found is None or verb not in STATES:
            return None
        properties = found.setdefault("properties", {})
        key = "deploymentState" if target[0] == "deployments" else "state"
        properties[key] = STATES[verb]
        return copy.deepcopy(found)

    def _wider(self, method: str, lower: str, path: str, body: Any) -> dict | None:
        """Cognitive Services paths above one account."""
        if PROVIDER not in lower:
            return None
        before = lower[: lower.index(PROVIDER)]
        parts = [unquote(p) for p in path[lower.index(PROVIDER) + len(PROVIDER) + 1 :].split("/")]
        if not before:
            level = "tenant"
        elif not before.startswith(f"/subscriptions/{data.SUB}"):
            return None
        elif "/resourcegroups/" in before:
            level = "group"
        else:
            level = "sub"
        if parts[0] == "locations":
            if "deletedAccounts" in parts:
                level, parts = "sub", ["deletedAccounts", parts[-1]]
            else:
                level, parts = "location", parts[2:]
        if method == "POST":
            return extra.query_answer(path, body)
        if parts[-1] in ("modelCapacities", "managedComputeCapacities"):
            return listed(extra.capacities())
        if parts[0] == "computeOperations":
            return {"name": parts[-1], "status": "Succeeded"}
        key = f"{level}/{'/'.join(parts)}"
        if method == "GET" and key in self.shared:
            return listed(self.shared[key])
        items = self.shared.setdefault(f"{level}/{'/'.join(parts[:-1])}", [])
        if method == "GET":
            found = find(items, parts[-1])
            if found is not None:
                return copy.deepcopy(found)
            return {"value": []} if parts[-1] == "accountAssociations" else None
        if method == "PUT":
            return self._upsert(items, parts[-1], body)
        if method == "PATCH":
            found = find(items, parts[-1])
            if found is None:
                return None
            _merge(found, body)
            return copy.deepcopy(found)
        if method == "DELETE":
            return self._remove(items, parts[-1])
        return None

    def _cost(self, lower: str, body: Any) -> dict | None:
        dataset = body["dataset"]
        mine = COGNITIVE in str(dataset.get("filter", "")).lower()
        if dataset.get("granularity") == "Daily":
            return data.cost_rows(body) if mine else None
        scope = lower.partition("/providers/microsoft.costmanagement")[0]
        whole_group = scope == data.RG_ID.lower() and dataset["grouping"][0]["name"] == "ResourceId"
        return extra.tag_rows(body) if mine or whole_group else None

    def _export(self, method: str, lower: str, path: str, body: Any) -> dict | None:
        scope, _, rest = lower.partition("/providers/microsoft.costmanagement/exports")
        if scope not in self.exports:
            return None
        items = self.exports[scope]
        parts = [unquote(p) for p in path[-len(rest) :].split("/") if p] if rest else []
        if not parts:
            return listed(items)
        if parts[-1].lower() == "runhistory":
            return extra.run_history()
        if method == "POST":
            return {"started": parts[0]}
        if method == "PUT":
            return self._upsert(items, parts[0], body)
        if method == "DELETE":
            return self._remove(items, parts[0])
        return copy.deepcopy(find(items, parts[0]))

    def _budget(self, method: str, lower: str, path: str, body: Any) -> dict | None:
        scope, _, name = lower.partition("/providers/microsoft.consumption/budgets")
        if not scope.startswith(f"/subscriptions/{data.SUB}"):
            return None
        items = self.budgets.setdefault(scope, [])
        if method == "GET":
            return listed(items)
        leaf = unquote(path.rsplit("/", 1)[1])
        if method == "DELETE":
            return self._remove(items, leaf)
        new = copy.deepcopy(body)
        old = find(items, leaf)
        spent = (old or {}).get("properties", {}).get("currentSpend")
        new["properties"]["currentSpend"] = spent or {"amount": 0, "unit": "EUR"}
        return self._upsert(items, leaf, new)

    def _alert(self, method: str, lower: str, path: str, body: Any) -> dict | None:
        if not lower.startswith(f"/subscriptions/{data.SUB}"):
            return None
        if method == "PUT":
            return self._upsert(self.alerts, unquote(path.rsplit("/", 1)[1]), body)
        return listed(self.alerts)

    @staticmethod
    def _upsert(items: list[dict], name: str, body: dict) -> dict:
        new = {**copy.deepcopy(body), "name": name}
        old = find(items, name)
        if old is None:
            items.append(new)
        else:
            items[items.index(old)] = new
        return copy.deepcopy(new)

    @staticmethod
    def _remove(items: list[dict], value: str, key: str = "") -> dict:
        found = (
            next((i for i in items if str(i.get(key)) == value), None)
            if key
            else find(items, value)
        )
        if found is not None:
            items.remove(found)
        return {"deleted": value}

    # ---- telemetry -------------------------------------------------------

    def _telemetry(self, query: str) -> dict:
        if query.startswith("exceptions"):
            return _table(
                ["parent", "type", "message"],
                [["c1", "TimeoutError", "lookup_order did not answer in 10 s"]]
                if any(r["operation_Id"] in query and r["errors"] for r in data.runs())
                else [],
            )
        if "parent = operation_ParentId, name" in query:
            operation = query.split('operation_Id == "', 1)[1].split('"', 1)[0]
            columns = [
                "timestamp",
                "id",
                "parent",
                "name",
                "duration",
                "success",
                "resultCode",
                "customDimensions",
            ]
            return _table(columns, data.spans(operation))
        runs = data.runs()
        if "by hour = bin(start, 1h)" in query:
            hours: dict[str, list[dict]] = {}
            for run in runs:
                hours.setdefault(run["start"][:13], []).append(run)
            return _records(
                [{"hour": hour, **_totals(found)} for hour, found in sorted(hours.items())]
            )
        if "by agent\n| order by runs desc" in query:
            names = sorted({r["agent"] for r in runs})
            found = [{"agent": n, **_totals([r for r in runs if r["agent"] == n])} for n in names]
            return _records(sorted(found, key=lambda r: -r["runs"]))
        if "| summarize runs = count()" in query:
            return _records([_totals(runs)])
        for name in ("triage", "refunds"):
            if f'agent == "{name}"' in query:
                runs = [r for r in runs if r["agent"] == name]
        if "distinct operation_Id" in query:
            wanted = query.split('operation_Id == "', 1)[1].split('"', 1)[0]
            if wanted != "conv_demo_1042":
                runs = [r for r in runs if wanted in (r["operation_Id"], r["agent"])]
        if "| where errors > 0" in query:
            runs = [r for r in runs if r["errors"]]
        if "| where ms > " in query:
            runs = sorted((r for r in runs if r["ms"] > 10_000), key=lambda r: -r["ms"])
        if "order by tokens desc" in query:
            runs = sorted(runs, key=lambda r: -r["tokens"])
        if "order by errors desc" in query:
            runs = sorted(runs, key=lambda r: -r["errors"])
        return _records(runs)

    # ---- project ---------------------------------------------------------

    def _project(self, method: str, url: str, body: Any) -> dict | None:
        path = url.split("/api/projects/", 1)[1].partition("/")[2]
        path = path.removeprefix("openai/v1/")
        parts = [unquote(p) for p in path.split("/")]
        path = "/".join(parts)
        if method == "STREAM":
            return {"lines": data.log_lines()} if path.endswith(":logstream") else None
        if method == "POST" and parts[-1] == "responses":
            if "protocols" in parts:
                return reply(parts[1], body)
            return reply(body.get("model") or body["agent_reference"]["name"], body)
        if path.endswith("/items:list"):
            scope = body["scope"]
            return listed(
                [
                    {"content": f"{scope} prefers email updates", "kind": "user_profile"},
                    {"content": f"{scope} returned headphones in October", "kind": "chat_summary"},
                ]
            )
        if method == "GET":
            return self._read(path, parts)
        return self._write(method, path, parts, body or {})

    def _read(self, path: str, parts: list[str]) -> dict | None:
        if path in self.project:
            return listed(self.project[path])
        if len(parts) == 2 and parts[0] == "insights":
            found = find(self.project["insights"], parts[1])
            return copy.deepcopy(found)
        # a real collection with nothing in it yet
        children = ("versions", "sessions", "files", "runs", "output_items", "insights")
        return {"value": []} if parts[-1] in (*children, "candidates") else None

    def _new_id(self, prefix: str) -> str:
        self.added += 1
        return f"{prefix}-new-{self.added}"

    def _write(self, method: str, path: str, parts: list[str], body: dict) -> dict | None:
        leaf, _, verb = parts[-1].partition(":")
        if verb:
            return self._action(parts[:-1], leaf, verb, body)
        if method == "DELETE":
            items = self.project.get("/".join(parts[:-1]), [])
            key = "version" if parts[-2] == "versions" else ""
            return self._remove(items, parts[-1], key)
        if method == "PUT":
            items = self.project.setdefault(parts[0], [])
            new = {**copy.deepcopy(body), "id": parts[1]}
            old = find(items, parts[1])
            if old is None:
                items.append(new)
            else:
                items[items.index(old)] = new
            return copy.deepcopy(new)
        if method == "PATCH":
            items = self.project.get("/".join(parts[:-1]), [])
            found = find(items, parts[-1])
            if found is None:
                return None
            found.update(copy.deepcopy(body))
            return copy.deepcopy(found)
        return self._create(path, parts, body)

    def _action(self, head: list[str], leaf: str, verb: str, body: dict) -> dict | None:
        if verb == "run" and head == ["redTeams"]:
            new = {**body, "id": self._new_id("rt"), "status": "queued"}
            self.project["redTeams/runs"].insert(0, new)
            return new
        collection = "/".join(head)
        found = find(self.project.get(collection, []), leaf)
        if found is None:
            return None
        if verb in ("enable", "disable"):
            if collection == "agents":
                found["state"] = f"{verb}d"
            else:
                found["enabled"] = verb == "enable"
        elif verb == "stop":
            found["status"] = "idle"
        elif verb == "cancel":
            found["status"] = "cancelled"
        elif verb == "promote":
            found["promotion"] = {"status": "succeeded"}
        elif verb == "dispatch_async":
            runs = self.project.setdefault(f"{collection}/{leaf}/runs", [])
            runs.insert(0, {"id": self._new_id("rr"), "status": "queued"})
        elif verb not in ("reset", "delete_scope"):
            return None
        return copy.deepcopy(found)

    def _create(self, path: str, parts: list[str], body: dict) -> dict | None:
        if parts[-1] == "cancel":
            found = find(self.project.get("/".join(parts[:-2]), []), parts[-2])
            if found is not None:
                found["status"] = "cancelled"
            return copy.deepcopy(found)
        if parts[0] == "agents" and parts[-1] == "versions":
            return self._version(parts[1], body)
        items = self.project.setdefault(path, [])
        new = copy.deepcopy(body)
        if parts[-1] == "sessions":
            new = {
                "agent_session_id": body.get("agent_session_id") or self._new_id("sess"),
                "status": "creating",
                "version_indicator": body["version_indicator"],
            }
        else:
            new.setdefault("id", self._new_id(parts[-1].rstrip("s")))
            if parts[-1] in ("runs", "data_generation_jobs", "agent_optimization_jobs"):
                new["status"] = "queued"
        items.insert(0, new)
        return copy.deepcopy(new)

    def _version(self, name: str, body: dict) -> dict:
        versions = self.project.setdefault(f"agents/{name}/versions", [])
        number = str(1 + max((int(v["version"]) for v in versions), default=0))
        new = {**copy.deepcopy(body), "name": name, "version": number, "status": "active"}
        versions.insert(0, new)
        latest = {"version": number, "definition": {"kind": body["definition"]["kind"]}}
        found = find(self.project["agents"], name)
        if found is None:
            self.project["agents"].append(
                {"name": name, "state": "enabled", "versions": {"latest": latest}}
            )
        else:
            found["versions"] = {"latest": latest}
        return copy.deepcopy(new)


def _merge(target: dict, change: dict) -> None:
    """Apply a PATCH body."""
    for key, value in change.items():
        if isinstance(value, dict) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        else:
            target[key] = copy.deepcopy(value)


def _totals(runs: list[dict]) -> dict:
    times = sorted(r["ms"] for r in runs) or [0]
    return {
        "runs": len(runs),
        "failed": sum(bool(r["errors"]) for r in runs),
        "p50": times[len(times) // 2],
        "p95": times[min(len(times) - 1, int(len(times) * 0.95))],
        "tokens": sum(r["tokens"] for r in runs),
    }


def _table(columns: list[str], rows: list[list]) -> dict:
    return {
        "tables": [
            {"name": "PrimaryResult", "columns": [{"name": c} for c in columns], "rows": rows}
        ]
    }


def _records(records: list[dict]) -> dict:
    columns = list(records[0]) if records else []
    return _table(columns, [list(r.values()) for r in records])


__all__ = ["RESOURCES", "Demo"]
