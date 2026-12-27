---
name: deploy-watch
description: Use when the user asks to watch a merged PR or MR's production rollout, check whether a deploy is healthy, or monitor a service after merge. Also use when the user says they merged, are merging or deployed something and asks to "keep an eye" on it. Reports early, then only on change.
argument-hint: <service or PR/MR link> [minutes available]
---

# Deploy Watch

Read-only. Never change a cluster or deploy (`kubectl`, `helm`, cloud CLIs, rollbacks), and never push a hotfix without the user's yes.

## Setup

1. Resolve the service name, environment and namespace from the repo's deploy config (Kubernetes manifests, Helm values, Terraform, the CI deploy job), never from the repo name. Confirm that a query returns data for them before watching.
2. Take the time budget from the user's request. Otherwise use 15 minutes.
3. Capture the pre-deploy baseline with the observability tools available in this session (Datadog, Grafana, Prometheus, Sentry, via MCP or CLI): 5xx rate, 401/403 by caller, p95 latency, restarts or unavailable replicas, new error-tracker issues. For auth changes add the token or login grant rate.

## Watch

- CI and deploy pipeline: pick the script from this skill's base directory by `git remote get-url origin`: `scripts/watch-github.sh <full-sha>` for GitHub, `scripts/watch-gitlab.sh <full-sha>` for GitLab. Run it from inside the repo, streamed through Monitor with an explicit deadline up to the time budget (Monitor caps at 30 minutes). Exit codes are listed at the top of each script.
- Rollout: confirm from the deploy system or metrics that the new commit or image is live on every deployment. If no deploy data appears within 5 minutes, say so and stop.
- Scope every query to the service, and check callers too: a regression often shows as 401s in the service calling this one.

## Report

- First report within 60 seconds, even if partial. After that, report only when something changes, or at the end of the budget.
- Three bullets: healthy, degraded, action needed. One link per claim. Human units, no scientific notation.
- On a regression: map errors to lines in the merged diff, state the root cause or label it "hypothesis, unverified", and propose a hotfix.
