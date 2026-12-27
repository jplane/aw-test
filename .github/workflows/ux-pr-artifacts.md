---
description: Publish validated UX screenshots as a versioned pull request artifact.
intent: Give human reviewers current, synthetic UI evidence for relevant pull requests.
on:
  workflow_call:
    inputs:
      capture_run_id:
        description: The workflow run whose UX screenshot artifact was just uploaded.
        required: true
        type: string
permissions:
  actions: read
  contents: read
  pull-requests: read
strict: true
environment: aw-test-dev-otel
env:
  OTEL_EXPORTER_OTLP_PROTOCOL: http/protobuf
  GH_AW_OTLP_LOGS_ENABLED: "false"
observability:
  otlp:
    endpoint:
      url: ${{ vars.FACTORY_OTLP_TRACES_ENDPOINT }}
      metrics-url: ${{ vars.FACTORY_OTLP_METRICS_ENDPOINT }}
    workload-identity:
      provider: azure
      azure-tenant-id: ${{ vars.FACTORY_OTEL_TENANT_ID }}
      azure-client-id: ${{ vars.FACTORY_OTEL_CLIENT_ID }}
jobs:
  activation:
    steps:
      - name: Validate Copilot inference token
        env:
          COPILOT_GITHUB_TOKEN: ${{ secrets.COPILOT_GITHUB_TOKEN }}
        run: |
          if [[ "$COPILOT_GITHUB_TOKEN" != github_pat_* ]]; then
            echo "::error::COPILOT_GITHUB_TOKEN must be a fine-grained PAT."
            exit 1
          fi
tools:
  bash:
    - "cat *"
safe-outputs:
  threat-detection:
    report-as-issue: true
  create-pull-request-artifact:
    target: "*"
    max: 1
    max-size: 32kb
    max-attachments: 2
    max-attachments-size: 32kb
    allowed-types: [generic]
    allowed-extensions: [.md, .png]
steps:
  - name: Check out the trusted artifact validator
    uses: actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd # v6.0.2
    with:
      ref: main
      persist-credentials: false
      sparse-checkout: |
        .github/aw/ux_artifact_validation.cjs
        .github/aw/ux_screenshot_scope.cjs
      sparse-checkout-cone-mode: false
  - name: Download the capture run's evidence
    uses: actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333 # v8.0.2
    with:
      github-token: ${{ github.token }}
      repository: ${{ github.repository }}
      run-id: ${{ inputs.capture_run_id }}
      name: ux-evidence-${{ inputs.capture_run_id }}
      path: /tmp/gh-aw/agent
  - name: Validate provenance and prepare the report
    id: evidence
    uses: actions/github-script@3a2844b7e9c422d3c10d287c895573f7108da1b3 # v9.0.0
    env:
      CAPTURE_RUN_ID: ${{ inputs.capture_run_id }}
    with:
      github-token: ${{ github.token }}
      script: |
        const fs = require("node:fs");
        const path = require("node:path");
        const { validateCapture } = require(path.join(
          process.env.GITHUB_WORKSPACE,
          ".github/aw/ux_artifact_validation.cjs",
        ));

        const run = context.payload.workflow_run;
        const associated = run?.pull_requests || [];
        const repository = context.repo.owner + "/" + context.repo.repo;
        const captureRunId = Number(process.env.CAPTURE_RUN_ID);
        if (run?.name !== "UX Screenshot Capture" || run.event !== "pull_request"
          || run.repository?.full_name !== repository
          || run.head_repository?.full_name !== repository
          || associated.length !== 1 || !Number.isSafeInteger(associated[0].number)
          || !Number.isSafeInteger(captureRunId) || run.id !== captureRunId) {
          throw new Error("Capture run does not have one trusted same-repository PR association.");
        }

        const pullNumber = associated[0].number;
        const { data: pr } = await github.rest.pulls.get({
          ...context.repo, pull_number: pullNumber,
        });

        const root = "/tmp/gh-aw/agent";
        const { context: validated, report } = validateCapture({
          root,
          repository,
          captureRunId,
          pullRequestNumber: pullNumber,
          associatedHeadSha: associated[0].head?.sha,
          pr,
        });
        fs.writeFileSync(path.join(root, "ux-evidence.md"), report, { mode: 0o600 });
        fs.writeFileSync(
          path.join(root, "ux-evidence-context.json"),
          JSON.stringify(validated),
          { mode: 0o600 },
        );
---

# UX Screenshot Artifact Publisher

The trusted preparation step downloaded and validated the capture artifact without executing it. Read `/tmp/gh-aw/agent/ux-evidence-context.json` with `cat`; use only that compact context:

If `status` is `noop`, call `noop` with the provided reason and do not publish. If `status` is `publish`, create exactly one generic PR Artifact named `UX screenshot evidence` for the exact `pull_request_number` and `head_sha` in the context. The wildcard target is required because `workflow_run` has no triggering-PR target; never select a different PR or SHA. Use the prepared Markdown file `ux-evidence.md`; attach exactly the basenames in `attachments`. Do not invent screenshots, claim visual checks or approvals occurred, or change review/merge decisions. Every visible write must use the configured safe output.

If the context file is missing, malformed, or does not show a current validated PR capture, call `noop` with a brief reason.

## Safe outputs

- Use `create_pull_request_artifact` only for `status: publish`, with `pull_request_number` and `head_sha` copied exactly from the validated context, `name: "UX screenshot evidence"`, `artifact_type: "generic"`, `file: "ux-evidence.md"`, and the provided attachment list.
- Use `noop` when the PR is out of scope or the capture is not current.
