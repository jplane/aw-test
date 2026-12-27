import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { AppShell } from './AppShell';

afterEach(cleanup);

it('shows the signed-out action without rendering private content', async () => {
  const signIn = vi.fn();
  render(<AppShell accounts={[]} selectedAccount={undefined} busy={false} error=""
    onSelectAccount={vi.fn()} onSignIn={signIn} onSignOut={vi.fn()}>
    <p>Private content</p>
  </AppShell>);
  expect(screen.queryByText('Private content')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Sign in with Microsoft' }));
  expect(signIn).toHaveBeenCalledOnce();
});

it('presents selected account choices and delegates selection and sign-out', async () => {
  const select = vi.fn();
  const signOut = vi.fn();
  render(<AppShell accounts={[{ id: 'one', username: 'one@example.test' }, { id: 'two', username: 'two@example.test' }]}
    selectedAccount="one" busy={false} error="" onSelectAccount={select} onSignIn={vi.fn()} onSignOut={signOut}>
    <p>Projects content</p>
  </AppShell>);
  expect(screen.getByText('Projects content')).toBeVisible();
  await userEvent.selectOptions(screen.getByRole('combobox', { name: 'Account' }), 'two');
  expect(select).toHaveBeenCalledWith('two');
  await userEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  expect(signOut).toHaveBeenCalledOnce();
});
