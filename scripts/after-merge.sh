#!/usr/bin/env bash
# Move generated_at after a merge that changed published data, as the "After a merge" workflow
# runs it: after-merge.sh <commit of main before the push>
#
# The review branch keeps the published generated_at: a new one would conflict with every check
# that is committed to main while the request is open. So the time is set here, once it is merged.
set -euo pipefail

BEFORE=$1
PUBLISHED=(data v1 schema index.html feed.xml openapi.yaml)

git config user.name "github-actions[bot]"
git config user.email "41898283+github-actions[bot]@users.noreply.github.com"

generated_at() { git show "$1:v1/meta.json" | jq -r .generated_at; }

# A daily check may push in the meantime: then look at main again.
for _ in 1 2 3; do
  git fetch --quiet origin main
  git reset --quiet --keep origin/main
  if git diff --quiet "$BEFORE" HEAD -- v1 ':!v1/meta.json' ':!v1/schema'; then
    echo "no published data changed"
    exit 0
  fi
  if [[ "$(generated_at "$BEFORE")" != "$(generated_at HEAD)" ]]; then
    echo "generated_at has already moved"
    exit 0
  fi
  python -m mkfin build --data-only --stamp new
  git add -A "${PUBLISHED[@]}"
  git commit --quiet -m "data: new generated_at after a merge"
  if git push --quiet origin HEAD:main; then
    exit 0
  fi
  sleep "${RETRY_AFTER:-10}"
done
echo "::error::generated_at could not be updated"
exit 1
