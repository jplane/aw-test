import { lazy, Suspense } from 'react';
import { LocalApp } from './LocalApp';

const EntraApp = lazy(() => import('./EntraApp'));

export function AppRoot({ config }: { config: NonNullable<Window['__APP_CONFIG__']> }) {
  const {
    VITE_API_URL: apiUrl,
    VITE_ENTRA_TENANT_ID: tenantId,
    VITE_ENTRA_SPA_CLIENT_ID: clientId,
    VITE_ENTRA_API_SCOPE: scope,
    VITE_AUTH_MODE: configuredMode,
  } = config;
  const mode = configuredMode || 'entra';
  if (mode === 'local' && apiUrl) return <LocalApp apiUrl={apiUrl} />;
  if (mode === 'entra' && apiUrl && tenantId && clientId && scope) {
    return (
      <Suspense fallback={<main><p role="status">Loading sign-in...</p></main>}>
        <EntraApp apiUrl={apiUrl} tenantId={tenantId} clientId={clientId} scope={scope} />
      </Suspense>
    );
  }
  return <main><p role="alert">Invalid or missing application configuration. See the development guide.</p></main>;
}
