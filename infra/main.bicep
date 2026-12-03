// SharePoint Manager: scanner infrastructure (resource-group scope).
//
// Creates: user-assigned managed identity, storage account (shared key off), Log Analytics
// workspace + custom tables (from schemas/tables.json), workspace-based Application Insights
// (local auth off), DCR kind Direct (no DCE), Flex Consumption plan + Function App, Azure RBAC
// for the identity, and an optional "Scanner unhealthy" alert.
//
// Not created here, on purpose:
//   - the CanNotDelete lock on the resource group (manual step, see docs/deployment.md)
//   - Microsoft Graph / SharePoint app roles (infra/grant-permissions.ps1, Entra, four-eyes)
//   - the dashboard's app registration and its app roles (Entra, docs/deployment.md "Dashboard"); the web app
//     itself is modules/dashboard.bicep, deployed when dashboardClientId is set
//   - Logic App, Key Vault and the other alert rules (later)
//
// No secrets, keys or connection strings. The App Insights connection string is not a secret:
// with DisableLocalAuth=true, ingestion needs an Entra token from the identity.

targetScope = 'resourceGroup'

// ---------------------------------------------------------------------------------------------
// Parameters
// ---------------------------------------------------------------------------------------------

@description('Azure region. Flex Consumption must be available there. Defaults to the resource group\'s region.')
param location string = resourceGroup().location

@description('Short prefix for resource names. Lowercase letters and digits.')
@minLength(2)
@maxLength(8)
param namePrefix string = 'spm'

@description('Your organisation\'s name, sent in the User-Agent as NONISV|name|SharePointManager/version, as Microsoft asks of apps that read SharePoint unattended. Letters, digits, spaces and . & _ -.')
@minLength(1)
@maxLength(64)
param organisation string

@description('SharePoint tenant host without scheme, e.g. contoso.sharepoint.com. SharePoint REST calls go only to this host.')
@minLength(5)
param tenantHost string

@description('Comma-separated links to the sites to scan; any link inside a site means the whole site, subsites included. PILOT: 3-5 sites. Empty is refused by the scanner unless scanAllSites is true.')
param siteAllowlist string = ''

@description('true = scan EVERY site in the tenant (after the pilot). Must be set deliberately: with false, an empty siteAllowlist stops the scanner instead of widening its scope.')
param scanAllSites bool = false

@description('Comma-separated links to sites that are never scanned (the whole site, subsites included).')
param siteExclude string = ''

@description('Tenant storage quota in bytes, copied from SharePoint admin center > Storage (decision D7). A string because the value can exceed 32 bits. "0" = unknown.')
param tenantQuotaBytes string = '0'

@description('ISO date (yyyy-MM-dd) the quota value was copied. Empty = never confirmed.')
param tenantQuotaConfirmed string = ''

@description('Run the pilot validation probes in the daily run and log them in SPM_RunLog_CL.Probes.')
param pilotProbes bool = true

@description('Approved exceptions (check C4): path of the JSON file, relative to the function app root, that your build copies into the package. Empty = no exceptions. See schemas/settings.md.')
param exceptionsFile string = ''

@description('NCRONTAB schedule (UTC) of the hourly timer, read by the scanner as %SPM_HOURLY_SCHEDULE%. Catch-up mode for the first full baseline: \'0 */15 * * * *\'. Flex has no time zone setting (WEBSITE_TIME_ZONE and TZ are unsupported).')
param hourlySchedule string = '0 5 * * * *'

@description('NCRONTAB schedule (UTC) of the daily timer, read by the scanner as %SPM_DAILY_SCHEDULE%.')
param dailySchedule string = '0 30 2 * * *'

@description('Extra non-secret scanner settings from schemas/settings.md (e.g. {"SPM_RU_PER_MINUTE": "300"}). Only SPM_* keys are applied; settings set by this template always win. Never put secrets here.')
param extraAppSettings object = {}

@description('Daily ingestion cap for the workspace in GB (R13). -1 = no cap.')
param dailyQuotaGb int = 2

