#!/usr/bin/env bash
# Runs the checks of .github/workflows/validate-matrix.yml locally.
# Exit codes: 0 all passed, 1 a check failed, 3 a check could not run.
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.." || exit 3

failed=0
notrun=0
summary=()

note() { # state, name, detail
  summary+=("$1  $2${3:+ ($3)}")
  case "$1" in
    FAIL) failed=1 ;;
    "NOT RUN") notrun=1 ;;
  esac
}

check() { # name, command...
  local name=$1
  shift
  echo "== $name"
  if "$@"; then note PASS "$name"; else note FAIL "$name" "exit $?"; fi
}

# The Windows Store alias can stand in for Python, so test that the interpreter works.
py=
for candidate in python3 python; do
  found=$(command -v "$candidate") || continue
  case "$found" in *WindowsApps*) continue ;; esac
  if "$found" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    py=$found
    break
  fi
done

if [ -z "$py" ]; then
  note "NOT RUN" "script tests, validator and stale guard" "no Python 3.10 or later"
else
  check "scripts compile" "$py" -m compileall -q scripts
  check "unit tests" "$py" -m unittest discover -s tests
  if [ -n "$(git status --porcelain)" ]; then
    note "NOT RUN" "matrix and confidentiality validator" "it reads commits only, and there are uncommitted changes: commit first"
  elif git merge-base origin/main HEAD >/dev/null 2>&1; then
    check "matrix and confidentiality validator" "$py" scripts/validate_bot_pr.py --base-ref origin/main
  else
    note "NOT RUN" "matrix and confidentiality validator" "no common history with origin/main: run git fetch origin main, with --unshallow in a shallow clone"
  fi
  echo "== stale rows (information only)"
  "$py" scripts/stale_guard.py || echo "stale_guard.py exited with $?"
fi

if command -v actionlint >/dev/null 2>&1; then
  check "workflow lint" actionlint
else
  note "NOT RUN" "workflow lint" "actionlint is not installed; CI runs it"
fi

echo
echo "Summary"
printf '  %s\n' "${summary[@]}"
if [ "$failed" -ne 0 ]; then exit 1; fi
if [ "$notrun" -ne 0 ]; then exit 3; fi
exit 0
