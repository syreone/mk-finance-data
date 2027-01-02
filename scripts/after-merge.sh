#!/usr/bin/env bash
# Bring the published files up to date after a push to main, as the "After a merge" workflow runs
# it: after-merge.sh <commit of main before the push>
#
# 1. A push that changed data/ or the code, but not v1/: the files are rebuilt from data/, and
#    generated_at moves if the data in v1/ changed.
# 2. A merged review: it has the new v1/ but keeps the published generated_at, because a new one
#    would conflict with every check that is committed to main while the request is open. So the
#    time is set here.
# 3. A push that did both itself, such as the local job's: nothing differs, so nothing is committed.
set -euo pipefail

BEFORE=$1
PUBLISHED=(data v1 schema index.html feed.xml openapi.yaml)

git config user.name "github-actions[bot]"
git config user.email "41898283+github-actions[bot]@users.noreply.github.com"

# Whether the data in v1/ is not what it was before the push, although generated_at is.
time_is_old() {
  ! git diff --quiet "$BEFORE" -- v1 ':!v1/meta.json' ':!v1/schema' &&
    [[ "$(git show "$BEFORE:v1/meta.json" | jq -r .generated_at)" == "$(jq -r .generated_at v1/meta.json)" ]]
}

# A daily check may push in the meantime: then look at main again.
for _ in 1 2 3; do
  git fetch --quiet origin main
  git reset --quiet --keep origin/main
  python -m mkfin build --data-only
  if time_is_old; then
    python -m mkfin build --data-only --stamp new
  fi
  git add -A "${PUBLISHED[@]}"
  if git diff --cached --quiet; then
    echo "the published files are up to date"
    exit 0
  fi
  git commit --quiet -m "data: rebuilt after a merge"
  if git push --quiet origin HEAD:main; then
    exit 0
  fi
  sleep "${RETRY_AFTER:-10}"
done
echo "::error::the published files could not be updated"
exit 1
