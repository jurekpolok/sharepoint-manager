// SharePoint Manager: the read-only dashboard (ADR-003, docs/dashboard-design-pass.md).
//
// Creates: an App Service plan (Linux B1) and web app with a system-assigned identity, App Service Authentication
// (Easy Auth) for one Entra tenant, and two data roles for the identity:
//   - Log Analytics Data Reader on the scanner's workspace, limited by a condition to the SPM tables it reads
//   - Storage Table Data Reader on the state store's spmfindings table only (file names and links, when the
//     scanner keeps them out of Log Analytics)
//
// Not created here: the app registration (Entra), its app roles and their assignment to a group. See
// docs/deployment.md, "Dashboard". Sign-in only: no client secret, no token store, no Graph or SharePoint
// permission, so a signed-in user's session holds no token that can read or change content (review H2).
// Operator actions (v0.3, operatorClientId set) use a separate app registration that only SPM.Operator can sign in
// to; its write token is fetched at the moment of an action and dropped after it (dashboard/backend/spmdash/actions.py).

param location string
param namePrefix string
param suffix string
param tags object
param clientId string
param tenantId string
param workspaceName string
param storageName string
param fileNamesInLogs bool
param canonicalHost string = ''
// v0.3 operator actions: the operator app registration and the action log's data collection rule. Empty: read-only.
param operatorClientId string = ''
param actionsDcrName string = ''
param archiveSyncClientId string = ''
param sharePointTenant string = ''

var appName = 'app-${namePrefix}-dashboard-${suffix}'
var actionsOn = !empty(operatorClientId)
var archiveSyncOn = !empty(archiveSyncClientId)
// With operator actions on, the dashboard also reads its own action log: the files moved in the last hours stay
// hidden after a restart (queries.py recent_moves). Without that read the query is refused and the list is empty.
var dashboardTables = concat([
  'SPM_Changes_CL'
  'SPM_FileEvents_CL'
  'SPM_Findings_CL'
  'SPM_Libraries_CL'
  'SPM_RecycleBins_CL'
  'SPM_RunLog_CL'
  'SPM_SiteStorage_CL'
  'SPM_Sites_CL'
  'SPM_Tenant_CL'
], actionsOn ? ['SPM_Actions_CL'] : [])
var dashboardTableList = join(map(dashboardTables, t => '\'${t}\''), ', ')
var roleIds = {
  monitoringMetricsPublisher: '3913510d-42f4-4e42-8a64-420c390055eb'
  logAnalyticsDataReader: '3b03c2da-16b3-4a49-8834-0f8130efdd3b'
  storageTableDataReader: '76199698-9eea-4c19-bc75-cec21354c6b6'
  storageTableDataContributor: '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3'
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' existing = {
  name: workspaceName
}

resource actionsDcr 'Microsoft.Insights/dataCollectionRules@2024-03-11' existing = if (actionsOn) {
  name: actionsDcrName
}

resource storage 'Microsoft.Storage/storageAccounts@2024-01-01' existing = {
  name: storageName
}

resource tableService 'Microsoft.Storage/storageAccounts/tableServices@2024-01-01' existing = {
  parent: storage
  name: 'default'
}

// The scanner creates its tables on first use; declaring this one makes the role below deployable on a fresh
// install. Creating an existing table changes nothing.
resource findingsTable 'Microsoft.Storage/storageAccounts/tableServices/tables@2024-01-01' = {
  parent: tableService
  name: 'spmfindings'
}

// Operator actions: the credential of the operator app registration, through a federated identity credential (only a
// user-assigned identity can be one). It has no Azure role: it only proves to Entra that a token request comes from
// this web app.
resource operatorIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (actionsOn) {
  name: 'id-${namePrefix}-dashboard-operator'
  location: location
  tags: tags
}

// The archive app's federated credential is independent of the file-recycle operator app.
resource archiveSyncIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = if (archiveSyncOn) {
  name: 'id-${namePrefix}-dashboard-archive-sync'
  location: location
  tags: tags
}

resource archiveInventory 'Microsoft.Storage/storageAccounts/tableServices/tables@2024-01-01' existing = {
  parent: tableService
  name: 'spmarchiveinventory'
}

resource archiveInventoryWriter 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (archiveSyncOn) {
  scope: archiveInventory
  name: guid(archiveInventory.id, archiveSyncIdentity!.id, roleIds.storageTableDataContributor)
  properties: {
    principalId: archiveSyncIdentity!.properties.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageTableDataContributor)
    description: 'SharePoint Manager dashboard: publish verified archive inventory'
  }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'asp-${namePrefix}-dashboard'
  location: location
  tags: tags
  kind: 'linux'
  sku: {
    name: 'B1'
    tier: 'Basic'
  }
  properties: {
    reserved: true
  }
}

