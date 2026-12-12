// /towns: "Do you cover my places?" Paste a list (one a line, or commas between): each line says whether we
// read that place's agendas every day, with a link to its page, and a link to follow all the covered ones.
// Reads /data/towns.json (the same index the alert API checks against). No network beyond that file.
(() => {
  const form = document.querySelector('form[data-coverage]');
  if (!form) return;
  const box = form.querySelector('textarea');
  const out = document.getElementById('coverage-result');
  const STATES = {
    alabama: 'AL', alaska: 'AK', arizona: 'AZ', arkansas: 'AR', california: 'CA', colorado: 'CO', connecticut: 'CT',
    delaware: 'DE', florida: 'FL', georgia: 'GA', hawaii: 'HI', idaho: 'ID', illinois: 'IL', indiana: 'IN', iowa: 'IA',
    kansas: 'KS', kentucky: 'KY', louisiana: 'LA', maine: 'ME', maryland: 'MD', massachusetts: 'MA', michigan: 'MI',
    minnesota: 'MN', mississippi: 'MS', missouri: 'MO', montana: 'MT', nebraska: 'NE', nevada: 'NV', 'new hampshire': 'NH',
    'new jersey': 'NJ', 'new mexico': 'NM', 'new york': 'NY', 'north carolina': 'NC', 'north dakota': 'ND', ohio: 'OH',
    oklahoma: 'OK', oregon: 'OR', pennsylvania: 'PA', 'rhode island': 'RI', 'south carolina': 'SC', 'south dakota': 'SD',
    tennessee: 'TN', texas: 'TX', utah: 'UT', vermont: 'VT', virginia: 'VA', washington: 'WA', 'west virginia': 'WV',
    wisconsin: 'WI', wyoming: 'WY',
  };
  const CODES = new Set(Object.values(STATES));
  // "Town of Carver", "Carver Township", "City of Lansing" and "Carver" all find the same place
  const key = (s) => String(s).toLowerCase().replace(/[’'.]/g, '').replace(/\(.*?\)/g, ' ')
    .replace(/\b(town|city|village|borough|township|charter|county|of|the)\b/g, ' ').replace(/\s+/g, ' ').trim();
  let index = null;
  const load = async () => {
    if (index) return index;
    const res = await fetch('/data/towns.json', { headers: { accept: 'application/json' } });
    const doc = await res.json();
    index = new Map();
    for (const t of doc.towns || []) {
      const k = key(t.town);
      if (!index.has(k)) index.set(k, []);
      index.get(k).push(t);
    }
    return index;
  };
  // "Carver, MA" / "Carver MA" / "Carver, Massachusetts" / "Carver" -> {name, state}
  const parse = (line) => {
    let s = line.trim().replace(/\s+/g, ' ');
    let state = null;
    const m = s.match(/[, ]\s*([A-Za-z]{2})$/);
    if (m && CODES.has(m[1].toUpperCase())) { state = m[1].toUpperCase(); s = s.slice(0, m.index); }
    else {
      for (const [name, code] of Object.entries(STATES)) {
        if (s.toLowerCase().endsWith(` ${name}`) || s.toLowerCase().endsWith(`,${name}`)) { state = code; s = s.slice(0, -name.length); break; }
      }
    }
    return { name: s.replace(/[,\s]+$/, '').trim(), state };
  };
  const el = (tag, attrs = {}, ...kids) => {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) if (v != null) n.setAttribute(k, v);
    for (const c of kids) if (c != null) n.append(c);
    return n;
  };
  form.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    out.replaceChildren(el('p', { class: 'hint' }, 'Checking…'));
    let idx;
    try { idx = await load(); } catch { out.replaceChildren(el('p', {}, 'The list of places didn’t load. Try again in a minute.')); return; }
    const lines = box.value.split(/\n|;/).flatMap((l) => (/,\s*[A-Za-z]{2}\s*,/.test(l) ? l.split(/(?<=,\s*[A-Za-z]{2})\s*,/) : [l]))
      .map((l) => l.trim()).filter(Boolean).slice(0, 200);
    if (!lines.length) { out.replaceChildren(); return; }
    const covered = [];
    const items = lines.map((line) => {
      const { name, state } = parse(line);
      let found = (idx.get(key(name)) || []).filter((t) => !state || t.state === state);
      if (found.length > 1) {
        const exact = found.filter((t) => t.town.toLowerCase() === name.toLowerCase());
        if (exact.length) found = exact;
      }
      if (!found.length) return el('li', { 'data-status': 'none' }, el('b', {}, line), ': not on the site yet. ',
        el('a', { href: '/contact' }, 'Ask us to add it'));
      if (found.length > 1 && !state) {
        return el('li', { 'data-status': 'many' }, el('b', {}, line), `: in ${found.length} states (${found.map((t) => t.state).join(', ')}). Add the state, like “${name}, ${found[0].state}”.`);
      }
      const t = found[0];
      const link = el('a', { href: `/${t.state.toLowerCase()}/${t.slug}` }, `${t.town}, ${t.state}`);
      if (t.monitored) { covered.push(t.id); return el('li', { 'data-status': 'yes' }, link, ': covered, read every day.'); }
      return el('li', { 'data-status': 'no' }, link, `: not read yet (${t.why || 'not worked out yet'}).`);
    });
    const n = covered.length;
    const head = el('p', {}, el('b', {}, `${n} of ${lines.length} covered.`));
    const follow = n ? el('p', {}, el('a', { class: 'button', href: `/watch?town=${encodeURIComponent(covered.slice(0, 50).join(','))}` },
      n === 1 ? 'Get alerts for it' : `Get alerts for the ${n} covered`)) : null;
    out.replaceChildren(head, el('ul', { class: 'list coverage-list' }, ...items), follow);
  });
})();
