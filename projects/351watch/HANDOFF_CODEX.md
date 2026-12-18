# AgendaPing handoff for Codex (Dec 18, 2026)

Timothy is handing the rest of coverage and the go-live to Codex. This note is what the Claude
sessions built and learned between Dec 11 and Dec 18. Everything below was checked in the repo
or the task notes on Dec 18 unless it says "estimate".

## Ground rules Timothy set (still in force)

- No outreach to towns or vendors, and no data licences. The Worcester and Ingham permission
  notes were dropped unsent.
- Never get around a deliberate block: robots.txt, bot checks (Cloudflare, Akamai), BoardDocs,
  the Legistar API 403, vendor robots (PrimeGov, Granicus). No disguised user agent, no rotating
  addresses, no proxies, no mirror hosts (for example Ingham County's board PDFs also sit on
  cms3.revize.com; not used, because ingham.org's robots.txt allows only search bots).
- Alerts stay off (`DISPATCH_ENABLED=no`). No DNS changes, no domain purchases, no plan changes
  without Timothy. Credentials (LEGISTAR_TOKEN, GITHUB_TOKEN, Web Bot Auth private key) are
  added by Timothy himself as Worker secrets; never ask for or handle them.
- The name is AgendaPing. agendaping.com belongs to someone else; Timothy chose agenda-ping.com
  (not bought). The old public name was Agenda Ahead (agendaahead.vercel.app).

## Repo and branches (github.com/sulmusic2-star/sulmusic2-star, folder projects/351watch)

| Branch | What it is |
|---|---|
| `claude/massachusetts-market-service-ead9ho` | The **daily branch**. Towns files, crawler, adapters, build.py. The daily crawl commits here. All reader work goes here. |
| `claude/agenda-ahead-states` | State reader (Cloudflare Worker `agendaping-state-reader`, folder `cloudflare-states/`), all-states discovery (`experiments/state_wave.py`), monthly refresh, gap fills, daily stand-in, R2 publish. |
| `claude/agenda-ahead-cloudflare` | Redesigned AgendaPing site (Worker `agendaping`, folder `cloudflare/`, `live.mjs`). Production branch of the `agendaping` Worker. |
| `claude/agendaping-proof-pages-watch` | The three new features (below). Built and tested, not merged, not live. |
| `claude/agenda-ahead-for-teams`, `claude/agenda-ahead-polish`, `claude/georgia-counties` | Older work, folded into the branches above. |
| `main` | Do not push. A push to main deploys other projects. |

## How the daily crawl runs

- Timothy's own routines (Claude Code scheduled triggers) run it; leave them alone unless he says:
  - "351 Watch daily crawl": 6:59 AM ET daily. Follows `OPERATIONS.md`: pull the daily branch,
    `ops/daily.sh`, deploy the printed SHA to Vercel project `prj_iabrmjhEjYOlkpWyuPeQvZjul2I2`.
  - "Agenda Ahead afternoon re-check": 2:29 PM ET daily, `ops/recheck.sh`, same Vercel deploy.
- Towns: `data/towns_<st>.json` (Massachusetts is `towns_ma_all.json`), keys `towns`, `count`,
  `automated`. A row with `automated: true` and `listings` is read every day.
- Crawler: `crawler/watch351/` (`daily.py`, `crawl.py`, `fetch.py` PoliteFetcher with robots,
  rate limits, UA `AgendaAheadBot/0.1 (+https://agendaahead.vercel.app/bot)` and Web Bot Auth
  signing; `extract.py`; `current.py` builds and validates `hits_current.json`).
- Adapters: `crawler/watch351/adapters/`, registered in `__init__.py`. Interface:
  `discover(cfg)` and `list_agendas(cfg, window) -> [AgendaDoc]`. `doc.extra["inline_html"]`
  lets an adapter hand over agenda text it already holds (no second request).
- Build check before committing towns or crawler changes: `timeout 900 python3 build.py` and look
  for "built N pages"; then revert the site output it writes (keep only towns/crawler changes).
- Web Bot Auth key directory is live at
  agendaahead.vercel.app/.well-known/http-message-signatures-directory (one Ed25519 key), and the
  /bot page for site managers is live.

## Cloudflare (Timothy's account, workers.dev subdomain pulse-tracker)

- `agendaping-state-reader` (from `claude/agenda-ahead-states`, root projects/351watch, build
  `sh cloudflare-states/build.sh`, deploy `npx wrangler@4 deploy -c cloudflare-states/wrangler.jsonc`).
  Cron `17 * * * *`; Durable Object + container; results in R2 bucket `agenda-ahead-store`
  (`states/<run>/`, `states/gapfill-1/`, `states/gapfill-2/`, `states/daily-YYYY-MM-DD/`,
  `site-live/`). GET `/status` shows runs. Monthly light refresh starts Jan 1 2027 00:17 UTC.
  Daily stand-in ran Dec 13-17 only. `PUBLISH_FROM 12-18 / PUBLISH_UNTIL 2027-01-31,
  PUBLISH_HOUR 15` publishes a site build to R2 `site-live/manifest.json`.
- `agendaping` site Worker: https://agendaping.pulse-tracker.workers.dev, production branch
  `claude/agenda-ahead-cloudflare`. `live.mjs` serves `site-live/` from R2 first (delete
  `site-live/manifest.json` to revert to the deployed assets).
- Cloudflare's GitHub link is disconnected, so pushes don't trigger builds. Past deploys used a
  one-time deploy hook, deleted right after. Reconnecting GitHub is Timothy's step.
- The Workers Paid plan ($5/month) is Timothy's decision.

## Coverage today (counted from the towns files, Dec 18)

- **1,629 automated places out of 5,603** in the national list = **29%**. The towns files hold
  2,497 rows; the other ~3,100 places of the 5,603 are in `data/rank_missing.json`.
- Large unread groups inside the files: MA 240 of 351, MI 121 of 318, OH 45 of 219,
  VA 132 of 195, VT 62 of 256, CT 67 of 169, NY 130 of 147, MD 30 of 40.
- gapfill-2 found **341 more places** that sit in R2 (`states/gapfill-2/changes_<st>.json`) and
  were never merged: GA, OH, MI, PA, NC, IN, AK and others. Reading R2 needs Timothy signed in to
  Cloudflare. Merging them is about +6% (to ~35%, estimate). Review each row (right place, right
  board, recent agendas); about 1 in 3 earlier gap-fill rows were wrong matches.

## What's left, ranked by gain per effort

3,861 places are still unread (rank_missing minus automated). By cause, counted:

| Rank | Work | Places | Est. gain |
|---|---|---|---|
| 1 | Merge gapfill-2 from R2 (needs Timothy's Cloudflare sign-in) | 341 | +6% |
| 2 | Reader fixes (`reason_code` reader / no_agendas_found / unreachable): 454 no agendas found, 270 unreachable, rest thin | 847 | +8 to 10% |
| 3 | Places with a .gov site found in CISA's dotgov list but no listing yet | 527 | +3% |
| 4 | Utah Public Notice Website (utah.gov/pmn): Utah law makes public bodies post agendas there; RSS per body | 28 UT unread | small, one reader |
| 5 | Timothy's account steps: Cloudflare approved-bot form (159 places behind Cloudflare checks), Legistar key (105), Workers Paid | ~260 | ~+5% |
| 6 | Browser-only pages (JS-rendered) | 103 | +2% |
| 7 | Townships covered through the county (OH/MI) | 141 | counts via county |
| - | No website at all | 885 | notices only |
| - | No recent agendas online | 682 | notices only |
| - | robots.txt says no / other vendors / Akamai / other firewalls / crawl delay | 195 / 95 / 49 / 40 / 33 | leave (deliberate) |

Top unread places by importance to try next (from rank_missing): Phoenix, Syracuse, Amarillo,
Port St. Lucie, Lapeer County MI, Indiana County PA, Westmoreland County PA. Irving TX is behind a
Cloudflare bot check (skip). Sacramento posts only past meetings on Granicus. Brandon Twp and
Vevay Twp MI post no agendas online.

Websites alone top out around 55% (estimate). The rest post only newspaper legal notices; 44
states have a free press-association notice site, but none has a data feed, and bulk reading would
need a licence, which Timothy has ruled out.

## Readers added Dec 18 (daily branch)

- `d54e7753`: `mapsys.py` (Licking County OH), `mycalendar.py` (Lansing Twp MI), eSCRIBE calendar
  mode (Bakersfield CA), old Word `.doc` reader in `extract.py`, `agenda_page` `row_date_pattern`,
  `PoliteFetcher.post_json`. Rows: Licking, Union, Logan, Miami OH; Bakersfield; Lansing Twp.
- `743e6aae`: `county_calendar.py` (Dutchess County NY API), `tribe_events.py` (WordPress Events
  Calendar REST, Rensselaer County NY), `agenda_page` `doc_href_only` (Putnam County NY), inline
  agenda text in `crawl.py`/`daily.py`.
- `2ff77244`: fix, see Known bugs.
- Offline tests for these lived in a temporary folder and were not committed; the adapters have
  `parse_*` functions that are easy to test with a saved payload.

## The three features waiting to go live

Branch `claude/agendaping-proof-pages-watch`, private preview
https://claude.ai/artifact/UWUecdnhoZxu2NA6dGHAAx (owner only). Built and tested Dec 12; Timothy
has not said yes to putting them live.

1. Proof on alerts: first-seen date, days before the meeting, link to the agenda's page.
2. Town pages: next meeting, moratoriums, last 12 months, "do you cover my places?" check.
3. Address watch: `/sites` page takes addresses or KMZ/KML/CSV and matches items within a
   distance. Alerts for it stay off.

To ship: merge that branch into the daily branch, add `tools/hit_pages.py` and
`tools/geocode_items.py` to the daily run after `current.py`, then update the Cloudflare site. PDF
page numbers and geocodes fill in only on a real crawl.

## Known bugs and loose ends

- **Dec 18 daily run stopped at validation**: the new `.doc` reader labels text `"doc"`, which
  `current.py`'s `TEXT_SOURCES` didn't allow. Its data was committed (`a47499af`) but
  `hits_current.json` and the site were not rebuilt. Fixed in `2ff77244`; an in-memory rebuild
  validates with 0 errors (6,525 hits). The next daily run should publish normally.
- Three older email tests in `tools/test_watch_api.mjs` fail on date-dependent fixtures (they
  failed before any of this work).
- Live Vercel site and the Cloudflare site are separate; the Cloudflare one is fed by the R2
  publish until Jan 31, 2027. Moving production to Cloudflare needs Timothy (GitHub reconnect,
  domain).
- The Vercel connector returns 403 for project 351watch from Claude sessions; Timothy's routines
  deploy fine.
- Free plan backend (`site/api/_watch.js` `checkArea`) still allows neighbouring towns; the
  pricing page says one town plus neighbours by email.
- Legistar returns 403 to the reader for 11 places; switched where the town's own site works
  (Boston, Somerville, Harrisonburg), others marked not readable.
- The "Watch: AgendaPing state reader" routine is switched off (it ended after Dec 14).

## Where to read more

- `OPERATIONS.md`, `ARCHITECTURE.md`, `VALIDATION.md` in this folder.
- `research_notes/Expansion/rank_missing.md` (repo root), `projects/351watch/data/rank_missing.json`, `tools/rank_missing.py`.
- `research_notes/Expansion/legistar_403_dec2026.md` on branch `claude/agenda-ahead-states`.
- Claude's task notes: project folder `.task-notes/cmsg_01NhdbHPQ2VA1VX4y9KUqUoZDhAFfAyir55K8GyFUHFTDz/working-notes.md`.
