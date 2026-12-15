import { InteractionRequiredAuthError, InteractionStatus } from '@azure/msal-browser';
import { useMsal } from '@azure/msal-react';
import { useMemo, useState } from 'react';
import { projectsApi } from './api';
import { Projects } from './projects/Projects';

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
    <main>
      <header>
        <h1>Projects</h1>
        {account && <button disabled={busy} onClick={signOut}>Sign out</button>}
      </header>
      {error && <p role="alert">{error}</p>}
      {accounts.length > 1 && (
        <label>Account
          <select value={account?.homeAccountId ?? ''} disabled={busy} onChange={(event) => {
            const next = accounts.find(({ homeAccountId }) => homeAccountId === event.target.value);
            if (next) {
              instance.setActiveAccount(next);
              setSelected(next.homeAccountId);
              setError('');
            }
          }}>
            {!account && <option value="" disabled>Select an account</option>}
            {accounts.map((entry) => (
              <option key={entry.homeAccountId} value={entry.homeAccountId}>{entry.username}</option>
            ))}
          </select>
        </label>
      )}
      {account ? (
        <Projects key={account.homeAccountId} api={api} reconnect={reconnect} sessionRevision={revision}
          authBusy={busy} interactionRequired={(cause) => cause instanceof InteractionRequiredAuthError} />
      ) : accounts.length < 2 && (
        <button disabled={busy} onClick={signIn}>Sign in with Microsoft</button>
      )}
    </main>
  );
}
