#!/usr/bin/env bash
# The daily check of НБРМ, ТТК банка and Силк Роуд Банка, run from the maintainer's computer by a
# systemd user timer: their servers do not answer GitHub's.
#
# Reads only the sources with runs_on "local", rebuilds the published files and pushes them to
# main. Changed, new and removed offers are not published: they wait in out/report.md for
# "make accept".
set -euo pipefail
cd "$(dirname "$0")/.."

LOG="$HOME/.local/state/mk-finance-data/local-nbrm.log"
PUBLISHED=(data v1 schema index.html feed.xml openapi.yaml)
IDENTITY=(-c user.name=syreone -c user.email=211999898+syreone@users.noreply.github.com)
PYTHON=.venv/bin/python
export GIT_TERMINAL_PROMPT=0

mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1

say() { echo "$(date '+%F %T') $*"; }
stop() {
  say "stopped: $*"
  exit 1
}

exec 9>"$(dirname "$LOG")/lock"
flock -n 9 || exit 0

# Right after login the network may need a moment.
online() { git ls-remote --quiet --exit-code origin main >/dev/null 2>&1; }
for wait in 0 15 30 60 120; do
  sleep "$wait"
  if online; then break; fi
  if [[ $wait == 120 ]]; then exit 0; fi
done

[[ "$(git branch --show-current)" == main ]] || stop "the repository is not on main"
[[ -z "$(git status --porcelain --untracked-files=no)" ]] || stop "there are uncommitted changes"

update() {
  git pull --quiet --ff-only origin main || return 1
  # Never push somebody's unfinished work along with the data.
  [[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] || return 1
}

publish() {
  update || return 1
  $PYTHON -m mkfin validate && $PYTHON -m mkfin build || return 1
  git add -A "${PUBLISHED[@]}" || return 1
  if git diff --cached --quiet; then
    say "nothing changed"
    return 0
  fi
  git "${IDENTITY[@]}" commit --quiet -m "data: НБРМ update $(date +%F)" || return 1
  if git push --quiet origin HEAD:main; then
    say "pushed $(git rev-parse --short HEAD)"
    return 0
  fi
  git reset --quiet --keep HEAD~1 # take back only the commit made above
  return 1
}

say "started"
update || stop "main could not be fast-forwarded, or has commits that are not pushed"
$PYTHON -m mkfin fetch --only local || say "no local source could be read"

# The daily workflow may push in the meantime. What was read is kept, so nobody is asked again.
for _ in 1 2 3; do
  if publish; then exit 0; fi
  git restore --staged --worktree -- "${PUBLISHED[@]}"
  sleep 20
done
stop "the update could not be published"
