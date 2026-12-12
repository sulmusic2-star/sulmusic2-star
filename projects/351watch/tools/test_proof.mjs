#!/usr/bin/env node
// Proof on every alert: the agenda link opens at the item's page, and each item says when it was first seen
// and how many days before the meeting. Unit checks of the shared helpers and every message format.
//   node projects/351watch/tools/test_proof.mjs
import assert from 'node:assert/strict';
import { agendaUrl, buildPayload, daysBefore, proofLine, publicItem, withPages } from '../site/api/_watch.js';
import { digestMessage } from '../site/api/_email_alerts.js';

let passed = 0;
const t = (name, fn) => { fn(); passed += 1; console.log(`ok  ${name}`); };

const base = {
  id: 'abc123def456', state: 'MA', town: 'Carver', board: 'Planning Board', board_key: 'planning',
  meeting_date: '2026-12-21', topics: ['bess'], snippet: 'Public hearing on a battery storage special permit at 12 Main St.',
  source_url: 'https://carverma.gov/AgendaCenter/ViewFile/Agenda/_12212026-1.pdf', first_seen: '2026-12-12T13:05:00Z',
  days_before_meeting: 9,
};
const paged = withPages([base], { abc123def456: 4 })[0];
const wl = { id: 'w1', name: 'Test', towns: ['MA:Carver'], topics: ['bess'], email: { address: 'a@b.co', last_email: { ok: true } } };

t('withPages adds the page and leaves other hits alone', () => {
  assert.equal(paged.page, 4);
  assert.equal(withPages([base], { other: 2 })[0].page, undefined);
  assert.equal(withPages([base], { abc123def456: 'x' })[0].page, undefined);
  assert.equal(withPages([base], {})[0], base);
});
t('agendaUrl opens at the page, never twice', () => {
  assert.equal(agendaUrl(paged), `${base.source_url}#page=4`);
  assert.equal(agendaUrl(base), base.source_url);
  assert.equal(agendaUrl({ ...paged, source_url: 'https://x.gov/a.pdf#view=fit' }), 'https://x.gov/a.pdf#view=fit');
});
t('proofLine says when it was first seen and how far ahead', () => {
  assert.equal(proofLine(base), 'First seen Dec 12, 2026, 9 days before the meeting');
  assert.equal(proofLine({ ...base, meeting_date: '2026-12-13' }), 'First seen Dec 12, 2026, the day before the meeting');
  assert.equal(proofLine({ ...base, days_before_meeting: 4.5 }), 'First seen Dec 12, 2026, 9 days before the meeting'); // whole days, from the dates
  assert.equal(proofLine({ ...base, meeting_date: '2026-12-12' }), 'First seen Dec 12, 2026, on the day of the meeting');
  assert.equal(proofLine({ ...base, days_before_meeting: undefined, meeting_date: null }), 'First seen Dec 12, 2026');
  assert.equal(proofLine({ ...base, first_seen: '' }), '');
  assert.equal(daysBefore({ ...base, days_before_meeting: undefined }), 9);
  assert.equal(daysBefore({ ...base, meeting_date: null, days_before_meeting: 4.4 }), 4);
});
t('webhook JSON carries page, agenda_url and proof', () => {
  const item = publicItem(paged, 'https://agendaping.example');
  assert.equal(item.page, 4);
  assert.equal(item.agenda_url, `${base.source_url}#page=4`);
  assert.equal(item.proof, 'First seen Dec 12, 2026, 9 days before the meeting');
  const json = buildPayload('json', { wl, items: [paged], link: 'https://agendaping.example/w/x' });
  assert.equal(json.items[0].agenda_url, `${base.source_url}#page=4`);
});
t('Slack, Teams, Teams workflow and Discord show the page link and the proof', () => {
  for (const kind of ['slack', 'teams', 'teams_workflow', 'discord']) {
    const s = JSON.stringify(buildPayload(kind, { wl, items: [paged], link: 'https://agendaping.example/w/x' }));
    assert.ok(s.includes('#page=4'), `${kind}: page link`);
    assert.ok(s.includes('Open the agenda at page 4'), `${kind}: link text`);
    assert.ok(s.includes('9 days before the meeting'), `${kind}: proof`);
  }
  const plain = JSON.stringify(buildPayload('slack', { wl, items: [base], link: 'https://agendaping.example/w/x' }));
  assert.ok(plain.includes('|Open the agenda>') && !plain.includes('#page='));
});
t('email digest: text and HTML show the page link and the proof', () => {
  const msg = digestMessage(wl, [paged], 0, 'https://agendaping.example', Date.parse('2026-12-12T15:00:00Z'));
  assert.ok(msg.text.includes(`Agenda (page 4): ${base.source_url}#page=4`));
  assert.ok(msg.text.includes('First seen Dec 12, 2026, 9 days before the meeting.'));
  assert.ok(msg.html.includes(`${base.source_url}#page=4`));
  assert.ok(msg.html.includes('Open the agenda at page 4'));
  const plain = digestMessage(wl, [base], 0, 'https://agendaping.example', Date.parse('2026-12-12T15:00:00Z'));
  assert.ok(plain.text.includes(`Agenda: ${base.source_url}\n`));
});
console.log(`${passed} passed`);
