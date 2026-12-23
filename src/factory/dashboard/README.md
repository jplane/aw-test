# Factory dashboard

A local, read-only view of `jplane/aw-test` automation. It shows a graphical
factory flow, recent workflow runs, triggers from the local checkout, and
issues, PRs and runs that may need attention. It does not start workflows,
approve changes, modify GitHub, or require any third-party packages.

## Run

Requires Python 3.10 or later:

```sh
python3 src/factory/dashboard/server.py
```

Open <http://127.0.0.1:8765>. Use `--port 8766` to choose another port.
The server binds only to `127.0.0.1`; it is not a shared or production server.
Stop it with Ctrl+C.

For the published container and Compose profile, see
[local container deployment](../../../docs/DEVELOPMENT.md#local-container-deployment).
The container uses workflow files packaged at build time rather than files from
the local checkout, and its checkout revision may be unknown.

The [protected review relay](../relay/README.md) has its own lifecycle. A
compact indicator beside Refresh reports its operational state: Up means the
worker and configured tunnel responded, Down means the relay is unreachable,
Error means the worker, tunnel or a delivery needs attention, and Unknown means
status cannot be established. Set `RELAY_TUNNEL_URL` to the existing public
devtunnel base URL in the root `.env` for container deployment. For separately
run processes, add `--relay-port 8768` and set `RELAY_TUNNEL_URL` in the
dashboard environment. The indicator updates with dashboard refresh; it does
not prove GitHub delivery, approval or a passing review check. Failed and
retrying deliveries keep it in Error until resolved. The dashboard never
receives credentials or webhook payloads and cannot dispatch, retry, approve or
merge. Expose only the signed intake through devtunnel, not this dashboard.

The public repository works without a token, but GitHub limits unauthenticated
API requests to 60 per hour per IP. Auto-refresh is off by default; 10, 30 and
60 second intervals are available. Each refresh can require several requests.
Conditional requests reduce repeated transfers, but do not assume they remove
the unauthenticated rate limit. Errors and incomplete pages are displayed.

For a higher rate limit and the worker activation variable, optionally provide
`FACTORY_DASHBOARD_GITHUB_TOKEN` **to the server process**, not the browser.
[Create a separate, expiring fine-grained personal access token](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens)
limited to this repository. For the worker switch, request repository
**Variables: read-only**; the account must also have access to that variable.
The other data is public here; if GitHub denies a needed endpoint, add only
its required read-only permission (Actions, Issues, Pull requests or Checks).
Do not grant write permissions.

In Bash, start the server without placing the token in shell history:

```sh
read -rs -p "GitHub token: " FACTORY_DASHBOARD_GITHUB_TOKEN; echo
export FACTORY_DASHBOARD_GITHUB_TOKEN
python3 src/factory/dashboard/server.py
unset FACTORY_DASHBOARD_GITHUB_TOKEN
```

Alternatively, make a local launcher with the token saved in it:

```sh
cp -i src/factory/dashboard/start.local.sh.example src/factory/dashboard/start.local.sh
chmod 700 src/factory/dashboard/start.local.sh
```

Replace `REPLACE_WITH_YOUR_TOKEN` in `src/factory/dashboard/start.local.sh`, then run
`src/factory/dashboard/start.local.sh` (or add `--port 8766`). The local copy is
gitignored; the `.example` file is tracked and must not contain a real token.
The local copy contains a plaintext credential, so keep its permissions
restricted and do not share it. The launcher binds to loopback just like the
standard command.

Never put the token in tracked files, a URL, or a frontend variable. The dashboard
makes only GET requests to fixed GitHub API paths and does not send the token
to the browser. Do not expose this local server on a network or run it on a
machine where untrusted users can access its loopback interface.

## Reading the view

- Workflow enabled state, recent runs, issues, PRs and check runs come from the
  GitHub API. The view uses the first 100 results per endpoint and checks at
  most 20 PR heads; it marks incomplete pages. It is not a complete audit.
- Trigger names and cron expressions come from checked-out workflow files, not
  live GitHub settings. The checkout can differ from the default branch and
  include uncommitted changes. Dynamic workflows without a local file show an
  unknown trigger. Cron times are UTC unless the workflow specifies otherwise;
  scheduled runs can be late or skipped.
- Issue flows group observed coding-worker runs and PRs using run titles and
  PR references. Unmatched activity remains separate; when issue data is
  unavailable, its association is unknown. Historical runs without identifiers
  may not be associated. Waiting runs do not identify their cause; use their
  GitHub links to investigate. PR check counts cover check runs only, not all
  status contexts or merge rules; missing or truncated checks are incomplete.
- The worker's activation variable is **unknown** without sufficient access.
  Workflow enabled status alone does not establish that the worker will run.
  A successful run does not prove that an issue or PR was produced.
- Deploy shows workflow-specific publication history and image digests from the
  GHCR release artifact for the latest observed successful `main` run. The
  artifact is published only after exact-commit CI passes and all four images
  are pushed. The dashboard reads and validates the public artifact but does
  not verify that each image remains available or that anything is deployed
  locally. The latest run may have failed after publishing some images, and
  older runs or reruns may fall outside the loaded history. Unavailable or
  private artifacts are shown as unknown.
- If an API request fails, its state is unknown, not healthy. A failed dashboard
  refresh marks the previous snapshot stale. No secrets or logs are fetched.

Run the focused tests with:

```sh
python3 -m unittest discover -s src/factory/dashboard -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs
```
