import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { AppRoot } from './AppRoot';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('initializes the real Entra sign-in shell without requesting project data', async () => {
  const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(Response.json({ auth_mode: 'entra' }));
  vi.stubGlobal('fetch', fetchMock);
  render(<AppRoot config={{
    VITE_API_URL: 'http://localhost:8000',
    VITE_ENTRA_TENANT_ID: '11111111-1111-4111-8111-111111111111',
    VITE_ENTRA_SPA_CLIENT_ID: '22222222-2222-4222-8222-222222222222',
    VITE_ENTRA_API_SCOPE: 'api://33333333-3333-4333-8333-333333333333/access_as_user',
  }} />);
  expect(await screen.findByRole('button', { name: 'Sign in with Microsoft' })).toBeVisible();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(fetchMock.mock.calls[0][0]).toBe('http://localhost:8000/api/v1/auth-mode');
});
