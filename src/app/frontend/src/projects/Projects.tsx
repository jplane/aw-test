import { useEffect, useState, type FormEvent } from 'react';
import { ApiError, makeProjectsApi, type Project } from './api';
import styles from './Projects.module.css';

const pageSize = 25;

function message(cause: unknown) {
  if (cause instanceof ApiError) {
    if (cause.status === 401) return 'The API rejected the request. Check the authentication configuration.';
    if (cause.status === 403) return 'Your account does not have permission to access projects.';
    if (cause.status === 404) return 'This project no longer exists.';
    if (cause.status === 422) return 'Check the project name and description and try again.';
  }
  return 'The request failed. Please try again.';
}

export function Projects({ api, reconnect, authBusy, interactionRequired, sessionRevision, allowReconnect = true }: {
  api: ReturnType<typeof makeProjectsApi>;
  reconnect: () => Promise<void>;
  authBusy: boolean;
  interactionRequired: (cause: unknown) => boolean;
  sessionRevision: number;
  allowReconnect?: boolean;
}) {
  const [page, setPage] = useState(0);
  const [revision, setRevision] = useState(0);
  const [projects, setProjects] = useState<Project[]>([]);
  const [loadedFor, setLoadedFor] = useState<{ api: typeof api; page: number; revision: number; sessionRevision: number }>();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<{ cause: unknown }>();
  const [writeError, setWriteError] = useState<{ cause: unknown; sessionRevision: number }>();
  const [saving, setSaving] = useState(false);
  const [savePending, setSavePending] = useState(false);
  const [editId, setEditId] = useState<string>();
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError(undefined);
    api.list(page * pageSize, pageSize + 1, controller.signal).then((entries) => {
      if (!controller.signal.aborted) {
        setProjects(entries);
        setLoadedFor({ api, page, revision, sessionRevision });
      }
    }).catch((cause: unknown) => {
      if (!controller.signal.aborted) setLoadError({ cause });
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false);
    });
    return () => controller.abort();
  }, [api, page, revision, sessionRevision]);

  function resetForm() {
    setName('');
    setDescription('');
    setEditId(undefined);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setSavePending(true);
    setWriteError(undefined);
    try {
      await api.save({ name: name.trim(), description: description.trim() || null }, editId);
      if (!editId) setPage(0);
      resetForm();
      setRevision((value) => value + 1);
    } catch (cause) {
      setWriteError({ cause, sessionRevision });
    } finally {
      setSaving(false);
      setSavePending(false);
    }
  }

  async function remove(project: Project) {
    if (!window.confirm(`Delete "${project.name}"?`)) return;
    setSaving(true);
    setWriteError(undefined);
    try {
      await api.remove(project.id);
      if (editId === project.id) resetForm();
      if (projects.length === 1 && page > 0) setPage(page - 1);
      setRevision((value) => value + 1);
    } catch (cause) {
      setWriteError({ cause, sessionRevision });
    } finally {
      setSaving(false);
    }
  }

  const currentWriteError = writeError?.sessionRevision === sessionRevision ? writeError : undefined;
  const visibleCount = Math.min(projects.length, pageSize);
  const error = currentWriteError ?? loadError;
  const expired = allowReconnect && error && (
    (error.cause instanceof ApiError && error.cause.status === 401)
    || interactionRequired(error.cause)
  );
  return (
    <>
      {error && (
        <p role="alert">{expired ? 'Your session needs attention.' : message(error.cause)}{' '}
          {expired && <button disabled={authBusy} onClick={reconnect}>Reconnect</button>}
          {!expired && !currentWriteError && <button onClick={() => setRevision((value) => value + 1)}>Retry</button>}
        </p>
      )}
      <div className={styles.layout}>
        <form className={styles.form} aria-label={editId ? 'Edit project' : 'New project'} onSubmit={save}>
          <fieldset disabled={saving || authBusy || expired}>
            <legend>{editId ? 'Edit project' : 'New project'}</legend>
            <label>Name <input required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></label>
            <label>Description <textarea maxLength={4000} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
            <button disabled={!name.trim()} type="submit">
              {savePending ? (editId ? 'Saving...' : 'Creating...') : (editId ? 'Save changes' : 'Create project')}
            </button>
            {editId && <button type="button" onClick={() => {
              setWriteError(undefined);
              resetForm();
            }}>Cancel</button>}
            {!editId && (name || description) && <button type="button" onClick={() => {
              setWriteError(undefined);
              resetForm();
            }}>Clear form</button>}
          </fieldset>
        </form>
        <div className={styles.results}>
          {loading ? <p role="status">Loading projects...</p> : !loadError && (
            <>
              {loadedFor?.api === api && loadedFor.page === page && loadedFor.revision === revision
                && loadedFor.sessionRevision === sessionRevision && (
                <p role="status">Page {page + 1}: {visibleCount} {visibleCount === 1 ? 'project' : 'projects'} shown.</p>
              )}
              {projects.length === 0 && <p>{page === 0 ? 'No projects yet. Create one using the form.' : 'No projects on this page.'}</p>}
              <ul className={styles.list} aria-label="Your projects">
                {projects.slice(0, pageSize).map((project) => (
                  <li key={project.id}>
                    <h2>{project.name}</h2>
                    {project.description && <p className={styles.description}>{project.description}</p>}
                    <button disabled={saving || authBusy || expired} onClick={() => {
                      setWriteError(undefined);
                      setEditId(project.id);
                      setName(project.name);
                      setDescription(project.description ?? '');
                    }}>Edit</button>{' '}
                    <button disabled={saving || authBusy || expired} onClick={() => remove(project)}>Delete</button>
                  </li>
                ))}
              </ul>
              {(page > 0 || projects.length > pageSize) && (
                <nav aria-label="Project pages">
                  <button disabled={page === 0 || saving} onClick={() => setPage(page - 1)}>Previous</button>{' '}
                  <button disabled={projects.length <= pageSize || saving} onClick={() => setPage(page + 1)}>Next</button>
                </nav>
              )}
            </>
          )}
        </div>
      </div>
    </>
  );
}
