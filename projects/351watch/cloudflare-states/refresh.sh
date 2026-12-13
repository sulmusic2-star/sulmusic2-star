#!/bin/sh
# Monthly light refresh (MODE=refresh), inside the container: no full re-read. For every state, start from the last
# refresh's towns file (BASE_REFRESH) or, the first time, the full pass's (BASE_RUN, batch<N>/towns_<st>.json), then
# run experiments/light_refresh.py: read places get one request per agenda listing (discovered again only when a
# listing fails), places without a website get a new website search, and places that failed to load are tried once
# more. Blocked places are left as they are. Results go to R2 under states/<RUN_ID>/ (towns_<st>.json,
# changes_<st>.json, report.json). No alerts, no crawl of agenda items, nothing written to the live site's data.
# MODE=gapfill (a one-off gap fill, GAPFILL in wrangler.jsonc) runs the same steps from the full pass with --wider:
# places with no website, or whose site gave no agendas, are also tried at their official .gov address
# (experiments/gov_sites.json, from the public .gov domain list). Blocked places are never touched.
# DEEP=1 (the second gap fill, GAPFILL_DEEP in wrangler.jsonc, starting from the first gap fill's towns files via
# GAPFILL_BASE): adds --deep (deeper search of sites that gave no agendas, longer timeout, read places left alone)
# and --seeds experiments/seed_sites.json (official sites missing from the .gov list).
set -u
cd /app/projects/351watch/crawler
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
. /app/common.sh
RESULTS="$RESULTS/$RUN_ID"          # this refresh's own folder
BASE="https://results.state-reader.internal/base"
fetch run.log /tmp/run.log
log "${MODE:-refresh} $RUN_ID from ${BASE_REFRESH:-$BASE_RUN}"
IN=/tmp/refresh_in; OUT=/tmp/refresh_out
mkdir -p "$IN" "$OUT"
PAIRS=$(python3 -c "
import sys; sys.path.insert(0, 'experiments'); import state_wave as s
print(' '.join(f'{b}:{st}' for b in (2, 3, 4) for st in s.BATCHES[b]) + ' ' + ' '.join('1:' + st for st in s.BATCHES[5]))")
one() {  # one <batch>:<state>
  b=${1%%:*}; st=${1#*:}; l=$(lower "$st")
  fetch "towns_$l.json" "$OUT/towns_$l.json" || true       # carried on from an earlier start of this refresh
  fetch "changes_$l.json" "$OUT/changes_$l.json" || true
  if [ -n "${BASE_REFRESH:-}" ]; then src="$BASE_REFRESH/towns_$l.json"; else src="$BASE_RUN/batch$b/towns_$l.json"; fi
  curl -sSf --cacert /tmp/ca.pem "$BASE/$src" -o "$IN/towns_$l.json" 2>/dev/null || { log "$st: no towns file"; return 0; }
  WIDER=""; [ "${MODE:-refresh}" = gapfill ] && WIDER="--wider"
  [ "${MODE:-refresh}" = gapfill ] && [ "${DEEP:-}" = 1 ] && WIDER="--wider --deep --seeds experiments/seed_sites.json"
  RESTORE=""
  if [ -n "${BASE_REFRESH:-}" ] && [ -n "${BASE_RUN:-}" ]; then   # bring back places a failed check dropped
    mkdir -p "$IN/full"
    curl -sSf --cacert /tmp/ca.pem "$BASE/$BASE_RUN/batch$b/towns_$l.json" -o "$IN/full/towns_$l.json" 2>/dev/null \
      && RESTORE="--restore-from $IN/full"
  fi
  timeout "$((STATE_LIMIT + 300))" python3 experiments/light_refresh.py state --in "$IN" --out "$OUT" --state "$st" \
    --label "$RUN_ID" --workers 8 --time-limit "$STATE_LIMIT" --sites experiments/gov_sites.json $WIDER $RESTORE \
    >> /tmp/run.log 2>&1
  send "$OUT/towns_$l.json" "towns_$l.json"
  send "$OUT/changes_$l.json" "changes_$l.json"
  log "$st refreshed"
}
for p in $PAIRS; do
  st=${p#*:}
  if fetch "done_$(lower "$st")" /tmp/done 2>/dev/null; then continue; fi
  one "$p"
  date -u +%FT%TZ > /tmp/done && send /tmp/done "done_$(lower "$st")"
done
python3 experiments/light_refresh.py report --out "$OUT" --label "$RUN_ID" >> /tmp/run.log 2>&1
send "$OUT/report.json" report.json
log "done"
date -u +%FT%TZ > /tmp/finished && send /tmp/finished finished
