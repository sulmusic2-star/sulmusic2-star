// AgendaPing on Cloudflare Workers: the static site comes from Workers Static Assets (../dist),
// and this worker runs the existing site/api handlers unchanged (Vercel-style req/res), with
// private storage on R2 instead of Vercel Blob and the daily alert job on a cron trigger.
//
// Bindings (wrangler.jsonc): ASSETS (static files), STORE (R2 bucket; also holds the day's fresh pages, live.mjs).
// Secrets and vars are the same names as on Vercel (CRON_SECRET, RESEND_API_KEY, EMAIL_FROM,
// STRIPE_*, ADMIN_TOKEN, WBA_PRIVATE_KEY, PUBLIC_BASE_URL). DISPATCH_ENABLED=yes turns the daily
// alert job on; until then the cron trigger does nothing.
import { r2Blob } from './r2-blob.mjs';
import { livePage } from './live.mjs';
import checkout from '../site/api/checkout.js';
import contact from '../site/api/contact.js';
import email from '../site/api/email.js';
import feed from '../site/api/feed.js';
import keyDirectory from '../site/api/key-directory.js';
import status from '../site/api/status.js';
import * as stripeWebhook from '../site/api/stripe-webhook.js';
import watchlists from '../site/api/watchlists.js';
import adminSubmissions from '../site/api/admin/submissions.js';
import dispatch from '../site/api/cron/dispatch.js';

const ROUTES = {
  checkout, contact, email, feed, 'key-directory': keyDirectory, status, 'stripe-webhook': stripeWebhook,
  watchlists, 'admin/submissions': adminSubmissions, 'cron/dispatch': dispatch,
};

// The API reads the published data files (hits_current.json, neighbors.json) over HTTP from
// DATA_ORIGIN. On Cloudflare those reads go straight to the static assets binding.
const ASSET_ORIGIN = 'https://assets.internal';
let assets;
let store;
const realFetch = globalThis.fetch;
globalThis.fetch = async (input, init) => {
  const url = new URL(typeof input === 'string' || input instanceof URL ? input : input.url);
  if (assets && url.origin === ASSET_ORIGIN) {
    const req = new Request(url, init);
    return (await livePage(store, req, url.pathname)) || assets.fetch(req);  // the day's data files first
  }
  return realFetch(input, init);
};

// The day's build from R2 (live.mjs) when it has the path, else the static files deployed with the Worker.
async function page(env, request, path) {
  return (await livePage(env.STORE, request, path)) || env.ASSETS.fetch(request);
}

function setup(env) {
  assets = env.ASSETS;
  store = env.STORE;
  globalThis.__351watchBlobShim ||= r2Blob(env.STORE);
  process.env.DATA_ORIGIN = ASSET_ORIGIN;
}

const SECURITY = {
  'x-content-type-options': 'nosniff',
  'referrer-policy': 'strict-origin-when-cross-origin',
  'x-frame-options': 'DENY',
  'content-security-policy': "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
};

function withHeaders(response, extra = {}) {
  const out = new Response(response.body, response);
  for (const [k, v] of Object.entries({ ...SECURITY, ...extra })) if (!out.headers.has(k)) out.headers.set(k, v);
  return out;
}

function parseBody(raw, type = '') {
  if (!raw.length) return undefined;
  const text = () => new TextDecoder().decode(raw);
  if (type.includes('application/json')) {
    try { return JSON.parse(text()); } catch { return text(); }
  }
  if (type.includes('application/x-www-form-urlencoded')) return Object.fromEntries(new URLSearchParams(text()));
  if (type.startsWith('text/')) return text();
  return Buffer.from(raw);
}

