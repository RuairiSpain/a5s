# azpane

A keyboard-driven terminal UI for Azure. The core browses tenants, management
groups, subscriptions, resource groups and resources. Plugins add views for
each service. The name is a placeholder. This repository is `a5s`; the package
and command are `azpane`.

It starts read-only. Only the Foundry plugin can change Azure, and only after
you turn on manage mode and confirm the request. Nothing has been tested against
a live tenant yet.

## Quick start

Needs Python 3.11 or later.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e '.[dev]'
for p in plugins/azpane-*; do pip install -e "$p"; done

azpane --demo                    # made-up data, no sign-in
az login && azpane               # your Azure account
azpane --tenant <tenant-id>      # one tenant only
azpane --manage                  # allow Foundry changes, each one confirmed
pytest                           # slow, allow 20 minutes
```

Install only the plugins you want. In PowerShell, replace the loop with
`Get-ChildItem plugins -Directory | ForEach-Object { pip install -e $_.FullName }`.

See the [screen guide](docs/screen-guide.md) for a screenshot walkthrough of
sign-in, hierarchy navigation, and every Foundry account and project screen.

## Keys

| Key | Action |
|---|---|
| Enter | Open the selected item, or send a prompt |
| `Ctrl+R`, `F5` | Run the query in a query editor |
| Esc | Leave a prompt or editor, undo zoom, clear a filter, go back |
| `[`, `]` | Previous or next tab |
| Tab | Next panel |
| `z` | Zoom the focused panel |
| `b` | Show or hide the tree |
| `j`, `k` | Move down or up in a table |
| `/text` | Filter the focused table |
| `m` | Changes that apply to the selected row (Foundry) |
| `:manage` | Turn changes on or off |
| `:plugins`, `:help` | Plugin status, help |
| `r` | Refresh the current view |
| `y` | Copy the resource ID |
| `q` | Quit |

Some resources add copy keys. They are shown above the tabs.
Single-letter keys are off while you type in a query editor.

## Commands

| Command | Opens |
|---|---|
| `:microsoft.web/sites` | Any resource type in scope |
| `:foundry`, `:search`, `:iq`, `:apim`, `:usage` | Foundry, Search, IQ, APIM, token tabs |
| `:vnet`, `:nsg`, `:nic`, `:pip`, `:lb`, `:appgw`, `:firewall`, `:fwpolicy`, `:routes` | Network types |
| `:pe`, `:dns`, `:privatedns`, `:vpn`, `:er`, `:vwan`, `:tm`, `:bastion`, `:natgw`, `:frontdoor` | Network types |
| `:vm`, `:vmss`, `:disk`, `:snapshot`, `:gallery` | Compute types |
| `:st`, `:sql`, `:sqldb`, `:sqlpool`, `:sqlmi`, `:cosmos` | Data services |
| `:acr`, `:aca`, `:acajobs`, `:acaenv`, `:kv` | Containers and Key Vault |
| `:law`, `:appi`, `:actiongroups`, `:alertrules`, `:dcr`, `:workbooks` | Monitor types |
| `:capacity` | Fabric capacities in Azure |

Reports over everything in the selected scope:

| Command | Report |
|---|---|
| `:estate` | Foundry accounts in scope: readiness, spend and what is urgent |
| `:network` | Inventory, address spaces, overlaps, subnets, peerings, open rules, public IPs, private endpoints, unattached items |
| `:compute`, `:containers` | Compute and container overviews |
| `:sql-overview`, `:cosmos-overview`, `:kv-overview`, `:fabric-overview` | Service overviews |
| `:tokens` | Token use across Foundry accounts |
| `:kql` | Resource Graph query editor |
| `:logs` | Log queries on a workspace or Application Insights |
| `:alerts` | Alerts and health |

Tenant services are also entries in the tree:

| Command | Service |
|---|---|
| `:entra` | Entra ID |
| `:entrasearch` | Entra search |
| `:fabric` | Microsoft Fabric |

In the tree, `*` marks an entry that has a plugin.
Panel views hide the tree to make room. Terminals narrower than 90 columns
stack the panels and scroll.
Copy uses the terminal's OSC 52 support. Some terminals do not have it.

## What the plugins show

Every resource also gets **Metrics explorer** and **Monitor** tabs (diagnostic
settings, activity log, alerts, resource health) from `azpane-monitor`.

### Networking (`azpane-network`)

About 40 `Microsoft.Network` types, plus Front Door and CDN profiles. Each has
its child objects and settings. Covers virtual networks, security groups, load
balancing, firewalls, DNS, private link, VPN, ExpressRoute, Virtual WAN,
Network Watcher and more. `:network` reports across subscriptions. Run it at a
management group to cover everything below it.

### Entra ID (`azpane-entra`)

Organisation, users, groups, app registrations, expiring credentials,
enterprise applications, managed identities, agent identities and blueprints,
devices, directory roles and assignments, eligible roles, administrative units,
Conditional Access, named locations, authentication methods, policies, domains,
licences, sign-in and audit logs, risky users, access reviews and deleted users.
Selecting an item shows related items, such as members and owners.

### Compute (`azpane-compute`)

Virtual machines: status, configuration and metrics. Scale sets with instances
and rolling upgrades. Disks, snapshots, images, galleries, availability sets,
proximity placement groups, dedicated hosts and capacity reservations.

### Storage (`azpane-storage`)

Blob containers, folders and blob properties. File shares and folders. Tabs for
capabilities (services, queues, tables, lifecycle, replication, protection),
metrics, network and endpoints. File contents are not downloaded.

### Azure SQL (`azpane-sql`)

Servers, databases, elastic pools and managed instances: configuration,
security, backup, replication, advisors and usage. Management API only. It does
not connect to a database.

### Cosmos DB (`azpane-cosmos`)

Account settings and metrics. For the NoSQL API: databases, containers, index
policy, throughput, server-side code and a query editor. A query returns up to
100 items. Other APIs show management data only.

### Containers (`azpane-containers`)

Registry: repositories, tags, manifests, replications, webhooks, tasks, runs,
tokens and network settings. Container Apps: revisions, replicas, jobs, runs,
environments, configuration and logs from Log Analytics.

### Key Vault (`azpane-keyvault`)

Names, versions, dates and rotation policies for secrets, keys and
certificates. Expiring items. Vault settings. Secret values are never read.
Managed HSM shows management settings only.

### Monitor (`azpane-monitor`)

Log Analytics workspaces with a KQL editor, samples and tables. Application
Insights with reports and a KQL editor. Action groups, alert rules, data
collection, workbooks, web tests and Prometheus workspaces.

### Fabric (`azpane-fabric`)

Workspaces, items, roles, jobs, lakehouse tables, capacities, connections,
gateways, deployment pipelines and admin views. Also a tab on Azure Fabric
capacity resources.

### Foundry (`azpane-foundry`)

| Where | Tab | Contents |
|---|---|---|
| Account | Health | Go-live checks, failing first, with some fixes |
| Account | Cost | Spend, trend, projection, breakdowns, budgets, scheduled exports |
| Account | Controls | Cost controls in dollars or tokens (preview) |
| Account | Prices | Price search and your price sheet |
| Account | Models | Deployments by retirement date, detail, playground |
| Account | Projects | Projects. Enter opens one |
| Account | Guardrails | Content filters, blocklists, Defender, private endpoints |
| Account | Quota, Network, Resources | Quota in use, network and sign-in, connections and models |
| Account | Manage | Every resource type in the management SDK |
| Project | Home | Last 24 hours and what needs attention |
| Project | Agents | Agents, versions, traffic, chat |
| Project | Sessions | Hosted agent sessions, files, live log |
| Project | Traces | Runs and span waterfall from Application Insights |
| Project | Evaluate | Evaluations, results, comparison, continuous rules |
| Project | Automate | Schedules and routines |
| Project | Monitor | Agent insight monitors (preview) |
| Project | Data | Test data generation, datasets, evaluators |
| Project | Safety | Red team scans and failure analyses |
| Project | Optimise | Agent optimisation jobs (preview) |
| Project | Build | Deployments, connections, tools, memory, knowledge, jobs |
| Project | Controls, Manage | Cost controls and project resources |

The Manage tab covers `azure-mgmt-cognitiveservices` 15.1.0b1. Listing and
regenerating account keys are left out. A test compares the catalogue with a
saved list of the SDK operations. See `docs/foundry-design.md`.

### AI Search (`azpane-search`)

Indexes with fields and a query box. Indexers with run history. Data sources,
skillsets, synonym maps and aliases. Service usage, limits and configuration.

### Foundry IQ (`azpane-foundry-iq`)

Knowledge bases with a retrieval box that shows the answer or grounding data,
references and activity. Knowledge sources with sync status and files.
It appears on search services. `:iq` opens it first.

### Token analytics (`azpane-token-analytics`)

Totals, per-deployment tokens, requests and estimated cost, trends, latency,
provisioned utilisation and status codes. Ranges: 24 hours, 7 days, 30 days.
`:tokens` compares up to 100 accounts in the selected scope.

### API Management (`azpane-apim`)

APIs, operations and policies. MCP servers and tools. Products. Backends,
pools and circuit breakers. AI gateway policy coverage. Named values,
subscriptions, fragments, loggers, diagnostics, gateways, version sets,
workspaces, certificates and global policy. Traffic metrics.

## What can cost money or change things

Only the Foundry plugin can change Azure. Everything else is read-only. These
actions send a request that does work:

| Action | When it runs | Effect |
|---|---|---|
| Model playground | Enter | Uses tokens |
| Agent chat | Enter | Uses tokens. The agent's tools run, and may change other systems |
| Knowledge base retrieve | Enter | May use model tokens and search capacity |
| Index query | Enter | Uses search capacity |
| Log query editor | `Ctrl+R` | Runs your query. Some table plans bill queries |
| Application Insights report | Selecting it | Runs a read-only query |
| Container Apps log view | Selecting it | Runs a read-only query on the last 24 hours |
| Cosmos DB query | `Ctrl+R` | Uses request units |

### Manage mode

- A live session starts read-only. Start with `--manage` or type `:manage`.
  Demo mode starts with changes allowed. The top bar shows `MANAGE`.
- Press `m` to see the changes for a panel.
- Before anything is sent you see the request and an `az rest` equivalent.
- To remove something you type its name.
- Changes are sent once and never retried.
- Each change is logged to `~/.local/state/azpane/audit.log` (or under
  `XDG_STATE_HOME`): time, tenant, method, URL and result. Bodies are not
  logged. If the log cannot be written, nothing is sent.
- Manage mode can delete resources and change spend limits. Your Azure roles are
  the real limit. Try it on a test subscription first.

Prompts and queries you type are never retried or sent automatically. Model and
agent calls ask the service not to store the response (`store: false`). A
hosted agent can still keep its own state or logs.

## Roles

Typical roles. Your tenant may differ.

| Feature | Role |
|---|---|
| Hierarchy and management tabs | Reader |
| Metrics | Reader or Monitoring Reader |
| Log queries and container logs | Log Analytics Reader |
| Blob lists | Storage Blob Data Reader |
| File lists | Storage File Data Privileged Reader |
| Cosmos DB queries | Cosmos DB Built-in Data Reader (data plane role) |
| Registry repositories | AcrPull. With ABAC: Repository Reader and Repository Catalog Lister |
| Key Vault names | Key Vault Reader |
| Foundry project tabs and prompts | Foundry User on the project |
| Foundry cost and budgets | Cost Management Reader |
| Foundry changes | A role that allows the change, such as Contributor |
| Search definitions | Search Service Contributor |
| Search queries and retrieval | Search Index Data Reader |
| APIM policies | API Management Service Reader |
| Fabric | A role on each workspace. Admin views need a Fabric administrator |

Data plane lists also need network access to the resource.
AI Search needs role-based access enabled. Key-only services reject the token.

**Entra ID** needs Microsoft Graph read permissions and, for some views, a
directory role or licence. Examples: `User.Read.All`, `Group.Read.All`,
`Application.Read.All`, `Policy.Read.All`, `AuditLog.Read.All`. The Azure CLI
sign-in may not hold all of them. A refused view names the permission it needs.

## API versions

| API | Version |
|---|---|
| Azure Monitor metrics | 2023-10-01. Definitions 2024-02-01 |
| Diagnostic settings | 2021-05-01-preview |
| Network | 2026-05-01. Some types have their own, see `catalogue.py` |
| Compute | 2026-04-01. Disks 2026-03-02. Galleries 2026-03-03 |
| Storage management and Files | 2026-09-01 |
| Azure SQL | 2025-01-01 |
| Cosmos DB management | 2026-05-15 |
| Container Registry | 2026-11-01. Tasks use 2025-03-01-preview |
| Container Apps | 2026-07-01 |
| Key Vault | Management 2026-05-15. Data 2026-04-01 |
| Log Analytics workspaces | 2025-07-01 |
| Microsoft Graph | `v1.0` |
| Fabric | `v1`. Capacity resources 2023-11-01 |
| Cognitive Services management | 2025-06-01. Manage and Controls use 2026-11-15-preview |
| Cost Management query and exports | 2025-03-01 |
| Budgets | 2024-08-01 |
| Price sheet | 2026-06-01 |
| Foundry project data plane | `v1`, with preview headers for some features |
| Azure AI Search data plane | 2026-10-01 |
| API Management | 2024-05-01. MCP uses 2025-09-01-preview |

## Layout

```
src/azpane/
  api.py        plugin contract
  helpers.py    table, settings and browser builders for plugins
  metrics.py    Azure Monitor queries for plugins
  arm.py        resource browsers for plugins
  directory.py  tenant service browsers
  kql.py        query editors and result tables
  redact.py     hides secrets
  plugins.py    entry point loading and allow-list
  app.py        fixed frame and navigation
  widgets.py    draws plugin views and panel layouts
  azure.py      ARM, Resource Graph and data plane client
  backend.py    queries
  discovery.py  builds the hierarchy tree
  demo.py       made-up data
  generic.py    Overview, Tags and JSON tabs
