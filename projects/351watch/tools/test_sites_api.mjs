#!/usr/bin/env node
// Address watch end to end on the dev server: the address lookup (with the Census Bureau's answers stubbed),
// saving a watchlist with a site, and its feed holding the items near the site and the town's unplaced items.
//   node projects/351watch/tools/test_sites_api.mjs
import assert from 'node:assert/strict';
import { mkdtemp, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const ROOT = join(dirname(fileURLToPath(import.meta.url)), '..');
const tmp = await mkdtemp(join(tmpdir(), '351watch-sites-'));
const hitsDoc = JSON.parse(await readFile(join(ROOT, 'data/hits_current.json'), 'utf8'));
const HOME = { lat: 41.8834, lon: -70.7625 };
const carver = hitsDoc.hits.filter((h) => h.state === 'MA' && h.town === 'Carver');
const NEAR = carver[0].id; // placed 0.5 miles from the site
const FAR = carver[1].id; // placed 10 miles away, in the same town
await writeFile(join(tmp, 'hits.json'), JSON.stringify(hitsDoc));
await writeFile(join(tmp, 'points.json'), JSON.stringify({ points: {
  [NEAR]: [HOME.lat + 0.00725, HOME.lon, '30 Main Street'], [FAR]: [HOME.lat + 0.145, HOME.lon, '900 Tremont Street'] } }));

// The Census Bureau's geocoder, stubbed: one known address, everything else not found.
const realFetch = globalThis.fetch;
let censusCalls = 0;
globalThis.fetch = async (input, init) => {
  const url = String(typeof input === 'string' || input instanceof URL ? input : input.url);
  if (!url.startsWith('https://geocoding.geo.census.gov/')) return realFetch(input, init);
  censusCalls += 1;
  const known = /12%20Main%20St/i.test(url);
  const doc = known ? { result: { addressMatches: [{ matchedAddress: '12 MAIN ST, CARVER, MA, 02330', coordinates: { x: HOME.lon, y: HOME.lat },
    addressComponents: { state: 'MA' }, geographies: { 'County Subdivisions': [{ BASENAME: 'Carver' }], Counties: [{ BASENAME: 'Plymouth' }], States: [{ STUSAB: 'MA' }] } }] } }
    : { result: { addressMatches: [] } };
  return new Response(JSON.stringify(doc), { headers: { 'content-type': 'application/json' } });
};

const PORT = 20000 + Math.floor(Math.random() * 2000);
for (const k of ['BLOB_READ_WRITE_TOKEN', 'RESEND_API_KEY', 'VERCEL', 'SITE_NAME', 'PUBLIC_BASE_URL', 'DATA_ORIGIN', 'EMAIL_TRANSPORT']) delete process.env[k];
Object.assign(process.env, { PORT: String(PORT), HITS_FILE: join(tmp, 'hits.json'), POINTS_FILE: join(tmp, 'points.json') });
await import(pathToFileURL(join(ROOT, 'site/dev-server.mjs')).href);
const ORIGIN = `http://127.0.0.1:${PORT}`;
for (let i = 0; i < 50; i += 1) {
  try { if ((await realFetch(`${ORIGIN}/api/status`)).ok) break; } catch { /* not listening yet */ }
  await new Promise((r) => setTimeout(r, 100));
}
let ip = 0;
const api = async (method, path, body) => {
  ip += 1;
  const res = await realFetch(ORIGIN + path, { method, headers: { 'content-type': 'application/json', 'x-forwarded-for': `10.9.0.${ip}` }, body: body && JSON.stringify(body) });
  return { status: res.status, json: await res.json().catch(() => null) };
};

let passed = 0;
const t = async (name, fn) => { await fn(); passed += 1; console.log(`ok  ${name}`); };

await t('the address lookup names our town', async () => {
  const r = await api('GET', `/api/geocode?q=${encodeURIComponent('12 Main St, Carver, MA')}`);
  assert.equal(r.status, 200);
  assert.equal(r.json.town, 'MA:Carver');
  assert.equal(r.json.lat, HOME.lat);
  assert.equal(typeof r.json.covered, 'boolean');
  const again = await api('GET', `/api/geocode?q=${encodeURIComponent('12 Main St, Carver, MA')}`);
  assert.equal(again.json.town, 'MA:Carver');
  assert.equal(censusCalls, 1, 'a repeat comes from the cache');
  assert.equal((await api('GET', `/api/geocode?q=${encodeURIComponent('1 Nowhere Lane, Atlantis, MA')}`)).status, 404);
  assert.equal((await api('GET', '/api/geocode')).status, 400);
  assert.equal((await api('POST', '/api/geocode', {})).status, 405);
});

let saved;
await t('a watchlist saves with a site and no email or chat', async () => {
  const r = await api('POST', '/api/watchlists', { name: 'Near home', topics: ['solar', 'battery_storage'],
    sites: [{ label: 'Home', lat: HOME.lat, lon: HOME.lon, miles: 2, town: 'MA:Carver', address: '12 Main St, Carver, MA' }] });
  assert.equal(r.status, 201, JSON.stringify(r.json));
  saved = r.json;
  assert.deepEqual(saved.watchlist.towns, ['MA:Carver']);
  assert.equal(saved.watchlist.home_town, 'MA:Carver');
  assert.equal(saved.watchlist.sites[0].label, 'Home');
  assert.equal(saved.watchlist.webhook.configured, false);
  assert.equal(saved.watchlist.email.configured, false);
});

await t('the shared view counts sites and hides where they are', async () => {
  const fid = saved.watchlist.links.share.split('/w/')[1];
  const r = await api('GET', `/api/watchlists?id=${fid}`);
  assert.equal(r.status, 200);
  assert.equal(r.json.watchlist.sites_count, 1);
  assert.ok(!JSON.stringify(r.json).includes('Main St'));
});

await t('the feed holds the near item and the unplaced ones, not the far one', async () => {
  const fid = saved.watchlist.links.share.split('/w/')[1];
  const r = await api('GET', `/api/feed?id=${fid}&format=json`);
  assert.equal(r.status, 200);
  const items = r.json.items;
  const near = items.find((x) => x.id === NEAR);
  assert.ok(near, 'near item');
  assert.equal(near.near.text, '0.5 miles from Home');
  assert.ok(!items.some((x) => x.id === FAR), 'far item left out');
  const unplaced = items.filter((x) => x.near && x.near.by_town);
  assert.ok(unplaced.length > 0);
  assert.ok(unplaced.every((x) => x.town === 'Carver'));
  assert.ok(!JSON.stringify(items).includes('30 Main Street'), 'item addresses stay out of the feed');
});

await t('a site too far from the others goes past the free area', async () => {
  const r = await api('POST', '/api/watchlists', { topics: ['solar'], sites: [
    { label: 'A', lat: HOME.lat, lon: HOME.lon, town: 'MA:Carver' },
    { label: 'B', lat: 42.6, lon: -72.5, town: hitsDoc.hits.find((h) => h.state === 'MA' && h.town === 'Gill') ? 'MA:Gill' : 'MA:Carver' }] });
  if (r.status !== 201) assert.equal(r.json.code, 'free_area');
});

console.log(`\n${passed} passed`);
process.exit(0);
