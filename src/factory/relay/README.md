# Review relay

A deterministic event gateway beside the read-only factory dashboard. It verifies
GitHub webhook signatures, ignores bot/non-owner reviews, persists owner review
notifications, and requests `Factory Review Gate` on trusted `main`. It never
approves, merges, publishes checks itself, or runs PR code. Agents cannot edit
this directory under the worker's existing allowlist.

## Azure hosting and transition

The [Azure runbook](../../../docs/AZURE.md) describes the Container App,
separate Key Vault credentials, Table-backed durable queue and explicit webhook
cutover. The new cloud runtime is implemented but not yet deployed or accepted;
the existing local webhook remains unchanged.

Cloud mode uses `RELAY_TABLE_ENDPOINT` and the relay managed identity. Atomic
deduplication/capacity updates, expiring fenced claims and conditional completion
allow restart/revision overlap without relying on a filesystem lock. A separate
Table heartbeat gives the dashboard sanitized read-only status. No public
status/history/retry endpoint is started. Delivery acceptance is durable intake,
not review approval; dispatch remains at least once.

Intake checks the shared metadata ETag before pruning completed rows in the
same atomic transaction. Overlapping intakes therefore retry stale pruning
plans instead of failing on rows another replica just removed. Genuine storage
failures and exhausted contention still return 503 without acknowledging intake.

Keep the SQLite relay and existing tunnel until live cloud validation and
signed GitHub delivery succeed. Do not copy its SQLite database into Table
Storage or run destructive queue tests against the live partition. Drain and
inspect outstanding deliveries, then recover missed events through GitHub
redelivery or the protected manual gate. The instructions below document the
transitional local runtime, not a second long-term hosting target.

## Legacy local configuration

Requires Python 3.10+ on Linux or another Unix platform. No Python packages are
required. From the repository root:

```sh
python3 src/factory/relay/relay.py init
```

This creates a private, gitignored `.factory-relay/config.json` with a generated
webhook secret and an empty `dispatch_token`. Edit the file locally; never paste
its values into issues, chat, logs or tracked files. Use a separate, expiring
fine-grained GitHub token selected only for `jplane/aw-test`, with **Actions:
read and write** and mandatory Metadata/read. Do not reuse the dashboard read
token. `FACTORY_RELAY_DISPATCH_TOKEN`, supplied only to the relay process, can
override the configured dispatch token.

The relay credential can dispatch Actions; its code fixes the repository,
workflow and ref to `jplane/aw-test`, `factory-review-gate.yml`, and `main`.
Protect and rotate it accordingly. The independent review App's private key
remains exclusively in GitHub's main-only `factory-review` environment.

```sh
python3 src/factory/relay/relay.py serve
```

The signed intake is `http://127.0.0.1:8767/webhooks/github`; `/healthz` reports
whether the dispatch worker is running. Public intake exposes no status/history
or operator commands. A separate loopback-only status server listens on
`http://127.0.0.1:8768/status`. Stop with Ctrl+C. One process may own a data
directory; a file lock prevents competing workers.

Optionally start the standalone dashboard with `--relay-port 8768` and set
`RELAY_TUNNEL_URL` to the existing tunnel base URL. Its compact indicator uses
sanitized status and never receives relay credentials. An accepted dispatch is
**not** an approval or a passing review check.

## Live development using devtunnel

First merge the maintainer change enabling `workflow_dispatch` in the gate and
removing the old review-signal workflow. The gate executes from `main`, so a
PR cannot activate its own new dispatch entry point.

