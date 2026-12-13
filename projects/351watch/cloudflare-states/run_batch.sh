#!/bin/sh
# Runs inside the container. Batch 1 (crawler/experiments/batch1_wave.py), then batches 2 to 4
# (crawler/experiments/state_wave.py): for each state, find websites for places without one, discover every
# place, and send the state's file and the batch report to the Worker, which stores them in R2 under
# states/<RUN_ID>/batch<N>/. Then each batch is crawled once. No alerts are sent: the crawl writes files only,
# into data/test/batch<N>/. A restarted container fetches the files already stored and carries on.
set -u
case "${MODE:-full}" in refresh|gapfill) exec sh /app/refresh.sh ;; daily) exec sh /app/daily.sh ;; publish) exec sh /app/publish.sh ;; esac   # monthly light refresh, gap fill, daily crawl stand-in, site publish
cd /app/projects/351watch/crawler
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
. /app/common.sh
fetch run.log /tmp/run.log

log "start ${RUN_ID:-run} batches ${BATCHES:-1}"

# Census Bureau Vintage 2024 sub-county population estimates (cities and towns), for batches 2 to 4
SUB=/app/sub-est2024.csv
curl -sSf -A "$UA" --max-time 300 -o "$SUB" \
  https://www2.census.gov/programs-surveys/popest/datasets/2020-2024/cities/totals/sub-est2024.csv \
  || { log "census sub-county estimates unavailable: batches 2 to 4 read counties and listed towns only"; rm -f "$SUB"; }

# Places marked not readable when Legistar's Web API began refusing keyless calls: recheck them with the
# account's key when the LEGISTAR_TOKEN secret is set (the token is never printed or stored)
if [ -n "${LEGISTAR_TOKEN:-}" ] && ! fetch legistar/recheck.json /tmp/legistar_recheck.json; then
  log "legistar: recheck with the account key"
  python3 experiments/legistar_recheck.py ../data/towns_*.json --report /tmp/legistar_recheck.json >> /tmp/run.log 2>&1 || true
  [ -f /tmp/legistar_recheck.json ] && send /tmp/legistar_recheck.json legistar/recheck.json
fi

for b in $(echo "${BATCHES:-1}" | tr ',' ' '); do
  OUT=../data/test/batch$b
  mkdir -p "$OUT"
  export DISCOVER_SAMPLE_DIR=/tmp/samples/batch$b   # open-vendor pages we could not read, for building readers
  if fetch "batch$b/crawled" "/tmp/crawled_$b"; then log "batch $b already finished"; continue; fi
  if [ "$b" = 1 ]; then
    W="python3 experiments/batch1_wave.py"
    $W targets >> /tmp/run.log 2>&1
    STS="$STATES"
  else
    W="python3 experiments/state_wave.py"
    if [ "$b" = 5 ]; then   # cities and townships for batch 1 states: skip what batch 1 already listed
      mkdir -p ../data/test/batch1
      for st in OH MI PA GA NC IN; do l=$(lower "$st"); fetch "batch1/towns_$l.json" "../data/test/batch1/towns_$l.json" || true; done
    fi
    if [ -f "$SUB" ]; then $W targets --batch "$b" --sub-est "$SUB" >> /tmp/run.log 2>&1
    else $W targets --batch "$b" >> /tmp/run.log 2>&1; fi
    STS=$(python3 -c "import sys; sys.path.insert(0, 'experiments'); import state_wave as s; print(','.join(s.BATCHES[$b]))")
  fi
  if [ "$b" = 1 ]; then
    for st in $(echo "$STS" | tr ',' ' '); do
      l=$(lower "$st")
      fetch "batch$b/towns_$l.json" "$OUT/towns_$l.json" || true
      log "batch 1: discover $st"
      $W discover --state "$st" --workers 8 >> /tmp/run.log 2>&1
      $W report > /tmp/report.txt 2>&1
      send "$OUT/towns_$l.json" "batch$b/towns_$l.json"
      send "$OUT/report.json" "batch$b/report.json"
    done
  else
    # PARALLEL states at a time (run_state.sh does one state); each keeps its own time limits and saves as it goes
    log "batch $b: reading ${PARALLEL:-3} states at a time"
    echo "$STS" | tr ',' '\n' | xargs -P "${PARALLEL:-3}" -I{} sh /app/run_state.sh "$b" {}
  fi
  log "batch $b: crawl"
  if [ "$b" = 1 ]; then
    $W crawl --label "${RUN_ID:-run}" --workers 8 >> /tmp/run.log 2>&1
    $W report > /tmp/report.txt 2>&1
  else
    $W crawl --batch "$b" --label "${RUN_ID:-run}" --workers 8 >> /tmp/run.log 2>&1
    $W report --batch "$b" > /tmp/report.txt 2>&1
  fi
  send "$OUT/report.json" "batch$b/report.json"
  send "$OUT/hits_batch$b.json" "batch$b/hits_batch$b.json"
  for f in "$OUT"/state/runs/*.json; do send "$f" "batch$b/runs/$(basename "$f")"; done
  send /tmp/report.txt "batch$b/report.txt"
  if [ -d "$DISCOVER_SAMPLE_DIR" ]; then
    tar -czf "/tmp/samples_$b.tgz" -C "$DISCOVER_SAMPLE_DIR" . && send "/tmp/samples_$b.tgz" "batch$b/vendor_samples.tgz"
  fi
  date -u +%FT%TZ > "/tmp/crawled_$b"
  send "/tmp/crawled_$b" "batch$b/crawled"
  log "batch $b: done"
done
log "done"
date -u +%FT%TZ > /tmp/finished && send /tmp/finished finished
