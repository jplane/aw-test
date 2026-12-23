import { PublicClientApplication } from '@azure/msal-browser';
import { MsalProvider } from '@azure/msal-react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import './style.css';

const rootElement = document.getElementById('root');
if (!rootElement) throw new Error('Missing application root');
const root = createRoot(rootElement);
const {
  VITE_API_URL: apiUrl,
  VITE_ENTRA_TENANT_ID: tenantId,
  VITE_ENTRA_SPA_CLIENT_ID: clientId,
  VITE_ENTRA_API_SCOPE: scope,
} = { ...import.meta.env, ...window.__APP_CONFIG__ };

if (!apiUrl || !tenantId || !clientId || !scope) {
  root.render(<main><p role="alert">Missing application configuration. See the frontend .env.example.</p></main>);
} else {
  const client = new PublicClientApplication({
    auth: {
      clientId,
      authority: `https://login.microsoftonline.com/${tenantId}`,
      redirectUri: `${window.location.origin}/auth-popup.html`,
    },
    cache: { cacheLocation: 'sessionStorage' },
  });
  root.render(<MsalProvider instance={client}><App apiUrl={apiUrl} scope={scope} /></MsalProvider>);
}
