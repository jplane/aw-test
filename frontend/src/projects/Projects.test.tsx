import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { Projects } from './Projects';

afterEach(cleanup);

it('shows the empty state once the first page loads', async () => {
  const api = { list: vi.fn().mockResolvedValue([]), save: vi.fn(), remove: vi.fn() };
  render(
    <Projects api={api} reconnect={vi.fn()} authBusy={false}
      interactionRequired={() => false} sessionRevision={0} />,
  );

  expect(screen.queryByText('No projects on this page.')).not.toBeInTheDocument();
  expect(await screen.findByText('No projects on this page.')).toBeVisible();
});