@description('Email address (shared mailbox) for the "Scanner unhealthy" alert. Empty = no action group and no alert rule.')
param alertEmail string = ''

@description('Resource id of a Log Analytics workspace that receives this subscription\'s activity log (AzureActivity), for example the SIEM\'s. Set: the "identity change" alert counts the writes every 15 minutes and sends one email for a whole deployment, reading only that table and this subscription\'s rows. Empty: an activity-log alert, one email per write (a deployment sends several).')
param activityLogWorkspaceId string = ''

@description('With activityLogWorkspaceId set: also grant the alert\'s identity its read access on that workspace. Needs User Access Administrator or Owner on the workspace\'s resource group. Once granted, false lets someone without rights there deploy; the existing grant stays.')
param grantActivityLogReader bool = true

@description('Client (application) id of the dashboard\'s app registration (docs/deployment.md, "Dashboard"). Set: deploys the read-only dashboard web app (modules/dashboard.bicep). Empty: no dashboard.')
param dashboardClientId string = ''

@description('The dashboard\'s own address, a custom domain such as dashboard.contoso.com (host name only). Set: requests to the azurewebsites.net name are redirected there. The domain, its certificate and the sign-in redirect URI are added outside this template (docs/deployment.md, "Dashboard"). Empty: no redirect.')
param dashboardHost string = ''

@description('Client id of the separate operator app registration for the v0.3 actions (docs/deployment.md, "Operator actions"). Set: the dashboard can move flagged files to the recycle bin, and the action log gets its own data collection rule. Needs dashboardHost. Empty: the dashboard stays read-only.')
param operatorClientId string = ''

@description('Client ID for the optional delegated SharePoint archive sync app (docs/deployment.md, "Keep the archive inventory current"). Needs dashboardHost and a dashboard package built with SPM_PACKAGE_ARCHIVE_SYNC=1; without them the dashboard starts with the sync off. Empty disables the dashboard sync.')
param archiveSyncClientId string = ''

@description('Flex Consumption maximum instance count. The documented minimum is 1. The scanner is timer-only and serialises its runs with its own Table Storage lease (spmlease); timer triggers also use the host blob lease. 1 is enough.')
@minValue(1)
@maxValue(1000)
param maximumInstanceCount int = 1

@description('Tags applied to every resource.')
param tags object = {
  workload: 'sharepoint-manager'
  component: 'scanner'
}

// ---------------------------------------------------------------------------------------------
// Names and constants
// ---------------------------------------------------------------------------------------------

var suffix = uniqueString(resourceGroup().id)
var prefixAlnum = toLower(replace(namePrefix, '-', ''))

var uamiName = 'id-${namePrefix}-scanner'
var storageName = take('st${prefixAlnum}${suffix}', 24)
var workspaceName = 'law-${namePrefix}'
var appInsightsName = 'appi-${namePrefix}'
var dcrName = 'dcr-${namePrefix}'
var planName = 'asp-${namePrefix}-scanner'
var functionAppName = 'func-${namePrefix}-scanner-${suffix}'
var deploymentContainerName = 'deployments'
var dcrDestinationName = 'law'

// Built-in role definition IDs (learn.microsoft.com/azure/role-based-access-control/built-in-roles).
var roleIds = {
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  storageBlobDataOwner: 'b7e6dc6d-f1e8-4753-8033-0f276bb0955b'
  storageTableDataContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
}

// Single source of truth for the custom tables and DCR streams. Do not hand-copy columns.
var tableDefs = loadJsonContent('../schemas/tables.json').tables
// What the scanner may write: every table but the operator action log. That one is the record of who moved which
// file; only the dashboard writes it, through a rule of its own (actionsDcr), so the scanner's identity can't add to it.
var scannerTableDefs = filter(tableDefs, t => t.name != 'SPM_Actions_CL')

// tables.json uses Log Analytics/KQL type names. The workspaces/tables API spells datetime as
// 'dateTime'; the DCR stream declarations use lowercase 'datetime'.
var tableColumnType = {
  string: 'string'
  int: 'int'
  long: 'long'
  real: 'real'
  boolean: 'boolean'
  datetime: 'dateTime'
  dynamic: 'dynamic'
}

