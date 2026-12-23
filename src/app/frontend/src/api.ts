export type ProjectInput = { name: string; description: string | null };
export type Project = ProjectInput & { id: string; created_at: string; updated_at: string };

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`API request failed (${status})`);
  }
}

export function projectsApi(base: string, getToken: () => Promise<string>) {
  return makeProjectsApi(base, getToken);
}

export function localProjectsApi(base: string) {
  return makeProjectsApi(base);
}

function makeProjectsApi(base: string, getToken?: () => Promise<string>) {
  async function send(
    path: string,
    method: string,
    body?: ProjectInput,
    signal?: AbortSignal,
  ): Promise<Response> {
    const headers = new Headers();
    if (getToken) headers.set('Authorization', `Bearer ${await getToken()}`);
    if (body) headers.set('Content-Type', 'application/json');
    const response = await fetch(`${base.replace(/\/$/, '')}/api/v1/projects${path}`, {
      method, headers, body: body && JSON.stringify(body), signal,
    });
    if (!response.ok) throw new ApiError(response.status);
    return response;
  }

  return {
    async list(offset: number, limit: number, signal: AbortSignal): Promise<Project[]> {
      return (await send(`?offset=${offset}&limit=${limit}`, 'GET', undefined, signal)).json();
    },
    async save(project: ProjectInput, id?: string): Promise<void> {
      await send(id ? `/${encodeURIComponent(id)}` : '', id ? 'PUT' : 'POST', project);
    },
    async remove(id: string): Promise<void> {
      await send(`/${encodeURIComponent(id)}`, 'DELETE');
    },
  };
}
