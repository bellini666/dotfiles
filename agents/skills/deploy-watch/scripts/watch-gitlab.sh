#!/usr/bin/env bash
# Watch the GitLab pipeline for a full SHA, from inside the repo. One line per state change.
# Exit: 0 success, 1 failed, 2 canceled, 3 no pipeline appeared, 4 waiting on a manual job, 5 API unreachable,
# 6 skipped with no jobs run, 7 still running at the limit.
set -u

sha="${1:?usage: watch-gitlab.sh <full-sha> [poll-seconds]}"
poll="${2:-15}"
wait_limit="${WATCH_PIPELINE_WAIT:-300}"
error_limit=20
run_limit=3600

started=$(date +%s)
last=""
errors=0

while :; do
  if ! response=$(glab api "projects/:id/pipelines?sha=${sha}&per_page=1" 2>/dev/null) ||
    ! row=$(printf '%s' "$response" | jq -er 'if length > 0 then "\(.[0].id) \(.[0].status) \(.[0].web_url)" else "none" end' 2>/dev/null); then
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

  if [ "$row" = "none" ]; then
    [ "$last" != "none" ] && echo "no pipeline yet for ${sha}"
    last="none"
    if [ $(($(date +%s) - started)) -ge "$wait_limit" ]; then
      echo "no pipeline after ${wait_limit}s"
      exit 3
    fi
    sleep "$poll"
    continue
  fi

  read -r id status url <<<"$row"
  if [ "$status" != "$last" ]; then
    echo "pipeline ${id}: ${status} ${url}"
    last="$status"
  fi

  case "$status" in
  success) exit 0 ;;
  skipped) exit 6 ;;
  manual) exit 4 ;;
  canceled) exit 2 ;;
  failed)
    glab api "projects/:id/pipelines/${id}/jobs?scope[]=failed&per_page=50" 2>/dev/null |
      jq -r '.[] | "failed job \(.id): \(.stage)/\(.name) \(.web_url)"' 2>/dev/null
    exit 1
    ;;
  esac

  if [ $(($(date +%s) - started)) -ge "$run_limit" ]; then
    echo "pipeline ${id} still ${status} after ${run_limit}s"
    exit 7
  fi
  sleep "$poll"
done
