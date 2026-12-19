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

test("workflow on GitHub links point at the workflow file, not its numeric id", async () => {
  const snapshot = fixture();
  snapshot.workflows.data.workflows[0].path = ".github/workflows/research-test-gaps.lock.yml";
  snapshot.workflows.data.workflows[1].path = ".github/workflows/factory coding#worker.yml";
  const { elements } = await setup(snapshot);
  const workflowLinkOf = (index) => {
    const detail = elements.workflows.children[index].children[1];
    return detail.children.at(-1).children[0];
  };
  assert.equal(workflowLinkOf(0).href, "https://github.com/jplane/aw-test/actions/workflows/research-test-gaps.lock.yml");
  assert.equal(workflowLinkOf(1).href, "https://github.com/jplane/aw-test/actions/workflows/factory%20coding%23worker.yml");
  assert.equal(workflowLinkOf(2).href, "https://github.com/jplane/aw-test/actions");
});
