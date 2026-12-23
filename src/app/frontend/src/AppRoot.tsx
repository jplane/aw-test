import { lazy, Suspense, useEffect, useState, type ReactNode } from 'react';
import { LocalApp } from './LocalApp';

const EntraApp = lazy(() => import('./EntraApp'));

function ModeGate({ apiUrl, mode, children }: {
  apiUrl: string; mode: 'entra' | 'local'; children: ReactNode;
}) {
  const [result, setResult] = useState<{ apiUrl: string; mode: string; error: string | null }>();

  useEffect(() => {
    const controller = new AbortController();
    async function checkMode() {
      try {
        const response = await fetch(`${apiUrl.replace(/\/$/, '')}/api/v1/auth-mode`, {
          cache: 'no-store', signal: controller.signal,
        });
        if (!response.ok) throw new Error('Mode unavailable');
        const data: unknown = await response.json();
        if (!data || typeof data !== 'object' || !('auth_mode' in data)
          || (data.auth_mode !== 'entra' && data.auth_mode !== 'local')) {
          throw new Error('Invalid mode');
        }
        if (!controller.signal.aborted) {
          setResult({
            apiUrl,
            mode,
            error: data.auth_mode === mode
              ? null : 'Authentication mode mismatch. Configure the frontend and API to use the same mode.',
          });
        }
      } catch {
        if (!controller.signal.aborted) {
          setResult({ apiUrl, mode, error: 'Cannot verify the API authentication mode. Check the API and reload.' });
        }
      }
    }
    void checkMode();
    return () => controller.abort();
  }, [apiUrl, mode]);

  if (!result || result.apiUrl !== apiUrl || result.mode !== mode) {
    return <main><p role="status">Checking API authentication mode...</p></main>;
  }
  if (result.error) return <main><p role="alert">{result.error}</p></main>;
  return children;
}

export function AppRoot({ config }: { config: NonNullable<Window['__APP_CONFIG__']> }) {
  const {
    VITE_API_URL: apiUrl,
    VITE_ENTRA_TENANT_ID: tenantId,
    VITE_ENTRA_SPA_CLIENT_ID: clientId,
    VITE_ENTRA_API_SCOPE: scope,
    VITE_AUTH_MODE: configuredMode,
  } = config;
  const mode = configuredMode || 'entra';
  if (mode === 'local' && apiUrl) {
    return <ModeGate key={`${mode}:${apiUrl}`} apiUrl={apiUrl} mode={mode}><LocalApp apiUrl={apiUrl} /></ModeGate>;
  }
  if (mode === 'entra' && apiUrl && tenantId && clientId && scope) {
    return (
      <ModeGate key={`${mode}:${apiUrl}`} apiUrl={apiUrl} mode={mode}>
        <Suspense fallback={<main><p role="status">Loading sign-in...</p></main>}>
          <EntraApp apiUrl={apiUrl} tenantId={tenantId} clientId={clientId} scope={scope} />
        </Suspense>
      </ModeGate>
    );
  }
  return <main><p role="alert">Invalid or missing application configuration. See the development guide.</p></main>;
}