var deployAlerts = !empty(alertEmail)
var groupIdentityAlerts = deployAlerts && !empty(activityLogWorkspaceId)

// ---------------------------------------------------------------------------------------------
// Identity
// ---------------------------------------------------------------------------------------------

resource uami 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: uamiName
  location: location
  tags: tags
}

// ---------------------------------------------------------------------------------------------
// Storage: Functions host storage, Flex deployment container, scanner state tables
// ---------------------------------------------------------------------------------------------

resource storage 'Microsoft.Storage/storageAccounts@2024-01-01' = {
  name: storageName
  location: location
  tags: tags
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    accessTier: 'Hot'
    allowSharedKeyAccess: false
    allowBlobPublicAccess: false
    allowCrossTenantReplication: false
    defaultToOAuthAuthentication: true
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    publicNetworkAccess: 'Enabled'
    networkAcls: {
      defaultAction: 'Allow'
      bypass: 'AzureServices'
    }
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2024-01-01' = {
  parent: storage
  name: 'default'
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2024-01-01' existing = {
  parent: storage
  name: 'default'
}

resource archiveInventory 'Microsoft.Storage/storageAccounts/tableServices/tables@2024-01-01' = {
  parent: tableService
  name: 'spmarchiveinventory'
}

// Who wrote or deleted a blob, including the code package the app runs (pre-pilot review M6). Table writes are not
// logged here: the baseline writes millions of entities and would hit the workspace's daily cap.
resource blobDiagnostics 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'blob-writes-to-law'
  scope: blobService
  properties: {
    workspaceId: workspace.id
    logs: [
      {
        category: 'StorageWrite'
        enabled: true
      }
      {
        category: 'StorageDelete'
        enabled: true
      }
    ]
  }
}

resource deploymentContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2024-01-01' = {
  parent: blobService
  name: deploymentContainerName
  properties: {
    publicAccess: 'None'
  }
}

// ---------------------------------------------------------------------------------------------
// Log Analytics workspace and custom tables
// ---------------------------------------------------------------------------------------------

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' = {
  name: workspaceName
  location: location
  tags: tags
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: dailyQuotaGb
    }
    features: {
      enableLogAccessUsingOnlyResourcePermissions: true
      disableLocalAuth: true
    }
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

resource tables 'Microsoft.OperationalInsights/workspaces/tables@2025-02-01' = [
  for t in tableDefs: {
    parent: workspace
    name: t.name
    properties: {
      plan: 'Analytics'
      retentionInDays: t.retentionInDays
      totalRetentionInDays: any(t).?totalRetentionInDays ?? t.retentionInDays
      schema: {
        name: t.name
        columns: map(t.columns, c => {
          name: c.name
          type: tableColumnType[c.type]
        })
      }
    }
  }
]

// ---------------------------------------------------------------------------------------------
// Application Insights (workspace-based, Entra-only ingestion)
// ---------------------------------------------------------------------------------------------

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    IngestionMode: 'LogAnalytics'
    DisableLocalAuth: true
    publicNetworkAccessForIngestion: 'Enabled'
    publicNetworkAccessForQuery: 'Enabled'
  }
}

// ---------------------------------------------------------------------------------------------
// Data collection rule: kind Direct (own logs ingestion endpoint, no DCE), one stream per scanner table
// ---------------------------------------------------------------------------------------------

resource dcr 'Microsoft.Insights/dataCollectionRules@2024-03-11' = {
  name: dcrName
  location: location
  tags: tags
  kind: 'Direct'
  properties: {
    description: 'SharePoint Manager scanner to ${workspaceName} through the Logs Ingestion API. Streams are generated from schemas/tables.json.'
    streamDeclarations: toObject(
      scannerTableDefs,
      t => 'Custom-${t.name}',
      t => {
        columns: map(t.columns, c => {
          name: c.name
          type: c.type
        })
      }
    )
    destinations: {
      logAnalytics: [
        {
          name: dcrDestinationName
          workspaceResourceId: workspace.id
        }
      ]
    }
    dataFlows: map(scannerTableDefs, t => {
      streams: [
        'Custom-${t.name}'
      ]
      destinations: [
        dcrDestinationName
      ]
      transformKql: 'source'
      outputStream: 'Custom-${t.name}'
    })
  }
  // The destination tables must exist before the DCR references them.
  dependsOn: [
    tables
    archiveInventory
  ]
}

