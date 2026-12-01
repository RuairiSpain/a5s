# Navigation and Foundry screen guide

These 43 screenshots were captured from the running Textual UI at 160 columns
by 48 rows on 1 December 2026. They use built-in demo data and all bundled
plugins. Expand a screenshot or open its SVG for a full-size, searchable image.

**Capture scope:** the sign-in failure was simulated at the credential boundary;
the other screens use `azpane --demo` behavior. No live tenant, browser sign-in,
model prompt, agent tool, or Azure change was executed. The change dialogs were
cancelled before Apply. This is a UI walkthrough, not live-service validation.

## Shared actions, mentioned once

| Action | Use |
|---|---|
| Arrows or `j` / `k`; Enter | Select a table row; open it when it has a drill-down. Selecting a row also updates panels that follow it. |
| Tree arrows; Enter | Expand/collapse hierarchy branches; select the scope to browse. The top bar identifies the active scope. |
| `[` / `]`; Tab | Change resource tab; move between panels. |
| `/text`; Esc | Filter the focused table; leave input, undo zoom, clear a filter, or return to the preceding view. |
| `b`; `z` | Toggle the hierarchy tree; zoom the focused panel. Wide tables can otherwise clip columns. |
| `r`; `y`; `q` | Refresh the current view; copy a resource ID when available; quit. |
| `:` | Open the command bar. `:help`, `:commands`, and `:plugins` show help, registered commands, and plugin status. |
| Prompt Enter; editor `Ctrl+R` / `F5` | Explicitly submit text or run an editor query. Merely selecting a prompt panel does not submit it. |
| `:manage`; `m` | Allow/stop Foundry changes; show operations for the focused panel and selected row. Available operation keys appear on its border. |

Live mode starts read-only; demo mode starts with `MANAGE` enabled. Supported
creation, editing, and deletion are exposed through the same contextual menu,
not repeated below. Changes require request review; deletion also requires
typing the resource name. Prompts can incur charges, and agent tools can act
outside Azure even without manage mode.

## Sign-in and hierarchy

### 1. Sign-in required

There is **no built-in Login form**. A signed-out launch shows "Not signed in"
and an error notification. Run `az login` outside the app, then retry tenant
discovery or relaunch `azpane`; `--tenant <id>` restricts discovery to one tenant.

<details><summary>Screenshot: signed-out state</summary>

![Signed-out state with the az login notification](screenshots/01-sign-in.svg)

</details>

### 2. Tenants

The Azure tree lists accessible tenants. The first loads automatically;
expanding another loads its hierarchy on demand. Selecting a tenant lists its
top-level management groups or directly accessible subscriptions. Tenant-service
entries marked `*` open Entra or Fabric plugins.

<details><summary>Screenshot: tenant navigation</summary>

![Contoso and Fabrikam tenants in the hierarchy](screenshots/02-tenants.svg)

</details>

### 3. Root management group

Shows the immediate child management groups, with Kind and Name columns.
Choose a child to descend without mixing resources from unrelated branches.

<details><summary>Screenshot: root management group</summary>

![Contoso Root with Platform and Landing Zones](screenshots/03-management-groups.svg)

</details>

### 4. Management-group subscriptions

Shows subscriptions beneath the selected management group. This level is also
a useful starting scope for reports covering its descendant subscriptions,
such as `:estate`.

<details><summary>Screenshot: management-group subscriptions</summary>

![Landing Zones and Apps Production](screenshots/04-management-group-subscriptions.svg)

</details>

### 5. Subscription

The main table groups resources by type and count; Plugin indicates specialized
support. The tree exposes resource groups. Choose a type for its resource list,
or a group for a narrower inventory.

<details><summary>Screenshot: subscription resource types</summary>

![Apps Production resource types, counts, and plugin support](screenshots/05-subscription.svg)

</details>

### 6. Resource group

Lists resources with type, location, and resource group. Expanding the group
adds service-type shortcuts with counts. Type commands and scope reports now
retain this selected resource-group boundary.

