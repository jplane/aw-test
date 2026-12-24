import { createHash } from 'node:crypto';
import { Buffer } from 'node:buffer';
import { spawn } from 'node:child_process';
import { createRequire } from 'node:module';
import process from 'node:process';
import { createServer } from 'node:http';
import { lstat, mkdir, readFile, realpath, stat, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const frontendDirectory = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const repositoryRoot = path.resolve(frontendDirectory, '../../..');
const dashboardDirectory = path.join(repositoryRoot, 'src/factory/dashboard');
const outputDirectory = process.env.UX_CAPTURE_OUTPUT
  ? path.resolve(process.env.UX_CAPTURE_OUTPUT)
  : path.join(frontendDirectory, 'ux-screenshots');
const projectPort = 4173;
const dashboardPort = 4329;
const projectUrl = `http://127.0.0.1:${projectPort}`;
const dashboardUrl = `http://127.0.0.1:${dashboardPort}`;
const projectFixtures = [
  {
    id: 'ux-project-1',
    name: 'Northwind onboarding',
    description: 'Improve the first-run project setup.',
    created_at: '2026-01-02T03:04:05Z',
    updated_at: '2026-01-02T03:04:05Z',
  },
  {
    id: 'ux-project-2',
    name: 'Keyboard accessibility',
    description: 'Review navigation and focus states.',
    created_at: '2026-01-03T03:04:05Z',
    updated_at: '2026-01-03T03:04:05Z',
  },
];

function required(name, pattern) {
  const value = process.env[name];
  if (!value || !pattern.test(value)) throw new Error(`Missing or invalid ${name}.`);
  return value;
}

function parseBoolean(name) {
  if (process.env[name] === 'true') return true;
  if (process.env[name] === 'false') return false;
  throw new Error(`Missing or invalid ${name}.`);
}

function parseCount(name) {
  const value = required(name, /^(0|[1-9][0-9]*)$/);
  const parsed = Number(value);
  if (!Number.isSafeInteger(parsed) || parsed >= 3000) throw new Error(`Missing or invalid ${name}.`);
  return parsed;
}

function startProcess(command, args, options) {
  const child = spawn(command, args, { ...options, stdio: ['ignore', 'ignore', 'pipe'] });
  let diagnostics = '';
  child.stderr.setEncoding('utf8');
  child.stderr.on('data', (chunk) => {
    diagnostics = `${diagnostics}${chunk}`.slice(-4000);
  });
  child.once('error', (error) => {
    diagnostics = `${diagnostics}\n${error.message}`.slice(-4000);
  });
  return { child, diagnostics: () => diagnostics };
}

async function waitForServer(url, server) {
  const deadline = Date.now() + 20000;
  while (Date.now() < deadline) {
    if (server.child && server.child.exitCode !== null) {
      throw new Error(`Server exited before becoming ready: ${server.diagnostics()}`);
    }
    try {
      const response = await globalThis.fetch(url, { signal: globalThis.AbortSignal.timeout(1500) });
      if (response.ok) return;
    } catch {
      await new Promise((resolve) => globalThis.setTimeout(resolve, 250));
    }
  }
  throw new Error(`Server did not become ready: ${server.diagnostics()}`);
}

async function startDashboardServer(directory, port) {
  const root = await realpath(directory);
  const contentTypes = new Map([
    ['.css', 'text/css; charset=utf-8'],
    ['.html', 'text/html; charset=utf-8'],
    ['.js', 'text/javascript; charset=utf-8'],
  ]);
  const server = createServer(async (request, response) => {
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      response.writeHead(405).end();
      return;
    }
    let pathname;
    try {
      pathname = decodeURIComponent(new globalThis.URL(request.url ?? '/', 'http://127.0.0.1').pathname);
    } catch {
      response.writeHead(400).end();
      return;
    }
    const requestedPath = pathname === '/' ? 'index.html' : pathname.replace(/^\/+/, '');
    const candidate = path.resolve(root, requestedPath);
    if (candidate !== root && !candidate.startsWith(`${root}${path.sep}`)) {
      response.writeHead(404).end();
      return;
    }
    try {
      const file = await realpath(candidate);
      if (!file.startsWith(`${root}${path.sep}`) || !(await lstat(file)).isFile()) {
        response.writeHead(404).end();
        return;
      }
      response.writeHead(200, {
        'Content-Type': contentTypes.get(path.extname(file)) ?? 'application/octet-stream',
      });
      response.end(request.method === 'HEAD' ? undefined : await readFile(file));
    } catch {
      response.writeHead(404).end();
    }
  });
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(port, '127.0.0.1', resolve);
  });
  return server;
}

async function stopProcess(server) {
  if (!server || server.child.exitCode !== null) return;
  server.child.kill('SIGTERM');
  await Promise.race([
    new Promise((resolve) => server.child.once('exit', resolve)),
    new Promise((resolve) => globalThis.setTimeout(resolve, 2000)),
  ]);
  if (server.child.exitCode === null) server.child.kill('SIGKILL');
}

async function stopServer(server) {
  if (!server?.listening) return;
  await new Promise((resolve, reject) => {
    server.close((error) => error ? reject(error) : resolve());
  });
}

