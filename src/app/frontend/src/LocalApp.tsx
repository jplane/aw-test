import { useMemo } from 'react';
import { localProjectsApi } from './api';
import { Projects } from './projects/Projects';

export function LocalApp({ apiUrl }: { apiUrl: string }) {
  const api = useMemo(() => localProjectsApi(apiUrl), [apiUrl]);
  return (
    <main>
      <header><h1>Projects</h1></header>
      <p>Local development mode: authentication is disabled.</p>
      <Projects api={api} reconnect={async () => {}} authBusy={false}
        interactionRequired={() => false} sessionRevision={0} allowReconnect={false} />
    </main>
  );
}
