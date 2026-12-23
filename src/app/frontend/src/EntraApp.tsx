import { PublicClientApplication } from '@azure/msal-browser';
import { MsalProvider } from '@azure/msal-react';
import { useMemo } from 'react';
import { App } from './App';

export default function EntraApp({ apiUrl, tenantId, clientId, scope }: {
  apiUrl: string; tenantId: string; clientId: string; scope: string;
}) {
  const client = useMemo(() => new PublicClientApplication({
    auth: {
      clientId,
      authority: `https://login.microsoftonline.com/${tenantId}`,
      redirectUri: `${window.location.origin}/auth-popup.html`,
    },
    cache: { cacheLocation: 'sessionStorage' },
  }), [clientId, tenantId]);
  return <MsalProvider instance={client}><App apiUrl={apiUrl} scope={scope} /></MsalProvider>;
}
