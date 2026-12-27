import { afterEach, expect, it, vi } from 'vitest';
import { localProjectsApi, projectsApi } from './api';

afterEach(() => {
  vi.unstubAllGlobals();
});

it('sends authenticated project writes with a bearer token', async () => {
  const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(new Response(null, { status: 204 }));
  const getToken = vi.fn().mockResolvedValue('api-token');
  vi.stubGlobal('fetch', fetchMock);
  const api = projectsApi('https://api.example.test', getToken);

  await api.save({ name: 'Private', description: null });
  await api.remove('project-id');

  expect(getToken).toHaveBeenCalledTimes(2);
  expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
    'https://api.example.test/api/v1/projects',
    'https://api.example.test/api/v1/projects/project-id',
  ]);
  for (const [, request] of fetchMock.mock.calls) {
    expect(new Headers(request?.headers).get('Authorization')).toBe('Bearer api-token');
  }
  expect(fetchMock.mock.calls[0][1]?.method).toBe('POST');
  expect(fetchMock.mock.calls[1][1]?.method).toBe('DELETE');
});

it('does not send credentials or requests for path traversal identifiers', async () => {
  const fetchMock = vi.fn<typeof fetch>();
  const getToken = vi.fn().mockResolvedValue('api-token');
  vi.stubGlobal('fetch', fetchMock);
  const api = projectsApi('https://api.example.test', getToken);

  for (const id of ['..', '.', 'a/b', 'a\\b']) {
    await expect(api.remove(id)).rejects.toThrow('Invalid project path');
  }
  expect(getToken).not.toHaveBeenCalled();
  expect(fetchMock).not.toHaveBeenCalled();
});

it('keeps local requests unauthenticated', async () => {
  const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(Response.json([]));
  vi.stubGlobal('fetch', fetchMock);
  await localProjectsApi('https://api.example.test').list(0, 25, new AbortController().signal);
  expect(new Headers(fetchMock.mock.calls[0][1]?.headers).has('Authorization')).toBe(false);
});

it('does not send a request if token acquisition fails', async () => {
  const fetchMock = vi.fn<typeof fetch>();
  const getToken = vi.fn().mockRejectedValue(new Error('Session expired'));
  vi.stubGlobal('fetch', fetchMock);
  await expect(projectsApi('https://api.example.test', getToken)
    .list(0, 25, new AbortController().signal)).rejects.toThrow('Session expired');
  expect(fetchMock).not.toHaveBeenCalled();
});
