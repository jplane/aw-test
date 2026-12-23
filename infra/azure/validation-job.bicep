param configuration object
param image string
param runId string

resource job 'Microsoft.App/jobs@2025-01-01' = {
  name: '${configuration.prefix}-telemetry-validation'
  location: configuration.location
  properties: {
    environmentId: configuration.environmentId
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 180
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [{
        name: 'validation'
        image: image
        command: ['python', '-c', loadTextContent('../../scripts/azure_telemetry_smoke.py')]
        env: [
          {
            name: 'COLLECTOR_ENDPOINT'
            value: 'https://${configuration.prefix}-collector.internal.${configuration.environmentDomain}'
          }
          { name: 'VALIDATION_RUN_ID', value: runId }
        ]
        resources: { cpu: json('0.25'), memory: '0.5Gi' }
      }]
    }
  }
}
