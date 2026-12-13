#!/bin/sh
# Offline checks of the Worker's storage paths and refresh months (node, no Cloudflare): sh cloudflare-states/test_worker.sh
set -eu
d=$(mktemp -d)
sed 's#import { DurableObject, WorkerEntrypoint } from "cloudflare:workers";#class DurableObject{}; class WorkerEntrypoint{};#' \
  "$(dirname "$0")/src/index.mjs" > "$d/index.mjs"
cp /dev/stdin "$d/t.mjs" <<'JS'
import { storeKey, refreshId, gapfillId, gapfillJob, dailyId, publishId } from "./index.mjs";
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
assert.deepEqual(gapfillJob({ GAPFILL: "gapfill-2", GAPFILL_BASE: "gapfill-1", GAPFILL_DEEP: "1" }, "gapfill-2"),
  { id: "gapfill-2", mode: "gapfill", base: "gapfill-1", deep: true });
assert.deepEqual(gapfillJob({ GAPFILL: "gapfill-1" }, "gapfill-1"), { id: "gapfill-1", mode: "gapfill", base: "", deep: false });
assert.equal(gapfillJob({ GAPFILL_BASE: "../x" }, "gapfill-2").base, "");
assert.equal(gapfillJob({ GAPFILL_BASE: "gapfill-2" }, "gapfill-2").base, "");
const d = { DAILY_FROM: "2026-12-13", DAILY_UNTIL: "2026-12-17", DAILY_HOUR: "12", DAILY_REPO: "o/r", DAILY_BRANCH: "b" };
assert.equal(dailyId(d, Date.parse("2026-12-12T23:17:00Z")), null);
assert.equal(dailyId(d, Date.parse("2026-12-13T11:17:00Z")), null);
assert.equal(dailyId(d, Date.parse("2026-12-13T12:17:00Z")), "daily-2026-12-13");
assert.equal(dailyId(d, Date.parse("2026-12-17T23:17:00Z")), "daily-2026-12-17");
assert.equal(dailyId(d, Date.parse("2026-12-18T12:17:00Z")), null);
assert.equal(dailyId({ ...d, DAILY_BRANCH: "" }, Date.parse("2026-12-14T12:17:00Z")), null);
assert.equal(storeKey(env, "daily-2026-12-13/outputs.tgz", "PUT"), "states/daily-2026-12-13/outputs.tgz");
assert.equal(storeKey(env, "base/daily-2026-12-13/outputs.tgz", "GET"), "states/daily-2026-12-13/outputs.tgz");
assert.equal(storeKey(env, "base/daily-2026-12-13/outputs.tgz", "PUT"), null);
assert.equal(storeKey(env, "daily-2026-1/x", "PUT"), "states/allstates-2026-12/daily-2026-1/x");
const H = "a".repeat(64);
assert.equal(storeKey(env, "live/manifest.json", "PUT"), "site-live/manifest.json");
assert.equal(storeKey(env, "live/manifest.json", "GET"), "site-live/manifest.json");
assert.equal(storeKey(env, `live/files/${H}`, "PUT"), `site-live/files/${H}`);
assert.equal(storeKey(env, "live/files/abc", "PUT"), null);
assert.equal(storeKey(env, "live/other.json", "PUT"), null);
const p = { ...d, DAILY_HOUR: "1", SITE_BRANCH: "s", PUBLISH_FROM: "2026-12-13", PUBLISH_UNTIL: "2027-01-31", PUBLISH_HOUR: "15" };
assert.equal(publishId(p, Date.parse("2026-12-14T15:17:00Z")), null);          // the daily stand-in publishes itself
assert.equal(publishId(p, Date.parse("2026-12-18T14:17:00Z")), null);
assert.equal(publishId(p, Date.parse("2026-12-18T15:17:00Z")), "publish-2026-12-18");
assert.equal(publishId(p, Date.parse("2027-02-01T15:17:00Z")), null);
assert.equal(publishId({ ...p, SITE_BRANCH: "" }, Date.parse("2026-12-18T15:17:00Z")), null);
assert.equal(storeKey(env, "publish-2026-12-18/run.log", "PUT"), "states/publish-2026-12-18/run.log");
console.log("worker tests ok");
JS
node "$d/t.mjs"
rm -rf "$d"
