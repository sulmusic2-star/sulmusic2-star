# Legistar places failing since Dec 7, 2026

Checked 2026-12-11 against the daily crawl's own files on claude/massachusetts-market-service-ead9ho
(data/state/town_health.json and data/state/runs/2026-12-11.json).

- Every place read through the Legistar web API (webapi.legistar.com, no key) returns HTTP 403 on its events list.
  Last good read 2026-12-06 for 11 of them; Somerville and Baltimore City failed from today's run.
- Places: Boston and Somerville MA; Baltimore City, Prince George's County, Rockville MD; Yonkers NY;
  Alexandria, Hampton, Harrisonburg, Richmond, Vienna VA. 13 places.
- Cause not confirmed. All at once on one host looks like a change on Granicus's side (a key now required, or
  automated readers refused). Until we know, treat it as a deliberate block: no other Legistar host, no browser
  workaround. Asking Granicus for a key or permission is an outside contact and needs Timothy's yes.
- Effect on coverage: the 646 "monitored" places include these 13. With the other 9 failing places in
  town_health, about 624 read cleanly today.

## Public sources on the places' own sites (found by search 2026-12-11; not yet tried by the reader)
- Boston: boston.gov/public-notices (the city's official posting of meetings and hearings, including the ZBA).
- Prince George's County: pgplanning.org calendar of events (Planning Board, M-NCPPC).
- Alexandria: alexandriava.gov Planning Commission dockets and hearing schedules (PDF).
- Richmond: rva.gov Planning Commission page and agenda PDFs (some link back to Legistar).
- Others (Somerville, Baltimore City, Rockville, Yonkers, Hampton, Harrisonburg, Vienna): look for the city's own
  agenda or public-notice page next; state notice portals do not exist in these states.

Ranking: tools/rank_missing.py now counts places failing 3+ runs in a row as unread (blocked), so they appear in
the work-first list with the lawful route.
