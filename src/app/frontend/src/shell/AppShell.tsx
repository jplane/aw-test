import type { ReactNode } from 'react';

type Account = { id: string; username: string };

export function AppShell({ accounts, selectedAccount, busy, error, onSelectAccount, onSignIn, onSignOut, children }: {
  accounts: Account[];
  selectedAccount: string | undefined;
  busy: boolean;
  error: string;
  onSelectAccount: (id: string) => void;
  onSignIn: () => void;
  onSignOut: () => void;
  children: ReactNode;
}) {
  const account = accounts.find((entry) => entry.id === selectedAccount);
  return (
    <main>
      <header>
        <h1>Projects</h1>
        {selectedAccount !== undefined && <button disabled={busy} onClick={onSignOut}>Sign out</button>}
      </header>
      {account && <p className="account-identity">Signed in as <strong>{account.username}</strong></p>}
      {error && <p role="alert">{error}</p>}
      {accounts.length > 1 && (
        <label>Account
          <select value={selectedAccount ?? ''} disabled={busy} onChange={(event) => onSelectAccount(event.target.value)}>
            {selectedAccount === undefined && <option value="" disabled>Select an account</option>}
            {accounts.map((entry) => (
              <option key={entry.id} value={entry.id}>{entry.username}</option>
            ))}
          </select>
        </label>
      )}
      {selectedAccount !== undefined ? children : accounts.length < 2 && (
        <button disabled={busy} onClick={onSignIn}>Sign in with Microsoft</button>
      )}
    </main>
  );
}
