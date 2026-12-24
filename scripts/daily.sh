#!/usr/bin/env bash
# The daily check, as the scheduled workflow runs it.
#
# 1. Dates of confirmed offers, market series and the status files go straight to main.
# 2. Changed, new and removed offers go to one pull request, which a person merges.
set -euo pipefail

BRANCH=data-changes
CHECK_BRANCH=daily-check
CHECKS=(test.yml security.yml)
DAY=$(date -u +%F)
PUBLISHED=(data v1 schema index.html feed.xml openapi.yaml)

git config user.name "github-actions[bot]"
git config user.email "41898283+github-actions[bot]@users.noreply.github.com"

commit() {
  git add -A "${PUBLISHED[@]}"
  if git diff --cached --quiet; then
    return 1
  fi
  git commit --quiet -m "$1"
}

# The ruleset for main wants green checks on a commit before it lands, and GitHub starts no
# workflow for a push made with the job's own token. So the job starts the checks itself.
start_checks() {
  for workflow in "${CHECKS[@]}"; do
    gh workflow run "$workflow" --ref "$1"
  done
}

wait_for_checks() {
  local runs
  for _ in $(seq 60); do
    sleep 10
    runs=$(gh run list --commit "$1" --event workflow_dispatch --json status,conclusion)
    if jq -e --argjson n "${#CHECKS[@]}" \
      'length >= $n and all(.status == "completed")' <<<"$runs" >/dev/null; then
      jq -e 'all(.conclusion == "success")' <<<"$runs" >/dev/null
      return
    fi
  done
  return 1
}

push_to_main() {
  local sha
  sha=$(git rev-parse HEAD)
  git push --force origin "HEAD:refs/heads/$CHECK_BRANCH"
  trap 'git push --quiet origin --delete "$CHECK_BRANCH"' EXIT
  start_checks "$CHECK_BRANCH"
  if ! wait_for_checks "$sha"; then
    echo "::error::The checks did not pass on $sha, so main was left as it was"
    return 1
  fi
  git push origin "$sha:refs/heads/main"
}

# Every source failing is not a crash: the issues below report it.
python -m mkfin fetch || echo "::warning::No source could be read"
python -m mkfin validate
python -m mkfin build
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  cat out/report.md >>"$GITHUB_STEP_SUMMARY"
fi

if commit "data: daily check $DAY"; then
  push_to_main
fi

open_pr=$(gh pr list --head "$BRANCH" --state open --json number --jq '.[0].number // empty')
if [[ -f out/pull_request.md ]]; then
  # The branch is rebuilt from main every day, so the request always shows the full difference.
  git switch --quiet -C "$BRANCH"
  python -m mkfin build --accept-changes
  commit "Changes $DAY"
  git push --force origin "$BRANCH"
  if [[ -n "$open_pr" ]]; then
    # "gh pr edit" also asks for classic projects, which GitHub has retired, and can fail on that.
    gh api --silent -X PATCH "repos/{owner}/{repo}/pulls/$open_pr" \
      -f title="Changes $DAY" -F body=@out/pull_request.md
  else
    gh pr create --base main --head "$BRANCH" --title "Changes $DAY" --body-file out/pull_request.md
  fi
  start_checks "$BRANCH"
  git switch --quiet -
elif [[ -n "$open_pr" ]]; then
  gh pr close "$open_pr" --comment "The sources show the published values again."
fi

python -m mkfin issues
