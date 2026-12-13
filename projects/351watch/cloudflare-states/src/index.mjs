// AgendaPing state reader: starts the all-states container once and keeps its results in R2.
//
// - The hourly cron asks the StateReader Durable Object to run. It starts the container when this RUN_ID has
//   not finished and is not running, and gives up after MAX_ATTEMPTS failed starts.
// - The container sends its files to https://results.state-reader.internal/<name>; the Durable Object routes
//   that address to ResultsGateway, which writes them to R2 at states/<RUN_ID>/<name>. Nothing else is
//   routed back into the Worker, and the Worker sends no email, Slack or other alerts. A GET to the same
//   address returns a file stored earlier in this run, so a restarted container picks up where it stopped.
// - GET /status shows the run's state and the per-state report (counts only).
import { DurableObject, WorkerEntrypoint } from "cloudflare:workers";

const RESULTS_HOST = "results.state-reader.internal";
const NAME_OK = /^[a-z0-9][a-z0-9._/-]{0,120}$/i;
const MAX_BYTES = 50 * 1024 * 1024;
// Keep the container running after the Durable Object leaves memory. Without a timeout Cloudflare stops it shortly
// after: the run then stopped about 15 minutes in, once the pending monitor() call let the object go. The hourly cron
// wakes the object again, and the constructor sets the timeout again, so a timeout longer than an hour covers the run.
const INACTIVITY_TIMEOUT_MS = 90 * 60 * 1000;

const REFRESH_ID = /^refresh-\d{4}-\d{2}$/;
// a one-off gap fill (GAPFILL var): tries the official .gov address of places the full pass couldn't read
const GAPFILL_ID = /^gapfill-[a-z0-9-]{1,40}$/;
// a day of the daily-crawl stand-in (DAILY_FROM..DAILY_UNTIL): daily-YYYY-MM-DD
const DAILY_ID = /^daily-\d{4}-\d{2}-\d{2}$/;
// a day's site publish on its own (PUBLISH_FROM..PUBLISH_UNTIL, outside the daily window): publish-YYYY-MM-DD
const PUBLISH_ID = /^publish-\d{4}-\d{2}-\d{2}$/;
const JOB_ID = (x) => REFRESH_ID.test(x) || GAPFILL_ID.test(x) || DAILY_ID.test(x) || PUBLISH_ID.test(x);
// The AgendaPing site built from the day's data (publish.sh): live/files/<sha256> and live/manifest.json, kept in R2
// under site-live/, where the site Worker reads them (cloudflare/live.mjs on the site branch).
const LIVE_NAME = /^live\/(manifest\.json|files\/[0-9a-f]{64})$/;

// Where a container's file lives in R2. "<name>" is the full pass's (states/<RUN_ID>/<name>); "refresh-YYYY-MM/<name>"
// a monthly refresh's own folder; "base/<run>/<name>" reads (never writes) the full pass's or an earlier refresh's file.
export function storeKey(env, name, method) {
  if (name.startsWith("live/")) return LIVE_NAME.test(name) ? `site-${name}` : null;
  const [first, ...rest] = name.split("/");
  if (first === "base") {
    const run = rest[0] || "";
    if (method !== "GET" || rest.length < 2 || !(run === env.RUN_ID || JOB_ID(run))) return null;
    return `states/${rest.join("/")}`;
  }
  if (JOB_ID(first)) return rest.length ? `states/${name}` : null;
  return `states/${env.RUN_ID}/${name}`;
}

export class ResultsGateway extends WorkerEntrypoint {
  async fetch(request) {
    const url = new URL(request.url);
    const name = url.pathname.replace(/^\/+/, "");
    const key = NAME_OK.test(name) && !name.includes("..") ? storeKey(this.env, name, request.method) : null;
    if (!["PUT", "GET"].includes(request.method) || url.hostname !== RESULTS_HOST || !key) {
      return new Response("not allowed", { status: 403 });
    }
    if (request.method === "GET") {
      const obj = await this.env.STORE.get(key);
      return obj ? new Response(obj.body, { status: 200 }) : new Response("not found", { status: 404 });
    }
    const body = await request.arrayBuffer();
    if (body.byteLength > MAX_BYTES) return new Response("too large", { status: 413 });
    await this.env.STORE.put(key, body);
    return new Response("stored", { status: 201 });
  }
}