Resource Graph reports filter before aggregation. Group-scoped joins, unions,
and query bindings are refused rather than silently broadened. Demo Graph
reports require a subscription scope because their canned results cannot apply
group filters.

<details><summary>Screenshot: resource-group inventory</summary>

![Resources and service branches in rg-ai](screenshots/06-resource-group.svg)

</details>

### 7. Foundry account list

`:foundry` (or `:ai`) filters the current scope to Cognitive Services accounts.
Opening `aif-shop` enters the account tabs below; this command does not create
or deploy anything.

<details><summary>Screenshot: Foundry accounts</summary>

![Foundry account inventory in rg-ai](screenshots/07-foundry-resources.svg)

</details>

### 8. Foundry estate

`:estate` combines readiness, month-to-date spend, projected spend, and urgent
issues across accounts in scope. Opening an account leads to Health; opening a
Cost drivers meter leads to the full Cost/budgets screen.

<details><summary>Screenshots: estate and repaired cost drill-down</summary>

![Foundry estate, urgent accounts, and cost drivers](screenshots/08-foundry-estate.svg)

![Cost and budgets opened from an estate meter](screenshots/estate-cost-drilldown.svg)

</details>

## Foundry account

### Health

A go-live scorecard sorts failing checks first and explains the selected issue.
`Fix` offers a targeted remedy where implemented, including network,
authentication, diagnostics, alerts, budgets, or spend controls.

<details><summary>Screenshot: Health</summary>

![Account readiness checks and explanation](screenshots/account-health.svg)

</details>

### Cost

Combines spend totals, daily trend, straight-line projection, budgets, and
breakdowns by meter, deployment, project, or agent. Budget controls include
amount and alert thresholds; the projection is not an Azure forecast.

<details><summary>Screenshot: Cost</summary>

![Account spend, budgets, trends, and breakdown selector](screenshots/account-cost.svg)

</details>

### Controls

Explains preview dollar/token limits, sharing, enforcement, and validity dates.
Configure the usage-data connection with **Set usage data**. Unlike a budget
notification, a configured blocking control can enforce a limit.

<details><summary>Screenshot: Controls</summary>

![Cost controls, usage-data setup, and enforcement explanation](screenshots/account-controls.svg)

</details>

### Prices

Search the subscription price sheet by meter words, then inspect scheduled
exports and their run history. **Run now** triggers an export rather than a
model request.

<details><summary>Screenshot: Prices</summary>

![Price search and scheduled export history](screenshots/account-prices.svg)

</details>

### Models

Deployments sort by retirement date, with model version, capacity, and definition.
Deployment operations configure SKU, content-filter policy, capacity, and version
upgrade behavior. The Playground submits a prompt to the selected deployment
and uses tokens.

<details><summary>Screenshot: Models</summary>

![Deployments, selected definition, and model playground](screenshots/account-models.svg)

</details>

### Projects

Lists project display names, default-project status, and provisioning state.
Opening a project leads to a screen picker containing the project views below.

<details><summary>Screenshots: Projects and project screen picker</summary>

![Account projects and selected project detail](screenshots/account-projects.svg)

![Project screen picker](screenshots/project-menu.svg)

</details>

### Guardrails

Displays content-filter policies and their filters alongside blocklists and
terms. Policy setup includes severity and blocking behavior; blocklist actions
include adding and removing individual terms.

<details><summary>Screenshot: Guardrails</summary>

![Content-filter policies, blocklists, and terms](screenshots/account-guardrails.svg)

</details>

### Quota

Shows regional usage against limits. Use it to identify exhausted capacity;
this screen does not request quota increases.

<details><summary>Screenshot: Quota</summary>

![Regional quota usage and limits](screenshots/account-quota.svg)

</details>

### Network

Pairs account networking/sign-in settings with private-endpoint connections.
Dedicated operations change public access, key authentication, and IP rules.

<details><summary>Screenshot: Network</summary>

![Account network settings and private endpoints](screenshots/account-network.svg)

</details>

### Resources

