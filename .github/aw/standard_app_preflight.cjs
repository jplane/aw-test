"use strict";

const APP_ID = 6427084;
const REPO = "jplane/aw-test";
const PERMISSIONS = { contents: "write", issues: "write", metadata: "read", pull_requests: "write" };

async function checkAutomationApp({ github, context, appSlug, installationId }) {
  if (context?.eventName !== "workflow_dispatch" || context.ref !== "refs/heads/main" ||
      context.repo?.owner !== "jplane" || context.repo.repo !== "aw-test" ||
      typeof appSlug !== "string" || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(appSlug) ||
      typeof installationId !== "string" || !/^[1-9][0-9]*$/.test(installationId) ||
      !Number.isSafeInteger(Number(installationId))) {
    throw new Error("Invalid App preflight invocation.");
  }
  const { data: app } = await github.request("GET /apps/{app_slug}", { app_slug: appSlug });
  if (app?.id !== APP_ID || app.slug !== appSlug || app.owner?.login !== "jplane" ||
      !app.permissions || typeof app.permissions !== "object" || Array.isArray(app.permissions) ||
      Object.keys(app.permissions).some((key) => !Object.hasOwn(PERMISSIONS, key)) ||
      Object.entries(PERMISSIONS).some(([key, value]) => app.permissions[key] !== value) ||
      !Array.isArray(app.events) || app.events.length !== 0) {
    throw new Error("Automation App identity or permissions do not match the approved configuration.");
  }
  const { data: repositories } = await github.request("GET /installation/repositories", { per_page: 100 });
  if (repositories?.total_count !== 1 || !Array.isArray(repositories.repositories) ||
      repositories.repositories.length !== 1 || repositories.repositories[0]?.full_name !== REPO) {
    throw new Error("Automation token repository scope is not verified.");
  }
  const { data: bot } = await github.rest.users.getByUsername({ username: `${appSlug}[bot]` });
  if (bot?.login !== `${appSlug}[bot]` || bot.type !== "Bot" ||
      !Number.isSafeInteger(bot.id) || bot.id < 1) {
    throw new Error("Automation bot identity is not verified.");
  }
  return { appId: app.id, appSlug, botUserId: bot.id };
}

module.exports = { checkAutomationApp };
