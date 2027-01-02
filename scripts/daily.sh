#!/usr/bin/env bash
# The daily check of the banks' pages, as the scheduled workflow runs it.
# НБРМ, ТТК банка and Силк Роуд Банка are read by scripts/local-nbrm.sh.
#
# 1. Dates of confirmed offers, market series and the status files go straight to main.
# 2. Changed, new and removed offers go to one pull request, which a person merges.
set -euo pipefail

BRANCH=data-changes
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

# Every source failing is not a crash: the issues below report it.
python -m mkfin fetch || echo "::warning::No source could be read"
python -m mkfin validate
python -m mkfin build
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  cat out/report.md >>"$GITHUB_STEP_SUMMARY"
fi

if commit "data: daily check $DAY"; then
  git push origin HEAD:main
fi

open_pr=$(gh pr list --head "$BRANCH" --state open --json number --jq '.[0].number // empty')
if [[ -f out/pull_request.md ]]; then
  # The branch is rebuilt from main every day, so the request always shows the full difference.
  git switch --quiet -C "$BRANCH"
  # The time stays as on main, or the two would conflict. scripts/after-merge.sh moves it later.
  python -m mkfin build --accept-changes --stamp keep
  commit "Changes $DAY"
  git push --force origin "$BRANCH"
  if [[ -n "$open_pr" ]]; then
    # "gh pr edit" also asks for classic projects, which GitHub has retired, and can fail on that.
    gh api --silent -X PATCH "repos/{owner}/{repo}/pulls/$open_pr" \
      -f title="Changes $DAY" -F body=@out/pull_request.md
  else
    gh pr create --base main --head "$BRANCH" --title "Changes $DAY" --body-file out/pull_request.md
  fi
  git switch --quiet -
elif [[ -n "$open_pr" ]]; then
  gh pr close "$open_pr" --comment "The sources show the published values again."
fi

python -m mkfin issues