A capability browser for connections, capability hosts, available models, and
Defender for AI settings. Category selection drives the item list and definition.

<details><summary>Screenshot: Resources</summary>

![Account capabilities, resources, and definitions](screenshots/account-resources.svg)

</details>

### Manage

A broader management catalogue exposes resource kinds, definitions, and
kind-specific lifecycle operations. Read-only tools include capacity queries;
edit their request in the Tool request editor before running it. JSON changes
still pass through the common confirmation flow. Key-reading/regeneration
operations are excluded.

<details><summary>Screenshot: account Manage</summary>

![Management catalogue, read-only tools, and request editor](screenshots/account-manage.svg)

</details>

### Tokens

Added by `azpane-token-analytics`: time ranges, per-deployment token/request
totals, estimated cost, latency, utilisation, and response-code views.
Change the time range and deployment to drive the linked charts.

<details><summary>Screenshot: Tokens</summary>

![Token analytics with range and deployment selection](screenshots/account-tokens.svg)

</details>

## Foundry project

Reach these through **Account > Projects > project > screen**, as captured
here, or open a project resource directly to get equivalent tabs.

### Home

The last-24-hours dashboard combines success, latency, tokens, agent summaries,
and a prioritized Needs attention list. Open an issue to reach its investigation
view, such as traces, sessions, or insight monitors.

<details><summary>Screenshot: project Home</summary>

![Project health dashboard and attention items](screenshots/project-home.svg)

</details>

### Agents

Shows agents, versions, definitions, and current traffic allocation. Add prompt
or hosted agents, create versions, split traffic, toggle availability, or start
a hosted session. The chat box sends one message without conversation history;
hosted-agent chat requires the Responses protocol.

<details><summary>Screenshot: Agents</summary>

![Agent inventory, versions, definition, and chat prompt](screenshots/project-agents.svg)

</details>

### Sessions

Select a hosted agent to inspect sessions, file metadata, and the live log.
Session-specific actions include **Stop**. File download is not implemented.

<details><summary>Screenshot: Sessions</summary>

![Hosted sessions, files, and live log](screenshots/project-sessions.svg)

</details>

### Traces

Presets show recent, failed, slow, or high-token runs; selection reveals a span
waterfall and span details. Find by trace/conversation/response ID or agent.
Turn a trace into an evaluation run or generated test data.

<details><summary>Screenshot: Traces</summary>

![Trace presets, runs, waterfall, and span detail](screenshots/project-traces.svg)

</details>

### Evaluate

Evaluations link to runs, recent-run comparisons, failure-first results, and
failure explanations. Run against an agent or traces, rerun a baseline, group
failures, or configure continuous/scheduled evaluation. Evaluation and generation
operations can use model tokens.

<details><summary>Screenshot: Evaluate</summary>

![Evaluations, runs, comparison, and failed test results](screenshots/project-evaluate.svg)

</details>

### Automate

Shows continuous evaluation rules, schedules, routines, and their run histories.
This is the operational view for toggling automation and running a routine now;
evaluation schedule creation is covered on Evaluate.

<details><summary>Screenshot: Automate</summary>

![Evaluation rules, schedules, routines, and execution history](screenshots/project-automate.svg)

</details>

### Monitor

Preview agent insight monitors link analysis runs to severity-ranked insights,
proposed fixes, and affected traces. Run/reset a monitor; resolve, ignore, or
reopen an insight. Proposed fixes are explanations, not automatically applied
agent changes.

<details><summary>Screenshot: project Monitor</summary>

![Insight monitors, analysis runs, recommendations, and affected traces](screenshots/project-monitor.svg)

</details>

### Data

Tracks test-data generation jobs, datasets, versions, and the evaluator
catalogue. Generate a dataset and inspect job output/version metadata;
evaluator authoring is not implemented.

<details><summary>Screenshot: Data</summary>

![Generation jobs, datasets, versions, and evaluators](screenshots/project-data.svg)

</details>

### Safety

