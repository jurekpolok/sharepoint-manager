// Lets the grouped "identity change" alert read the activity log in a workspace that may sit in another subscription
// or resource group (often the SIEM's). Log Analytics Data Reader at workspace scope, with a condition (granular RBAC)
// that limits reading to the AzureActivity table and to this subscription's rows. Deployed at the workspace's
// resource group, so the deployer needs User Access Administrator (or Owner) there.

@description('Name of the workspace that receives the subscription activity log.')
param workspaceName string

@description('Principal id of the alert rule\'s system-assigned identity.')
param principalId string

@description('Only rows of this subscription are readable.')
param subscriptionId string

var logAnalyticsDataReader = '3b03c2da-16b3-4a49-8834-0f8130efdd3b'

resource workspace 'Microsoft.OperationalInsights/workspaces@2025-02-01' existing = {
  name: workspaceName
}

resource reader 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(workspace.id, principalId, logAnalyticsDataReader)
  scope: workspace
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', logAnalyticsDataReader)
    principalId: principalId
    principalType: 'ServicePrincipal'
    description: 'SharePoint Manager identity-change alert: AzureActivity of one subscription only'
    conditionVersion: '2.0'
    condition: '((!(ActionMatches{\'Microsoft.OperationalInsights/workspaces/tables/data/read\'})) OR (@Resource[Microsoft.OperationalInsights/workspaces/tables:name] StringEquals \'AzureActivity\' AND @Resource[Microsoft.OperationalInsights/workspaces/tables/record:SubscriptionId<$key_case_sensitive$>] StringEqualsIgnoreCase \'${subscriptionId}\'))'
  }
}
