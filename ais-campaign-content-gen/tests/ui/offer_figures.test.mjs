// The offer tile's headline data figure must come from the description's own tiers, never the summed data_gb.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const root = process.env.AIS_STATIC ?? new URL("../../app/static", import.meta.url).pathname;
const { offerDataFigure, offerTiers } = await import(`${root}/format.js`);
const offers = JSON.parse(readFileSync(`${root}/fixtures/nbo_offers.json`, "utf8"));

for (const o of offers) {
  test(`${o.offering_name}: data figure is derived from the description`, () => {
    const fig = offerDataFigure(o);
    assert.ok(fig, "every fixture offer lists at least one GB tier");
    for (const gb of fig.value.match(/\d+(?:\.\d+)?(?=GB)/g)) assert.ok(o.description.includes(`${gb}GB`), `${gb}GB appears in "${o.description}"`);
    const tiers = offerTiers(o.description);
    if (tiers.length > 1) assert.ok(!fig.value.includes(`${o.data_gb}GB`), `summed ${o.data_gb}GB is not shown as one figure`);
  });
}

test("a description without GB tiers shows no data figure", () => {
  assert.equal(offerDataFigure({ description: "Unlimited calls, 30 days", data_gb: 40 }), null);
});