// The operator action log: a rule of its own with the one stream, so the dashboard's identity can write
// SPM_Actions_CL and nothing the scanner writes.
resource actionsDcr 'Microsoft.Insights/dataCollectionRules@2024-03-11' = if (!empty(operatorClientId)) {
  name: '${dcrName}-actions'
  location: location
  tags: tags
  kind: 'Direct'
  properties: {
    description: 'SharePoint Manager dashboard: operator actions to SPM_Actions_CL in ${workspaceName}.'
    streamDeclarations: {
      'Custom-SPM_Actions_CL': {
        columns: map(filter(tableDefs, t => t.name == 'SPM_Actions_CL')[0].columns, c => {
          name: c.name
          type: c.type
        })
      }
    }
    destinations: {
      logAnalytics: [
        {
          name: dcrDestinationName
          workspaceResourceId: workspace.id
        }
      ]
    }
    dataFlows: [
      {
        streams: [
          'Custom-SPM_Actions_CL'
        ]
        destinations: [
          dcrDestinationName
        ]
        transformKql: 'source'
        outputStream: 'Custom-SPM_Actions_CL'
      }
    ]
  }
  dependsOn: [
    tables
    archiveInventory
  ]
}

// ---------------------------------------------------------------------------------------------
// Azure RBAC for the scanner identity (deterministic names, built-in roles only)
// ---------------------------------------------------------------------------------------------

// Send rows through the Logs Ingestion API: on the DCR only.
resource raDcrPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(dcr.id, uami.id, roleIds.monitoringMetricsPublisher)
  scope: dcr
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.monitoringMetricsPublisher)
    principalId: uami.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'SPM scanner: Logs Ingestion API on ${dcrName} only'
  }
}

// Identity-based AzureWebJobsStorage (timer leases) and the Flex deployment container.
resource raBlobOwner 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, uami.id, roleIds.storageBlobDataOwner)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageBlobDataOwner)
    principalId: uami.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'SPM scanner: Functions host storage and Flex deployment package'
  }
}

// Scanner state (delta cursors, item index, findings, hashes, lease table).
resource raTableContributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, uami.id, roleIds.storageTableDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageTableDataContributor)
    principalId: uami.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'SPM scanner: state tables'
  }
}

// Entra-authenticated telemetry (APPLICATIONINSIGHTS_AUTHENTICATION_STRING).
resource raAppInsightsPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(appInsights.id, uami.id, roleIds.monitoringMetricsPublisher)
  scope: appInsights
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.monitoringMetricsPublisher)
    principalId: uami.properties.principalId
    principalType: 'ServicePrincipal'
    description: 'SPM scanner: Entra-authenticated Application Insights telemetry'
  }
}

// ---------------------------------------------------------------------------------------------
// Flex Consumption plan and Function App
// ---------------------------------------------------------------------------------------------

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: planName
  location: location
  tags: tags
  kind: 'functionapp'
  sku: {
    name: 'FC1'
    tier: 'FlexConsumption'
  }
  properties: {
    reserved: true
  }
}