export class StateReader extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    const container = ctx.container;
    if (container?.running) {
      void ctx.blockConcurrencyWhile(() => container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS));
    }
  }

  // job: { id, mode, base } -- the full pass (id RUN_ID, mode "full") or a monthly refresh (id refresh-YYYY-MM,
  // mode "refresh", base the last finished refresh or "" for the full pass). Each job has its own object and container.
  async state(id = this.env.RUN_ID) {
    return (await this.ctx.storage.get("run:" + id)) || { status: "not_started", attempts: 0 };
  }

  async save(s, id = this.env.RUN_ID) {
    await this.ctx.storage.put("run:" + id, s);
  }

  async run(trigger, job = { id: this.env.RUN_ID, mode: "full" }) {
    const id = job.id;
    const save = (x) => this.save(x, id);
    const s = await this.state(id);
    const container = this.ctx.container;
    if (s.status === "finished") return s;
    const code = String(this.env.READER_CODE || "1");
    if (container.running && (s.code || "1") === code) return { ...s, status: "running" };
    if (container.running) {
      // still running code from before the last deploy: stop it; the new container resumes from R2
      await container.destroy("replaced by reader code " + code);
    }
    // the container writes "finished" when every batch is done; the monitor() call may not be around to see it
    if (await this.env.STORE.head(`states/${id}/finished`)) {
      const done = { ...s, status: "finished", finished_at: s.finished_at || new Date().toISOString() };
      await save(done);
      return done;
    }
    if (s.attempts >= Number(this.env.MAX_ATTEMPTS || 2)) return { ...s, status: "gave_up" };
    container.interceptOutboundHttps(RESULTS_HOST, this.ctx.exports.ResultsGateway);
    container.start({
      image: container.images.base,
      instance: "standard-1",
      enableInternet: true,   // the crawler reads public town and county sites under its own robots.txt rules
      // LEGISTAR_TOKEN: a secret the owner adds in Cloudflare; passed only when set, used only on Legistar Web API calls
      // GITHUB_TOKEN: a secret the owner may add in Cloudflare; passed only to the daily stand-in, used only to push
      env: job.mode === "daily" || job.mode === "publish"
        ? { MODE: job.mode, RUN_ID: id, DAILY_REPO: this.env.DAILY_REPO, DAILY_BRANCH: this.env.DAILY_BRANCH,
            ...(this.env.SITE_BRANCH ? { SITE_BRANCH: this.env.SITE_BRANCH } : {}),
            ...(job.mode === "daily" && this.env.GITHUB_TOKEN ? { GITHUB_TOKEN: this.env.GITHUB_TOKEN } : {}) }
        : job.mode === "refresh" || job.mode === "gapfill"
        ? { MODE: job.mode, RUN_ID: id, BASE_RUN: this.env.RUN_ID, BASE_REFRESH: job.base || "",
            ...(job.deep ? { DEEP: "1" } : {}) }
        : { RUN_ID: this.env.RUN_ID, STATES: this.env.STATES, BATCHES: this.env.BATCHES,
             PARALLEL: String(this.env.PARALLEL || "3"),
             ...(this.env.LEGISTAR_TOKEN ? { LEGISTAR_TOKEN: this.env.LEGISTAR_TOKEN } : {}) },
    });
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);
    const next = { status: "running", attempts: s.attempts + 1, started_at: new Date().toISOString(), trigger, code,
                   mode: job.mode, ...(job.mode === "refresh" ? { base: job.base || this.env.RUN_ID } : {}) };
    await save(next);
    this.ctx.waitUntil(
      container.monitor().then(
        () => save({ ...next, status: "finished", finished_at: new Date().toISOString() }),
        (err) => save({ ...next, status: "failed", error: String(err).slice(0, 300), failed_at: new Date().toISOString() }),
      ),
    );
    return next;
  }
}

function reader(env, id = env.RUN_ID) {
  return env.READER.get(env.READER.idFromName(id));
}

// The month's refresh id, or null before REFRESH_FROM (YYYY-MM) or while the full pass hasn't finished.
export function refreshId(env, when) {
  const month = new Date(when).toISOString().slice(0, 7);
  return env.REFRESH_FROM && month >= env.REFRESH_FROM ? `refresh-${month}` : null;
}

// The newest earlier refresh that finished: the next one starts from its towns files. Before any refresh has
// finished, a finished gap fill (GAPFILL) is the starting point instead of the full pass.
async function lastRefresh(env, id) {
  const listed = await env.STORE.list({ prefix: "states/refresh-", delimiter: "/" });
  const ids = (listed.delimitedPrefixes || []).map((p) => p.slice(7, -1)).filter((x) => REFRESH_ID.test(x) && x < id)
    .sort().reverse();
  for (const x of ids) if (await env.STORE.head(`states/${x}/finished`)) return x;
  if (gapfillId(env) && await env.STORE.head(`states/${env.GAPFILL}/finished`)) return env.GAPFILL;
  return "";
}

// Today's daily stand-in id: from the first hourly check at or after DAILY_HOUR (UTC) on each day from DAILY_FROM
// through DAILY_UNTIL (YYYY-MM-DD), or null outside that window or when the settings are missing.
export function dailyId(env, when) {
  const t = new Date(when);
  const day = t.toISOString().slice(0, 10);
  const ok = /^\d{4}-\d{2}-\d{2}$/;
  if (!ok.test(env.DAILY_FROM || "") || !ok.test(env.DAILY_UNTIL || "") || !env.DAILY_REPO || !env.DAILY_BRANCH) return null;
  if (day < env.DAILY_FROM || day > env.DAILY_UNTIL || t.getUTCHours() < Number(env.DAILY_HOUR || 12)) return null;
  return `daily-${day}`;
}

