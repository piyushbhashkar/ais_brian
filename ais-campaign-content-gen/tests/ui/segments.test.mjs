// NBO segment names carry ids such as "casual_mobile"; the UI shows them as words and leaves real names alone.
import { test } from "node:test";
import assert from "node:assert/strict";

const root = process.env.AIS_STATIC ?? new URL("../../app/static", import.meta.url).pathname;
const { segmentText, segmentShort } = await import(`${root}/format.js`);

test("id parts read as words", () => {
  assert.equal(segmentText("casual_mobile | grow | THB 499 | Serenade Emerald"), "Casual mobile | grow | THB 499 | Serenade Emerald");
  assert.equal(segmentShort({ segment_name: "casual_mobile | grow" }), "Casual mobile");
});

test("Deloitte segment names are unchanged", () => {
  assert.equal(segmentText("Segment 3 | THB 299 | 4G Fixed Speed UL 1-20Mbps"), "Segment 3 | THB 299 | 4G Fixed Speed UL 1-20Mbps");
});
