param location string
param prefix string
param relayPrincipalId string
param dashboardPrincipalId string
param lineagePrincipalId string

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'awtest${take(uniqueString(subscription().id, resourceGroup().id, prefix), 16)}'
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
    supportsHttpsTrafficOnly: true
    minimumTlsVersion: 'TLS1_2'
    publicNetworkAccess: 'Enabled'
  }
}

resource service 'Microsoft.Storage/storageAccounts/tableServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource tables 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = [for name in ['deliveries', 'relaystatus', 'deploymentsapp', 'deploymentsdashboard', 'deploymentsrelay', 'factorylineage']: {
  parent: service
  name: name
}]

resource relayWriters 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [0, 1]: {
  scope: tables[index]
  name: guid(tables[index].id, relayPrincipalId, 'table-writer')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3')
    principalId: relayPrincipalId
    principalType: 'ServicePrincipal'
  }
}]

resource dashboardReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [1, 2, 3, 4, 5]: {
  scope: tables[index]
  name: guid(tables[index].id, dashboardPrincipalId, 'table-reader')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '76199698-9eea-4c19-bc75-cec21354c6b6')
    principalId: dashboardPrincipalId
    principalType: 'ServicePrincipal'
  }
}]

resource lineageRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [2, 3, 4, 5]: {
  scope: tables[index]
  name: guid(tables[index].id, lineagePrincipalId, 'lineage')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', index == 5 ? '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3' : '76199698-9eea-4c19-bc75-cec21354c6b6')
    principalId: lineagePrincipalId
    principalType: 'ServicePrincipal'
  }
}]

output tableEndpoint string = storage.properties.primaryEndpoints.table
output storageAccountId string = storage.id
