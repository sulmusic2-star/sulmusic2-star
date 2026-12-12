#!/usr/bin/env node
// Address watch: site validation, distance matching with the whole-town fallback, the Census answer parser,
// place matching against our town index, the watchlist rules for sites, and what each message says.
//   node projects/351watch/tools/test_sites.mjs
import assert from 'node:assert/strict';
import { milesBetween, nearLine, parseCensus, placeKey, siteMatch, townFor, validateSites, withPoints } from '../site/api/_geo.js';
import { buildPayload, factsLine, matchItems, publicItem, publicView, readonlyView, validateConfig } from '../site/api/_watch.js';

let passed = 0;
const t = (name, fn) => { fn(); passed += 1; console.log(`ok  ${name}`); };

const TOWNS = [
  { id: 'MA:Carver', state: 'MA', town: 'Carver', county: 'Plymouth', monitored: true },
  { id: 'MA:Plympton', state: 'MA', town: 'Plympton', county: 'Plymouth', monitored: true },
  { id: 'MI:Augusta Charter Township', state: 'MI', town: 'Augusta Charter Township', county: 'Washtenaw', monitored: true },
  { id: 'MI:Augusta Township', state: 'MI', town: 'Augusta Township', county: 'Kalamazoo', monitored: true },
  { id: 'AZ:Greenlee County', state: 'AZ', town: 'Greenlee County', county: 'Greenlee', monitored: true },
];
const ids = new Set(TOWNS.map((x) => x.id));
const HOME = { label: 'Home', lat: 41.8834, lon: -70.7625, miles: 2, town: 'MA:Carver', address: '12 Main St, Carver, MA' };
const hit = (id, town, point, topics = ['solar']) => ({
  id, state: 'MA', town, board: 'Planning Board', board_key: 'planning', meeting_date: '2026-12-21', topics,
  snippet: 'Solar special permit.', source_url: `https://x.gov/${id}.pdf`, first_seen: '2026-12-12T13:00:00Z', days_before_meeting: 9,
  ...(point ? { point } : {}),
});

t('milesBetween is about right', () => {
  const d = milesBetween([41.8834, -70.7625], [41.9134, -70.7625]); // 0.03 degrees of latitude
  assert.ok(Math.abs(d - 2.07) < 0.03, d);
  assert.equal(milesBetween([42, -71], [42, -71]), 0);
});

t('validateSites cleans, bounds and labels', () => {
  const { value } = validateSites([{ lat: '41.88340009', lon: -70.7625, miles: 99, town: 'MA:Carver' }, { label: ' Lot 7 ', lat: 41.9, lon: -70.8, miles: 0 }], ids);
  assert.equal(value[0].label, 'Site 1');
  assert.equal(value[0].lat, 41.8834);
  assert.equal(value[0].miles, 25);
  assert.equal(value[1].label, 'Lot 7');
  assert.equal(value[1].miles, 0.1);
  assert.equal(value[1].town, null);
  assert.match(validateSites([{ lat: 51.5, lon: -0.1 }], ids).error, /United States/);
  assert.match(validateSites([{ lat: 41.8, lon: -70.7, town: 'MA:Nowhere' }], ids).error, /unknown town/);
  assert.match(validateSites(Array.from({ length: 51 }, () => ({ lat: 41.8, lon: -70.7 })), ids).error, /up to 50/);
  assert.deepEqual(validateSites(undefined, ids).value, []);
});

t('siteMatch: within distance, any town; no address falls back to the town', () => {
  assert.deepEqual(siteMatch(hit('a', 'Carver', [41.8934, -70.7625]), [HOME]), { label: 'Home', miles: 0.7 });
  assert.equal(siteMatch(hit('b', 'Carver', [41.95, -70.7625]), [HOME]), null); // 4.6 miles, same town: too far
  assert.deepEqual(siteMatch(hit('c', 'Plympton', [41.9, -70.75]), [HOME]).label, 'Home'); // next town, close
  assert.deepEqual(siteMatch(hit('d', 'Carver'), [HOME]), { label: 'Home', town: true });
  assert.equal(siteMatch(hit('e', 'Plympton'), [HOME]), null);
  const far = { ...HOME, label: 'Yard', lat: 41.95 };
  assert.equal(siteMatch(hit('f', 'Carver', [41.95, -70.7625]), [HOME, far]).label, 'Yard'); // the nearest site
});

