#!/bin/sh
# Daily crawl on Cloudflare (MODE=daily), a stand-in while the usual daily crawl can't run (DAILY_FROM..DAILY_UNTIL in
# wrangler.jsonc). Inside the container:
#   1. clone the live daily branch (DAILY_BRANCH of the public repository DAILY_REPO, depth 1);
#   2. if an earlier Cloudflare day's outputs are in R2 and the branch has no crawl from that day or later, lay them
#      over the clone, so each day carries on from the last one even when nothing was pushed;
#   3. run the usual runbook, projects/351watch/ops/daily.sh: same crawler, same robots.txt rules and rate limits,
#      same AgendaAheadBot name. With the GITHUB_TOKEN secret set (added by the owner in Cloudflare, never printed or
#      stored) it commits "Daily refresh YYYY-MM-DD" and pushes like the usual crawl; without it, --no-commit;
#   4. send the changed data files (never the towns files or the site) to R2 as outputs.tgz, with the run summary
#      and the log, under states/daily-YYYY-MM-DD/;
#   5. build the AgendaPing site from the day's data and put it in R2 for the site Worker to serve (publish.sh).
# No alerts: the crawl writes files only, and nothing here calls the site's dispatch or any email or Slack service.
set -u
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
. /app/common.sh
RESULTS="$RESULTS/$RUN_ID"
BASE="https://results.state-reader.internal/base"
fetch run.log /tmp/run.log
DAY=${RUN_ID#daily-}
log "daily $DAY: $DAILY_REPO $DAILY_BRANCH"
W=/work; rm -rf "$W"; mkdir -p "$W"
export GIT_SSL_CAINFO=/tmp/ca.pem GIT_TERMINAL_PROMPT=0
if ! git clone -q --depth 1 --branch "$DAILY_BRANCH" "https://github.com/$DAILY_REPO.git" "$W/repo" >> /tmp/run.log 2>&1; then
  log "clone failed"; exit 1
fi
P="$W/repo/projects/351watch"
NEWEST=$(ls "$P/data/state/runs" 2>/dev/null | sed -n 's/^\([0-9-]\{10\}\)\.json$/\1/p' | sort | tail -n 1)
log "branch at $(git -C "$W/repo" rev-parse --short HEAD); newest crawl in it: ${NEWEST:-none}"
# 2. the newest earlier Cloudflare day (up to 6 days back) that the branch doesn't have yet
for n in 1 2 3 4 5 6; do
  d=$(date -u -d "$DAY -$n day" +%F)
  if curl -sSf --cacert /tmp/ca.pem "$BASE/daily-$d/outputs.tgz" -o /tmp/prev.tgz 2>/dev/null; then
    if [ -z "$NEWEST" ] || { [ "$NEWEST" != "$d" ] && [ "$(printf '%s\n%s\n' "$NEWEST" "$d" | sort | head -n 1)" = "$NEWEST" ]; }; then
      tar -xzf /tmp/prev.tgz -C "$W/repo" && log "carried on from Cloudflare day $d"
    else
      log "Cloudflare day $d is already in the branch (newest crawl $NEWEST)"
    fi
    break
  fi
done
# 3. the usual runbook
cd "$P"
export GIT_AUTHOR_NAME="Claude" GIT_AUTHOR_EMAIL="noreply@anthropic.com"
export GIT_COMMITTER_NAME="Claude" GIT_COMMITTER_EMAIL="noreply@anthropic.com"
( while sleep "$PROGRESS_EVERY"; do send /tmp/daily.log daily.log; done ) & TICK=$!
if [ -n "${GITHUB_TOKEN:-}" ]; then
  git -C "$W/repo" remote set-url origin "https://x-access-token:${GITHUB_TOKEN}@github.com/$DAILY_REPO.git"
  bash ops/daily.sh > /tmp/daily.log 2>&1; rc=$?
  git -C "$W/repo" remote set-url origin "https://github.com/$DAILY_REPO.git"
else
  bash ops/daily.sh --no-commit > /tmp/daily.log 2>&1; rc=$?
fi
kill "$TICK" 2>/dev/null
sed -i 's#x-access-token:[^@]*@#x-access-token:***@#g' /tmp/daily.log
send /tmp/daily.log daily.log
log "daily.sh exit $rc"
# 4. the changed data files (uncommitted, or the whole day's when nothing could be pushed)
cd "$W/repo"
git ls-files -m -o --exclude-standard -- projects/351watch/data | grep -v -E '/data/towns_[^/]*\.json$' > /tmp/changed || true
if [ -s /tmp/changed ]; then
  tar -czf /tmp/outputs.tgz -T /tmp/changed && send /tmp/outputs.tgz outputs.tgz
  log "outputs: $(wc -l < /tmp/changed) files, $(du -h /tmp/outputs.tgz | cut -f1)"
else
  log "outputs: nothing left uncommitted"
fi
[ -f "$P/data/state/runs/$DAY.json" ] && send "$P/data/state/runs/$DAY.json" summary.json
# 5. the AgendaPing site built from today's data, to R2 for the site Worker to serve (publish.sh)
if [ "$rc" -eq 0 ]; then sh /app/publish.sh "$W/repo" || true; else log "publish: skipped, runbook exit $rc"; fi
log "done"
# one complete attempt per day: a failed runbook is not retried (the log says why); a stopped container is
date -u +%FT%TZ > /tmp/finished && send /tmp/finished finished