plugins/        one package per plugin
```

## Writing a plugin

```python
from azpane.api import API_VERSION, Panel, PanelsView, Split, Tab
from azpane.helpers import detail, table


class ServiceBusPlugin:
    api_version = API_VERSION
    name = "servicebus"
    resource_types = ("microsoft.servicebus/namespaces",)  # lower case
    aliases = ("sb",)

    def tabs(self, res):
        return [Tab("queues", "Queues")]

    def actions(self, res):
        return []

    async def load(self, tab_id, res, ctx):
        async def queues(_):
            items = await ctx.arm_get_all(f"{res.id}/queues", "2024-01-01")
            return table(items, [("Name", "name")])

        return PanelsView(
            Split(
                [
                    Panel("queues", "Queues", queues),
                    Panel("detail", "Detail", detail, follows="queues", size=2),
                ]
            )
        )
```

Register it in the plugin package:

```toml
[project.entry-points."azpane.plugins"]
servicebus = "azpane_servicebus:ServiceBusPlugin"
```

The packages in `plugins/` are allowed by default. To add another, list every
allowed package in `~/.config/azpane/config.toml` (or set `AZPANE_CONFIG`).
The list replaces the default:

```toml
allowed_plugins = ["azpane-storage", "azpane-servicebus"]
```

- Views: `TableView`, `TreeView`, `TextView`, `LogView`, `StatsView`,
  `BarsView`, `TrendView`, `PanelsView`, `WidgetView`.
- `Panel.follows` names the panel whose selected row feeds this one.
- `Panel.prompt` adds an input box. The panel loads only on Enter.
- `Panel.multiline` adds a query editor. It runs only on `Ctrl+R` or `F5`.
  `fill` sets its text from the followed row. `initial` sets the starting text.
- `PanelsView(hide_tree=False)` keeps the tree visible.
- `scope_commands` adds a `:command` that runs over many resources.
- `tenant_services` adds a tree entry and `:command` for a tenant-wide service.
- `resource_types = ("*",)` adds tabs to every resource.
- A `demo(method, url, params, body)` method supplies demo responses.
- Raise `PluginError` for expected failures.
- `ctx.arm_get_all` reads management APIs. `ctx.graph` runs a Resource Graph
  query. `ctx.request` calls the data planes listed in `azure.py`. A plugin
  cannot add a new token audience.
- `Panel.operations` describes changes. Only `azpane-foundry` may offer them.
- Plugin API version 4. Versions 1 to 3 still load.

## Security

- Plugins run in-process and can use your credential. The allow-list is by
  package name. It does not verify who published the package.
- An allowed package is trusted completely.
- In the core client, management tokens go only to `management.azure.com`.
  Each data plane token goes only to its own hosts. Graph, Fabric, Key Vault
  and registry requests are GET only. Log requests are limited to query paths.
- Key Vault requests are limited to listing paths and rotation policies. The
  paths that return secret values are refused.
- Registry access exchanges your token for a short-lived registry token. It
  asks only to list repositories or read repository metadata.
- Storage and Cosmos DB data requests use the Azure SDKs.
- Only GET requests are retried.
- Changes go through a second allow-list in the core, `writes.py`, which
  checks method, host and path. It refuses key and credential operations.
- The plugins never ask Azure to list keys or connection secrets.
- Secret-looking fields and policy values are hidden before display. This is
  pattern matching and can miss a secret. Take care when sharing your screen.
- Query results, log lines, documents, search results and model replies are
  shown as returned. They can contain sensitive data.
- The core strips control characters from text it draws. `WidgetView` plugins
  must do this themselves.

## Limits

- Tested with mocks and demo data only, not against a live tenant. Expect
  fixes where a real response differs from the expected shape.
- Not every API path was checked against current reference documentation.
  Check diagnostic settings, alerts, resource health, virtual machine child
  paths, and many Graph and Fabric paths first.
- Outside Foundry, no create, edit, delete, run or deploy operations.
- No plugins yet for Azure Machine Learning, Bot Service, AKS, App Service,
  Functions, Service Bus, Event Hubs or governance.
- Networking: no effective routes, effective security rules, backend health or
  BGP peer status. Compute: no boot diagnostics.
- No T-SQL, PromQL, secret values, Managed HSM data or file downloads.
- Cosmos DB queries cover the NoSQL API only.
- NFS file shares cannot be listed.
- Container Apps logs need a Log Analytics destination.
- Foundry: no voice or realtime, file upload or download, hosted agent code
  upload, Microsoft 365 publishing, telephony or evaluator authoring.
- Cost controls, some Manage resources and several agent features use preview
  APIs. The request shape for a cost control with more than one filter is
  unverified.
- API Management: no users view.
- Agent chat is one message with no conversation history.
- Hosted agents that do not use the Responses protocol cannot be chatted to.
- Most lists stop at a fixed size. A note says when more exist.
- Azure public cloud only. Sign-in is through the Azure CLI.
- Resource Graph can lag behind recent changes.
- Resource-group Resource Graph queries support a single source table; joins,
  unions, and query bindings require a broader scope. Demo Graph reports require
  subscription scope because their canned results cannot apply group filters.
