#!/bin/sh
# Reads one state of a batch (2 to 5) inside the container: find websites for places without one, then discover
# every place, sending the state's file to the Worker as it goes. run_batch.sh starts PARALLEL of these at once.
# Usage: run_state.sh <batch> <state>
set -u
cd /app/projects/351watch/crawler
. /app/common.sh
b=$1; st=$2
l=$(lower "$st")
OUT=../data/test/batch$b
W="python3 experiments/state_wave.py"
export DISCOVER_SAMPLE_DIR=/tmp/samples/batch$b   # open-vendor pages we could not read, for building readers
fetch "batch$b/towns_$l.json" "$OUT/towns_$l.json" || true
log "batch $b: websites and discover $st"
fetch "batch$b/targets_$l.json" "$OUT/targets_$l.json" || true
# resolve saves as it goes and stops itself at RESOLVE_LIMIT; rows it didn't reach are tried on a restart
timeout "$((RESOLVE_LIMIT + 300))" $W resolve --batch "$b" --state "$st" --workers 16 \
  --time-limit "$RESOLVE_LIMIT" > "/tmp/state_$l.log" 2>&1
cat "/tmp/state_$l.log" >> /tmp/run.log
send "$OUT/targets_$l.json" "batch$b/targets_$l.json"
progress "$b" "$st" &
PROG=$!
timeout "$((STATE_LIMIT + 300))" $W discover --batch "$b" --state "$st" --workers 8 \
  --time-limit "$STATE_LIMIT" > "/tmp/state_$l.log" 2>&1
cat "/tmp/state_$l.log" >> /tmp/run.log
kill "$PROG" 2>/dev/null; wait "$PROG" 2>/dev/null
send "$OUT/towns_$l.json" "batch$b/towns_$l.json"
report "$b"
log "batch $b: $st finished"
