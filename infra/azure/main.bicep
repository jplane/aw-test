targetScope = 'subscription'

@description('Azure region for the development environment.')
param location string = 'centralus'

@minLength(3)
@maxLength(15)
param prefix string = 'aw-test-dev'

param tenantId string = subscription().tenantId

resource platformGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: '${prefix}-platform'
  location: location
  tags: { project: 'aw-test', environment: 'development', lifecycle: 'platform' }
}

resource dataGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: '${prefix}-data'
  location: location
  tags: { project: 'aw-test', environment: 'development', lifecycle: 'data' }
}

resource factoryDataGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: '${prefix}-factory-data'
  location: location
  tags: { project: 'aw-test', environment: 'development', lifecycle: 'factory-data' }
}

resource componentGroups 'Microsoft.Resources/resourceGroups@2024-03-01' = [for component in ['app', 'dashboard', 'relay']: {
  name: '${prefix}-${component}'
  location: location
  tags: { project: 'aw-test', environment: 'development', lifecycle: component }
}]

module platform 'platform.bicep' = {
  name: '${prefix}-platform'
  scope: platformGroup
  params: {
    location: location
    prefix: prefix
    tenantId: tenantId
  }
}

var identities = toObject(platform.outputs.identityRecords, item => item.key, item => item.value)

module database 'database.bicep' = {
  name: '${prefix}-database'
  scope: dataGroup
  params: {
    location: location
    prefix: prefix
    tenantId: tenantId
    subnetId: platform.outputs.databaseSubnetId
    privateDnsZoneId: platform.outputs.databaseDnsZoneId
    bootstrapPrincipalId: identities.bootstrap.principalId
    bootstrapPrincipalName: identities.bootstrap.name
  }
}

module factoryState 'state.bicep' = {
  name: '${prefix}-state'
  scope: factoryDataGroup
  params: {
    location: location
    prefix: prefix
    relayPrincipalId: identities.relay.principalId
    dashboardPrincipalId: identities.dashboard.principalId
    lineagePrincipalId: identities.lineage.principalId
  }
}

output configuration object = {
  schema: 1
  subscriptionId: subscription().subscriptionId
  tenantId: tenantId
  location: location
  prefix: prefix
  platformGroup: platformGroup.name
  dataGroup: dataGroup.name
  factoryDataGroup: factoryDataGroup.name
  componentGroups: { app: componentGroups[0].name, dashboard: componentGroups[1].name, relay: componentGroups[2].name }
  environmentId: platform.outputs.environmentId
  environmentDomain: platform.outputs.environmentDomain
  identities: identities
  vaultUri: platform.outputs.vaultUri
  vaultName: platform.outputs.vaultName
  databaseHost: database.outputs.hostname
  databaseName: 'enterprise'
  storageEndpoint: factoryState.outputs.tableEndpoint
  storageAccountId: factoryState.outputs.storageAccountId
  workspaceId: platform.outputs.workspaceId
  metricsEndpoint: platform.outputs.metricsEndpoint
  collector: platform.outputs.collector
}