// Contract with scanner/spm/config.py: see schemas/settings.md.
var managedAppSettings = {
  // Functions host storage, identity-based.
  AzureWebJobsStorage__accountName: storage.name
  AzureWebJobsStorage__credential: 'managedidentity'
  AzureWebJobsStorage__clientId: uami.properties.clientId
  // Telemetry, Entra-only.
  APPLICATIONINSIGHTS_CONNECTION_STRING: appInsights.properties.ConnectionString
  APPLICATIONINSIGHTS_AUTHENTICATION_STRING: 'Authorization=AAD;ClientId=${uami.properties.clientId}'
  // Scanner.
  AZURE_CLIENT_ID: uami.properties.clientId
  SPM_TENANT_HOST: tenantHost
  SPM_ORGANISATION: organisation
  SPM_STATE_TABLE_ENDPOINT: 'https://${storage.name}.table.${environment().suffixes.storage}'
  SPM_DCR_ENDPOINT: dcr.properties.endpoints.logsIngestion
  SPM_DCR_IMMUTABLE_ID: dcr.properties.immutableId
  SPM_SITE_ALLOWLIST: siteAllowlist
  SPM_SCAN_ALL_SITES: scanAllSites ? 'true' : 'false'
  SPM_SITE_EXCLUDE: siteExclude
  SPM_TENANT_QUOTA_BYTES: tenantQuotaBytes
  SPM_TENANT_QUOTA_CONFIRMED: tenantQuotaConfirmed
  SPM_PILOT_PROBES: pilotProbes ? 'true' : 'false'
  SPM_EXCEPTIONS_FILE: exceptionsFile
  // Timer schedules: the functions fail to load if these are missing.
  SPM_HOURLY_SCHEDULE: hourlySchedule
  SPM_DAILY_SCHEDULE: dailySchedule
}

// Extras may only carry scanner tuning knobs (SPM_*): never a credential, a host setting or AzureWebJobs.*.Disabled.
var extraSpmSettings = toObject(filter(items(extraAppSettings), s => startsWith(s.key, 'SPM_')), s => s.key, s => s.value)

// union(): later objects win, so the managed settings above cannot be overridden by extras.
var appSettings = union(extraSpmSettings, managedAppSettings)

resource functionApp 'Microsoft.Web/sites@2024-04-01' = {
  name: functionAppName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${uami.id}': {}
    }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    // ftpsState is deliberately not set: it is listed under "Flex Consumption plan deprecations"
    // (FTPS isn't supported on Flex). FTP/SCM basic auth is turned off below instead.
    siteConfig: {
      minTlsVersion: '1.2'
      // No HTTP triggers: refuse all inbound traffic to the app, including the host admin API. Deployments go
      // through the SCM site, which keeps its own (open) rules and Entra-only auth.
      ipSecurityRestrictionsDefaultAction: 'Deny'
      scmIpSecurityRestrictionsUseMain: false
      scmIpSecurityRestrictionsDefaultAction: 'Allow'
      appSettings: map(items(appSettings), s => {
        name: s.key
        value: s.value
      })
    }
    functionAppConfig: {
      deployment: {
        storage: {
          type: 'blobContainer'
          value: '${storage.properties.primaryEndpoints.blob}${deploymentContainerName}'
          authentication: {
            type: 'UserAssignedIdentity'
            userAssignedIdentityResourceId: uami.id
          }
        }
      }
      scaleAndConcurrency: {
        maximumInstanceCount: maximumInstanceCount
        instanceMemoryMB: 2048
      }
      runtime: {
        name: 'python'
        version: '3.12'
      }
    }
  }
  // Roles first, so the host can reach storage and App Insights on its first start.
  dependsOn: [
    deploymentContainer
    raBlobOwner
    raTableContributor
    raAppInsightsPublisher
    raDcrPublisher
  ]
}

// Basic-auth publishing off (R1). Deployments must use Entra (az / func / pipeline).
resource scmBasicAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: functionApp
  name: 'scm'
  properties: {
    allow: false
  }
}

resource ftpBasicAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: functionApp
  name: 'ftp'
  properties: {
    allow: false
  }
}

