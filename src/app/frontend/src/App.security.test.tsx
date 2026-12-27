import { InteractionStatus } from '@azure/msal-browser';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { App } from './App';

const auth = vi.hoisted(() => ({
  accounts: [] as { homeAccountId: string; username: string }[],
  silent: vi.fn(),
  popup: vi.fn(),
  login: vi.fn(),
  setActive: vi.fn(),
}));

vi.mock('@azure/msal-react', () => {
  const instance = {
    getActiveAccount: () => null,
    acquireTokenSilent: auth.silent,
    acquireTokenPopup: auth.popup,
    loginPopup: auth.login,
    setActiveAccount: auth.setActive,
  };
  return { useMsal: () => ({ instance, accounts: auth.accounts, inProgress: InteractionStatus.None }) };
});

const fetchMock = vi.fn<typeof fetch>();
const project = {
  id: 'one', name: 'Private project', description: null, created_at: '', updated_at: '',
};

function open() {
  return render(<App apiUrl="http://localhost:8000" scope="api://id/access_as_user" />);
}

function signedIn() {
  auth.accounts = [{ homeAccountId: 'owner', username: 'owner@example.test' }];
  auth.silent.mockResolvedValue({ accessToken: 'api-token' });
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal('fetch', fetchMock);
  auth.accounts = [];
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

it('does not request projects while signed out', () => {
  open();
  expect(screen.getByRole('button', { name: 'Sign in with Microsoft' })).toBeEnabled();
  expect(fetchMock).not.toHaveBeenCalled();
});

it('creates a project using the selected account API access token', async () => {
  signedIn();
  fetchMock
    .mockResolvedValueOnce(Response.json([]))
    .mockResolvedValueOnce(Response.json(project, { status: 201 }))
    .mockResolvedValueOnce(Response.json([project]));
  const user = userEvent.setup();
  open();

  expect(await screen.findByRole('list')).toBeEmptyDOMElement();
  await user.type(screen.getByRole('textbox', { name: 'Name' }), project.name);
  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(await screen.findByRole('heading', { name: project.name })).toBeVisible();
  expect(auth.silent).toHaveBeenCalledWith({
    account: auth.accounts[0], scopes: ['api://id/access_as_user'],
  });
  const [url, request] = fetchMock.mock.calls[1];
  expect(url).toBe('http://localhost:8000/api/v1/projects');
  expect(request?.method).toBe('POST');
  expect(new Headers(request?.headers).get('Authorization')).toBe('Bearer api-token');
  expect(request?.body).toBe(JSON.stringify({ name: project.name, description: null }));
});

it('offers interactive recovery when the API rejects the session', async () => {
  signedIn();
  fetchMock
    .mockResolvedValueOnce(new Response(null, { status: 401 }))
    .mockResolvedValueOnce(Response.json([project]));
  auth.popup.mockResolvedValue({ accessToken: 'refreshed' });
  open();

  expect(await screen.findByRole('alert')).toHaveTextContent('Your session needs attention.');
  await userEvent.click(screen.getByRole('button', { name: 'Reconnect' }));
  await waitFor(() => expect(auth.popup).toHaveBeenCalledWith({
    account: auth.accounts[0], scopes: ['api://id/access_as_user'],
  }));
  expect(await screen.findByRole('heading', { name: project.name })).toBeVisible();
});

it('uses the newly selected account for project requests', async () => {
  auth.accounts = [
    { homeAccountId: 'one', username: 'one@example.test' },
    { homeAccountId: 'two', username: 'two@example.test' },
  ];
  auth.silent
    .mockResolvedValueOnce({ accessToken: 'one-token' })
    .mockResolvedValueOnce({ accessToken: 'two-token' });
  fetchMock
    .mockImplementationOnce(async () => Response.json([{ ...project, name: 'First account project' }]))
    .mockImplementationOnce(async () => Response.json([{ ...project, name: 'Second account project' }]));
  const user = userEvent.setup();
  open();

  expect(auth.silent).not.toHaveBeenCalled();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Account' }), 'one');
  await waitFor(() => expect(auth.silent).toHaveBeenCalledWith({
    account: auth.accounts[0], scopes: ['api://id/access_as_user'],
  }));
  expect(await screen.findByRole('heading', { name: 'First account project' })).toBeVisible();
  await user.selectOptions(screen.getByRole('combobox', { name: 'Account' }), 'two');
  await waitFor(() => expect(auth.silent).toHaveBeenCalledWith({
    account: auth.accounts[1], scopes: ['api://id/access_as_user'],
  }));
  expect(await screen.findByRole('heading', { name: 'Second account project' })).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'First account project' })).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.map(([, request]) => new Headers(request?.headers).get('Authorization')))
    .toEqual(['Bearer one-token', 'Bearer two-token']);
  expect(auth.setActive).toHaveBeenLastCalledWith(auth.accounts[1]);
});
