#!/bin/sh
# Runs every end-to-end scenario (m*.mjs) against the running stack, in order, inside the Playwright image.
# Usage: see "E2E suite" in the root CLAUDE.md. Optional arguments: scenario names to run (e.g. m09-ui.mjs).
# Prints one summary line per scenario; on failure, the scenario's last lines. Exit code 1 if any failed.
# Registration is rate limited to 10 per minute per IP and every scenario registers 2-3 users from this one
# container, so scenarios start SPACING seconds apart (default 30).
set -u
cd /tmp || exit 1
cp /e2e/*.mjs /tmp/
npm i --silent --no-audit --no-fund playwright@1.49.0 axe-core || exit 1

if [ "$#" -gt 0 ]; then scenarios="$*"; else scenarios=$(cd /tmp && ls m*.mjs); fi
failed=0
first=1
for name in $scenarios; do
  [ "$first" -eq 1 ] || sleep "${SPACING:-30}"
  first=0
  start=$(date +%s)
  node "/tmp/$name" > "/tmp/$name.log" 2>&1
  code=$?
  checks=$(grep -c '^ok - ' "/tmp/$name.log")
  echo "$name: exit=$code checks=$checks time=$(( $(date +%s) - start ))s"
  if [ "$code" -ne 0 ]; then
    failed=1
    tail -n 8 "/tmp/$name.log"
  fi
done
exit $failed
