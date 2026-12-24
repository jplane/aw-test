"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { it } = require("node:test");

function dimensions(file) {
  const png = fs.readFileSync(path.join(process.env.UX_CAPTURE_OUTPUT, file));
  assert.deepEqual(png.subarray(0, 8), Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]));
  return { width: png.readUInt32BE(16), height: png.readUInt32BE(20) };
}

for (const app of ["projects", "dashboard"]) {
  it(`${app} preview preserves the full desktop capture's aspect ratio`, () => {
    const full = dimensions(`${app}-full.png`);
    const preview = dimensions(`${app}-preview.png`);
    assert.ok(preview.width < full.width);
    assert.equal(preview.height, Math.max(1, Math.round(full.height * preview.width / full.width)));
  });
}
