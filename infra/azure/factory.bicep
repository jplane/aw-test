param configuration object
param image string
@allowed(['dashboard'])
param component string
param version string
param revisionSuffix string
param previousRevision string = ''
param dashboardPublic bool = false

var identity = configuration.identities[component]
var secretNames = ['dashboard-auth', 'dashboard-github']
var environmentVariables = [
  { name: 'DASHBOARD_ORIGIN', value: configuration.origins.dashboard }
  { name: 'DASHBOARD_AZURE_TENANT_ID', value: configuration.tenantId }
  { name: 'DASHBOARD_DATABASE_RESOURCE', value: first(split(configuration.databaseHost, '.')) }
  { name: 'AZURE_METRICS_ENDPOINT', value: configuration.metricsEndpoint }
  { name: 'AZURE_TABLE_ENDPOINT', value: configuration.storageEndpoint }
  { name: 'DASHBOARD_AZURE_SUBSCRIPTION_ID', value: configuration.subscriptionId }
  { name: 'DASHBOARD_AZURE_RESOURCE_PREFIX', value: configuration.prefix }
  { name: 'DASHBOARD_AZURE_COMPONENT_GROUPS', value: string(configuration.componentGroups) }
  { name: 'FACTORY_DASHBOARD_GITHUB_TOKEN', secretRef: 'dashboard-github' }
]

resource app 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${configuration.prefix}-${component}'
  location: configuration.location
  tags: { 'aw-test-source-sha': version, 'aw-test-component': component }
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    managedEnvironmentId: configuration.environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'
      secrets: [for secret in secretNames: {
        name: secret
        keyVaultUrl: '${configuration.vaultUri}secrets/${secret}'
        identity: identity.id
      }]
      ingress: {
        external: dashboardPublic
        targetPort: 8765
        transport: 'http'
        allowInsecure: false
        traffic: empty(previousRevision) ? [{ latestRevision: true, weight: 100 }] : [{ revisionName: previousRevision, weight: 100 }]
      }
    }
    template: {
      revisionSuffix: revisionSuffix
      containers: [{
        name: component
        image: image
        env: concat(environmentVariables, [
          { name: 'AW_TEST_SOURCE_SHA', value: version }
          { name: 'AZURE_CLIENT_ID', value: identity.clientId }
          { name: 'FACTORY_SERVICE_VERSION', value: version }
          { name: 'FACTORY_OTEL_ENABLED', value: 'true' }
          { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: 'https://${configuration.prefix}-collector.internal.${configuration.environmentDomain}' }
        ])
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        probes: [
          { type: 'Liveness', httpGet: { path: '/health/live', port: 8765 }, initialDelaySeconds: 10, periodSeconds: 15 }
          { type: 'Readiness', httpGet: { path: '/health/live', port: 8765 }, initialDelaySeconds: 5, periodSeconds: 10 }
        ]
      }]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

resource authentication 'Microsoft.App/containerApps/authConfigs@2025-01-01' = {
  parent: app
  name: 'current'
  properties: {
    platform: { enabled: true }
    globalValidation: {
      unauthenticatedClientAction: 'RedirectToLoginPage'
      redirectToProvider: 'azureactivedirectory'
      excludedPaths: ['/health/live']
    }
    identityProviders: {
      azureActiveDirectory: {
        enabled: true
        registration: {
          clientId: configuration.entra.dashboardClientId
          clientSecretSettingName: 'dashboard-auth'
          openIdIssuer: '${environment().authentication.loginEndpoint}${configuration.tenantId}/v2.0'
        }
        validation: { allowedAudiences: [configuration.entra.dashboardClientId] }
      }
    }
    httpSettings: { requireHttps: true }
  }
}
