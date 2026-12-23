param configuration object
param image string
@allowed(['bootstrap', 'migration'])
param operation string

var identity = configuration.identities[operation]
var databaseName = operation == 'bootstrap' ? 'postgres' : 'enterprise'
var command = operation == 'bootstrap' ? ['python', '-m', 'app.bootstrap_database'] : ['alembic', 'upgrade', 'head']

resource job 'Microsoft.App/jobs@2025-01-01' = {
  name: '${configuration.prefix}-${operation}'
  location: configuration.location
  identity: { type: 'UserAssigned', userAssignedIdentities: { '${identity.id}': {} } }
  properties: {
    environmentId: configuration.environmentId
    configuration: {
      triggerType: 'Manual'
      replicaTimeout: 600
      replicaRetryLimit: 0
      manualTriggerConfig: { parallelism: 1, replicaCompletionCount: 1 }
    }
    template: {
      containers: [{
        name: operation
        image: image
        command: command
        env: [
          { name: 'DATABASE_URL', value: 'postgresql+psycopg://${identity.name}@${configuration.databaseHost}/${databaseName}' }
          { name: 'DATABASE_AUTH_MODE', value: 'managed-identity' }
          { name: 'DATABASE_MANAGED_IDENTITY_CLIENT_ID', value: identity.clientId }
          { name: 'DATABASE_RUNTIME_NAME', value: configuration.identities.api.name }
          { name: 'DATABASE_RUNTIME_OID', value: configuration.identities.api.principalId }
          { name: 'DATABASE_MIGRATION_NAME', value: configuration.identities.migration.name }
          { name: 'DATABASE_MIGRATION_OID', value: configuration.identities.migration.principalId }
        ]
        resources: { cpu: json('0.5'), memory: '1Gi' }
      }]
    }
  }
}
