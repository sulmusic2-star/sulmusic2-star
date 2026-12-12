#!/bin/sh
# Offline checks of the Worker's storage paths and refresh months (node, no Cloudflare): sh cloudflare-states/test_worker.sh
set -eu
d=$(mktemp -d)
sed 's#import { DurableObject, WorkerEntrypoint } from "cloudflare:workers";#class DurableObject{}; class WorkerEntrypoint{};#' \
  "$(dirname "$0")/src/index.mjs" > "$d/index.mjs"
cp /dev/stdin "$d/t.mjs" <<'JS'
import { storeKey, refreshId, gapfillId } from "./index.mjs";
import assert from "node:assert";
const env = { RUN_ID: "allstates-2026-12", REFRESH_FROM: "2027-01" };
assert.equal(storeKey(env, "batch1/report.json", "PUT"), "states/allstates-2026-12/batch1/report.json");
assert.equal(storeKey(env, "refresh-2027-01/towns_oh.json", "PUT"), "states/refresh-2027-01/towns_oh.json");
assert.equal(storeKey(env, "base/allstates-2026-12/batch1/towns_oh.json", "GET"), "states/allstates-2026-12/batch1/towns_oh.json");
assert.equal(storeKey(env, "base/allstates-2026-12/batch1/towns_oh.json", "PUT"), null);
assert.equal(storeKey(env, "base/other-run/x.json", "GET"), null);
assert.equal(storeKey(env, "refresh-2027-01", "PUT"), null);
assert.equal(refreshId(env, Date.parse("2026-12-20T00:17:00Z")), null);
assert.equal(refreshId(env, Date.parse("2027-01-01T00:17:00Z")), "refresh-2027-01");
assert.equal(refreshId({ RUN_ID: "x" }, Date.parse("2027-03-01T00:17:00Z")), null);
assert.equal(storeKey(env, "gapfill-1/towns_oh.json", "PUT"), "states/gapfill-1/towns_oh.json");
assert.equal(storeKey(env, "base/gapfill-1/towns_oh.json", "GET"), "states/gapfill-1/towns_oh.json");
assert.equal(storeKey(env, "base/gapfill-1/towns_oh.json", "PUT"), null);
assert.equal(gapfillId({ GAPFILL: "gapfill-1" }), "gapfill-1");
assert.equal(gapfillId({ GAPFILL: "../x" }), null);
assert.equal(gapfillId({}), null);
console.log("worker tests ok");
JS
node "$d/t.mjs"
rm -rf "$d"
