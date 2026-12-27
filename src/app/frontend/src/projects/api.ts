export type ProjectInput = { name: string; description: string | null };
export type Project = ProjectInput & { id: string; created_at: string; updated_at: string };

export class ApiError extends Error {
  constructor(readonly status: number) {
    super(`API request failed (${status})`);
  }
}

export type ProjectRequest = (
  path: string, method: 'GET' | 'POST' | 'PUT' | 'DELETE',
  body?: ProjectInput, signal?: AbortSignal,
) => Promise<Response>;

export function makeProjectsApi(send: ProjectRequest) {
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
