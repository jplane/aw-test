import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { AppRoot } from './AppRoot';

vi.mock('./EntraApp', () => ({
  default: ({ tenantId }: { tenantId: string }) => <p>Entra tenant: {tenantId}</p>,
}));

const fetchMock = vi.fn<typeof fetch>();
const project = {
  id: 'one', name: 'Local project', description: null, created_at: '', updated_at: '',
};

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it('uses local projects without sign-in or an authorization header', async () => {
  fetchMock
    .mockResolvedValueOnce(Response.json({ auth_mode: 'local' }))
    .mockResolvedValueOnce(Response.json([]))
    .mockResolvedValueOnce(Response.json(project, { status: 201 }))
    .mockResolvedValueOnce(Response.json([project]));
  const user = userEvent.setup();
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);

  expect(await screen.findByText('Local development mode: authentication is disabled.')).toBeVisible();
  expect(screen.queryByRole('button', { name: /sign in/i })).not.toBeInTheDocument();
  await screen.findByText('No projects yet. Create one above.');
  await user.type(screen.getByRole('textbox', { name: 'Name' }), project.name);
  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(await screen.findByRole('heading', { name: project.name })).toBeVisible();
  for (const [, request] of fetchMock.mock.calls) {
    expect(new Headers(request?.headers).has('Authorization')).toBe(false);
  }
});

it('reports a local API authentication mismatch without prompting for sign-in', async () => {
  fetchMock
    .mockResolvedValueOnce(Response.json({ auth_mode: 'local' }))
    .mockResolvedValueOnce(new Response(null, { status: 401 }));
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Check the authentication configuration.');
  expect(screen.queryByRole('button', { name: 'Reconnect' })).not.toBeInTheDocument();
});

it('defaults to Entra and rejects missing or invalid configuration', async () => {
  const config = {
    VITE_API_URL: 'http://localhost:8000',
    VITE_ENTRA_TENANT_ID: 'tenant',
    VITE_ENTRA_SPA_CLIENT_ID: 'client',
    VITE_ENTRA_API_SCOPE: 'scope',
  };
  fetchMock.mockResolvedValueOnce(Response.json({ auth_mode: 'entra' }));
  const { rerender } = render(<AppRoot config={config} />);
  expect(await screen.findByText('Entra tenant: tenant')).toBeVisible();
  rerender(<AppRoot config={{ VITE_API_URL: config.VITE_API_URL }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('Invalid or missing');
  rerender(<AppRoot config={{ ...config, VITE_AUTH_MODE: 'invalid' }} />);
  expect(screen.getByRole('alert')).toHaveTextContent('Invalid or missing');
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('blocks the Entra interface when the API is in local mode', async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ auth_mode: 'local' }));
  render(<AppRoot config={{
    VITE_API_URL: 'http://localhost:8000',
    VITE_ENTRA_TENANT_ID: 'tenant',
    VITE_ENTRA_SPA_CLIENT_ID: 'client',
    VITE_ENTRA_API_SCOPE: 'scope',
  }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Authentication mode mismatch');
  expect(screen.queryByText('Entra tenant: tenant')).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('blocks the local interface when the API is in Entra mode', async () => {
  fetchMock.mockResolvedValueOnce(Response.json({ auth_mode: 'entra' }));
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Authentication mode mismatch');
  expect(screen.queryByRole('form', { name: 'New project' })).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it('does not enable projects until the API mode has been verified', async () => {
  let resolve!: (response: Response) => void;
  fetchMock
    .mockReturnValueOnce(new Promise<Response>((done) => { resolve = done; }))
    .mockResolvedValueOnce(Response.json([]));
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);
  expect(screen.getByRole('status')).toHaveTextContent('Checking API authentication mode');
  expect(screen.queryByRole('form', { name: 'New project' })).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledTimes(1);
  resolve(Response.json({ auth_mode: 'local' }));
  expect(await screen.findByText('No projects yet. Create one above.')).toBeVisible();
});

it('fails closed when the API mode cannot be verified', async () => {
  fetchMock.mockResolvedValueOnce(new Response(null, { status: 404 }));
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Cannot verify the API authentication mode');
  expect(screen.queryByRole('form', { name: 'New project' })).not.toBeInTheDocument();
  expect(fetchMock).toHaveBeenCalledTimes(1);
});

it.each([{}, { auth_mode: 'unknown' }, null])('rejects an invalid API mode response', async (data) => {
  fetchMock.mockResolvedValueOnce(Response.json(data));
  render(<AppRoot config={{ VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local' }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Cannot verify the API authentication mode');
  expect(screen.queryByRole('form', { name: 'New project' })).not.toBeInTheDocument();
});

it('rechecks the mode before using a different API', async () => {
  let resolve!: (response: Response) => void;
  fetchMock
    .mockResolvedValueOnce(Response.json({ auth_mode: 'local' }))
    .mockResolvedValueOnce(Response.json([]))
    .mockReturnValueOnce(new Promise<Response>((done) => { resolve = done; }));
  const { rerender } = render(<AppRoot config={{
    VITE_API_URL: 'http://localhost:8000', VITE_AUTH_MODE: 'local',
  }} />);
  expect(await screen.findByText('No projects yet. Create one above.')).toBeVisible();
  rerender(<AppRoot config={{
    VITE_API_URL: 'http://localhost:8001', VITE_AUTH_MODE: 'local',
  }} />);
  expect(screen.queryByRole('form', { name: 'New project' })).not.toBeInTheDocument();
  resolve(Response.json({ auth_mode: 'entra' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Authentication mode mismatch');
  expect(fetchMock).toHaveBeenCalledTimes(3);
});
