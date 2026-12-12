#!/bin/sh
# Runs inside the container. Batch 1 (crawler/experiments/batch1_wave.py), then batches 2 to 4
# (crawler/experiments/state_wave.py): for each state, find websites for places without one, discover every
# place, and send the state's file and the batch report to the Worker, which stores them in R2 under
# states/<RUN_ID>/batch<N>/. Then each batch is crawled once. No alerts are sent: the crawl writes files only,
# into data/test/batch<N>/. A restarted container fetches the files already stored and carries on.
set -u
cd /app/projects/351watch/crawler
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
RESULTS="https://results.state-reader.internal"
UA="AgendaAheadBot/0.1 (+https://agendaahead.vercel.app/bot)"
send() {  # send <file> <name>
  [ -f "$1" ] && curl -sS --cacert /tmp/ca.pem -X PUT --data-binary "@$1" "$RESULTS/$2" > /dev/null || true
}
fetch() {  # fetch <name> <file>: a file stored earlier in this run, if any
  curl -sSf --cacert /tmp/ca.pem "$RESULTS/$1" -o "$2.part" 2>/dev/null && mv "$2.part" "$2" || { rm -f "$2.part"; return 1; }
}
log() { echo "$(date -u +%FT%TZ) $*" | tee -a /tmp/run.log; send /tmp/run.log run.log; }
lower() { echo "$1" | tr 'A-Z' 'a-z'; }
# Each state's discovery gets STATE_LIMIT seconds; places not reached by then stay unchecked, so one slow state
# can't hold up the rest. While it runs, the state's file and the batch report are sent every PROGRESS_EVERY
# seconds, so /status shows progress and a restarted container resumes from there.
STATE_LIMIT=${STATE_LIMIT:-2700}
RESOLVE_LIMIT=${RESOLVE_LIMIT:-3600}
PROGRESS_EVERY=${PROGRESS_EVERY:-600}
progress() {  # progress <batch> <state>
  while sleep "$PROGRESS_EVERY"; do
    pl=$(lower "$2")
    send "../data/test/batch$1/towns_$pl.json" "batch$1/towns_$pl.json"
    python3 experiments/state_wave.py report --batch "$1" > /dev/null 2>&1 && send "../data/test/batch$1/report.json" "batch$1/report.json"
    log "batch $1: $2 progress sent"
  done
}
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
  for st in $(echo "$STS" | tr ',' ' '); do
    l=$(lower "$st")
    fetch "batch$b/towns_$l.json" "$OUT/towns_$l.json" || true
    if [ "$b" = 1 ]; then
      log "batch 1: discover $st"
      $W discover --state "$st" --workers 8 >> /tmp/run.log 2>&1
      $W report > /tmp/report.txt 2>&1
    else
      log "batch $b: websites and discover $st"
      fetch "batch$b/targets_$l.json" "$OUT/targets_$l.json" || true
      # resolve saves as it goes and stops itself at RESOLVE_LIMIT; rows it didn't reach are tried on a restart
      timeout "$((RESOLVE_LIMIT + 300))" $W resolve --batch "$b" --state "$st" --workers 16 \
        --time-limit "$RESOLVE_LIMIT" >> /tmp/run.log 2>&1
      send "$OUT/targets_$l.json" "batch$b/targets_$l.json"
      progress "$b" "$st" &
      PROG=$!
      timeout "$((STATE_LIMIT + 300))" $W discover --batch "$b" --state "$st" --workers 8 \
        --time-limit "$STATE_LIMIT" >> /tmp/run.log 2>&1
      kill "$PROG" 2>/dev/null; wait "$PROG" 2>/dev/null
      $W report --batch "$b" > /tmp/report.txt 2>&1
    fi
    send "$OUT/towns_$l.json" "batch$b/towns_$l.json"
    send "$OUT/report.json" "batch$b/report.json"
  done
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
