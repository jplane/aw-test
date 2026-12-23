param location string
param prefix string
param environmentId string
param identity object
param ingestion object

resource collector 'Microsoft.App/containerApps@2025-01-01' = {
  name: '${prefix}-collector'
  location: location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    managedEnvironmentId: environmentId
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: { external: false, targetPort: 4318, transport: 'http', allowInsecure: false }
    }
    template: {
      terminationGracePeriodSeconds: 30
      containers: [{
        name: 'collector'
        image: 'otel/opentelemetry-collector-contrib@sha256:8164eab2e6bca9c9b0837a8d2f118a6618489008a839db7f9d6510e66be3923c'
        args: ['--config=env:OTEL_CONFIG']
        env: [
          { name: 'OTEL_CONFIG', value: loadTextContent('collector.yaml') }
          { name: 'AZURE_CLIENT_ID', value: identity.clientId }
          { name: 'AZURE_TRACES_ENDPOINT', value: ingestion.tracesEndpoint }
          { name: 'AZURE_LOGS_ENDPOINT', value: ingestion.logsEndpoint }
          { name: 'AZURE_METRICS_ENDPOINT', value: ingestion.metricsEndpoint }
        ]
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
        probes: [
          { type: 'Liveness', httpGet: { path: '/', port: 13133 }, initialDelaySeconds: 10, periodSeconds: 15 }
          { type: 'Readiness', httpGet: { path: '/', port: 13133 }, initialDelaySeconds: 5, periodSeconds: 10 }
        ]
      }]
      scale: { minReplicas: 1, maxReplicas: 1 }
    }
  }
}

output endpoint string = 'https://${collector.properties.configuration.ingress.fqdn}'