// Today's site publish on its own: from the first hourly check at or after PUBLISH_HOUR (UTC) on each day from
// PUBLISH_FROM through PUBLISH_UNTIL that the daily stand-in doesn't cover (it publishes after its own crawl).
export function publishId(env, when) {
  const t = new Date(when);
  const day = t.toISOString().slice(0, 10);
  const ok = /^\d{4}-\d{2}-\d{2}$/;
  if (!env.SITE_BRANCH || !ok.test(env.PUBLISH_FROM || "") || !ok.test(env.PUBLISH_UNTIL || "") || !env.DAILY_REPO
      || !env.DAILY_BRANCH) return null;
  if (day < env.PUBLISH_FROM || day > env.PUBLISH_UNTIL || t.getUTCHours() < Number(env.PUBLISH_HOUR || 15)) return null;
  if (dailyId(env, when) || (ok.test(env.DAILY_FROM || "") && ok.test(env.DAILY_UNTIL || "")
      && day >= env.DAILY_FROM && day <= env.DAILY_UNTIL)) return null;
  return `publish-${day}`;
}

export function gapfillJob(env, gid) {
  const base = env.GAPFILL_BASE && GAPFILL_ID.test(env.GAPFILL_BASE) && env.GAPFILL_BASE !== gid ? env.GAPFILL_BASE : "";
  return { id: gid, mode: "gapfill", base, deep: env.GAPFILL_DEEP === "1" };
}

export function gapfillId(env) {
  return env.GAPFILL && GAPFILL_ID.test(env.GAPFILL) ? env.GAPFILL : null;
}

export default {
  // Hourly. Until the full pass has finished, this only keeps it going. After that, the first check of each month
  // (from REFRESH_FROM on) starts that month's light refresh, later checks resume it if its container stopped, and
  // once it has finished they do nothing until the next month.
  async scheduled(controller, env, ctx) {
    const trigger = "cron " + new Date(controller.scheduledTime).toISOString();
    ctx.waitUntil((async () => {
      // the daily stand-in runs on its own, whatever the full pass is doing
      const did = dailyId(env, controller.scheduledTime);
      if (did) await reader(env, did).run(trigger, { id: did, mode: "daily" }).catch(() => null);
      const pid = publishId(env, controller.scheduledTime);
      if (pid) await reader(env, pid).run(trigger, { id: pid, mode: "publish" }).catch(() => null);
      const full = await reader(env).run(trigger);
      if (full.status !== "finished") return;
      const gid = gapfillId(env);
      // a later gap fill can start from an earlier one's towns files (GAPFILL_BASE) and search deeper (GAPFILL_DEEP)
      if (gid) await reader(env, gid).run(trigger, gapfillJob(env, gid));
      const id = refreshId(env, controller.scheduledTime);
      if (!id) return;
      await reader(env, id).run(trigger, { id, mode: "refresh", base: await lastRefresh(env, id) });
    })());
  },
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/status") {
      const run = await reader(env).state();
      const reports = {};
      for (const b of String(env.BATCHES || "1").split(",")) {
        const obj = await env.STORE.get(`states/${env.RUN_ID}/batch${b.trim()}/report.json`);
        reports[`batch${b.trim()}`] = obj ? await obj.json() : null;
      }
      const rid = refreshId(env, Date.now());
      const refresh = { schedule: `monthly: the first hourly check of each month from ${env.REFRESH_FROM || "(not set)"}`,
                        current: rid };
      if (rid) {
        refresh.run = await reader(env, rid).state(rid);
        const rep = await env.STORE.get(`states/${rid}/report.json`);
        refresh.report = rep ? await rep.json() : null;
      }
      const gid = gapfillId(env);
      let gapfill = null;
      if (gid) {
        const rep = await env.STORE.get(`states/${gid}/report.json`);
        gapfill = { id: gid, run: await reader(env, gid).state(gid), report: rep ? await rep.json() : null };
      }
      const did = dailyId(env, Date.now());
      const daily = { window: `${env.DAILY_FROM || "(not set)"} to ${env.DAILY_UNTIL || "(not set)"}`, current: did,
                      run: did ? await reader(env, did).state(did) : null };
      const pid = publishId(env, Date.now());
      const live = await env.STORE.get("site-live/manifest.json");
      const site = { publish_window: `${env.PUBLISH_FROM || "(not set)"} to ${env.PUBLISH_UNTIL || "(not set)"}`,
                     current: pid, run: pid ? await reader(env, pid).state(pid) : null,
                     live: live ? (({ built, source, files }) => ({ built, source, files: Object.keys(files || {}).length }))(
                       await live.json()) : null };
      return Response.json({ run_id: env.RUN_ID, batches: env.BATCHES, run, reports, refresh, gapfill, daily, site });
    }
    return new Response("AgendaPing state reader. GET /status for the current run.\n", { status: 200 });
  },
};
