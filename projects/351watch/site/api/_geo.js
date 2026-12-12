// Address watch: a watchlist can follow sites (a home, a project's parcel) instead of whole towns. An item
// matches a site when the item's own address is within the site's distance; an item whose agenda names no
// address we could place matches on the site's town instead. Points for items come from
// /data/item_points.json (tools/geocode_items.py); points for sites from /api/geocode or a KML/KMZ/CSV upload.

export const MAX_SITES = 50;
export const DEFAULT_MILES = 2;
export const MIN_MILES = 0.1;
export const MAX_MILES = 25;

export function milesBetween(a, b) {
  const rad = (d) => (d * Math.PI) / 180;
  const [lat1, lon1, lat2, lon2] = [rad(a[0]), rad(a[1]), rad(b[0]), rad(b[1])];
  const h = Math.sin((lat2 - lat1) / 2) ** 2 + Math.cos(lat1) * Math.cos(lat2) * Math.sin((lon2 - lon1) / 2) ** 2;
  return 3958.8 * 2 * Math.asin(Math.min(1, Math.sqrt(h)));
}

const num = (v) => (typeof v === 'number' ? v : typeof v === 'string' && v.trim() !== '' ? Number(v) : NaN);
const clip = (s, n) => String(s ?? '').replace(/[\u0000-\u001f]/g, ' ').replace(/\s+/g, ' ').trim().slice(0, n);

// The sites a watchlist sends: [{label, lat, lon, miles, town, address}]. Labels default to "Site 1" so a
// shared link never shows a home address. Returns {value} or {error}.
export function validateSites(raw, towns) {
  if (raw == null || raw === '') return { value: [] };
  if (!Array.isArray(raw)) return { error: 'Sites must be a list.' };
  if (raw.length > MAX_SITES) return { error: `Add up to ${MAX_SITES} sites.` };
  const value = [];
  for (const [i, s] of raw.entries()) {
    const lat = num(s?.lat);
    const lon = num(s?.lon);
    if (!(lat >= 17 && lat <= 72 && lon >= -180 && lon <= -60)) return { error: `Site ${i + 1}: that place isn’t in the United States.` };
    let miles = num(s?.miles ?? DEFAULT_MILES);
    if (!Number.isFinite(miles)) miles = DEFAULT_MILES;
    miles = Math.min(MAX_MILES, Math.max(MIN_MILES, Math.round(miles * 10) / 10));
    const town = clip(s?.town, 80) || null;
    if (town && !towns.has(town)) return { error: `Site ${i + 1}: unknown town ${town}.` };
    value.push({
      label: clip(s?.label, 60) || `Site ${i + 1}`,
      lat: Math.round(lat * 1e6) / 1e6,
      lon: Math.round(lon * 1e6) / 1e6,
      miles,
      town,
      address: clip(s?.address, 160) || null,
    });
  }
  return { value };
}

// Does an item belong to a site list? {label, miles} for an item within a site's distance (the nearest),
// {label, town: true} for an item with no map point in a site's town, else null.
export function siteMatch(h, sites) {
  if (Array.isArray(h.point) && h.point.length >= 2) {
    let best = null;
    for (const s of sites) {
      const d = milesBetween([s.lat, s.lon], h.point);
      if (d <= s.miles && (!best || d < best.miles)) best = { label: s.label, miles: Math.round(d * 10) / 10 };
    }
    return best;
  }
  const id = `${h.state}:${h.town}`;
  const s = sites.find((x) => x.town === id);
  return s ? { label: s.label, town: true } : null;
}

// "0.8 miles from Home", or "In Carver; the agenda gives no street address" for an item matched on its town.
export function nearLine(h) {
  const n = h.near;
  if (!n) return '';
  if (n.town) return `In ${h.town}, near ${n.label}; the agenda gives no street address`;
  return n.miles < 0.1 ? `At ${n.label}` : `${n.miles} mile${n.miles === 1 ? '' : 's'} from ${n.label}`;
}

export function withPoints(hits, points) {
  if (!points || !Object.keys(points).length) return hits;
  return hits.map((h) => {
    const p = points[h.id];
    return Array.isArray(p) && Number.isFinite(p[0]) && Number.isFinite(p[1]) ? { ...h, point: [p[0], p[1]], address: p[2] || null } : h;
  });
}

