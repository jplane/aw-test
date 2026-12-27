param location string
@minLength(3)
@maxLength(15)
param prefix string
param tenantId string

var suffix = uniqueString(subscription().id, resourceGroup().id)
var identityNames = ['api', 'migration', 'bootstrap', 'dashboard', 'relay', 'collector', 'validation', 'deploy-app', 'deploy-dashboard', 'deploy-relay', 'learn', 'lineage']

resource identities 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = [for name in identityNames: {
  name: '${prefix}-${name}'
  location: location
}]

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: '${prefix}-vnet'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.42.0.0/16'] }
    subnets: [
      {
        name: 'containers'
        properties: {
          addressPrefix: '10.42.0.0/23'
          delegations: [{ name: 'containers', properties: { serviceName: 'Microsoft.App/environments' } }]
        }
      }
      {
        name: 'database'
        properties: {
          addressPrefix: '10.42.2.0/27'
          delegations: [{ name: 'postgresql', properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' } }]
        }
      }
    ]
  }
}

resource databaseDns 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: '${prefix}.postgres.database.azure.com'
  location: 'global'
}

resource dnsLink 'Microsoft.Network/privateDnsZones/virtualNetworkLinks@2024-06-01' = {
  parent: databaseDns
  name: '${prefix}-vnet'
  location: 'global'
  properties: { registrationEnabled: false, virtualNetwork: { id: vnet.id } }
}

resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    features: { enableLogAccessUsingOnlyResourcePermissions: true }
    workspaceCapping: { dailyQuotaGb: 1 }
  }
}

resource metrics 'Microsoft.Monitor/accounts@2023-04-03' = {
  name: '${prefix}-metrics'
  location: location
  properties: {}
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: '${prefix}-insights'
  location: location
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
    DisableLocalAuth: true
    IngestionMode: 'LogAnalytics'
  }
}

resource endpoint 'Microsoft.Insights/dataCollectionEndpoints@2024-03-11' = {
  name: '${prefix}-otlp'
  location: location
  properties: { networkAcls: { publicNetworkAccess: 'Enabled' } }
}

resource rule 'Microsoft.Insights/dataCollectionRules@2024-03-11' = {
  name: '${prefix}-otlp'
  location: location
  properties: any({
    dataCollectionEndpointId: endpoint.id
    references: { applicationInsights: [{ resourceId: insights.id, name: 'application' }] }
    directDataSources: {
      otelMetrics: [{
        name: 'metrics'
        streams: ['Custom-Metrics-Otel']
        enrichWithResourceAttributes: ['*']
        enrichWithReference: 'application'
      }]
      otelLogs: [{
        name: 'logs'
        streams: ['Microsoft-OTel-Logs']
        enrichWithResourceAttributes: ['*']
        enrichWithReference: 'application'
        replaceResourceIdWithReference: true
      }]
      otelTraces: [{
        name: 'traces'
        streams: ['Microsoft-OTel-Traces-Spans', 'Microsoft-OTel-Traces-Events', 'Microsoft-OTel-Traces-Resources']
        enrichWithResourceAttributes: ['*']
        enrichWithReference: 'application'
        replaceResourceIdWithReference: true
      }]
    }
    destinations: {
      monitoringAccounts: [{ name: 'metrics', accountResourceId: metrics.id }]
      logAnalytics: [{ name: 'logs', workspaceResourceId: workspace.id }]
    }
    dataFlows: [
      { streams: ['Custom-Metrics-Otel'], destinations: ['metrics'] }
      {
        streams: ['Microsoft-OTel-Logs', 'Microsoft-OTel-Traces-Spans', 'Microsoft-OTel-Traces-Events', 'Microsoft-OTel-Traces-Resources']
        destinations: ['logs']
      }
    ]
  })
}

resource environment 'Microsoft.App/managedEnvironments@2025-01-01' = {
  name: '${prefix}-containers'
  location: location
  properties: {
    vnetConfiguration: { infrastructureSubnetId: vnet.properties.subnets[0].id, internal: false }
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    appLogsConfiguration: { destination: 'azure-monitor' }
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: '${prefix}-${take(suffix, 8)}'
  location: location
  properties: {
    tenantId: tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
    enablePurgeProtection: true
    publicNetworkAccess: 'Enabled'
  }
}

resource collectorWriter 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: rule
  name: guid(rule.id, identities[5].id, 'monitoring-metrics-publisher')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '3913510d-42f4-4e42-8a64-420c390055eb')
    principalId: identities[5].properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource logReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [6]: {
  scope: workspace
  name: guid(workspace.id, identities[index].id, 'log-reader')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '73c42c96-874c-492b-b04d-ab87d138a893')
    principalId: identities[index].properties.principalId
    principalType: 'ServicePrincipal'
  }
}]

resource metricReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [3, 6, 10]: {
  scope: metrics
  name: guid(metrics.id, identities[index].id, 'metrics-data-reader')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', 'b0d8363b-8ddd-447d-831f-62ca05bff136')
    principalId: identities[index].properties.principalId
    principalType: 'ServicePrincipal'
  }
}]

output environmentId string = environment.id
output environmentDomain string = environment.properties.defaultDomain
output databaseSubnetId string = vnet.properties.subnets[1].id
output databaseDnsZoneId string = databaseDns.id
output vaultUri string = vault.properties.vaultUri
output vaultName string = vault.name
output workspaceId string = workspace.properties.customerId
output metricsEndpoint string = metrics.properties.metrics.prometheusQueryEndpoint
output identityRecords array = [for (name, index) in identityNames: {
  key: name
  value: {
    id: identities[index].id
    name: identities[index].name
    clientId: identities[index].properties.clientId
    principalId: identities[index].properties.principalId
  }
}]
output collector object = {
  ruleId: rule.id
  tracesEndpoint: '${endpoint.properties.logsIngestion.endpoint}/datacollectionRules/${rule.properties.immutableId}/streams/Microsoft-OTLP-Traces/otlp/v1/traces'
  logsEndpoint: '${endpoint.properties.logsIngestion.endpoint}/datacollectionRules/${rule.properties.immutableId}/streams/Microsoft-OTLP-Logs/otlp/v1/logs'
  metricsEndpoint: '${endpoint.properties.metricsIngestion.endpoint}/datacollectionRules/${rule.properties.immutableId}/streams/Custom-Metrics-Otel/otlp/v1/metrics'
}
