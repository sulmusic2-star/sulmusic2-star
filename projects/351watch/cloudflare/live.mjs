// Fresh pages from the daily crawl, served from R2 ahead of the static files deployed with the Worker.
//
// The state reader's daily job (cloudflare-states/publish.sh) builds the site from the day's crawl and puts each file
// in R2 under site-live/files/<sha256>, then writes site-live/manifest.json ({ files: { "/path": "<sha256>" } }).
// Files are stored by content, so a half-finished upload never breaks a page: the old manifest keeps pointing at
// files that are all there until the new manifest is written, last. A path the manifest doesn't list (the search
// index, fonts, anything new in the deployed build) falls through to the static files, as before. With no manifest
// in R2, every request falls through, so deleting site-live/manifest.json goes back to the deployed pages.
const MANIFEST_KEY = 'site-live/manifest.json';
const FILE_PREFIX = 'site-live/files/';
const MANIFEST_TTL_MS = 60 * 1000;
const HASH = /^[0-9a-f]{64}$/;

const TYPES = {
  html: 'text/html; charset=utf-8', json: 'application/json; charset=utf-8', js: 'text/javascript; charset=utf-8',
  mjs: 'text/javascript; charset=utf-8', css: 'text/css; charset=utf-8', svg: 'image/svg+xml', png: 'image/png',
  jpg: 'image/jpeg', jpeg: 'image/jpeg', webp: 'image/webp', ico: 'image/x-icon', txt: 'text/plain; charset=utf-8',
  xml: 'application/xml; charset=utf-8', ics: 'text/calendar; charset=utf-8', csv: 'text/csv; charset=utf-8',
  woff2: 'font/woff2', woff: 'font/woff', pdf: 'application/pdf', webmanifest: 'application/manifest+json',
};

let cached = { at: 0, manifest: null };

async function manifest(store) {
  const now = Date.now();
  if (now - cached.at < MANIFEST_TTL_MS) return cached.manifest;
  let m = null;
  try {
    const obj = await store.get(MANIFEST_KEY);
    const parsed = obj ? await obj.json() : null;
    m = parsed && typeof parsed.files === 'object' ? parsed : null;
  } catch (err) {
    console.error('live manifest unreadable', err);
    m = cached.manifest;  // keep serving the last good one
  }
  cached = { at: now, manifest: m };
  return m;
}

// The same lookups Workers Static Assets makes with html_handling "drop-trailing-slash".
function candidates(path) {
  if (path === '/' || path === '') return ['/index.html'];
  const p = path.replace(/\/+$/, '');
  if (/\.[a-z0-9]+$/i.test(p)) return [p];
  return [p + '.html', p + '/index.html'];
}

function cacheControl(path) {
  if (path.startsWith('/data/')) return 'public, max-age=300';
  if (path.startsWith('/fonts/')) return 'public, max-age=31536000, immutable';
  return 'public, max-age=0, must-revalidate';
}

// A Response for the path from the day's build, or null to fall through to the static files.
export async function livePage(store, request, path) {
  if (!store || !['GET', 'HEAD'].includes(request.method)) return null;
  const m = await manifest(store);
  if (!m) return null;
  for (const c of candidates(path)) {
    const hash = m.files[c];
    if (!hash || !HASH.test(hash)) continue;
    const etag = `"${hash}"`;
    const ext = (c.match(/\.([a-z0-9]+)$/i) || [])[1]?.toLowerCase() || '';
    const headers = {
      'content-type': TYPES[ext] || 'application/octet-stream',
      'cache-control': cacheControl(c),
      etag,
      'x-agendaping-build': String(m.built || ''),
    };
    if (request.headers.get('if-none-match') === etag) return new Response(null, { status: 304, headers });
    const obj = await store.get(FILE_PREFIX + hash);
    if (!obj) return null;  // listed but missing: serve the deployed file instead
    return new Response(request.method === 'HEAD' ? null : obj.body, { status: 200, headers });
  }
  return null;
}

export function _resetForTest() { cached = { at: 0, manifest: null }; }
