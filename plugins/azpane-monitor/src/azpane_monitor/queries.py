"""Sample and report queries. All of them only read data."""

from __future__ import annotations

# Log Analytics workspace
WORKSPACE = (
    (
        "Data ingested by table",
        "Usage\n| where TimeGenerated > ago(7d)\n"
        "| summarize GB = round(sum(Quantity) / 1024, 3) by DataType\n| order by GB desc",
    ),
    (
        "Agent heartbeats",
        "Heartbeat\n| where TimeGenerated > ago(1h)\n"
        "| summarize LastSeen = max(TimeGenerated) by Computer, OSType\n| order by LastSeen asc",
    ),
    (
        "Failed control plane operations",
        "AzureActivity\n| where TimeGenerated > ago(24h) and ActivityStatusValue =~ 'Failure'\n"
        "| project TimeGenerated, OperationNameValue, ResourceGroup, Caller\n"
        "| order by TimeGenerated desc\n| take 200",
    ),
    (
        "Azure diagnostics errors",
        "AzureDiagnostics\n| where TimeGenerated > ago(24h) and Level =~ 'Error'\n| take 200",
    ),
    (
        "Search every table",
        "search 'error'\n| where TimeGenerated > ago(1h)\n| take 100",
    ),
)

# Application Insights component (classic table names)
APPLICATION = (
    (
        "Requests by operation",
        "requests\n| where timestamp > ago(24h)\n"
        "| summarize total = sum(itemCount), failed = sumif(itemCount, success == false),\n"
        "    p95 = round(percentile(duration, 95), 1) by operation_Name\n| order by total desc",
    ),
    (
        "Failed requests",
        "requests\n| where timestamp > ago(24h) and success == false\n"
        "| project timestamp, name, resultCode, duration, operation_Id\n"
        "| order by timestamp desc\n| take 200",
    ),
    (
        "Exceptions",
        "exceptions\n| where timestamp > ago(24h)\n"
        "| summarize total = sum(itemCount), last = max(timestamp) by type, outerMessage\n"
        "| order by total desc",
    ),
    (
        "Dependencies",
        "dependencies\n| where timestamp > ago(24h)\n"
        "| summarize total = sum(itemCount), failed = sumif(itemCount, success == false),\n"
        "    p95 = round(percentile(duration, 95), 1) by type, target\n| order by total desc",
    ),
    (
        "Availability tests",
        "availabilityResults\n| where timestamp > ago(24h)\n"
        "| summarize runs = count(), failed = countif(tostring(success) in ('0', 'False'))\n"
        "    by name, location",
    ),
    (
        "Page views",
        "pageViews\n| where timestamp > ago(24h)\n"
        "| summarize views = sum(itemCount) by name\n| order by views desc",
    ),
    (
        "Recent traces",
        "traces\n| where timestamp > ago(1h)\n"
        "| project timestamp, severityLevel, message, operation_Id\n"
        "| order by timestamp desc\n| take 200",
    ),
    (
        "Generative AI calls",
        "dependencies\n| where timestamp > ago(24h)\n"
        "| extend model = tostring(customDimensions['gen_ai.request.model'])\n"
        "| where isnotempty(model)\n"
        "| summarize calls = sum(itemCount),\n"
        "    input = sum(tolong(customDimensions['gen_ai.usage.input_tokens'])),\n"
        "    output = sum(tolong(customDimensions['gen_ai.usage.output_tokens'])) by model",
    ),
)

# Azure Resource Graph
GRAPH = (
    (
        "Resources by type",
        "resources\n| summarize count_ = count() by type\n| order by count_ desc",
    ),
    (
        "Resources by location",
        "resources\n| summarize count_ = count() by location\n| order by count_ desc",
    ),
    (
        "Untagged resources",
        "resources\n| where isnull(tags) or tostring(tags) == '{}'\n"
        "| project id, name, type, resourceGroup\n| order by id asc",
    ),
    (
        "Public network access enabled",
        "resources\n| where tostring(properties.publicNetworkAccess) =~ 'Enabled'\n"
        "| project id, name, type, resourceGroup\n| order by id asc",
    ),
    (
        "Role assignments",
        "authorizationresources\n"
        "| where type =~ 'microsoft.authorization/roleassignments'\n"
        "| project id, principalType = tostring(properties.principalType),\n"
        "    principalId = tostring(properties.principalId),\n"
        "    scope = tostring(properties.scope)\n| order by id asc",
    ),
    (
        "Recent resource changes",
        "resourcechanges\n"
        "| extend at = todatetime(properties.changeAttributes.timestamp)\n"
        "| where at > ago(1d)\n"
        "| project at, change = tostring(properties.changeType),\n"
        "    target = tostring(properties.targetResourceId), id\n| order by at desc",
    ),
)

ALERT_REPORTS = (
    (
        "Alerts fired",
        "alertsmanagementresources\n| where type =~ 'microsoft.alertsmanagement/alerts'\n"
        "| extend e = properties.essentials\n"
        "| where todatetime(e.startDateTime) > ago(7d)\n"
        "| project name, severity = tostring(e.severity),\n"
        "    condition = tostring(e.monitorCondition), state = tostring(e.alertState),\n"
        "    started = tostring(e.startDateTime), target = tostring(e.targetResourceName), id\n"
        "| order by started desc",
    ),
    (
        "Alert rules",
        "resources\n| where type in~ ('microsoft.insights/metricalerts',\n"
        "    'microsoft.insights/scheduledqueryrules',\n"
        "    'microsoft.insights/activitylogalerts',\n"
        "    'microsoft.alertsmanagement/smartdetectoralertrules')\n"
        "| project name, type, enabled = tostring(properties.enabled), resourceGroup, id\n"
        "| order by id asc",
    ),
    (
        "Action groups",
        "resources\n| where type =~ 'microsoft.insights/actiongroups'\n"
        "| project name, enabled = tostring(properties.enabled), resourceGroup, id\n"
        "| order by id asc",
    ),
    (
        "Unavailable resources",
        "healthresources\n"
        "| where type =~ 'microsoft.resourcehealth/availabilitystatuses'\n"
        "| where tostring(properties.availabilityState) != 'Available'\n"
        "| project target = tostring(properties.targetResourceId),\n"
        "    state = tostring(properties.availabilityState),\n"
        "    reason = tostring(properties.reasonType), id\n| order by id asc",
    ),
    (
        "Service health events",
        "servicehealthresources\n| where type =~ 'microsoft.resourcehealth/events'\n"
        "| where tostring(properties.Status) =~ 'Active'\n"
        "| project title = tostring(properties.Title), kind = tostring(properties.EventType),\n"
        "    since = tostring(properties.ImpactStartTime), id\n| order by id asc",
    ),
    (
        "Advisor recommendations",
        "advisorresources\n| where type =~ 'microsoft.advisor/recommendations'\n"
        "| project category = tostring(properties.category),\n"
        "    impact = tostring(properties.impact),\n"
        "    problem = tostring(properties.shortDescription.problem),\n"
        "    target = tostring(properties.impactedValue), id\n| order by id asc",
    ),
)
