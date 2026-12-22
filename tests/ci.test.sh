#!/usr/bin/env bash
# When does CI need its Mac jobs? tools/ci-changes.sh in a small repository, with a stand-in for GitHub's answers.
set -euo pipefail
script="$(cd "$(dirname "$0")/.." && pwd)/tools/ci-changes.sh"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/bin" "$tmp/repo"; cd "$tmp/repo"
export PATH="$tmp/bin:$PATH" GITHUB_REPOSITORY=o/r GIT_CONFIG_GLOBAL=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset GITHUB_EVENT_NAME
# Artifact "$have" belongs to run 7, which ended as "$ended" with "$jobs" of the three jobs passed; "$fork" and "$expired" as named.
cat > "$tmp/bin/gh" <<'G'
#!/usr/bin/env bash
[ "$have" != down ] || exit 1
case "$2" in
  */artifacts\?name="$have"\&*) json="{\"artifacts\":[{\"expired\":$expired,\"workflow_run\":{\"id\":7,\"repository_id\":1,\"head_repository_id\":$fork}}]}" ;;
  */artifacts*) json='{"artifacts":[]}' ;;
  */runs/7) json="{\"conclusion\":\"$ended\",\"path\":\"$path\"}" ;;
  */runs/7/jobs*) json="{\"jobs\":[{\"name\":\"build\",\"conclusion\":\"success\"},{\"name\":\"install (macos-15)\",\"conclusion\":\"success\"},{\"name\":\"install (macos-26)\",\"conclusion\":\"$last\"}]}" ;;
esac
jq -r "$4" <<< "$json"
G
chmod +x "$tmp/bin/gh"
commit() { git add -A && git commit -q -m x && git rev-parse HEAD; }
fresh() { export have=none ended=success path=.github/workflows/ci.yml last=success fork=1 expired=false; }
value() { bash "$script" "${2:-}" 2>/dev/null | sed -n "s/^$1=//p"; }
is() { [ "$2" = "$3" ] || { echo "FAIL $1: got '$2', expected '$3'"; exit 1; }; }

git init -q; mkdir -p src docs .github/workflows; echo a > src/a; echo a > README.md; echo a > .github/workflows/ci.yml; echo a > .github/workflows/codeql.yml
first=$(commit); fresh
is "new files" "$(value code)" true
is "unknown base" "$(value code 1234567890123456789012345678901234567890)" true
name=$(value artifact)
echo b > README.md; echo b > docs/x; echo b > .github/workflows/codeql.yml; second=$(commit)
is "docs and other workflows" "$(value code "$first")" false
is "docs don't change the name" "$(value artifact)" "$name"
have=$name
is "tested before" "$(value run) $(value code)" "7 false"
is "started by hand" "$(GITHUB_EVENT_NAME=workflow_dispatch value code)" true
fork=2;                    is "from a fork" "$(value run) $(value code)" " true"; fresh; have=$name
expired=true;              is "installer expired" "$(value run) $(value code)" " true"; fresh; have=$name
ended=failure;             is "failed run" "$(value run) $(value code)" " true"; fresh; have=$name
last=skipped;              is "a job was skipped" "$(value run) $(value code)" " true"; fresh; have=$name
path=.github/workflows/x;  is "another workflow" "$(value run) $(value code)" " true"; fresh
have=down;                 is "GitHub doesn't answer" "$(value run) $(value code)" " true"; fresh; have=$name
echo b > src/a; third=$(commit);                     is "code changed" "$(value run) $(value code "$second")" " true"
git mv src/a src/b; fourth=$(commit);                is "file renamed" "$(value code "$third")" true
chmod +x src/b; fifth=$(commit);                     is "file mode" "$(value code "$fourth")" true
echo b > .github/workflows/ci.yml; commit > /dev/null; is "ci.yml changed" "$(value code "$fifth")" true
echo "all passed"