async function screenshot(browser, app, url, setupPage) {
  const viewport = { width: 1280, height: 900 };
  const context = await browser.newContext({ viewport, deviceScaleFactor: 1 });
  const page = await context.newPage();
  await setupPage(page);
  await page.goto(url, { waitUntil: 'networkidle', timeout: 20000 });
  await page.locator('h1').first().waitFor({ state: 'visible', timeout: 10000 });
  const fullName = `${app}-full.png`;
  const previewName = `${app}-preview.png`;
  const fullBytes = await page.screenshot({ path: path.join(outputDirectory, fullName), fullPage: true });
  const thumbnailPage = await context.newPage();
  const preview = await thumbnailPage.evaluate(async (source) => {
    const image = new globalThis.Image();
    image.src = `data:image/png;base64,${source}`;
    await image.decode();
    const canvas = globalThis.document.createElement('canvas');
    canvas.width = 320;
    canvas.height = Math.max(1, Math.round(image.naturalHeight * canvas.width / image.naturalWidth));
    const drawing = canvas.getContext('2d');
    drawing.drawImage(image, 0, 0, canvas.width, canvas.height);
    const pixels = drawing.getImageData(0, 0, canvas.width, canvas.height);
    for (let i = 0; i < pixels.data.length; i += 4) {
      for (let channel = 0; channel < 3; channel++) {
        pixels.data[i + channel] = Math.round(pixels.data[i + channel] / 17) * 17;
      }
    }
    drawing.putImageData(pixels, 0, 0);
    return canvas.toDataURL('image/png').split(',')[1];
  }, fullBytes.toString('base64'));
  await writeFile(path.join(outputDirectory, previewName), Buffer.from(preview, 'base64'));
  await context.close();
  return Promise.all([fullName, previewName].map(async (file) => ({
    app,
    file,
    viewport,
    sha256: await hashFile(path.join(outputDirectory, file)),
    size_bytes: (await stat(path.join(outputDirectory, file))).size,
  })));
}

async function hashFile(file) {
  return createHash('sha256').update(await readFile(file)).digest('hex');
}

const relevant = parseBoolean('UX_RELEVANT');
const reason = required('UX_REASON', /^[a-z_]+$/);
const matchedPathCount = parseCount('UX_MATCHED_PATH_COUNT');
const repository = required('GITHUB_REPOSITORY', /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/);
const pullRequestNumber = Number(required('PR_NUMBER', /^[1-9][0-9]*$/));
const headSha = required('PR_HEAD_SHA', /^[a-f0-9]{40}$/);
const mergeSha = required('CAPTURE_MERGE_SHA', /^[a-f0-9]{40}$/);
const runId = Number(required('GITHUB_RUN_ID', /^[1-9][0-9]*$/));
const baseSha = required('PR_BASE_SHA', /^[a-f0-9]{40}$/);

await mkdir(outputDirectory, { recursive: true });

const manifest = {
  schema_version: 1,
  repository,
  pull_request_number: pullRequestNumber,
  head_sha: headSha,
  base_sha: baseSha,
  captured_merge_sha: mergeSha,
  workflow_run_id: runId,
  relevant,
  relevance_reason: reason,
  matched_path_count: matchedPathCount,
  capture_status: relevant ? 'pending' : 'not_applicable',
  screenshots: [],
};

if (relevant) {
  const vite = startProcess(process.execPath, [
    path.join(frontendDirectory, 'node_modules/vite/bin/vite.js'),
    '--host', '127.0.0.1', '--port', String(projectPort), '--strictPort',
  ], { cwd: frontendDirectory, env: process.env });
  let dashboard;
  let browser;
  try {
    dashboard = await startDashboardServer(dashboardDirectory, dashboardPort);
    await Promise.all([waitForServer(projectUrl, vite), waitForServer(dashboardUrl, dashboard)]);
    const { chromium } = await import('@playwright/test');
    browser = await chromium.launch({ headless: true });

    const projectScreenshots = await screenshot(
      browser,
      'projects',
      projectUrl,
      async (page) => {
        await page.route('**/runtime-config.js', (route) => route.fulfill({
          contentType: 'application/javascript',
          body: `window.__APP_CONFIG__ = ${JSON.stringify({
            VITE_API_URL: projectUrl,
            VITE_AUTH_MODE: 'local',
          })};`,
        }));
        await page.route('**/api/v1/auth-mode', (route) => route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ auth_mode: 'local' }),
        }));
        await page.route('**/api/v1/projects**', (route) => route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify(projectFixtures),
        }));
      },
    );

    const dashboardRequire = createRequire(path.join(dashboardDirectory, 'ui_test_helpers.cjs'));
    const { fixture } = dashboardRequire('./ui_test_helpers.cjs');
    const dashboardFixture = fixture();
    dashboardFixture.issues.data[0].title = 'Improve project setup';
    dashboardFixture.pulls.data[0].title = 'Improve project setup';
    const dashboardScreenshots = await screenshot(
      browser,
      'dashboard',
      dashboardUrl,
      async (page) => {
        await page.route('**/api/snapshot', (route) => route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify(dashboardFixture),
        }));
        await page.route('**/api/observe**', (route) => route.fulfill({
          contentType: 'application/json',
          body: JSON.stringify({ configured: false }),
        }));
      },
    );

    manifest.screenshots = [...projectScreenshots, ...dashboardScreenshots];
    manifest.capture_status = 'succeeded';
  } catch (error) {
    manifest.capture_status = 'failed';
    await writeFile(path.join(outputDirectory, 'manifest.json'), JSON.stringify(manifest, null, 2));
    throw error;
  } finally {
    await browser?.close();
    await Promise.all([stopProcess(vite), stopServer(dashboard)]);
  }
}

await writeFile(path.join(outputDirectory, 'manifest.json'), JSON.stringify(manifest, null, 2));
