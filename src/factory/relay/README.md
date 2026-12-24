# Review relay

A deterministic Azure-hosted event gateway beside the read-only dashboard. It
verifies GitHub signatures, ignores bot/non-owner reviews, durably records owner
review notifications and dispatches `Factory Review Gate` on trusted `main`.
It never approves, merges, publishes checks itself or runs PR code.

The [Azure runbook](../../../docs/AZURE.md) covers deployment, accepted POC
evidence, webhook configuration, credential rotation and recovery. The existing
repository hook now targets Azure. SQLite, file locks, local status servers,
devtunnel management and local factory Compose hosting are retired; existing
user state, secrets and tunnel records are not automatically deleted.

## Runtime and authority

The sole production queue is Azure Tables, configured by
`RELAY_TABLE_ENDPOINT` and the purpose-specific managed identity
(`AZURE_CLIENT_ID`). Separate Key Vault-backed
`FACTORY_RELAY_WEBHOOK_SECRET` and `FACTORY_RELAY_DISPATCH_TOKEN` enter through
the process environment. Never print them, put them in command arguments, or
reuse the dashboard read token or independent review App credential.

The image starts `python3 relay.py serve --bind 0.0.0.0` on port 8767 behind
Container Apps HTTPS ingress. Only `/webhooks/github` and `/healthz` are served;
status, history and retry are not public routes. Request body size, read time
and concurrent intake are bounded. The image runs as non-root with no local
queue volume.

Signature, repository ID/name, designated owner, event/action, open PR, main
base and head-shape checks remain mandatory. Dispatch sends only the PR number
to the fixed `jplane/aw-test`, `factory-review-gate.yml`, `main` destination.
Notifications are hints: the protected gate rereads authoritative GitHub state.
The independent review App key stays in its main-only environment.

Keep the gate's workflow-specific event policy allowing `pull_request_target`
and `workflow_dispatch`; preserve its integrity, approval and environment gates.
Transport acceptance is not evidence that a workflow executed. The historical
[owner-approval deployment evidence](https://github.com/jplane/aw-test/pull/79#issuecomment-7879498500)
is separate from the new Azure COMMENT transport check.

## Durable delivery and recovery

Same-partition transactions atomically update deduplication, capacity and delivery
state. The metadata ETag is checked before completed-row pruning, so competing
writers take bounded conflict retries rather than losing intake.
Identical signed payloads and repeated delivery IDs deduplicate; conflicting IDs
fail. Storage uncertainty returns 503 without acknowledging successful intake.
No raw webhook body, review text, header or credential enters stored status.

Expiring leases and fenced completion support restarted/overlapping workers
without stealing live claims. Dispatch is at least once: a crash after GitHub
accepts a request can cause another refresh, never approval. Network failures,
429 and 5xx retry up to five times with bounded backoff. Authentication failures
and unexpected responses require operator attention. Completed history is
bounded; at most 1,000 unfinished/failed deliveries fit before intake returns 503.

The dashboard reads a separate sanitized heartbeat/status table with read-only
authority, not the delivery store. Failed/retrying work remains visible and an
expired heartbeat is not healthy.

After fixing the underlying failure, an authorized operator can use restricted
Container Apps exec in the running relay's existing environment/identity:

```sh
python3 relay.py retry DELIVERY_UUID
```

This is not a public endpoint; do not print the environment or clear the queue.
Inspect GitHub delivery history and redeliver missed events. The manual fallback
is **Actions -> Factory Review Gate -> Run workflow**, `main`, PR number.
It preserves the same current-head owner-review policy. If a dispatch ends in
`startup_failure`, inspect annotations and the exact-workflow event policy.

A COMMENT review proves transport only. Approval requires a legitimate
**Review changes -> Approve -> Submit review** on the current head and the
resulting App check; chat confirmation and relay counters are not approvals.

## Build and checks

```sh
docker build -f src/factory/relay/Dockerfile -t factory-relay:local .
docker run --rm factory-relay:local --help
uv run --project src/factory --locked python -m unittest discover -s src/factory/relay
```

Ordinary tests use the production Table queue with faithful transactional
in-memory service doubles. The opt-in real Azure contract uses disposable
validation tables only; never point tests at the active delivery partition.
Full live restart/overlap/dispatch-outage drills remain explicitly deferred for
this POC, not claimed as passed by deterministic tests.
