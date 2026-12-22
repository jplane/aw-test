"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const { fixture, setup } = require("./ui_test_helpers.cjs");

test("untrusted issue titles are displayed as text rather than HTML", async () => {
  const snapshot = fixture();
  const title = '<img src=x onerror="alert(1)">';
  snapshot.issues.data[0].title = title;
  const { elements, stages } = await setup(snapshot);
  stages[0].click();
  assert.ok(elements["issue-flows"].textContent.includes(title));
  function inspect(node) {
    assert.equal(node.innerHTML, undefined);
    assert.notEqual(node.tag, "img");
    for (const child of node.children || []) inspect(child);
  }
  inspect(elements["issue-flows"]);
});
