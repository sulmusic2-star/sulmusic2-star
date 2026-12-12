// /sites: watch an address or project sites. Reads typed addresses or a KML, KMZ or CSV file, finds each place
// with /api/geocode (US Census Bureau), previews the items near them from the published data, and saves a
// watchlist with `sites` (no email or chat: sending for site watches is off for now).
(() => {
  const $ = (id) => document.getElementById(id);
  const form = $('sites-form');
  if (!form) return;
  const MAX = 50;
  const status = (node, text, kind) => { node.textContent = text || ''; node.dataset.kind = kind || ''; };
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === 'text') n.textContent = v;
      else if (k === 'class') n.className = v;
      else n.setAttribute(k, v);
    }
    for (const k of kids) if (k != null) n.append(k);
    return n;
  };

  let sites = []; // {label, address?, lat?, lon?, town?, town_name?, covered?, state: 'found'|'missing'|'outside'|'error', why?}
  let fileSites = [];

  // ---------- reading what was typed ----------
  const LATLON = /^\s*(-?\d{1,2}\.\d+)\s*[, ]\s*(-?\d{1,3}\.\d+)\s*$/;
  function parseLines(text) {
    const out = [];
    for (const raw of text.split(/\r?\n/)) {
      const line = raw.trim();
      if (!line) continue;
      let label = '';
      let rest = line;
      const m = line.match(/^([^:,\d][^:]{0,58}):\s*(.+)$/);
      if (m) { label = m[1].trim(); rest = m[2].trim(); }
      const ll = rest.match(LATLON);
      if (ll) out.push({ label, lat: Number(ll[1]), lon: Number(ll[2]) });
      else out.push({ label, address: rest });
    }
    return out;
  }

  // ---------- files ----------
  function fromKml(text) {
    const doc = new DOMParser().parseFromString(text, 'application/xml');
    const out = [];
    for (const pm of doc.getElementsByTagName('Placemark')) {
      const name = (pm.getElementsByTagName('name')[0] || {}).textContent || '';
      const coordNode = pm.getElementsByTagName('coordinates')[0];
      if (!coordNode) {
        const addr = (pm.getElementsByTagName('address')[0] || {}).textContent;
        if (addr) out.push({ label: name.trim(), address: addr.trim() });
        continue;
      }
      // A point, or the middle of a line or outline (average of its corners: close enough for a mile or more).
      const pts = coordNode.textContent.trim().split(/\s+/).map((c) => c.split(',').map(Number)).filter((c) => c.length >= 2 && c.every(Number.isFinite));
      if (!pts.length) continue;
      const lon = pts.reduce((a, c) => a + c[0], 0) / pts.length;
      const lat = pts.reduce((a, c) => a + c[1], 0) / pts.length;
      out.push({ label: name.trim(), lat, lon });
    }
    return out;
  }

  async function unzipKml(buf) {
    // Read the zip's central directory, then inflate the first .kml file (KMZ files hold doc.kml).
    const v = new DataView(buf);
    let eocd = -1;
    for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 65557); i -= 1) {
      if (v.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
    }
    if (eocd < 0) throw new Error('That KMZ file couldn’t be opened.');
    const count = v.getUint16(eocd + 10, true);
    let p = v.getUint32(eocd + 16, true);
    const dec = new TextDecoder();
    for (let n = 0; n < count; n += 1) {
      if (v.getUint32(p, true) !== 0x02014b50) break;
      const method = v.getUint16(p + 10, true);
      const size = v.getUint32(p + 20, true);
      const nameLen = v.getUint16(p + 28, true);
      const extra = v.getUint16(p + 30, true);
      const comment = v.getUint16(p + 32, true);
      const local = v.getUint32(p + 42, true);
      const name = dec.decode(new Uint8Array(buf, p + 46, nameLen));
      p += 46 + nameLen + extra + comment;
      if (!/\.kml$/i.test(name)) continue;
      const start = local + 30 + v.getUint16(local + 26, true) + v.getUint16(local + 28, true);
      const data = new Uint8Array(buf, start, size);
      if (method === 0) return dec.decode(data);
      if (method !== 8 || typeof DecompressionStream === 'undefined') throw new Error('This browser can’t open that KMZ file. Save it as KML and try again.');
      const stream = new Blob([data]).stream().pipeThrough(new DecompressionStream('deflate-raw'));
      return await new Response(stream).text();
    }
    throw new Error('That KMZ file has no map inside it.');
  }

  function fromCsv(text) {
    const rows = text.split(/\r?\n/).filter((r) => r.trim()).map((r) => {
      const cells = [];
      let cur = ''; let q = false;
      for (const ch of r) {
        if (ch === '"') q = !q;
        else if (ch === ',' && !q) { cells.push(cur.trim()); cur = ''; } else cur += ch;
      }
      cells.push(cur.trim());
      return cells;
    });
    if (!rows.length) return [];
    const head = rows[0].map((h) => h.toLowerCase());
    const col = (...names) => head.findIndex((h) => names.includes(h));
    const iLat = col('lat', 'latitude', 'y');
    const iLon = col('lon', 'lng', 'long', 'longitude', 'x');
    const iName = col('name', 'label', 'site', 'project');
    const iAddr = col('address', 'street address', 'location');
    const hasHead = iLat >= 0 || iAddr >= 0 || iName >= 0;
    if (!hasHead) return parseLines(rows.map((r) => r.join(', ')).join('\n'));
    return rows.slice(1).map((r) => {
      const lat = Number(r[iLat]); const lon = Number(r[iLon]);
      const label = iName >= 0 ? r[iName] : '';
      if (iLat >= 0 && iLon >= 0 && Number.isFinite(lat) && Number.isFinite(lon) && r[iLat] !== '') return { label, lat, lon };
      if (iAddr >= 0 && r[iAddr]) return { label, address: r[iAddr] };
      return null;
    }).filter(Boolean);
  }

  $('sites-file').addEventListener('change', async (event) => {
    const file = event.target.files && event.target.files[0];
    fileSites = [];
    if (!file) return;
    try {
      if (file.size > 5 * 1024 * 1024) throw new Error('That file is over 5 MB. Upload up to 50 sites.');
      if (/\.kmz$/i.test(file.name)) fileSites = fromKml(await unzipKml(await file.arrayBuffer()));
      else if (/\.kml$/i.test(file.name)) fileSites = fromKml(await file.text());
      else fileSites = fromCsv(await file.text());
      status($('find-status'), fileSites.length ? `${fileSites.length} site${fileSites.length === 1 ? '' : 's'} in ${file.name}. Press Find these places.` : `No sites found in ${file.name}.`, fileSites.length ? '' : 'err');
    } catch (err) {
      status($('find-status'), err.message || 'That file couldn’t be read.', 'err');
    }
  });

  // ---------- finding places ----------
  async function geocode(s) {
    const q = s.address ? `q=${encodeURIComponent(s.address)}` : `lat=${s.lat}&lon=${s.lon}`;
    const res = await fetch(`/api/geocode?${q}`, { headers: { Accept: 'application/json' } });
    const data = await res.json().catch(() => ({}));
    if (res.status === 404) return { ...s, state: 'missing', why: data.error || 'Not found.' };
    if (!res.ok || !data.ok) return { ...s, state: 'error', why: data.error || 'The lookup didn’t answer.' };
    const found = { ...s, lat: data.lat, lon: data.lon, matched: data.matched, town: data.town, town_name: data.town_name, covered: data.covered };
    found.state = data.town ? 'found' : 'outside';
    return found;
  }

  function renderSites() {
    const list = $('site-list');
    list.replaceChildren(...sites.map((s, i) => {
      const name = s.label || `Site ${i + 1}`;
      const where = s.matched || s.address || `${Number(s.lat).toFixed(5)}, ${Number(s.lon).toFixed(5)}`;
      let note;
      if (s.state === 'found') note = s.covered ? `In ${s.town_name}. We read its agendas.` : `In ${s.town_name}. We don’t read its agendas yet, so only items with an address nearby count.`;
      else if (s.state === 'outside') note = `In ${s.town_name || 'a place'} we don’t list yet. Items with an address nearby still count.`;
      else note = s.why || 'Not found.';
      return el('li', { 'data-status': s.state }, el('b', { text: `${name}: ` }), where, el('br'), el('span', { class: 'form-note', text: note }));
    }));
  }

  $('sites-find').addEventListener('click', async () => {
    const typed = parseLines($('sites-text').value);
    const all = [...typed, ...fileSites];
    if (!all.length) { status($('find-status'), 'Type an address or upload a file first.', 'err'); return; }
    if (all.length > MAX) { status($('find-status'), `That’s ${all.length} sites. Add up to ${MAX}.`, 'err'); return; }
    $('sites-find').disabled = true;
    sites = [];
    for (const [i, s] of all.entries()) {
      status($('find-status'), `Finding ${i + 1} of ${all.length}…`);
      try { sites.push(await geocode(s)); } catch { sites.push({ ...s, state: 'error', why: 'The lookup didn’t answer.' }); }
      renderSites();
    }
    $('sites-find').disabled = false;
    const usable = sites.filter((s) => s.state === 'found' || s.state === 'outside');
    status($('find-status'), `Found ${usable.length} of ${sites.length}.`, usable.length ? 'ok' : 'err');
    $('sites-save').disabled = !sites.some((s) => s.state === 'found');
    preview();
  });

  // ---------- preview, with the same rule as site/api/_geo.js siteMatch() ----------
  const miles = (a, b) => {
    const r = (d) => (d * Math.PI) / 180;
    const h = Math.sin((r(b[0]) - r(a[0])) / 2) ** 2 + Math.cos(r(a[0])) * Math.cos(r(b[0])) * Math.sin((r(b[1]) - r(a[1])) / 2) ** 2;
    return 3958.8 * 2 * Math.asin(Math.min(1, Math.sqrt(h)));
  };
  let data = null;
  const loadData = () => data || (data = Promise.all([
    fetch('/data/hits_current.json').then((r) => r.json()),
    fetch('/data/item_points.json').then((r) => (r.ok ? r.json() : { points: {} })).catch(() => ({ points: {} })),
  ]));

  const chosenTopics = () => [...form.querySelectorAll('input[name="topics"]:checked')].map((x) => x.value);
  const radius = () => Number($('sites-miles').value) || 2;
  const usableSites = () => sites.filter((s) => s.state === 'found' || s.state === 'outside').map((s, i) => ({
    label: s.label || `Site ${sites.indexOf(s) + 1}`, lat: s.lat, lon: s.lon, miles: radius(), town: s.town || null, address: s.matched || s.address || null,
  }));

  async function preview() {
    const ws = usableSites();
    if (!ws.length) { $('sites-preview').hidden = true; return; }
    const [hitsDoc, pointsDoc] = await loadData();
    const topics = new Set(chosenTopics());
    const pts = pointsDoc.points || {};
    const rows = [];
    for (const h of hitsDoc.hits || []) {
      if (!(h.topics || []).some((t) => topics.has(t))) continue;
      const p = pts[h.id];
      let near = null;
      if (p) {
        for (const s of ws) {
          const d = miles([s.lat, s.lon], p);
          if (d <= s.miles && (!near || d < near.d)) near = { label: s.label, d };
        }
      } else {
        const s = ws.find((x) => x.town === `${h.state}:${h.town}`);
        if (s) near = { label: s.label, town: true };
      }
      if (near) rows.push({ h, near });
    }
    rows.sort((a, b) => (b.h.meeting_date || '').localeCompare(a.h.meeting_date || ''));
    const byAddress = rows.filter((r) => !r.near.town).length;
    $('preview-count').textContent = rows.length
      ? `${rows.length} item${rows.length === 1 ? '' : 's'} in the agendas we hold now: ${byAddress} placed by street address, ${rows.length - byAddress} in a site’s town with no address on the agenda.`
      : 'Nothing near these sites in the agendas we hold now. New items will show on your page as towns post them.';
    $('preview-items').replaceChildren(...rows.slice(0, 12).map(({ h, near }) => el('li', {},
      el('b', { text: `${h.town}, ${h.state}: ${h.board}` }), ` · meeting ${h.meeting_date || 'date not found'}`, el('br'),
      el('span', { class: 'form-note', text: near.town ? `In ${h.town}, near ${near.label}; the agenda gives no street address` : `${near.d.toFixed(1)} miles from ${near.label}` }),
      el('br'), el('q', { text: String(h.snippet || '').slice(0, 220) }))));
    $('sites-preview').hidden = false;
  }
  $('sites-miles').addEventListener('change', preview);
  form.addEventListener('change', (e) => { if (e.target.name === 'topics') preview(); });

  // ---------- saving ----------
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const ws = usableSites().filter((s) => s.town);
    const topics = chosenTopics();
    if (!ws.length) { status($('save-status'), 'Find at least one place in a town we list first.', 'err'); return; }
    if (!topics.length) { status($('save-status'), 'Choose at least one topic.', 'err'); return; }
    const outside = usableSites().filter((s) => !s.town);
    const name = $('sites-name').value.trim() || (ws.length === 1 ? `Near ${ws[0].label}` : `${ws.length + outside.length} sites`);
    const body = { name, topics, sites: [...ws, ...outside], website: form.elements.website.value };
    $('sites-save').disabled = true;
    status($('save-status'), 'Setting up your page…');
    try {
      const res = await fetch('/api/watchlists', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const out = await res.json().catch(() => ({}));
      if (!res.ok || out.ok === false) {
        const fields = out.fields || {};
        throw new Error(fields.sites || fields.towns || out.error || 'Something went wrong on our end. Try again in a minute.');
      }
      if (window.w351 && window.w351.remember) window.w351.remember(out.id, name);
      status($('save-status'), 'Done. Opening your page…', 'ok');
      location.assign(`/w/${out.id}?new=1`);
    } catch (err) {
      status($('save-status'), err.message, 'err');
      $('sites-save').disabled = false;
    }
  });
})();