// ---------- the US Census Bureau geocoder (free, no key) ----------

const CENSUS = 'https://geocoding.geo.census.gov/geocoder/geographies';
const PARAMS = 'benchmark=Public_AR_Current&vintage=Current_Current&layers=all&format=json';

export const censusAddressUrl = (q) => `${CENSUS}/onelineaddress?address=${encodeURIComponent(q)}&${PARAMS}`;
export const censusPointUrl = (lat, lon) => `${CENSUS}/coordinates?x=${encodeURIComponent(lon)}&y=${encodeURIComponent(lat)}&${PARAMS}`;

const STATE_FIPS = {
  '01': 'AL', '02': 'AK', '04': 'AZ', '05': 'AR', '06': 'CA', '08': 'CO', '09': 'CT', 10: 'DE', 11: 'DC', 12: 'FL', 13: 'GA',
  15: 'HI', 16: 'ID', 17: 'IL', 18: 'IN', 19: 'IA', 20: 'KS', 21: 'KY', 22: 'LA', 23: 'ME', 24: 'MD', 25: 'MA', 26: 'MI',
  27: 'MN', 28: 'MS', 29: 'MO', 30: 'MT', 31: 'NE', 32: 'NV', 33: 'NH', 34: 'NJ', 35: 'NM', 36: 'NY', 37: 'NC', 38: 'ND',
  39: 'OH', 40: 'OK', 41: 'OR', 42: 'PA', 44: 'RI', 45: 'SC', 46: 'SD', 47: 'TN', 48: 'TX', 49: 'UT', 50: 'VT', 51: 'VA',
  53: 'WA', 54: 'WV', 55: 'WI', 56: 'WY',
};

// {lat, lon, matched, state, place, subdivision, county} from a geographies answer (address or point), or null.
export function parseCensus(doc) {
  const result = doc?.result || {};
  let lat; let lon; let geo; let matched = ''; let state = '';
  if (Array.isArray(result.addressMatches)) {
    const m = result.addressMatches[0];
    if (!m) return null;
    lat = m.coordinates?.y; lon = m.coordinates?.x; geo = m.geographies || {};
    matched = m.matchedAddress || ''; state = m.addressComponents?.state || '';
  } else if (result.geographies) {
    lat = num(result.input?.location?.y); lon = num(result.input?.location?.x); geo = result.geographies;
  } else {
    return null;
  }
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  const first = (k) => (Array.isArray(geo[k]) && geo[k][0]) || null;
  const st = first('States');
  state = String(state || st?.STUSAB || STATE_FIPS[st?.STATE] || '').toUpperCase();
  const base = (g) => (g ? String(g.BASENAME || g.NAME || '').trim() : '');
  return {
    lat: Math.round(lat * 1e6) / 1e6,
    lon: Math.round(lon * 1e6) / 1e6,
    matched,
    state,
    place: base(first('Incorporated Places')),
    subdivision: base(first('County Subdivisions')),
    county: base(first('Counties')),
  };
}

// "Town of Carver", "Carver Township (Lenawee County)", "Carver" -> "carver"
export const placeKey = (s) => String(s).toLowerCase().replace(/[’'.]/g, '').replace(/\(.*?\)/g, ' ')
  .replace(/\b(town|city|village|borough|township|charter|county|of|the)\b/g, ' ').replace(/\s+/g, ' ').trim();

// Our place id for a geocoder answer: the city or village it is in, else its town or township, else its county.
// `towns` is the town index ([{id, state, town, county}]). Null when we don't list any of them.
export function townFor(g, towns) {
  if (!g?.state) return null;
  const inState = towns.filter((t) => t.state === g.state);
  const pick = (name, isCounty) => {
    if (!name) return null;
    const k = placeKey(name);
    let found = inState.filter((t) => placeKey(t.town) === k && (/county/i.test(t.town) === isCounty));
    if (found.length > 1 && g.county) {
      const same = found.filter((t) => placeKey(t.county || '') === placeKey(g.county));
      if (same.length) found = same;
    }
    return found.length ? found[0].id : null;
  };
  return pick(g.place, false) || pick(g.subdivision, false) || pick(g.county ? `${g.county} County` : '', true);
}
