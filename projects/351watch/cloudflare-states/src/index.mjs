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

export class ResultsGateway extends WorkerEntrypoint {
  async fetch(request) {
    const url = new URL(request.url);
    const name = url.pathname.replace(/^\/+/, "");
    if (!["PUT", "GET"].includes(request.method) || url.hostname !== RESULTS_HOST || !NAME_OK.test(name)
        || name.includes("..")) {
      return new Response("not allowed", { status: 403 });
    }
    if (request.method === "GET") {
      const obj = await this.env.STORE.get(`states/${this.env.RUN_ID}/${name}`);
      return obj ? new Response(obj.body, { status: 200 }) : new Response("not found", { status: 404 });
    }
    const body = await request.arrayBuffer();
    if (body.byteLength > MAX_BYTES) return new Response("too large", { status: 413 });
    await this.env.STORE.put(`states/${this.env.RUN_ID}/${name}`, body);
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

  async state() {
    return (await this.ctx.storage.get("run:" + this.env.RUN_ID)) || { status: "not_started", attempts: 0 };
  }

  async save(s) {
    await this.ctx.storage.put("run:" + this.env.RUN_ID, s);
  }

  async run(trigger) {
    const s = await this.state();
    const container = this.ctx.container;
    if (s.status === "finished") return s;
    const code = String(this.env.READER_CODE || "1");
    if (container.running && (s.code || "1") === code) return { ...s, status: "running" };
    if (container.running) {
      // still running code from before the last deploy: stop it; the new container resumes from R2
      await container.destroy("replaced by reader code " + code);
    }
    // the container writes "finished" when every batch is done; the monitor() call may not be around to see it
    if (await this.env.STORE.head(`states/${this.env.RUN_ID}/finished`)) {
      const done = { ...s, status: "finished", finished_at: s.finished_at || new Date().toISOString() };
      await this.save(done);
      return done;
    }
    if (s.attempts >= Number(this.env.MAX_ATTEMPTS || 2)) return { ...s, status: "gave_up" };
    container.interceptOutboundHttps(RESULTS_HOST, this.ctx.exports.ResultsGateway);
    container.start({
      image: container.images.base,
      instance: "standard-1",
      enableInternet: true,   // the crawler reads public town and county sites under its own robots.txt rules
      // LEGISTAR_TOKEN: a secret the owner adds in Cloudflare; passed only when set, used only on Legistar Web API calls
      env: { RUN_ID: this.env.RUN_ID, STATES: this.env.STATES, BATCHES: this.env.BATCHES,
             PARALLEL: String(this.env.PARALLEL || "3"),
             ...(this.env.LEGISTAR_TOKEN ? { LEGISTAR_TOKEN: this.env.LEGISTAR_TOKEN } : {}) },
    });
    await container.setInactivityTimeout(INACTIVITY_TIMEOUT_MS);
    const next = { status: "running", attempts: s.attempts + 1, started_at: new Date().toISOString(), trigger, code };
    await this.save(next);
    this.ctx.waitUntil(
      container.monitor().then(
        () => this.save({ ...next, status: "finished", finished_at: new Date().toISOString() }),
        (err) => this.save({ ...next, status: "failed", error: String(err).slice(0, 300), failed_at: new Date().toISOString() }),
      ),
    );
    return next;
  }
}

function reader(env) {
  return env.READER.get(env.READER.idFromName(env.RUN_ID));
}

export default {
  async scheduled(controller, env, ctx) {
    ctx.waitUntil(reader(env).run("cron " + new Date(controller.scheduledTime).toISOString()));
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
      return Response.json({ run_id: env.RUN_ID, batches: env.BATCHES, run, reports });
    }
    return new Response("AgendaPing state reader. GET /status for the current run.\n", { status: 200 });
  },
};
