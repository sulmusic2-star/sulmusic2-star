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