t('nearLine and factsLine read naturally', () => {
  assert.equal(nearLine({ town: 'Carver', near: { label: 'Home', miles: 0.7 } }), '0.7 miles from Home');
  assert.equal(nearLine({ town: 'Carver', near: { label: 'Home', miles: 1 } }), '1 mile from Home');
  assert.equal(nearLine({ town: 'Carver', near: { label: 'Home', miles: 0 } }), 'At Home');
  assert.equal(nearLine({ town: 'Carver', near: { label: 'Home', town: true } }), 'In Carver, near Home; the agenda gives no street address');
  assert.equal(nearLine({ town: 'Carver' }), '');
  assert.equal(factsLine({ ...hit('a', 'Carver'), near: { label: 'Home', miles: 0.7 } }), '0.7 miles from Home. First seen Dec 12, 2026, 9 days before the meeting');
});

t('withPoints attaches points by id', () => {
  const [a, b] = withPoints([hit('a', 'Carver'), hit('b', 'Carver')], { a: [41.9, -70.7, '5 Elm St'] });
  assert.deepEqual(a.point, [41.9, -70.7]);
  assert.equal(a.address, '5 Elm St');
  assert.equal(b.point, undefined);
});

t('matchItems with sites: distance, town fallback, topics', () => {
  const hits = [
    hit('near', 'Plympton', [41.9, -70.75]),
    hit('far', 'Carver', [41.99, -70.7625]),
    hit('town', 'Carver'),
    hit('offtopic', 'Carver', [41.8834, -70.7625], ['wireless_telecom']),
  ];
  const got = matchItems(hits, { towns: ['MA:Carver'], topics: ['solar'], sites: [HOME] });
  assert.deepEqual(got.map((h) => h.id).sort(), ['near', 'town']);
  assert.equal(got.find((h) => h.id === 'near').near.label, 'Home');
  // Without sites, the old whole-town rule
  assert.deepEqual(matchItems(hits, { towns: ['MA:Carver'], topics: ['solar'] }).map((h) => h.id).sort(), ['far', 'town']);
});

t('publicItem says how near, never the address', () => {
  const [h] = matchItems([hit('near', 'Carver', [41.8934, -70.7625])], { towns: [], topics: ['solar'], sites: [HOME] });
  const item = publicItem({ ...h, address: '20 Main St' }, 'https://example.org');
  assert.deepEqual(item.near, { label: 'Home', miles: 0.7, by_town: false, text: '0.7 miles from Home' });
  assert.ok(!JSON.stringify(item).includes('20 Main St'));
});

t('every message format carries the distance', () => {
  const [h] = matchItems([hit('near', 'Carver', [41.8934, -70.7625])], { towns: [], topics: ['solar'], sites: [HOME] });
  const wl = { id: 'w', name: 'Sites', towns: ['MA:Carver'], topics: ['solar'], sites: [HOME] };
  for (const kind of ['slack', 'teams', 'teams_workflow', 'discord']) {
    const out = JSON.stringify(buildPayload(kind, { wl, items: [h], link: 'https://example.org/w/x' }));
    assert.ok(out.includes('0.7 miles from Home'), kind);
  }
});