Check the gate's **workflow-specific Actions event policy** as part of that
one-time deployment. It must permit `pull_request_target` and `workflow_dispatch`
for `.github/workflows/factory-review-gate.yml`. If it still permits the old
`workflow_run` notifier, replace that event rather than widening the rule to all
workflows. Keep the main-only environment, required App check and integrity
gates unchanged. This repository's initial live dispatch was accepted by the API
but failed before jobs started because of that old allowlist; the corrected
[deployment evidence](https://github.com/jplane/aw-test/pull/79#issuecomment-7879498500)
includes an actual successful owner-approval refresh.

Use Microsoft's standard
[devtunnel CLI](https://learn.microsoft.com/en-us/azure/developer/dev-tunnels/get-started),
not an Azure-hosted service you need to deploy. On Linux x64, install it once in
the normal user-tools directory:

```sh
mkdir -p ~/.local/bin
curl --fail --location https://aka.ms/TunnelsCliDownload/linux-x64 \
  --output ~/.local/bin/devtunnel
chmod 755 ~/.local/bin/devtunnel
```

Ensure `~/.local/bin` is on your `PATH` (or use `~/.local/bin/devtunnel` directly).
Sign in once with your GitHub account; `-g` selects GitHub and `-d` gives a
browser/device-code sign-in. The CLI caches the login locally. Create a
**persistent** tunnel with only port 8767 and anonymous access scoped to that
port; never add the dashboard or status port:

```sh
devtunnel user login -g -d
devtunnel create --expiration 30d
# Use the tunnel ID printed by create in the following commands.
devtunnel port create YOUR_TUNNEL_ID -p 8767
devtunnel access create YOUR_TUNNEL_ID --port-number 8767 --anonymous
devtunnel show YOUR_TUNNEL_ID
```

Anonymous tunnel access is necessary for GitHub delivery, but intake still
requires the valid webhook signature. Anyone who knows the URL can connect;
request size, read time and concurrent connections are bounded. Devtunnel is
development infrastructure, not a production availability guarantee. A
persistent tunnel still expires: monitor its expiration and authentication,
and renew it as allowed by the CLI. `devtunnel host -p 8767 --allow-anonymous`
without a tunnel ID creates a temporary tunnel that is deleted when its host
stops; it cannot be reused by the manager.

Record the port's HTTPS URL ending in `.devtunnels.ms` from `devtunnel show`
and set `RELAY_TUNNEL_URL` to that base URL in the root `.env`. If there is no
repository review webhook yet, create one through the operator's separately
authenticated `gh` CLI:

```sh
python3 src/factory/relay/relay.py hook --url https://YOUR-TUNNEL.devtunnels.ms/
```

The command sends the generated secret directly to GitHub through stdin, without
printing it or putting it in command arguments. It subscribes only to
`pull_request_review`; do not create duplicate hooks. Record the returned hook ID.
If replacing an existing tunnel, update the **existing** hook's URL instead:

```sh
gh api --method PATCH repos/jplane/aw-test/hooks/HOOK_ID/config \
  -f url=https://YOUR-TUNNEL.devtunnels.ms/webhooks/github --silent
```

The [webhook configuration endpoint](https://docs.github.com/rest/webhooks/repo-config#update-a-webhook-configuration-for-a-repository)
updates the URL without replacing the existing secret. Reuse the matching
private relay configuration; if the secret no longer matches, securely
configure the same secret at both ends before proceeding. After starting the
relay and tunnel with the manager below, request a ping:

```sh
gh api --method POST repos/jplane/aw-test/hooks/HOOK_ID/pings --silent
```

Confirm the signed ping succeeds in the hook's GitHub delivery history. Verify
an actual bot review is ignored, then
a human current-head approval causes a main gate run and the App's successful
check on that exact head. A COMMENT review tests transport, not elevated-scope approval.

When retiring the relay, remove the specific repository hook through GitHub settings or
`gh api --method DELETE repos/jplane/aw-test/hooks/HOOK_ID` and stop devtunnel.
Stop both services when they are no longer needed. Do not leave a hook pointing
at an expired temporary tunnel.

## Failure and recovery

Owner review submissions, edits and dismissals are refresh hints, not approval
evidence. GitHub is reread by the protected gate. The webhook is acknowledged
only after durable queue insertion. Duplicate IDs and identical signed payloads
do not enqueue twice; conflicting IDs fail. No raw payload, review body, header
or credential is stored in the queue or dashboard status.

Network failures, HTTP 429 and HTTP 5xx retry up to five attempts with bounded
backoff. Authentication/permission errors and unexpected responses remain failed
and visible; fix configuration, restart the relay if credentials changed, then:

```sh
python3 src/factory/relay/relay.py retry DELIVERY_UUID
```

Dispatch is at-least-once: a crash after GitHub accepts a request may cause an
extra refresh. Main gate concurrency and fresh authoritative reads prevent a
duplicate notification from granting approval. Completed history is bounded;
up to 1,000 unfinished/failed deliveries are retained before intake returns 503.
Operator retry requires local access; it is not a public HTTP endpoint.
To inspect sanitized queue status and find delivery UUIDs for a containerized
relay, run:

```sh
docker compose -p aw-test-relay -f compose.relay.yaml exec -T factory-relay \
  python3 -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:8768/status').read().decode())"
```

GitHub does not automatically redeliver every failed webhook. If the laptop or
tunnel was unavailable, inspect and redeliver failed deliveries in GitHub.
Alternatively, use **Actions → Factory Review Gate → Run workflow**, choose
`main`, and enter the PR number. This manual fallback preserves the same
head-bound approval policy and does not require approving an old bot workflow.
If an accepted request ends in `startup_failure`, inspect the run's annotations
and the exact-workflow event policy; accepted transport does not prove execution.

An owner must submit **Review changes → Approve → Submit review** on GitHub.
A chat confirmation or COMMENT review does not grant approval. Verify the
submitted review's commit SHA and the resulting App check, not just the relay
counter. Normal GitHub Actions startup time still applies; there is no scheduled
polling delay or second workflow-approval step.

## Container and eventual Azure hosting

After the one-time setup above, the published image and existing tunnel can be
started and stopped independently of the dashboard and app:

```sh
sh scripts/relay-local.sh start --tunnel-id YOUR_EXISTING_TUNNEL_ID
sh scripts/relay-local.sh stop
```

The lifecycle manager requires Linux with accessible procfs to verify process
identity before stopping a tunnel. It rejects unsupported hosts before changing
containers or tunnels. The standalone Python relay above remains supported on
other Unix platforms.

The commands use the checkout's published release by default (`RELEASE_REF`
selects another published SHA or digest). They require `devtunnel` and `gh`
to be authenticated, and check that exactly one active review webhook points
to the existing tunnel's port 8767. They never create a tunnel or webhook.
Stop any manually hosted instance of that tunnel first; the manager only stops
a tunnel process it started. Repeated starts and stops are safe. Tunnel logs
and process identity are stored in the private `.factory-relay` directory.
The manager does not auto-restart or redeliver missed webhooks.
The host uses one `aw-test-relay` Compose project; manage it from the checkout
that started it rather than running a second instance from another worktree.

The relay and dashboard join a shared Docker network for sanitized status; only
signed intake is published on host loopback. Local Docker users who can join the
network can access relay status. Set `RELAY_TUNNEL_URL` to the tunnel's HTTPS
base URL in the root `.env` and deploy the dashboard separately to enable the
indicator's tunnel check. See [local container deployment](../../../docs/DEVELOPMENT.md#local-container-deployment)
for migration from the old `--relay` flag.

Build from the repository root:

```sh
docker build -f src/factory/relay/Dockerfile -t factory-relay:local .
docker run --rm --user "$(id -u):$(id -g)" \
  -p 127.0.0.1:8767:8767 -p 127.0.0.1:8768:8768 \
  -v "$PWD/.factory-relay:/data" factory-relay:local
```

Keep the private state directory writable by that UID. The image contains only
the relay code; credentials and queue state enter through the private mounted
directory. Both published ports remain loopback-only; tunnel only 8767.

For Container Apps, retain the protected event gateway and read-only dashboard
as separately configured components. Add managed secrets, authenticated
dashboard access, HTTPS ingress, monitoring and missed-delivery recovery.
Replace local SQLite with a managed durable queue before using multiple replicas
or ephemeral revision storage. Do not expose the current local dashboard or
status endpoint publicly or claim this prototype is production-ready.

## Checks

```sh
python3 -m unittest discover -s src/factory/relay
python3 -m unittest discover -s src/factory/dashboard -p 'test_*.py'
node --test src/factory/dashboard/test_*.cjs .github/aw/test_factory_review.cjs
```
