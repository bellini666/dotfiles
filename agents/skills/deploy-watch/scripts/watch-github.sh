#!/usr/bin/env bash
# Watch GitHub check runs and commit statuses for a full SHA, from inside the repo. One line per state change.
# Exit: 0 success, 1 failed, 2 canceled, 3 no checks appeared, 4 waiting on an approval, 5 API unreachable,
# 6 skipped with no jobs run, 7 still running at the limit.
# shortcut: GitHub has no pipeline object, so a check that registers after all others finished is missed.
set -u

sha="${1:?usage: watch-github.sh <full-sha> [poll-seconds]}"
poll="${2:-15}"
wait_limit="${WATCH_PIPELINE_WAIT:-300}"
error_limit=20
run_limit=3600
url=""

started=$(date +%s)
last=""
errors=0

while :; do
  if ! runs=$(gh api "repos/{owner}/{repo}/commits/${sha}/check-runs?per_page=100" 2>/dev/null) ||
    ! statuses=$(gh api "repos/{owner}/{repo}/commits/${sha}/status" 2>/dev/null) ||
    ! status=$(jq -enr --argjson r "$runs" --argjson s "$statuses" '
      ($r.check_runs) as $c | ($s.statuses) as $st |
      if ($c | length) + ($st | length) == 0 then "none"
      elif any(([$c[].conclusion] + [$st[].state])[]; . == "failure" or . == "error" or . == "timed_out" or . == "startup_failure") then "failed"
      elif any($c[]; .conclusion == "action_required" or .status == "waiting") then "manual"
      elif any($c[]; .status != "completed") or any($st[]; .state == "pending") then "running"
      elif any($c[]; .conclusion == "cancelled") then "canceled"
      elif ($st | length) == 0 and all($c[]; .conclusion == "skipped") then "skipped"
      else "success" end' 2>/dev/null); then
    errors=$((errors + 1))
    [ "$errors" -eq 1 ] && echo "api error, retrying"
    if [ "$errors" -ge "$error_limit" ]; then
      echo "api unreachable after ${errors} attempts"
      exit 5
    fi
    sleep "$poll"
    continue
  fi
  errors=0
  [ -z "$url" ] && url="$(jq -r .repository.html_url <<<"$statuses")/commit/${sha}/checks"

  if [ "$status" = "none" ]; then
    [ "$last" != "none" ] && echo "no checks yet for ${sha}"
    last="none"
    if [ $(($(date +%s) - started)) -ge "$wait_limit" ]; then
      echo "no checks after ${wait_limit}s"
      exit 3
    fi
    sleep "$poll"
    continue
  fi

  if [ "$status" != "$last" ]; then
    echo "checks: ${status} ${url}"
    last="$status"
  fi

  case "$status" in
  success) exit 0 ;;
  skipped) exit 6 ;;
  manual) exit 4 ;;
  canceled) exit 2 ;;
  failed)
    jq -r '.check_runs[] | select(.conclusion == "failure" or .conclusion == "timed_out" or .conclusion == "startup_failure")
        | "failed check \(.id): \(.name) \(.html_url)"' <<<"$runs"
    jq -r '.statuses[] | select(.state == "failure" or .state == "error") | "failed status: \(.context) \(.target_url)"' <<<"$statuses"
    exit 1
    ;;
  esac

  if [ $(($(date +%s) - started)) -ge "$run_limit" ]; then
    echo "checks still ${status} after ${run_limit}s"
    exit 7
  fi
  sleep "$poll"
done