// Runs a Vercel/Node-style handler (req, res) against a Web Request and returns a Web Response.
async function runNode(handler, request, url) {
  const raw = ['GET', 'HEAD'].includes(request.method) ? new Uint8Array() : new Uint8Array(await request.arrayBuffer());
  const headers = {};
  request.headers.forEach((v, k) => { headers[k] = v; });
  const ip = request.headers.get('cf-connecting-ip') || '';
  if (ip) headers['x-forwarded-for'] = ip;
  headers['x-forwarded-proto'] = url.protocol.replace(':', '');
  headers['x-forwarded-host'] = url.host;
  if (raw.length) headers['content-length'] = String(raw.length);

  const req = {
    method: request.method, url: url.pathname + url.search, headers,
    query: Object.fromEntries(url.searchParams), body: parseBody(raw, headers['content-type']),
    socket: { remoteAddress: ip },
  };
  const outHeaders = new Headers();
  const chunks = [];
  let ended = false;
  const res = {
    statusCode: 200,
    get headersSent() { return ended; },
    status(code) { res.statusCode = code; return res; },
    setHeader(k, v) { outHeaders.set(k, Array.isArray(v) ? v.join(', ') : String(v)); return res; },
    getHeader(k) { return outHeaders.get(k) ?? undefined; },
    removeHeader(k) { outHeaders.delete(k); },
    writeHead(code, h = {}) { res.statusCode = code; for (const [k, v] of Object.entries(h)) res.setHeader(k, v); return res; },
    write(data) { if (data != null) chunks.push(typeof data === 'string' ? new TextEncoder().encode(data) : data); return true; },
    end(data) { res.write(data); ended = true; return res; },
    json(data) {
      if (!outHeaders.has('content-type')) outHeaders.set('content-type', 'application/json; charset=utf-8');
      return res.end(JSON.stringify(data));
    },
    send(data) {
      if (typeof data === 'object' && data !== null && !(data instanceof Uint8Array)) return res.json(data);
      if (!outHeaders.has('content-type')) outHeaders.set('content-type', 'text/html; charset=utf-8');
      return res.end(data);
    },
    redirect(a, b) { const [code, loc] = typeof a === 'number' ? [a, b] : [307, a]; res.statusCode = code; outHeaders.set('location', loc); return res.end(); },
  };
  await handler(req, res);
  const body = request.method === 'HEAD' || [204, 304].includes(res.statusCode) ? null : new Blob(chunks);
  return new Response(body, { status: res.statusCode, headers: outHeaders });
}

async function runApi(name, request, url) {
  const mod = ROUTES[name];
  if (!mod) return Response.json({ ok: false, error: 'Not found' }, { status: 404 });
  if (typeof mod === 'function') return runNode(mod, request, url);
  if (typeof mod.default === 'function') return runNode(mod.default, request, url);
  const fn = mod[request.method];
  if (typeof fn === 'function') return fn(request);
  return Response.json({ ok: false, error: 'Method not allowed' }, { status: 405 });
}

export default {
  async fetch(request, env) {
    setup(env);
    const url = new URL(request.url);
    const path = url.pathname;
    try {
      if (path.startsWith('/api/')) {
        const name = path.slice(5).replace(/\/$/, '');
        const res = await runApi(name, request, url);
        return withHeaders(res, name === 'feed' ? {} : { 'cache-control': 'no-store' });
      }
      if (/^\/\.well-known\/http-message-signatures-directory\/?$/.test(path)) {
        return withHeaders(await runApi('key-directory', request, url));
      }
      if (path === '/w' || path.startsWith('/w/')) {
        // every watchlist address (/w/<id>) is the same page; the script reads the id from the URL
        const w = await page(env, new Request(new URL('/w', url), request), '/w');
        return withHeaders(w, { 'x-robots-tag': 'noindex' });
      }
      if (path === '/index.html') return Response.redirect(new URL('/', url), 301);
      const live = await livePage(env.STORE, request, path);
      return live ? withHeaders(live) : env.ASSETS.fetch(request);
    } catch (err) {
      console.error('worker error', path, err);
      return withHeaders(Response.json({ ok: false, error: 'Server error' }, { status: 500 }));
    }
  },

  // Daily alert job (cron "30 13 * * *", 8:30 AM New York in winter). Off until DISPATCH_ENABLED=yes.
  async scheduled(event, env, ctx) {
    if (env.DISPATCH_ENABLED !== 'yes') {
      console.log('dispatch skipped: DISPATCH_ENABLED is not yes');
      return;
    }
    setup(env);
    if (!process.env.CRON_SECRET) {
      process.env.CRON_SECRET = [...crypto.getRandomValues(new Uint8Array(24))].map((b) => b.toString(16).padStart(2, '0')).join('');
    }
    const base = (process.env.PUBLIC_BASE_URL || 'https://agenda-ahead.workers.dev').replace(/\/$/, '');
    const request = new Request(`${base}/api/cron/dispatch`, {
      method: 'POST', headers: { authorization: `Bearer ${process.env.CRON_SECRET}` },
    });
    const res = await runApi('cron/dispatch', request, new URL(request.url));
    console.log('dispatch', res.status, await res.text());
  },
};
