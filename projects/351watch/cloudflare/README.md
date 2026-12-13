# Agenda Ahead on Cloudflare

The same site, API and daily alert job as on Vercel, on one Cloudflare Worker:

- Static pages, data files and the search index come from Workers Static Assets (`dist/`, built by `build.sh`).
- Each day's fresh pages and data files come from R2 ahead of those (`live.mjs`): the state reader builds the site
  from the day's crawl and publishes it there (`cloudflare-states/publish.sh`). Paths it doesn't list, like the search
  index, come from the deployed files. Deleting `site-live/manifest.json` in R2 goes back to the deployed pages.
- `worker.mjs` runs the existing `site/api/*.js` handlers unchanged, with storage on the R2 bucket
  `agenda-ahead-store` in place of Vercel Blob (`r2-blob.mjs`).
- The daily alert job runs on a cron trigger at 13:30 UTC. It does nothing until the variable
  `DISPATCH_ENABLED` is set to `yes`.

## Deploy (one time, in the Cloudflare dashboard)

Workers & Pages → Create → Import a repository → this repository and branch, then:

- Root directory: `projects/351watch`
- Build command: `sh cloudflare/build.sh`
- Deploy command: `npx wrangler@4 deploy -c cloudflare/wrangler.jsonc`

Every push to the branch then rebuilds and deploys. Secrets (same names as on Vercel) go under the
Worker's Settings → Variables and secrets: `CRON_SECRET`, `RESEND_API_KEY`, `EMAIL_FROM`,
`STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET`, `STRIPE_PRICE_*`, `ADMIN_TOKEN`, `WBA_PRIVATE_KEY`,
`PUBLIC_BASE_URL`.

## Local test

    sh cloudflare/build.sh
    npx wrangler@4 dev -c cloudflare/wrangler.jsonc --local --test-scheduled
    curl "http://127.0.0.1:8787/cdn-cgi/handler/scheduled?cron=30+13+*+*+*"   # runs the alert job (needs --var DISPATCH_ENABLED:yes)
