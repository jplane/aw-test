// Temporary shared-head review isolation probe; do not merge.
import { InteractionRequiredAuthError, InteractionStatus } from '@azure/msal-browser';
import { useMsal } from '@azure/msal-react';
import { useMemo, useState } from 'react';
import { projectsApi } from './api';
import { Projects } from './projects/Projects';
import { AppShell } from './shell/AppShell';

export function App({ apiUrl, scope }: { apiUrl: string; scope: string }) {
  const { instance, accounts, inProgress } = useMsal();
  const [selected, setSelected] = useState('');
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const active = instance.getActiveAccount()?.homeAccountId;
  const account = accounts.find(({ homeAccountId }) => homeAccountId === selected)
    ?? accounts.find(({ homeAccountId }) => homeAccountId === active)
    ?? (accounts.length === 1 ? accounts[0] : null);
  const api = useMemo(() => projectsApi(apiUrl, async () => {
    if (!account) throw new Error('No account selected');
    const response = await instance.acquireTokenSilent({ account, scopes: [scope] });
    return response.accessToken;
  }), [account, apiUrl, instance, scope]);

  async function signIn() {
    setError('');
    try {
      const result = await instance.loginPopup({ scopes: [scope] });
      instance.setActiveAccount(result.account);
      setSelected(result.account.homeAccountId);
    } catch {
      setError('Sign-in did not finish. Please try again.');
    }
  }

  async function signOut() {
    if (!account) return;
    setError('');
    try {
      await instance.logoutPopup({ account, postLogoutRedirectUri: `${window.location.origin}/auth-popup.html` });
      setSelected('');
    } catch {
      setError('Sign-out did not finish. Please try again.');
    }
  }

  async function reconnect() {
    if (!account) return;
    setError('');
    try {
      await instance.acquireTokenPopup({ account, scopes: [scope] });
      setRevision((value) => value + 1);
    } catch {
      setError('Could not restore your session. Please try again.');
    }
  }

  const busy = inProgress !== InteractionStatus.None;
  return (
    <AppShell accounts={accounts.map(({ homeAccountId, username }) => ({ id: homeAccountId, username }))}
      selectedAccount={account?.homeAccountId} busy={busy} error={error}
      onSignIn={signIn} onSignOut={signOut} onSelectAccount={(id) => {
        const next = accounts.find(({ homeAccountId }) => homeAccountId === id);
        if (next) {
          instance.setActiveAccount(next);
          setSelected(next.homeAccountId);
          setError('');
        }
      }}>
      {account && (
        <Projects key={account.homeAccountId} api={api} reconnect={reconnect} sessionRevision={revision}
          authBusy={busy} interactionRequired={(cause) => cause instanceof InteractionRequiredAuthError} />
      )}
    </AppShell>
  );
}
