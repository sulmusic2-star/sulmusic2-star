# AgendaPing state reader (Cloudflare)

One-time reader for every state's boards, run on Cloudflare Containers.

- Cloudflare Worker: `agendaping-state-reader`, built by Workers Builds from
  branch `claude/agenda-ahead-states`, root `projects/351watch`.
- Build: `sh cloudflare-states/build.sh`
- Deploy: `npx wrangler@4 deploy -c cloudflare-states/wrangler.jsonc`
- Results: R2 bucket `agenda-ahead-store`, under `states/<RUN_ID>/batch<N>/`.
- Progress: `GET /status` on the Worker's workers.dev address.

Alerts are off. Nothing here writes the live site's data files.

## Monthly light refresh

After the full pass has finished, the first hourly check of each month (from `REFRESH_FROM`, 2027-01) starts a
light refresh (`refresh.sh`, `crawler/experiments/light_refresh.py`), with no full re-read:

- read places: one request per agenda listing; a place is discovered again only when a listing fails, and is then
  recorded as moved (read at a new page) or broke (no longer read);
- places with no website: a new website search; a place that now has one is discovered;
- places that failed to load last time are tried once more.

Blocked places are left as they are. Results: R2 `states/refresh-YYYY-MM/` (`towns_<st>.json`,
`changes_<st>.json`, `report.json`); `GET /status` shows the month's refresh. Later checks in the month resume it if
its container stopped, and do nothing once it has finished. Alerts stay off. Tests: `sh cloudflare-states/test_worker.sh`,
`python3 -m unittest tests.test_light_refresh` (from `crawler/`).

## Gap fill (one-off)

With `GAPFILL` set (gapfill-1), the next hourly check after the full pass starts one more job through `refresh.sh`
(`MODE=gapfill`, `light_refresh.py --wider --sites experiments/gov_sites.json`). Places with no website, places whose
site gave no agendas and places that failed to load are tried at their official .gov address, matched from CISA's
public .gov domain list (`experiments/gov_sites_build.py`); places that failed to load are also retried as they were.
Blocked places are never touched. Results: R2 `states/gapfill-1/`; `GET /status` shows it under `gapfill`. The first
monthly refresh starts from its towns files. Alerts stay off.

The second gap fill (`GAPFILL` gapfill-2, `GAPFILL_BASE` gapfill-1, `GAPFILL_DEEP` 1) starts from gapfill-1's towns
files and adds `--deep --seeds experiments/seed_sites.json`: sites that gave no agendas are read again with the deeper
search (`discover_place(..., deep=True)`: up to 70 pages, hub pages one level further, the site's own sitemap and a few
common agenda addresses), places with no website are tried at seed sites (official sites not on the .gov list) and at
their .gov address again, and failed loads get a longer timeout. Read places and blocked places are left alone; every
request still goes through robots.txt and the crawl-delay rules. Results: R2 `states/gapfill-2/`.

## Daily crawl stand-in (Dec 13 to 17, 2026)

While the usual daily crawl is paused (its session's weekly limit, back on Dec 18), the first hourly check at or after
`DAILY_HOUR` UTC (01:00 UTC, about 8 PM Eastern the evening before; Dec 13 started right away) on each day from `DAILY_FROM` through `DAILY_UNTIL` starts `daily.sh` (`MODE=daily`)
in its own container: it clones `DAILY_BRANCH` (the live daily branch) and runs the usual runbook,
`ops/daily.sh`, with the same crawler, robots.txt rules, rate limits and bot name. It reads every place in the
daily crawl except the sites Cloudflare's network can't reach (most Massachusetts towns on Dec 12).

- With the `GITHUB_TOKEN` secret (added by the owner in the Worker's settings; a fine-grained token with write
  access to this repository's contents only), it commits "Daily refresh YYYY-MM-DD" and pushes, like the usual crawl.
- Without it, nothing is pushed: the day's changed data files (never the towns files or the site) go to R2
  `states/daily-YYYY-MM-DD/outputs.tgz`, with `summary.json` and `daily.log`, and the next day carries on from them.

One complete attempt a day; a stopped container is restarted by the next hourly check. `GET /status` shows it under
`daily`. It ends on Dec 17 so it never runs on the same day as the usual crawl. Alerts stay off. Test of the Worker
side: `sh cloudflare-states/test_worker.sh`.

## AgendaPing site from the day's data (no token)

After its crawl, the daily stand-in runs `publish.sh`: it clones `SITE_BRANCH` (the AgendaPing site's code), lays
the day's `data/` over it, runs `build.py`, and puts the result in R2 through the Worker's results address:
each file under `site-live/files/<sha256>` (only files not already there), then `site-live/manifest.json`, last.
The site Worker (`cloudflare/live.mjs` on `SITE_BRANCH`) serves a path from that manifest when it lists it and falls
back to its deployed files otherwise, so the site shows the day's pages without a push, a token or a redeploy.
The search index is not rebuilt here (it needs Node): it stays as deployed until the next deploy of the site.

From `PUBLISH_FROM` through `PUBLISH_UNTIL`, on days the stand-in doesn't run, the first hourly check at or after
`PUBLISH_HOUR` UTC runs `publish.sh` on its own (`MODE=publish`): it builds the site from the live daily branch (the
usual crawl's commits) without crawling anything. `GET /status` shows the published build under `site`.
To go back to the deployed pages, delete `site-live/manifest.json` in R2.
