import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../api';
import { Projects } from './Projects';
import styles from './Projects.module.css';

afterEach(cleanup);

it('clears entered and whitespace-only values without making requests', async () => {
  const api = { list: vi.fn().mockResolvedValue([]), save: vi.fn(), remove: vi.fn() };
  const user = userEvent.setup();
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  await screen.findByText('No projects yet. Create one above.');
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
  await screen.findByText('No projects yet. Create one above.');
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

  expect(screen.queryByText('No projects yet. Create one above.')).not.toBeInTheDocument();
  expect(await screen.findByText('No projects yet. Create one above.')).toBeVisible();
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
});