Preview red-team scans sit beside failure/agent analyses and grouped
suggestions. **New scan** selects risk categories, attack strategies, and a
target model; running it sends adversarial prompts and uses tokens.

<details><summary>Screenshot: Safety</summary>

![Red-team scans and failure-analysis groups](screenshots/project-safety.svg)

</details>

### Optimise

Preview optimisation jobs rank candidate definitions and their scores.
**Promote** turns a chosen candidate into an agent version.

<details><summary>Screenshot: Optimise</summary>

![Optimisation jobs, ranked candidates, and candidate details](screenshots/project-optimise.svg)

</details>

### Build

Browses deployments, connections, toolboxes, skills, memory stores, indexes,
files, vector stores, custom models, fine-tuning jobs, and batches.
Memory-specific actions search by scope or forget a scope; memory-store
creation and supported job cancellation are also available. This is not a
hosted-code upload screen.

<details><summary>Screenshot: Build</summary>

![Project build categories, items, definitions, and scoped memories](screenshots/project-build.svg)

</details>

### Controls

Reuses the account control editor, restricted to controls relevant to this
project. The explanation identifies whether limits are shared or per agent;
there are no additional interaction keys.

<details><summary>Screenshot: project Controls</summary>

![Project-specific cost controls and explanation](screenshots/project-controls.svg)

</details>

### Manage

Reuses the management-catalogue interaction for project-scoped resources,
including their JSON definitions and applicable lifecycle operations. The
account-level read-only Tools area is not present.

<details><summary>Screenshot: project Manage</summary>

![Project management catalogue and definitions](screenshots/project-manage.svg)

</details>

## Common resource tabs

These appear on Foundry resources too. They are documented once rather than
repeated for both accounts and projects.

### Overview

Resource identity, type, location, subscription, and properties in a key/value
table. No additional actions.

<details><summary>Screenshot: Overview</summary>

![Generic resource overview](screenshots/shared-overview.svg)

</details>

### Tags

Read-only tag names and values. This is not a tag editor.

<details><summary>Screenshot: Tags</summary>

![Resource tags](screenshots/shared-tags.svg)

</details>

### JSON

The resource definition with secret-looking fields redacted. This is not an
export of credentials and should still be treated as potentially sensitive.

<details><summary>Screenshot: JSON</summary>

![Redacted resource JSON](screenshots/shared-json.svg)

</details>

### Metrics explorer

Added by `azpane-monitor`: select an available metric definition to draw its
trend. This differs from the Foundry-specific Tokens dashboard.

<details><summary>Screenshot: Metrics explorer</summary>

![Metric definitions and selected trend](screenshots/shared-metrics-explorer.svg)

</details>

### Monitor

Also added by `azpane-monitor`: browse diagnostic settings, activity log,
alerts, and resource health. This is Azure resource monitoring, not the
project's agent insight Monitor screen.

<details><summary>Screenshot: resource Monitor</summary>

![Resource monitoring categories and details](screenshots/shared-monitor.svg)

</details>

## Change screens

These dialogs are shared by all Foundry write operations. The example changes
a model deployment; nothing was applied during capture.

### Operation menu

Lists only operations applicable to the focused panel/row. Choose an entry
with its letter or selection; a read-only session displays a warning.

<details><summary>Screenshot: operation menu</summary>

![Deployment operation menu](screenshots/change-menu.svg)

</details>

### Form

Collects typed fields, choices, and optional values; invalid input is reported
in the dialog. **Review / Ctrl+S** advances without sending the change.

<details><summary>Screenshot: edit form</summary>

![Deployment edit form with version, capacity, and policy](screenshots/change-form.svg)

</details>

### Request confirmation

Shows method, URL, query parameters, and redacted request body.
Here `y` copies the `az rest` equivalent rather than a resource ID.
**Back** returns to the form; **Apply** is the explicit send action. A delete
additionally disables Apply until its typed-name confirmation matches.

<details><summary>Screenshot: request review</summary>

![Exact request preview and confirmation controls](screenshots/change-confirmation.svg)

</details>
