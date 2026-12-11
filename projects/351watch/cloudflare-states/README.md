# AgendaPing state reader (Cloudflare)

One-time reader for every state's boards, run on Cloudflare Containers.

- Cloudflare Worker: `agendaping-state-reader`, built by Workers Builds from
  branch `claude/agenda-ahead-states`, root `projects/351watch`.
- Build: `sh cloudflare-states/build.sh`
- Deploy: `npx wrangler@4 deploy -c cloudflare-states/wrangler.jsonc`
- Results: R2 bucket `agenda-ahead-store`, under `states/<RUN_ID>/batch<N>/`.
- Progress: `GET /status` on the Worker's workers.dev address.

Alerts are off. Nothing here writes the live site's data files.
