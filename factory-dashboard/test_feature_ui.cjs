"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { setup } = require("./ui_test_helpers.cjs");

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
