param location string
param prefix string
param dashboardPrincipalId string
param lineagePrincipalId string
param securityWriterPrincipalId string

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

resource tables 'Microsoft.Storage/storageAccounts/tableServices/tables@2023-05-01' = [for name in ['deploymentsapp', 'deploymentsdashboard', 'factorylineage', 'factorysecurity']: {
  parent: service
  name: name
}]

resource dashboardReaders 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [0, 1, 2]: {
  scope: tables[index]
  name: guid(tables[index].id, dashboardPrincipalId, 'table-reader')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', '76199698-9eea-4c19-bc75-cec21354c6b6')
    principalId: dashboardPrincipalId
    principalType: 'ServicePrincipal'
  }
}]

resource lineageRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [0, 1, 2, 3]: {
  scope: tables[index]
  name: guid(tables[index].id, lineagePrincipalId, 'lineage')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', index >= 2 ? '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3' : '76199698-9eea-4c19-bc75-cec21354c6b6')
    principalId: lineagePrincipalId
    principalType: 'ServicePrincipal'
  }
}]

resource securityWriterRoles 'Microsoft.Authorization/roleAssignments@2022-04-01' = [for index in [0, 1, 2, 3]: {
  scope: tables[index]
  name: guid(tables[index].id, securityWriterPrincipalId, 'security-writer')
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', index == 2 ? '76199698-9eea-4c19-bc75-cec21354c6b6' : '0a9a7e1f-b9d0-4cc4-a60d-0319b160aaa3')
    principalId: securityWriterPrincipalId
    principalType: 'ServicePrincipal'
  }
}]

output tableEndpoint string = storage.properties.primaryEndpoints.table
output storageAccountId string = storage.id
