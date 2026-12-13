#!/bin/sh
# publish.sh <repo with the day's data>: builds the AgendaPing site from the day's crawl and puts it in R2, where the
# site Worker serves it ahead of its deployed pages (cloudflare/live.mjs on SITE_BRANCH). Needs no token: the site's
# code comes from SITE_BRANCH of the public repository, the data from the clone the daily crawl just updated, and the
# files go to R2 through the Worker's results address. Sends no alerts and touches no branch.
# Also run on its own (MODE=publish) on days the usual crawl runs: it then builds from the live daily branch.
set -u
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
. /app/common.sh
RESULTS="$RESULTS/$RUN_ID"
export GIT_SSL_CAINFO=/tmp/ca.pem GIT_TERMINAL_PROMPT=0
if [ "${MODE:-}" = "publish" ]; then   # on its own: the live daily branch as it stands, no crawl
  fetch run.log /tmp/run.log
  rm -rf /work/repo; mkdir -p /work
  if ! git clone -q --depth 1 --branch "$DAILY_BRANCH" "https://github.com/$DAILY_REPO.git" /work/repo >> /tmp/run.log 2>&1; then
    log "publish: clone of $DAILY_BRANCH failed"; exit 1
  fi
  MODE=publish-step sh /app/publish.sh /work/repo; rc=$?
  date -u +%FT%TZ > /tmp/finished && send /tmp/finished finished
  exit $rc
fi
SRC="$1"
[ -n "${SITE_BRANCH:-}" ] || { log "publish: SITE_BRANCH not set, skipped"; exit 0; }
S=/work/site; rm -rf "$S"
if ! git clone -q --depth 1 --branch "$SITE_BRANCH" "https://github.com/$DAILY_REPO.git" "$S" >> /tmp/run.log 2>&1; then
  log "publish: clone of $SITE_BRANCH failed"; exit 1
fi
SP="$S/projects/351watch"
rm -rf "$SP/data" && cp -a "$SRC/projects/351watch/data" "$SP/data"
log "publish: site code $(git -C "$S" rev-parse --short HEAD), data from $(git -C "$SRC" rev-parse --short HEAD) plus today's crawl"
cd "$SP"
if ! python3 build.py > /tmp/publish_build.log 2>&1; then
  send /tmp/publish_build.log publish_build.log; log "publish: build.py failed"; exit 1
fi
send /tmp/publish_build.log publish_build.log
PUBLISH_SOURCE="$(git -C "$SRC" rev-parse --short HEAD) ${RUN_ID:-}" python3 /app/publish_live.py "$SP" >> /tmp/run.log 2>&1
rc=$?
log "publish: exit $rc"
exit $rc
