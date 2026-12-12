# Shared by run_batch.sh and run_state.sh (sourced, never run on its own): where results go, and the helpers
# that send and fetch them. Several states can run at once (PARALLEL), so the batch report is written under a lock.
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
report() {  # report <batch>: rebuild the batch report from every state's file and send it, one state at a time
  ( flock 9
    python3 experiments/state_wave.py report --batch "$1" > "/tmp/report_$1.txt" 2>&1 \
      && send "../data/test/batch$1/report.json" "batch$1/report.json" ) 9> /tmp/report.lock
}
progress() {  # progress <batch> <state>
  while sleep "$PROGRESS_EVERY"; do
    pl=$(lower "$2")
    send "../data/test/batch$1/towns_$pl.json" "batch$1/towns_$pl.json"
    report "$1"
    log "batch $1: $2 progress sent"
  done
}
