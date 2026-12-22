#!/usr/bin/env bash
# Mac runners are scarce, so the same files never need them twice. Prints, for GITHUB_OUTPUT:
#   artifact=  the installer's name in CI, with a hash of every file that can change it or its tests
#   run=       a CI run of this repository's own that built, tested and installed exactly those files; empty if none
#   code=      false if there is such a run, or, on a pull request, if none of those files changed since commit $1;
#              unsure is always true. A push needs the run: the commit before it may have failed or been cancelled.
# Not counted: docs, pictures, the license and workflows other than ci.yml.
set -euo pipefail
base="${1:-}"

hash_of() {
  git ls-tree -r "$1" | awk -F '\t' '
    $2 == ".github/workflows/ci.yml" { print; next }
    $2 ~ /^(docs|\.github)\// || $2 ~ /\.(md|png|jpg|jpeg|gif|webp)$/ || $2 == "LICENSE" { next }
    { print }' | shasum -a 256 | cut -c1-32
}

# Runs from forks don't count: anyone can start one. The run's own commit must have these files too, this script and ci.yml
# among them: a branch with another ci.yml could give anything this name.
tested_run() {
  local id ended path sha passed
  for id in $(gh api "repos/$GITHUB_REPOSITORY/actions/artifacts?name=$artifact&per_page=100" --jq '.artifacts[]
      | select((.expired | not) and .workflow_run.head_repository_id == .workflow_run.repository_id) | .workflow_run.id'); do
    read -r ended path sha <<< "$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$id" --jq '"\(.conclusion) \(.path) \(.head_sha)"')"
    [ "$ended $path" = "success .github/workflows/ci.yml" ] || continue
    git cat-file -e "$sha^{commit}" 2>/dev/null && [ "$(hash_of "$sha")" = "$hash" ] || continue
    passed=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$id/jobs?per_page=100" --jq '[.jobs[] | select(.conclusion == "success") | .name
      | select(. == "build" or . == "install (macos-15)" or . == "install (macos-26)")] | unique | length')
    if [ "$passed" = 3 ]; then echo "$id"; return; fi
  done
}

hash=$(hash_of HEAD)
artifact="setup-android-emu-macos-$hash"
run=$(tested_run) || run=""
code=true
if [ "${GITHUB_EVENT_NAME:-}" = workflow_dispatch ]; then
  echo "ci-changes: started by hand, running everything" >&2
elif [ -n "$run" ]; then
  echo "ci-changes: run $run already tested these files" >&2; code=false
elif [ "${GITHUB_EVENT_NAME:-}" = pull_request ] && [ -n "$base" ] && git cat-file -e "$base^{commit}" 2>/dev/null && [ "$(hash_of "$base")" = "$hash" ]; then
  echo "ci-changes: only docs or other workflows changed" >&2; code=false
else
  echo "ci-changes: these files are new, running everything" >&2
fi
printf 'artifact=%s\nrun=%s\ncode=%s\n' "$artifact" "$run" "$code"
