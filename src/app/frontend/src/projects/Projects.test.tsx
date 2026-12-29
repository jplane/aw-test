import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../api';
import { Projects } from './Projects';
import styles from './Projects.module.css';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('places the form and results in a responsive two-column layout', async () => {
  const project = { id: 'project-1', name: 'Alpha', description: null, created_at: '', updated_at: '' };
  const api = { list: vi.fn().mockResolvedValue([project]), save: vi.fn(), remove: vi.fn() };
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  const form = screen.getByRole('form', { name: 'New project' });
  const list = await screen.findByRole('list', { name: 'Your projects' });
  const results = list.parentElement;
  expect(results).toHaveClass(styles.results);
  expect(form.parentElement).toHaveClass(styles.layout);
  expect(results?.parentElement).toBe(form.parentElement);
  expect(form.nextElementSibling).toBe(results);

  const style = document.createElement('style');
  style.textContent = readFileSync(resolve('src/projects/Projects.module.css'), 'utf8');
  document.head.append(style);
  try {
    const rules = Array.from(style.sheet!.cssRules);
    const base = rules.find((rule) => rule instanceof CSSStyleRule && rule.selectorText === '.layout') as CSSStyleRule;
    const wide = rules.find((rule) => rule instanceof CSSMediaRule && rule.conditionText === '(min-width: 48rem)') as CSSMediaRule;
    const wideLayout = Array.from(wide.cssRules).find((rule) => rule instanceof CSSStyleRule && rule.selectorText === '.layout') as CSSStyleRule;
    expect(base.style.display).toBe('grid');
    expect(base.style.getPropertyValue('grid-template-columns')).toBe('minmax(0, 1fr)');
    expect(wideLayout.style.getPropertyValue('grid-template-columns')).toBe('repeat(2, minmax(0, 1fr))');
  } finally {
    style.remove();
  }
});

it('keeps a project when Delete confirmation is declined', async () => {
  const project = { id: 'project-1', name: 'Alpha', description: null, created_at: '', updated_at: '' };
  const api = { list: vi.fn().mockResolvedValue([project]), save: vi.fn(), remove: vi.fn() };
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);
  const user = userEvent.setup();

  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await user.click(await screen.findByRole('button', { name: 'Delete' }));

  expect(confirm).toHaveBeenCalledWith('Delete "Alpha"?');
  expect(api.remove).not.toHaveBeenCalled();
  expect(screen.getByRole('heading', { name: 'Alpha' })).toBeVisible();
  confirm.mockRestore();
});

it('clears entered and whitespace-only values without making requests', async () => {
  const api = { list: vi.fn().mockResolvedValue([]), save: vi.fn(), remove: vi.fn() };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await screen.findByText('No projects yet. Create one using the form.');
  expect(screen.queryByRole('button', { name: 'Clear form' })).not.toBeInTheDocument();
  await user.type(screen.getByLabelText('Name'), '   ');
  await user.type(screen.getByLabelText('Description'), 'Draft description');
  await user.click(screen.getByRole('button', { name: 'Clear form' }));

  expect(screen.getByRole('form', { name: 'New project' })).toBeVisible();
  expect(screen.getByLabelText('Name')).toHaveValue('');
  expect(screen.getByLabelText('Description')).toHaveValue('');
  expect(screen.queryByRole('button', { name: 'Clear form' })).not.toBeInTheDocument();
  expect(api.save).not.toHaveBeenCalled();
  expect(api.remove).not.toHaveBeenCalled();
  expect(api.list).toHaveBeenCalledTimes(1);
});

