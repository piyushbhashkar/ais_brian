// The ended-offer notice prints both calendars, and "today" is the user's local date, comparable with brief ISO dates.
import { test } from "node:test";
import assert from "node:assert/strict";

const root = process.env.AIS_STATIC ?? new URL("../../app/static", import.meta.url).pathname;
const { bothDates, todayIso } = await import(`${root}/format.js`);

test("the seeded end date reads in both calendars", () => {
  assert.equal(bothDates("2026-10-09"), "9 Oct 2026 / 9 ต.ค. 2569");
});

test("today is the local calendar day, zero-padded", () => {
  assert.equal(todayIso(new Date(2026, 10, 20, 23, 59)), "2026-11-20");
  assert.equal(todayIso(new Date(2026, 0, 5, 0, 1)), "2026-01-05");
  assert.ok("2026-10-09" < todayIso(new Date(2026, 10, 20)), "an October end date has passed on 20 Nov");
});
