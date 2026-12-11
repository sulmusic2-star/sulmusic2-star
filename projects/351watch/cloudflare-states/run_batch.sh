#!/bin/sh
# Runs inside the container: discover every batch-1 place, crawl the ones that can be read, write the report,
# and send the results to the Worker, which stores them in R2 under states/<RUN_ID>/. No alerts are sent:
# the crawl writes files only, into data/test/batch1/.
set -u
cd /app/projects/351watch/crawler
# the Worker's results address is served by Cloudflare's container certificate; trust it beside the usual ones
cat /etc/ssl/certs/ca-certificates.crt /etc/cloudflare/certs/cloudflare-containers-ca.crt > /tmp/ca.pem 2>/dev/null \
  || cp /etc/ssl/certs/ca-certificates.crt /tmp/ca.pem
OUT=../data/test/batch1
RESULTS="https://results.state-reader.internal"
send() {  # send <file> <name>
  [ -f "$1" ] && curl -sS --cacert /tmp/ca.pem -X PUT --data-binary "@$1" "$RESULTS/$2" > /dev/null || true
}
log() { echo "$(date -u +%FT%TZ) $*" | tee -a /tmp/run.log; send /tmp/run.log run.log; }

log "start ${RUN_ID:-run} states ${STATES}"
python3 experiments/batch1_wave.py targets >> /tmp/run.log 2>&1
for st in $(echo "$STATES" | tr ',' ' '); do
  log "discover $st"
  python3 experiments/batch1_wave.py discover --state "$st" --workers 8 >> /tmp/run.log 2>&1
  lower=$(echo "$st" | tr 'A-Z' 'a-z')
  send "$OUT/towns_$lower.json" "towns_$lower.json"
  python3 experiments/batch1_wave.py report > /tmp/report.txt 2>&1
  send "$OUT/report.json" report.json
done
log "crawl"
python3 experiments/batch1_wave.py crawl --label "${RUN_ID:-run}" --workers 8 >> /tmp/run.log 2>&1
python3 experiments/batch1_wave.py report > /tmp/report.txt 2>&1
for f in report.json hits_batch1.json; do send "$OUT/$f" "$f"; done
for f in "$OUT"/state/runs/*.json; do send "$f" "runs/$(basename "$f")"; done
log "done"
send /tmp/report.txt report.txt
