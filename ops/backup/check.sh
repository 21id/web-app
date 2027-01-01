#!/usr/bin/env bash
# Alerts when the last complete backup is too old. Run by 21id-backup-check.timer.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_config
last=$(cut -d' ' -f1 "$STATE_DIR/last-success" 2>/dev/null || echo 0)
hours=$((($(date +%s) - last) / 3600))
if ((last == 0)); then
  alert 'there is no complete backup yet'
  exit 1
elif ((hours >= MAX_AGE_HOURS)); then
  alert "the last complete backup is $hours hours old"
  exit 1
fi
log "the last complete backup is $hours hours old"
