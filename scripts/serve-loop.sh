#!/usr/bin/env bash
# serve-loop.sh — supervised Imager (this box has no init; a live parent loop
# is the proven-surviving topology — orphaned processes get killed here).
# Layers: this loop respawns the server (~3s); cron re-runs the ensure script
# (<=5 min); /etc/profile.d bootstrap covers logins.
# `.no-serve` in the repo root = maintenance flag honoured by every layer
# (the ui test tier raises it so the watchdog never fights the test server).
cd "$(dirname "${BASH_SOURCE[0]}")/.." || exit 1
PORT=8124
while true; do
  if [ -f .no-serve ]; then
    echo "$(date '+%F %T') serve-loop: .no-serve present, exiting" >> imager.log
    exit 0
  fi
  # adopt an existing listener instead of double-launching
  if ss -tln 2>/dev/null | grep -q ":$PORT "; then
    echo "$(date '+%F %T') serve-loop: $PORT already served; waiting" >> imager.log
    sleep 10
    continue
  fi
  # module launch: argv carries no "run.py" (cross-project pattern-kill immunity)
  .venv/bin/python -m imager >> imager.log 2>&1
  echo "$(date '+%F %T') serve-loop: server exited rc=$?; restarting in 3s" >> imager.log
  sleep 3
done
