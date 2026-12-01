# Foundry plugin design

## Goal

A developer or a go-live SRE can answer these questions without leaving the terminal,
and act on the answer.

1. Is my estate healthy, and what needs attention?
2. Why did this agent run fail or run slowly?
3. Is quality holding, and what should I change?
4. Is this account ready for production?
5. What is it costing, and will it break the budget?

## Journeys

| Journey | Path |
|---|---|
| Morning check | `:estate`, open an account, Health, Enter on a failing check |
| Incident | Project Home, failing run, Traces, span waterfall, span detail |
| Hosted agent bug | Sessions, pick a session, live log, stop or restart |
| Quality drop | Monitor, insight, proposed fix, new agent version, evaluate, shift traffic |
| Release gate | Evaluate, run on the new version, compare with baseline, continuous rule |
| Go-live | Account Health scorecard, fix each failing check |
| Cost | Account Cost, trend and projection, budget and alerts |

## Screens

Account: Health, Cost, Controls, Prices, Models, Projects, Guardrails, Quota,
Network, Resources, Manage.

Project: Home, Agents, Sessions, Traces, Evaluate, Automate, Monitor, Data, Safety,
Optimise, Build, Controls, Manage.

Scope command: `:estate`.

Every list has a detail panel. Problems sort first. Status has a symbol and a colour,
so colour is never the only signal. Panel borders show the keys that work there.

## Changes

Foundry can make changes. Every other plugin stays read-only.

- Live sessions start read-only. `--manage` or `:manage` allows changes.
  Demo mode starts with changes allowed. The top bar shows MANAGE.
- A plugin cannot send a change. It describes one: key, form fields and the request.
- The core shows the exact request and an `az rest` equivalent, then asks.
- Every delete needs the resource name typed.
- The core checks method, host and path against its own allow-list.
  Only the `azpane-foundry` package may offer changes.
- Key listing, credential reading and key regeneration are never allowed.
- Changes are sent once. They are never retried.
- Each change is written to a local audit log: time, tenant, method, URL and
  result. Bodies are not logged. If the log cannot be written, nothing is sent.

## SDK coverage

The Manage tab is drawn from `catalogue.py`, which describes
`azure-mgmt-cognitiveservices` 15.1.0b1. A test compares it with
`tests/data/cognitiveservices-15.1.0b1.txt`.

- Every write operation in the SDK is allowed, except the key operations. This
  includes changing the account itself.
- `accounts_list_keys` and `accounts_regenerate_key` are excluded.
- Requests use API version 2026-11-15-preview.
- Cost controls are preview. They are covered here although the Microsoft Learn
  how-to says the management SDKs do not include them.

## Signals

| Signal | Source |
|---|---|
| Runs, latency, errors, tokens, traces | Application Insights linked to the project |
| Session logs | Session log stream |
| Quality | Evaluation runs, continuous rules, insight monitors |
| Cost and budgets | Cost Management and Consumption APIs |
| Readiness | Resource Manager settings, quota, model catalogue |

## Limits

- Preview APIs are labelled preview. Agent insights is preview in Microsoft's guide.
- The cost projection is a straight line from this month's daily cost. It is not an
  Azure forecast.
- Not covered: file upload and download, hosted agent code upload, Microsoft 365
  publishing, telephony management and evaluator authoring.
- API shapes come from the `azure-ai-projects` 2.11.0 SDK and Microsoft Learn.
  They have not been run against a live tenant.
