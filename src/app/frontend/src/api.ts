import { ApiError, makeProjectsApi, type ProjectRequest } from './projects/api';

export { ApiError } from './projects/api';
export type { Project, ProjectInput } from './projects/api';

export function projectsApi(base: string, getToken: () => Promise<string>) {
  return makeProjectsApi(projectTransport(base, getToken));
}

export function localProjectsApi(base: string) {
  return makeProjectsApi(projectTransport(base));
}

function projectTransport(base: string, getToken?: () => Promise<string>): ProjectRequest {
  return async (path, method, body, signal) => {
    if (path && !path.startsWith('?')) {
      const segment = path.startsWith('/') ? path.slice(1) : '';
      let decoded = '';
      try {
        decoded = decodeURIComponent(segment);
      } catch {
        throw new Error('Invalid project path');
      }
      if (!segment || decoded === '.' || decoded === '..' || /[/\\?#]/.test(decoded)) {
        throw new Error('Invalid project path');
      }
    }
    if (path.startsWith('?') && path.includes('#')) throw new Error('Invalid project path');
    const headers = new Headers();
    if (getToken) headers.set('Authorization', `Bearer ${await getToken()}`);
    if (body) headers.set('Content-Type', 'application/json');
    const response = await fetch(`${base.replace(/\/$/, '')}/api/v1/projects${path}`, {
      method, headers, body: body && JSON.stringify(body), signal,
    });
    if (!response.ok) throw new ApiError(response.status);
    return response;
  };
}
