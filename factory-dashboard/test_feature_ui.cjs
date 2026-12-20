"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("auto-refresh is off until selected and uses the selected interval", async () => {
  const { elements, intervals } = await setup();
  assert.equal(intervals.length, 0);
  elements.interval.value = "30";
  elements.interval.events.change();
  assert.equal(intervals[0].delay, 30000);
  elements.interval.value = "10";
  elements.interval.events.change();
  assert.equal(intervals[0].cleared, true);
  assert.equal(intervals[1].delay, 10000);
  elements.interval.value = "0";
  elements.interval.events.change();
  assert.equal(intervals[1].cleared, true);
});

test("issue flow links point to the associated worker run", async () => {
  const snapshot = fixture();
  const { elements } = await setup(snapshot);
  const runLink = elements["issue-flows"].children[0].children[1].children[0].children[0].children[0];
  assert.equal(runLink.href, "https://github.com/jplane/aw-test/actions/runs/11");
});

test("refresh shows pending state and suppresses a simultaneous request", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);
  let resolveFetch;
  let fetchCount = 0;
  setFetch(() => {
    fetchCount++;
    return new Promise((resolve) => { resolveFetch = resolve; });
  });

  const first = elements.refresh.click();
  assert.equal(elements.refresh.disabled, true);
  assert.equal(elements.refresh.textContent, "Refreshing...");

  await elements.refresh.click();
  assert.equal(fetchCount, 1);

  resolveFetch({ ok: true, json: async () => snapshot });
  await first;
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
});

test("refresh restores the idle label after success and failure", async () => {
  const snapshot = fixture();
  const { elements, setFetch } = await setup(snapshot);

  setFetch(async () => ({ ok: true, json: async () => snapshot }));
  await elements.refresh.click();
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");

  setFetch(async () => ({ ok: false, status: 503 }));
  await elements.refresh.click();
  assert.equal(elements.refresh.disabled, false);
  assert.equal(elements.refresh.textContent, "Refresh now");
  assert.match(elements.notice.textContent, /Refresh failed \(HTTP 503\).*stale/i);
});
