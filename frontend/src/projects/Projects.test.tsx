import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, expect, it, vi } from 'vitest';
import { ApiError } from '../api';
import { Projects } from './Projects';

afterEach(cleanup);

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
