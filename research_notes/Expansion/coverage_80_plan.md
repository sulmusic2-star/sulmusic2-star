# Getting AgendaPing to 80% of Americans (plan, 2026-12-11)

"Covered" means the board that decides land use where a person lives is read every day: the city or town for
people inside one, the county (or township, in township states) for everyone else. About 63% of Americans live
inside incorporated places (Census); the rest depend on counties and townships.

Today: 643 places in the daily crawl, about 6.7% of Americans (estimate). All numbers below are estimates until
the all-states run reports its Census-weighted totals.

## Routes, largest first (no one's permission needed)

| # | Route | Adds (est.) | When |
|---|---|---|---|
| 1 | Finish the all-states run (every county, plus cities and towns with readable sites, batches 1 to 4) | to 35 to 45% | when the run ends |
| 2 | Readers for common vendors still open to us: Laserfiche WebLink, Municode Meetings, NovusAgenda, BoardBook, HeyGov, Google Drive folders (CivicPlus, CivicClerk, eSCRIBE, OnBase already read) | +3 to 5% | 1 to 2 weeks |
| 3 | Second pass on places marked "no agendas found", "no recent agendas" or "script-only page" with a robots-respecting page renderer (Cloudflare Browser Rendering, needs the Workers Paid plan, his step) | +5 to 8% | 2 to 3 weeks |
| 4 | Township and small-town lists in township states (PA, NJ, MI, OH, IN, IL, WI, MN, NY) | +4 to 6% | 2 to 3 weeks |

Realistic without anyone's permission: 50 to 60% by the end of January 2027.

## Routes that need Timothy's yes (permission or data licence)

| # | Option | Adds (est.) | Note |
|---|---|---|---|
| A | Legistar Web API: ask Granicus, or the largest Legistar cities, for API tokens or allow-listing | +15 to 20% | Most of the biggest US cities publish only through Legistar; its web API has answered our reader with HTTP 403 since Dec 7. Single biggest lever. |
| B | Crawl permission or data feed from Granicus (meeting portals), Diligent/iCompass, BoardDocs | +5 to 10% | Their robots.txt or firewall refuses us today. |
| C | Licence public-notice data (state press association notice sites or a notice aggregator) for zoning and land-use hearing notices | +10 to 15% | Notices, not full agendas; covers nearly every jurisdiction because hearings must be published. |

With A to C: 80% is plausible by spring 2027, depending on the answers. Without A, 80% is unlikely, because the
largest cities sit behind Legistar and Granicus.

## Not done
- Retrying the 7 places just marked not readable through Legistar's public web API: that API is the one answering
  403. This workspace cannot reach it, and a check from Timothy's browser was refused by a safety check. They come
  back under option A.
- No place or vendor has been contacted.

## Current vendor picture (7 states in the daily crawl, places counted per vendor and status)
civicclerk supported 95; granicus blocked 25 (+5 robots); iqm2 blocked 16; mytowngovernment challenge 15;
google_drive no reader 15; legistar blocked 11; boarddocs blocked 11; laserfiche 10 (+3 no reader);
diligent blocked 6; municode_meetings open 6; heygov script-only 5; icompass blocked 5; novusagenda open 3.
Unread places by reason: no recent agendas 139, none found 86, no website 74, bot challenge 78, unreachable 41,
firewall 30, script-only 24, robots 21.