it('clears a failed create without clearing a load error or making additional requests', async () => {
  const api = {
    list: vi.fn().mockRejectedValue(new ApiError(403)),
    save: vi.fn().mockRejectedValue(new ApiError(500)),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  expect(await screen.findByRole('alert')).toHaveTextContent('Your account does not have permission');
  await user.type(screen.getByLabelText('Name'), 'Draft');
  await user.type(screen.getByLabelText('Description'), 'Details');
  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('The request failed. Please try again.');
  await user.click(screen.getByRole('button', { name: 'Clear form' }));

  expect(screen.getByRole('alert')).toHaveTextContent('Your account does not have permission');
  expect(screen.getByRole('form', { name: 'New project' })).toBeVisible();
  expect(screen.getByLabelText('Name')).toHaveValue('');
  expect(screen.getByLabelText('Description')).toHaveValue('');
  expect(api.save).toHaveBeenCalledTimes(1);
  expect(api.remove).not.toHaveBeenCalled();
  expect(api.list).toHaveBeenCalledTimes(1);
});

it('keeps clear disabled during authentication and session recovery', async () => {
  const api = { list: vi.fn().mockResolvedValue([]), save: vi.fn().mockRejectedValue(new ApiError(401)), remove: vi.fn() };
  const user = userEvent.setup();
  const { rerender } = render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );
  await screen.findByText('No projects yet. Create one using the form.');
  await user.type(screen.getByLabelText('Name'), 'Draft');
  rerender(<Projects api={api} reconnect={vi.fn()} authBusy interactionRequired={() => false} sessionRevision={0} />);
  expect(screen.getByRole('button', { name: 'Clear form' })).toBeDisabled();
  rerender(<Projects api={api} reconnect={vi.fn()} authBusy={false} interactionRequired={() => false} sessionRevision={0} />);
  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Your session needs attention.');
  expect(screen.getByRole('button', { name: 'Clear form' })).toBeDisabled();
  expect(screen.getByLabelText('Name')).toHaveValue('Draft');
  expect(api.save).toHaveBeenCalledTimes(1);
  expect(api.list).toHaveBeenCalledTimes(1);
  expect(api.remove).not.toHaveBeenCalled();
});

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (cause: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

it('shows Creating... while a new project save is pending and restores the idle label after success', async () => {
  const save = deferred<unknown>();
  const api = {
    list: vi.fn().mockResolvedValue([]),
    save: vi.fn().mockReturnValue(save.promise),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await user.type(await screen.findByLabelText('Name'), 'Alpha');
  await user.click(screen.getByRole('button', { name: 'Create project' }));

  const pending = await screen.findByRole('button', { name: 'Creating...' });
  expect(pending).toBeDisabled();
  expect(screen.getByLabelText('Name')).toBeDisabled();
  expect(screen.getByLabelText('Description')).toBeDisabled();

  save.resolve({});

  expect(await screen.findByRole('button', { name: 'Create project' })).toBeDisabled();
  expect(screen.getByLabelText('Name')).toBeEnabled();
  expect(screen.queryByRole('button', { name: 'Creating...' })).not.toBeInTheDocument();
});

it('shows Saving... while an edit is pending and keeps values after a failed save', async () => {
  const project = { id: 'project-1', name: 'Alpha', description: null, created_at: '', updated_at: '' };
  const save = deferred<unknown>();
  const api = {
    list: vi.fn().mockResolvedValue([project]),
    save: vi.fn().mockReturnValue(save.promise),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await user.click(await screen.findByRole('button', { name: 'Edit' }));
  await user.type(screen.getByLabelText('Name'), ' edited');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));

  expect(await screen.findByRole('button', { name: 'Saving...' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Edit' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled();

  save.reject(new ApiError(500));

  expect(await screen.findByRole('alert')).toHaveTextContent('The request failed. Please try again.');
  expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  expect(screen.getByLabelText('Name')).toHaveValue('Alpha edited');
  expect(screen.getByLabelText('Name')).toBeEnabled();
});

it('re-enables create after a failed save so the user can retry', async () => {
  const first = deferred<unknown>();
  const api = {
    list: vi.fn().mockResolvedValue([]),
    save: vi.fn().mockReturnValueOnce(first.promise).mockResolvedValueOnce({}),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await user.type(await screen.findByLabelText('Name'), 'Alpha');
  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(await screen.findByRole('button', { name: 'Creating...' })).toBeDisabled();

  first.reject(new ApiError(500));

  expect(await screen.findByRole('alert')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Create project' })).toBeEnabled();
  expect(screen.getByLabelText('Name')).toHaveValue('Alpha');

  await user.click(screen.getByRole('button', { name: 'Create project' }));
  expect(api.save).toHaveBeenCalledTimes(2);
});

it('clears a failed edit and its save error when Cancel abandons the edit', async () => {
  const project = { id: 'project-1', name: 'Alpha', description: null, created_at: '', updated_at: '' };
  const api = {
    list: vi.fn().mockResolvedValue([project]),
    save: vi.fn().mockRejectedValue(new ApiError(500)),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await user.click(await screen.findByRole('button', { name: 'Edit' }));
  await user.type(screen.getByLabelText('Name'), ' edited');
  await user.click(screen.getByRole('button', { name: 'Save changes' }));

  expect(await screen.findByRole('alert')).toHaveTextContent('The request failed. Please try again.');
  expect(screen.getByRole('form', { name: 'Edit project' })).toBeVisible();
  expect(screen.getByLabelText('Name')).toHaveValue('Alpha edited');

  await user.click(screen.getByRole('button', { name: 'Cancel' }));

  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByRole('form', { name: 'New project' })).toBeVisible();
  expect(screen.getByLabelText('Name')).toHaveValue('');
  expect(api.save).toHaveBeenCalledTimes(1);
  expect(api.remove).not.toHaveBeenCalled();
  expect(api.list).toHaveBeenCalledTimes(1);
});

it('renders saved description line breaks in the project list', async () => {
  const project = {
    id: 'project-1',
    name: 'Alpha',
    description: 'First line\nSecond line',
    created_at: '',
    updated_at: '',
  };
  const api = { list: vi.fn().mockResolvedValue([project]), save: vi.fn(), remove: vi.fn() };
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  const description = await screen.findByText(/First line/);
  expect(description.tagName).toBe('P');
  expect(description).toHaveTextContent('First line');
  expect(description.textContent).toBe('First line\nSecond line');
  expect(description).toHaveClass(styles.description);
});

it('shows the empty state once the first page loads', async () => {
  const api = { list: vi.fn().mockResolvedValue([]), save: vi.fn(), remove: vi.fn() };
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  expect(screen.queryByText('No projects yet. Create one using the form.')).not.toBeInTheDocument();
  expect(await screen.findByText('No projects yet. Create one using the form.')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Page 1: 0 projects shown.');
});

it('counts only visible projects and updates the indicator when navigating', async () => {
  const projects = Array.from({ length: 26 }, (_, index) => ({
    id: `project-${index}`,
    name: `Project ${index}`,
    description: null,
    created_at: '',
    updated_at: '',
  }));
  const api = {
    list: vi.fn((offset: number) => Promise.resolve(offset === 0 ? projects : projects.slice(25))),
    save: vi.fn(),
    remove: vi.fn(),
  };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  expect(await screen.findByText('Page 1: 25 projects shown.')).toHaveRole('status');
  expect(screen.queryByRole('heading', { name: 'Project 25' })).not.toBeInTheDocument();
  await user.click(screen.getByRole('button', { name: 'Next' }));
  expect(await screen.findByText('Page 2: 1 project shown.')).toHaveRole('status');
  await user.click(screen.getByRole('button', { name: 'Previous' }));
  expect(await screen.findByText('Page 1: 25 projects shown.')).toHaveRole('status');
  expect(api.list).toHaveBeenCalledWith(25, 26, expect.any(AbortSignal));
});

it('keeps the later-page empty state on an empty page', async () => {
  const projects = Array.from({ length: 26 }, (_, index) => ({
    id: `project-${index}`,
    name: `Project ${index}`,
    description: null,
    created_at: '',
    updated_at: '',
  }));
  const api = {
    list: vi.fn((offset: number) => Promise.resolve(offset === 0 ? projects : [])),
    save: vi.fn(),
    remove: vi.fn(),
  };

  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await userEvent.setup().click(await screen.findByRole('button', { name: 'Next' }));

  expect(await screen.findByText('No projects on this page.')).toBeVisible();
  expect(screen.getByRole('status')).toHaveTextContent('Page 2: 0 projects shown.');
});

it('does not announce an old count while loading or after a list failure', async () => {
  const projects = Array.from({ length: 26 }, (_, index) => ({
    id: `project-${index}`, name: `Project ${index}`, description: null, created_at: '', updated_at: '',
  }));
  let rejectPage: (reason: Error) => void = () => {};
  const api = {
    list: vi.fn((offset: number) => offset === 0 ? Promise.resolve(projects) : new Promise<typeof projects>((_, reject) => {
      rejectPage = reject;
    })),
    save: vi.fn(),
    remove: vi.fn(),
  };
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await userEvent.setup().click(await screen.findByRole('button', { name: 'Next' }));
  expect(screen.getByRole('status')).toHaveTextContent('Loading projects...');
  expect(screen.queryByText(/projects shown/)).not.toBeInTheDocument();
  rejectPage(new Error('List failed'));
  expect(await screen.findByRole('alert')).toHaveTextContent('The request failed.');
  expect(screen.queryByText(/projects shown/)).not.toBeInTheDocument();
});
