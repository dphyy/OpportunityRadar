#!/usr/bin/env bash
# Surface only fixed milestones, never the temporary URL or provider output.
set -eu
log="$RUNNER_TEMP/app-session.log"
pidfile="$RUNNER_TEMP/app-session.pid"
if [[ "$1" == stop && ! -s "$pidfile" ]]; then exit 0; fi
pid=$(cat "$pidfile")
[[ "$pid" =~ ^[1-9][0-9]+$ ]]
running() {
  [[ -r "/proc/$pid/cmdline" ]] && grep -aqF 'scripts.pilot_miniapp' "/proc/$pid/cmdline"
}
case "$1" in
  ready) marker="Waiting for /app" ;;
  button) marker="Private Mini App button confirmed." ;;
  feed) marker="Authenticated feed loaded." ;;
  finished) marker="Retired this session's Telegram button." ;;
  stop)
    if running; then kill -TERM "$pid"; fi
    exit 0 ;;
  *) exit 1 ;;
esac
while running; do
  if grep -qF "$marker" "$log"; then exit 0; fi
  sleep 3
done
if grep -qF "$marker" "$log"; then exit 0; fi
# Only the parent process writes this file. Its child logs are kept separate.
grep -E '^(The temporary HTTPS|Mini App failed during|Mini App process|The private Mini App|Private Mini App test stopped|Public HTTPS or|Telegram |No recent private|Resolve earlier|Could not verify|The profile or session|Mini App test host)' "$log" || true
echo "The private trial ended before this step finished."
exit 1
