// GET /api/geocode?q=<address>  or  /api/geocode?lat=<lat>&lon=<lon>
// For the address watch: where an address is, and which of our places holds it, from the US Census Bureau's
// geocoder. -> { ok, lat, lon, matched, town: "MA:Carver" | null, town_name, covered }
// Nothing is stored. Limited to 60 lookups an hour per network.
import { allow, clean, noStore, throttled } from './_store.js';
import { censusAddressUrl, censusPointUrl, parseCensus, townFor } from './_geo.js';
import { loadTownIndexList } from './_watch.js';

const HOUR = 60 * 60 * 1000;
const cache = new Map();

export default async function handler(req, res) {
  noStore(res);
  if (!allow(req, res, ['GET'])) return;
  const url = new URL(req.url, 'http://local');
  const q = clean(url.searchParams.get('q'), 200);
  const lat = Number(url.searchParams.get('lat'));
  const lon = Number(url.searchParams.get('lon'));
  const byPoint = !q && Number.isFinite(lat) && Number.isFinite(lon) && url.searchParams.get('lat') !== null;
  if (!q && !byPoint) return res.status(400).json({ ok: false, error: 'Type an address.' });
  if (q && q.length < 6) return res.status(400).json({ ok: false, error: 'Type the street address, town and state.' });
  if (throttled(req, 'geocode', 60, HOUR)) return res.status(429).json({ ok: false, error: 'Too many lookups from this network. Try again later.' });

  const key = q ? `q:${q.toLowerCase()}` : `p:${lat.toFixed(5)},${lon.toFixed(5)}`;
  let g = cache.get(key);
  if (g === undefined) {
    try {
      const r = await fetch(q ? censusAddressUrl(q) : censusPointUrl(lat, lon), { signal: AbortSignal.timeout(12000), headers: { accept: 'application/json' } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      g = parseCensus(await r.json());
    } catch (err) {
      console.error('geocode failed', err.message);
      return res.status(502).json({ ok: false, error: 'The address lookup isn’t answering right now. Try again in a minute.' });
    }
    if (cache.size > 2000) cache.clear();
    cache.set(key, g);
  }
  if (!g) return res.status(404).json({ ok: false, error: 'That address wasn’t found. Check the number, street, town and state.' });
  const towns = await loadTownIndexList(req);
  const id = townFor(g, towns);
  const t = id ? towns.find((x) => x.id === id) : null;
  return res.status(200).json({
    ok: true, lat: g.lat, lon: g.lon, matched: g.matched || null, state: g.state,
    town: id, town_name: t ? t.town : (g.place || g.subdivision || (g.county ? `${g.county} County` : null)),
    covered: Boolean(t?.monitored),
  });
}