t('validateConfig: sites set the towns and the home town', () => {
  const ref = { towns: ids, topics: new Set(['solar']), neighbors: { 'MA:Carver': ['MA:Plympton'], 'MA:Plympton': ['MA:Carver'] } };
  const ok = validateConfig({ topics: ['solar'], sites: [HOME, { ...HOME, label: 'Lot', town: 'MA:Plympton' }] }, ref);
  assert.deepEqual(ok.errors, {});
  assert.deepEqual(ok.value.towns, ['MA:Carver', 'MA:Plympton']);
  assert.equal(ok.value.home_town, 'MA:Carver');
  assert.equal(ok.value.sites.length, 2);
  const none = validateConfig({ topics: ['solar'], sites: [{ label: 'Far', lat: 40, lon: -100 }] }, ref);
  assert.match(none.errors.sites, /None of these sites/);
  const bad = validateConfig({ topics: ['solar'], sites: [{ lat: 'x', lon: 2 }] }, ref);
  assert.ok(bad.errors.sites);
  const plain = validateConfig({ home_town: 'MA:Carver', towns: ['MA:Carver'], topics: ['solar'] }, ref);
  assert.deepEqual(plain.errors, {});
  assert.deepEqual(plain.value.sites, []);
});

t('views: the private one lists sites, the shared one only counts them', () => {
  const wl = { id: 'w', feed_id: 'f', name: 'S', home_town: 'MA:Carver', towns: ['MA:Carver'], topics: ['solar'], sites: [HOME] };
  assert.equal(publicView(wl, 'https://e.org').sites[0].address, HOME.address);
  const ro = readonlyView(wl, 'https://e.org');
  assert.equal(ro.sites_count, 1);
  assert.ok(!JSON.stringify(ro).includes('Main St'));
  assert.ok(!JSON.stringify(ro).includes('41.88'));
});

t('parseCensus reads an address answer and a point answer', () => {
  const addr = { result: { addressMatches: [{ matchedAddress: '12 MAIN ST, CARVER, MA, 02330', coordinates: { x: -70.7625, y: 41.8834 },
    addressComponents: { state: 'MA' }, geographies: {
      'County Subdivisions': [{ BASENAME: 'Carver', NAME: 'Carver town' }], Counties: [{ BASENAME: 'Plymouth', NAME: 'Plymouth County' }],
      States: [{ STUSAB: 'MA', STATE: '25' }] } }] } };
  assert.deepEqual(parseCensus(addr), { lat: 41.8834, lon: -70.7625, matched: '12 MAIN ST, CARVER, MA, 02330', state: 'MA', place: '', subdivision: 'Carver', county: 'Plymouth' });
  assert.equal(parseCensus({ result: { addressMatches: [] } }), null);
  const pt = { result: { input: { location: { x: -85.35, y: 42.25 } }, geographies: {
    'Incorporated Places': [], 'County Subdivisions': [{ BASENAME: 'Augusta', NAME: 'Augusta charter township' }],
    Counties: [{ BASENAME: 'Kalamazoo' }], States: [{ STATE: '26' }] } } };
  const p = parseCensus(pt);
  assert.equal(p.state, 'MI');
  assert.equal(p.subdivision, 'Augusta');
  assert.equal(parseCensus({}), null);
});

t('townFor picks our place, by county when names repeat', () => {
  assert.equal(townFor({ state: 'MA', place: '', subdivision: 'Carver', county: 'Plymouth' }, TOWNS), 'MA:Carver');
  assert.equal(townFor({ state: 'MI', place: '', subdivision: 'Augusta', county: 'Kalamazoo' }, TOWNS), 'MI:Augusta Township');
  assert.equal(townFor({ state: 'MI', place: '', subdivision: 'Augusta', county: 'Washtenaw' }, TOWNS), 'MI:Augusta Charter Township');
  assert.equal(townFor({ state: 'AZ', place: 'Clifton', subdivision: 'Clifton', county: 'Greenlee' }, TOWNS), 'AZ:Greenlee County');
  assert.equal(townFor({ state: 'MA', place: '', subdivision: 'Boston', county: 'Suffolk' }, TOWNS), null);
  assert.equal(placeKey('Town of Carver'), 'carver');
});

console.log(`\n${passed} passed`);
