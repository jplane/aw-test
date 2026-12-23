param configuration object
param images object
param version string
param revisionSuffix string
param previousRevisions object = {}

var prefix = configuration.prefix
var apiIdentity = configuration.identities.api
var databaseUrl = 'postgresql+psycopg://${apiIdentity.name}@${configuration.databaseHost}/enterprise'
var collectorEndpoint = 'https://${prefix}-collector.internal.${configuration.environmentDomain}'

resource backend 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${prefix}-backend'
  location: configuration.location
  tags: { 'aw-test-source-sha': version, 'aw-test-component': 'app' }
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${apiIdentity.id}': {} } }
  properties: {
    managedEnvironmentId: configuration.environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: {
        external: true
        targetPort: 8000
        transport: 'http'
        allowInsecure: false
        traffic: contains(previousRevisions, 'backend') ? [{ revisionName: previousRevisions.backend, weight: 100 }] : [{ latestRevision: true, weight: 100 }]
      }
    }
    template: {
      revisionSuffix: revisionSuffix
      containers: [{
        name: 'backend'
        image: images['app-backend']
        args: ['uvicorn', 'app.main:create_app', '--factory', '--host', '0.0.0.0', '--port', '8000', '--no-access-log']
        env: [
          { name: 'AW_TEST_SOURCE_SHA', value: version }
          { name: 'AUTH_MODE', value: 'entra' }
          { name: 'DATABASE_URL', value: databaseUrl }
          { name: 'DATABASE_AUTH_MODE', value: 'managed-identity' }
          { name: 'DATABASE_MANAGED_IDENTITY_CLIENT_ID', value: apiIdentity.clientId }
          { name: 'ENTRA_TENANT_ID', value: configuration.tenantId }
          { name: 'ENTRA_API_CLIENT_ID', value: configuration.entra.apiClientId }
          { name: 'CORS_ORIGINS', value: string([configuration.origins.frontend]) }
          { name: 'OTEL_ENABLED', value: 'true' }
          { name: 'OTEL_EXPORTER_OTLP_ENDPOINT', value: collectorEndpoint }
          { name: 'OTEL_SERVICE_VERSION', value: version }
          { name: 'OTEL_DEPLOYMENT_ENVIRONMENT', value: 'development' }
        ]
        resources: { cpu: json('0.5'), memory: '1Gi' }
        probes: [
          { type: 'Startup', httpGet: { path: '/health/live', port: 8000 }, periodSeconds: 5, failureThreshold: 30 }
          { type: 'Liveness', httpGet: { path: '/health/live', port: 8000 }, periodSeconds: 15 }
          { type: 'Readiness', httpGet: { path: '/health/ready', port: 8000 }, periodSeconds: 10, failureThreshold: 3 }
        ]
      }]
      scale: { minReplicas: 1, maxReplicas: 2 }
    }
  }
}

resource frontend 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${prefix}-frontend'
  location: configuration.location
  tags: { 'aw-test-source-sha': version, 'aw-test-component': 'app' }
  dependsOn: [backend]
  properties: {
    managedEnvironmentId: configuration.environmentId
    configuration: {
      activeRevisionsMode: 'Multiple'
      ingress: {
        external: true
        targetPort: 8080
        transport: 'http'
        allowInsecure: false
        traffic: contains(previousRevisions, 'frontend') ? [{ revisionName: previousRevisions.frontend, weight: 100 }] : [{ latestRevision: true, weight: 100 }]
      }
    }
    template: {
      revisionSuffix: revisionSuffix
      containers: [{
        name: 'frontend'
        image: images['app-frontend']
        env: [
          { name: 'AW_TEST_SOURCE_SHA', value: version }
          { name: 'VITE_API_URL', value: configuration.origins.api }
          { name: 'VITE_AUTH_MODE', value: 'entra' }
          { name: 'VITE_ENTRA_TENANT_ID', value: configuration.tenantId }
          { name: 'VITE_ENTRA_SPA_CLIENT_ID', value: configuration.entra.spaClientId }
          { name: 'VITE_ENTRA_API_SCOPE', value: configuration.entra.apiScope }
        ]
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        probes: [
          { type: 'Liveness', httpGet: { path: '/', port: 8080 }, periodSeconds: 15 }
          { type: 'Readiness', httpGet: { path: '/', port: 8080 }, periodSeconds: 10 }
        ]
      }]
      scale: { minReplicas: 0, maxReplicas: 2 }
    }
  }
}
