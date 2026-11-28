// The replace confirm step and the nav trace chip say what they are about in plain counts.
import { test } from "node:test";
import assert from "node:assert/strict";

const root = process.env.AIS_STATIC ?? new URL("../../app/static", import.meta.url).pathname;
const { replacesText, traceChip } = await import(`${root}/format.js`);

test("the replace confirm names what is replaced", () => {
  assert.equal(replacesText({ messages: 12, creatives: 16, checked: 4 }), "12 messages and 16 creatives (4 Brand QA checked)");
  assert.equal(replacesText({ messages: 1, creatives: 0 }), "1 message and 0 creatives");
});

test("the trace chip shows only when exports failed", () => {
  assert.equal(traceChip(null), null);
  assert.equal(traceChip({ error_count: 0, ok: true }), null);
  const failing = traceChip({ error_count: 3, ok: false, destination: "mlflow_experiment", last_export_error: "ConnectionError: refused", last_export_error_at: "2026-11-20T01:00:00Z", last_export_ok_at: null });
  assert.equal(failing.text, "Trace export failing");
  assert.match(failing.title, /3 failed trace exports to mlflow_experiment\. .*ConnectionError: refused\. Last good export never\./);
  assert.equal(traceChip({ error_count: 1, ok: true, last_export_ok_at: "2026-11-20T02:00:00Z" }).text, "1 trace export error");
});