// ---------------------------------------------------------------------------------------------
// Optional alerting: "Scanner unhealthy", identity and code changes, and unusual site growth (the other alert rules
// come with the dashboard phase)
// ---------------------------------------------------------------------------------------------

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (deployAlerts) {
  name: 'ag-${namePrefix}-scanner'
  location: 'Global'
  tags: tags
  properties: {
    groupShortName: take('${namePrefix}-scanner', 12)
    enabled: true
    emailReceivers: [
      {
        name: 'scanner-owners'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

// Anyone adding a federated credential to the identity, or a role assignment in the group, could take over the
// scanner's tenant-wide read access without touching its code (pre-pilot review H1). Security also needs a
// subscription-scope rule: this alert only sees the resource group.
resource alertIdentityChange 'Microsoft.Insights/activityLogAlerts@2020-10-01' = if (deployAlerts && !groupIdentityAlerts) {
  name: 'alert-${namePrefix}-identity-change'
  location: 'Global'
  tags: tags
  properties: {
    description: 'A federated credential or role assignment was written in ${resourceGroup().name}. Check it against the change record.'
    enabled: true
    scopes: [
      resourceGroup().id
    ]
    condition: {
      allOf: [
        {
          field: 'category'
          equals: 'Administrative'
        }
        {
          anyOf: [
            {
              field: 'operationName'
              equals: 'Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials/write'
            }
            {
              field: 'operationName'
              equals: 'Microsoft.Authorization/roleAssignments/write'
            }
          ]
        }
      ]
    }
    actions: {
      actionGroups: [
        {
          actionGroupId: actionGroup.id
        }
      ]
    }
  }
}

// The same check, grouped: a deployment rewrites several role assignments at once, and the activity-log alert above sends
// an email for each. This one counts the writes by the time they reached the workspace (ingestion time), so every
// write is counted in exactly one 15-minute slice whatever its delay, and one email covers a whole deployment. The
// slices overlap by a minute so none is missed; a write in that minute can be reported twice. The window only bounds
// how late a row may arrive (the activity log usually takes about 5 minutes).
resource alertIdentityChangeGrouped 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = if (groupIdentityAlerts) {
  name: 'alert-${namePrefix}-identity-change-grouped'
  location: location
  tags: tags
  kind: 'LogAlert'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    displayName: 'SPM: identity change in ${resourceGroup().name}'
    description: 'Someone wrote a role assignment or a federated credential in ${resourceGroup().name}, where the scanner\'s identity lives. The dimensions say who (Caller), from where (CallerIpAddress), what (Change) and how often (Writes). A deployment by a known admin is expected: check it against the change record. Act at once on an unknown caller or IP, or on any federated credential: that could let someone take over the scanner\'s read access to every site.'
    severity: 1
    enabled: true
    scopes: [
      activityLogWorkspaceId
    ]
    evaluationFrequency: 'PT15M'
    windowSize: 'PT6H'
    criteria: {
      allOf: [
        {
          query: 'AzureActivity\n| where ingestion_time() > ago(16m)\n| where SubscriptionId =~ "${subscription().subscriptionId}" and ResourceGroup =~ "${resourceGroup().name}"\n| where CategoryValue == "Administrative"\n| where OperationNameValue in~ ("Microsoft.ManagedIdentity/userAssignedIdentities/federatedIdentityCredentials/write", "Microsoft.Authorization/roleAssignments/write")\n| extend Change = iff(OperationNameValue has "federatedIdentityCredentials", "federated credential", "role assignment")\n| summarize Writes = count() by Caller, CallerIpAddress, Change'
          // One alert, and one email, per caller, IP and kind of change: a deployment is one email, and a stranger's
          // write never hides inside it. The email lists these values.
          metricMeasureColumn: 'Writes'
          timeAggregation: 'Total'
          dimensions: [
            { name: 'Caller', operator: 'Include', values: [ '*' ] }
            { name: 'CallerIpAddress', operator: 'Include', values: [ '*' ] }
            { name: 'Change', operator: 'Include', values: [ '*' ] }
          ]
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: false
    // The rule's identity gets its read access in the same deployment, after the rule exists.
    skipQueryValidation: true
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

module activityLogReader 'modules/activity-log-reader.bicep' = if (groupIdentityAlerts && grantActivityLogReader) {
  name: 'spm-activity-log-reader'
  scope: resourceGroup(split(activityLogWorkspaceId, '/')[2], split(activityLogWorkspaceId, '/')[4])
  params: {
    workspaceName: last(split(activityLogWorkspaceId, '/'))
    principalId: alertIdentityChangeGrouped!.identity.principalId
    subscriptionId: subscription().subscriptionId
  }
}

// The identity runs whatever code package sits in the deployments container, so a write there is a way to read every
// site that the identity-change alert doesn't see (R1). Every deployment fires it too: check each against the change
// record. Only operations that change content count; blob leases and property reads would be noise.
resource alertCodeChange 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = if (deployAlerts) {
  name: 'alert-${namePrefix}-code-change'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'SPM: code change in ${resourceGroup().name}'
    description: 'The code package the scanner runs (container ${deploymentContainerName}) was written or deleted. The dimensions say who (Who), how they signed in (AuthenticationType), from where (IP) and how often (Writes). A publish writes it as the scanner\'s own identity: check that against the change record. Act at once on any other writer, or on a write when nobody published.'
    severity: 1
    enabled: true
    scopes: [
      workspace.id
    ]
    evaluationFrequency: 'PT15M'
    // Twice the frequency, so a log row that arrives late is still seen; the mute stops a second mail for it.
    windowSize: 'PT30M'
    criteria: {
      allOf: [
        {
          query: 'StorageBlobLogs\n| where ObjectKey startswith "/${storageName}/${deploymentContainerName}"\n| where OperationName in ("PutBlob", "PutBlock", "PutBlockList", "PutBlockFromURL", "CopyBlob", "CopyBlobFromURL", "AppendBlock", "PutPage", "DeleteBlob", "UndeleteBlob", "DeleteContainer")\n| extend Who = coalesce(RequesterUpn, RequesterAppId, RequesterObjectId, "anonymous")\n| extend Who = iff(Who == "${uami.properties.clientId}", strcat("scanner identity (publish): ", Who), Who)\n| extend IP = tostring(split(CallerIpAddress, ":")[0])\n| summarize Writes = count() by Who, AuthenticationType, IP'
          metricMeasureColumn: 'Writes'
          timeAggregation: 'Total'
          dimensions: [
            { name: 'Who', operator: 'Include', values: [ '*' ] }
            { name: 'AuthenticationType', operator: 'Include', values: [ '*' ] }
            { name: 'IP', operator: 'Include', values: [ '*' ] }
          ]
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: false
    muteActionsDuration: 'PT30M'
    // StorageBlobLogs exists only once the first blob log has arrived, which a new workspace may not have yet.
    skipQueryValidation: true
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
}

resource alertScannerUnhealthy 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = if (deployAlerts) {
  name: 'alert-${namePrefix}-scanner-unhealthy'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'Scanner unhealthy'
    description: 'No row in SPM_RunLog_CL with Status == "Succeeded" in the last 3 hours.'
    severity: 1
    enabled: true
    scopes: [
      workspace.id
    ]
    evaluationFrequency: 'PT1H'
    windowSize: 'PT3H'
    criteria: {
      allOf: [
        {
          query: 'SPM_RunLog_CL\n| where Status == "Succeeded"'
          timeAggregation: 'Count'
          operator: 'LessThan'
          threshold: 1
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: true
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
  // Query validation needs SPM_RunLog_CL to exist.
  dependsOn: [
    tables
    archiveInventory
  ]
}

resource alertArchiveInventory 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = if (deployAlerts && toLower(string(extraSpmSettings.?SPM_ARCHIVE_INVENTORY ?? 'false')) == 'true') {
  name: 'alert-${namePrefix}-archive-inventory'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'Archive inventory sync stale or unreadable'
    description: 'The scanner could not load a recent SharePoint archive inventory.'
    severity: 2
    enabled: true
    scopes: [
      workspace.id
    ]
    evaluationFrequency: 'PT1H'
    windowSize: 'PT1H'
    criteria: {
      allOf: [
        {
          query: 'SPM_RunLog_CL\n| where toint(Probes.stats.archiveInventoryUnhealthy) > 0'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: true
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
  dependsOn: [
    tables
    archiveInventory
  ]
}

// Check C7: the daily run marks a site that grew far more in a day than it usually does (IsGrowthAnomaly, judged
// against the site's own last weeks). The scanner keeps that history: a log alert can query at most two days.
resource alertUnusualGrowth 'Microsoft.Insights/scheduledQueryRules@2023-12-01' = if (deployAlerts) {
  name: 'alert-${namePrefix}-unusual-growth'
  location: location
  tags: tags
  kind: 'LogAlert'
  properties: {
    displayName: 'Unusual site growth'
    description: 'A site grew far more in a day than it usually does (SPM_Sites_CL.IsGrowthAnomaly). One alert per site.'
    severity: 2
    enabled: true
    scopes: [
      workspace.id
    ]
    evaluationFrequency: 'P1D'
    windowSize: 'P1D'
    criteria: {
      allOf: [
        {
          query: 'SPM_Sites_CL\n| where IsGrowthAnomaly == true\n| extend GrowthGB = round(Growth1dBytes / 1073741824.0, 1), UsualGB = round(GrowthUsualBytes / 1073741824.0, 1)'
          timeAggregation: 'Count'
          operator: 'GreaterThan'
          threshold: 0
          dimensions: [
            {
              name: 'SiteUrl'
              operator: 'Include'
              values: [
                '*'
              ]
            }
          ]
          failingPeriods: {
            numberOfEvaluationPeriods: 1
            minFailingPeriodsToAlert: 1
          }
        }
      ]
    }
    autoMitigate: false
    actions: {
      actionGroups: [
        actionGroup.id
      ]
    }
  }
  // Query validation needs SPM_Sites_CL to exist.
  dependsOn: [
    tables
    archiveInventory
  ]
}

// ---------------------------------------------------------------------------------------------
// Outputs (no secrets)
// ---------------------------------------------------------------------------------------------

// ---------------------------------------------------------------------------------------------
// Optional: the read-only dashboard
// ---------------------------------------------------------------------------------------------

module dashboard 'modules/dashboard.bicep' = if (!empty(dashboardClientId)) {
  name: 'spm-dashboard'
  params: {
    location: location
    namePrefix: namePrefix
    suffix: suffix
    tags: tags
    clientId: dashboardClientId
    tenantId: tenant().tenantId
    workspaceName: workspace.name
    storageName: storage.name
    fileNamesInLogs: toLower(string(extraAppSettings.?SPM_FILE_NAMES_IN_LOGS ?? 'true')) == 'true'
    canonicalHost: dashboardHost
    operatorClientId: operatorClientId
    archiveSyncClientId: archiveSyncClientId
    sharePointTenant: split(tenantHost, '.')[0]
    actionsDcrName: empty(operatorClientId) ? '' : actionsDcr.name
  }
  dependsOn: [
    tables
    archiveInventory
  ]
}

output dashboardHostName string = empty(dashboardClientId) ? '' : dashboard!.outputs.hostName
output dashboardPrincipalId string = empty(dashboardClientId) ? '' : dashboard!.outputs.principalId
output dashboardOperatorIdentityPrincipalId string = empty(dashboardClientId) ? '' : dashboard!.outputs.operatorIdentityPrincipalId
output functionAppName string = functionApp.name
output uamiName string = uami.name
output uamiPrincipalId string = uami.properties.principalId
output uamiClientId string = uami.properties.clientId
output storageAccountName string = storage.name
output stateTableEndpoint string = managedAppSettings.SPM_STATE_TABLE_ENDPOINT
output workspaceId string = workspace.id
output workspaceCustomerId string = workspace.properties.customerId
output dcrLogsIngestionEndpoint string = dcr.properties.endpoints.logsIngestion
output dcrImmutableId string = dcr.properties.immutableId
output dcrStreams array = map(scannerTableDefs, t => 'Custom-${t.name}')

output dashboardArchiveSyncIdentityPrincipalId string = empty(dashboardClientId) ? '' : dashboard!.outputs.archiveSyncIdentityPrincipalId