resource app 'Microsoft.Web/sites@2024-04-01' = {
  name: appName
  location: location
  tags: tags
  kind: 'app,linux'
  identity: actionsOn || archiveSyncOn ? {
    type: 'SystemAssigned, UserAssigned'
    userAssignedIdentities: union(
      actionsOn ? { '${operatorIdentity!.id}': {} } : {},
      archiveSyncOn ? { '${archiveSyncIdentity!.id}': {} } : {}
    )
  } : {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    clientAffinityEnabled: false
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.12'
      appCommandLine: 'gunicorn --bind=0.0.0.0:8000 --workers=1 --threads=8 --timeout=120 wsgi:app'
      alwaysOn: true
      minTlsVersion: '1.2'
      scmMinTlsVersion: '1.2'
      ftpsState: 'Disabled'
      http20Enabled: true
      remoteDebuggingEnabled: false
      appSettings: [
        { name: 'SPM_WORKSPACE_ID', value: workspace.properties.customerId }
        { name: 'SPM_TENANT_ID', value: tenantId }
        { name: 'SPM_TABLE_ENDPOINT', value: storage.properties.primaryEndpoints.table }
        { name: 'SPM_FILE_NAMES_IN_LOGS', value: fileNamesInLogs ? 'true' : 'false' }
        { name: 'SPM_CANONICAL_HOST', value: canonicalHost }
        { name: 'SPM_OPERATOR_CLIENT_ID', value: operatorClientId }
        { name: 'SPM_ACTIONS_DCR_ENDPOINT', value: actionsOn ? actionsDcr!.properties.endpoints.logsIngestion : '' }
        { name: 'SPM_ACTIONS_DCR_IMMUTABLE_ID', value: actionsOn ? actionsDcr!.properties.immutableId : '' }
        { name: 'SPM_OPERATOR_IDENTITY_CLIENT_ID', value: actionsOn ? operatorIdentity!.properties.clientId : '' }
        { name: 'SPM_ARCHIVE_SYNC_CLIENT_ID', value: archiveSyncClientId }
        { name: 'SPM_ARCHIVE_SYNC_IDENTITY_CLIENT_ID', value: archiveSyncOn ? archiveSyncIdentity!.properties.clientId : '' }
        { name: 'SPM_SHAREPOINT_TENANT', value: sharePointTenant }
        { name: 'SCM_DO_BUILD_DURING_DEPLOYMENT', value: 'true' } // installs requirements.txt (hashed) on deploy
        // The image refreshes its CA certificates and the app builds the front page before it answers; 230 s (the default) is too short
        { name: 'WEBSITES_CONTAINER_START_TIME_LIMIT', value: '600' }
      ]
    }
  }
}

// Basic-auth publishing off: deployments use Entra (az webapp deploy).
resource scmBasicAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: app
  name: 'scm'
  properties: {
    allow: false
  }
}

resource ftpBasicAuth 'Microsoft.Web/sites/basicPublishingCredentialsPolicies@2024-04-01' = {
  parent: app
  name: 'ftp'
  properties: {
    allow: false
  }
}

// Easy Auth: every request signs in first, one tenant, the app registration's own audience. Without a client
// secret Easy Auth asks for an ID token only. The token store is off: no access or refresh tokens are kept.
// "Assignment required" on the enterprise app and the role check in the backend decide who gets in.
resource auth 'Microsoft.Web/sites/config@2024-04-01' = {
  parent: app
  name: 'authsettingsV2'
  properties: {
    platform: {
      enabled: true
    }
    globalValidation: {
      requireAuthentication: true
      unauthenticatedClientAction: 'RedirectToLoginPage'
      redirectToProvider: 'azureactivedirectory'
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          openIdIssuer: '${environment().authentication.loginEndpoint}${tenantId}/v2.0'
          clientId: clientId
        }
        validation: {
          allowedAudiences: [
            clientId
          ]
        }
      }
    }
    login: {
      tokenStore: {
        enabled: false
      }
    }
    httpSettings: {
      requireHttps: true
    }
  }
}

// Read the tables the dashboard queries and nothing else in the workspace. Table names take exact matches only
// (StringEquals and its list forms): a StringStartsWith condition is accepted but matches nothing, so every query
// comes back empty. Keep this list in step with the tables in dashboard/backend/spmdash/queries.py.
resource raLogReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(workspace.id, app.id, roleIds.logAnalyticsDataReader)
  scope: workspace
  properties: {
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.logAnalyticsDataReader)
    description: 'SharePoint Manager dashboard: read the SPM tables it uses, nothing else'
    conditionVersion: '2.0'
    condition: '((!(ActionMatches{\'Microsoft.OperationalInsights/workspaces/tables/data/read\'})) OR (@Resource[Microsoft.OperationalInsights/workspaces/tables:name] ForAllOfAnyValues:StringEquals {${dashboardTableList}}))'
  }
}

// File names and links for flagged files: the findings table only, read-only.
// Also for actions: each file is checked against its open finding (and its eTag) before it is moved.
resource raFindingsReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (!fileNamesInLogs || actionsOn) {
  name: guid(findingsTable.id, app.id, roleIds.storageTableDataReader)
  scope: findingsTable
  properties: {
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.storageTableDataReader)
    description: 'SharePoint Manager dashboard: read file names and links of open findings'
  }
}

// Operator actions: write rows to SPM_Actions_CL, on the action log's own rule only.
resource raActionsPublisher 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (actionsOn) {
  name: guid(actionsDcrName, app.id, roleIds.monitoringMetricsPublisher)
  scope: actionsDcr
  properties: {
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.monitoringMetricsPublisher)
    description: 'SharePoint Manager dashboard: write the operator action log only'
  }
}

output appName string = app.name
output hostName string = app.properties.defaultHostName
output principalId string = app.identity.principalId
output operatorIdentityPrincipalId string = actionsOn ? operatorIdentity!.properties.principalId : ''
output archiveSyncIdentityPrincipalId string = archiveSyncOn ? archiveSyncIdentity!.properties.principalId : ''
