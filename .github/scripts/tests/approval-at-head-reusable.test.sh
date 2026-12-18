#!/usr/bin/env bash
# approval-at-head-reusable.test.sh -- .github#77 (TM-MQ1219 N1, N2, M1, M3, SM-08, SM-11, SM-13)
#
# Tests .github/workflows/approval-at-head-reusable.yml in two ways:
#   1. STATIC shape of the file (one job, no needs/if, permissions, judge pin, timeout,
#      inputs optional, no inputs on the merge_group path). Each rule is run against the
#      real file (must pass) and against a deliberately broken copy (must fail), so a
#      check that cannot go red cannot pass.
#   2. DYNAMIC: the route, prpath, parse and verify blocks are CUT OUT of the real file
#      (between "# <name>-begin" and "# <name>-end") and run, the verify block with a stub
#      gh. The shipped code is what is tested, not a copy.
# Stubs prove the decision path, not the live merge_group event: the real proof is the
# fleet-chezmoi pilot (fc#2895).
#
# Exit 0 all passed, 1 a check failed, 2 COULD NOT MEASURE.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
WF="${REUSABLE_UNDER_TEST:-$ROOT/.github/workflows/approval-at-head-reusable.yml}"
[ -f "$WF" ] || { echo "COULD NOT MEASURE: $WF not found" >&2; exit 2; }
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
FAILS=0
ASSERTIONS=0

check() {
  ASSERTIONS=$((ASSERTIONS + 1))
  if [ "$2" = "$3" ]; then
    echo "ok $1"
  else
    echo "FAIL $1"
    echo "  actual:   $2"
    echo "  expected: $3"
    FAILS=$((FAILS + 1))
  fi
}

# ---------- 1. static shape ----------
PERMS=$'contents: read\npull-requests: read\nactions: read'

# static_check <file>: prints the first broken rule and returns 1, else returns 0.
static_check() {
  local f="$1" n top job
  n=$(awk '/^jobs:/{j=1; next} j && /^  [A-Za-z0-9_-]+:[[:space:]]*$/{c++} END{print c+0}' "$f")
  [ "$n" = "1" ] || { echo "N1 jobs=$n, want exactly 1"; return 1; }
  awk '/^jobs:/{j=1; next} j && /^  gate:[[:space:]]*$/{f=1} END{exit !f}' "$f" || { echo "N1 the one job is not gate"; return 1; }
  if grep -Eq '^    (needs|if):' "$f"; then echo "N1 gate has a job-level needs or if"; return 1; fi
  top=$(awk '/^permissions:/{p=1; next} p && /^  [a-z-]+:/{sub(/^  /,""); print; next} p{exit}' "$f")
  [ "$top" = "$PERMS" ] || { echo "M1 workflow permissions differ"; return 1; }
  job=$(awk '/^    permissions:/{p=1; next} p && /^      [a-z-]+:/{sub(/^      /,""); print; next} p{exit}' "$f")
  [ "$job" = "$PERMS" ] || { echo "M1 gate permissions differ"; return 1; }
  [ "$(grep -cE '^[[:space:]]+(- )?uses:' "$f")" = "1" ] || { echo "M1 not exactly one uses:"; return 1; }
  grep -Eq '^[[:space:]]+uses: skyphusion-labs/\.github/\.github/actions/approval-at-head@[0-9a-f]{40}( |$)' "$f" || { echo "M1 judge uses: is not a 40 hex pin"; return 1; }
  grep -Eq '^    timeout-minutes: 5$' "$f" || { echo "M3 gate timeout-minutes is not 5"; return 1; }
  if grep -Eq 'required: true' "$f"; then echo "N2 an input is required: true"; return 1; fi
  if awk '/id: parse/{r=1} /# Exit 0 PASS/{r=0} r' "$f" | grep -q 'inputs\.'; then echo "N2 the merge_group path reads an input"; return 1; fi
  grep -q 'github.event.merge_group.head_ref' "$f" || { echo "N2 head_ref is not read from the event"; return 1; }
  grep -Eq '^          HEAD_REF: \$\{\{ github\.event\.merge_group\.head_ref \}\}$' "$f" || { echo "SM-08 head_ref does not enter through env"; return 1; }
  if grep -E '^\s+run:|^\s+#' "$f" >/dev/null && awk '/^        run: \|/{r=1; next} /^      - /{r=0} r' "$f" | grep -q '\${{'; then echo "SM-08 an expression inside run:"; return 1; fi
  return 0
}

# mutate <name> <old> <new>: write a broken copy; the edit must have LOADED.
mutate() {
  python3 -I - "$WF" "$T/$1.yml" "$2" "$3" <<'PY' || { echo "COULD NOT MEASURE: mutation $1 did not apply" >&2; exit 2; }
import sys
src, dst, old, new = sys.argv[1:5]
old = old.encode().decode("unicode_escape"); new = new.encode().decode("unicode_escape")
s = open(src, encoding="utf-8").read()
if old not in s:
    sys.exit(1)
open(dst, "w", encoding="utf-8").write(s.replace(old, new))
PY
}

out=$(static_check "$WF"); check "the real file passes every static rule${out:+ ($out)}" "$?" "0"

red() { # red <label> <old> <new> <rule prefix>
  mutate "$1" "$2" "$3"
  local out rc
  out=$(static_check "$T/$1.yml"); rc=$?
  check "$1: red" "$rc" "1"
  check "$1: red for the right rule" "${out%% *}" "$4"
}
red "a second job" '\n      - name: route by event' '\n  extra:\n    runs-on: ubuntu-latest\n    steps:\n      - run: true\n      - name: route by event' N1
red "gate with needs" '    name: gate\n' '    name: gate\n    needs: other\n' N1
red "gate with a job-level if" '    name: gate\n' '    name: gate\n    if: always()\n' N1
red "pull-requests write" 'pull-requests: read' 'pull-requests: write' M1
red "actions permission dropped" '      actions: read\n    steps:' '    steps:' M1
red "workflow permissions dropped" 'permissions:\n  contents: read\n  pull-requests: read\n  actions: read\n\njobs:' 'jobs:' M1
red "judge on a branch" 'approval-at-head@e4223a9c244ee772957f792fe513faf8d623e4d2' 'approval-at-head@main' M1
red "judge pin 39 hex" 'approval-at-head@e4223a9c244ee772957f792fe513faf8d623e4d2' 'approval-at-head@e4223a9c244ee772957f792fe513faf8d623e4d' M1
red "timeout changed" 'timeout-minutes: 5' 'timeout-minutes: 60' M3
red "an input required" 'required: false\n        type: number' 'required: true\n        type: number' N2
red "merge_group path reads an input" '          PR: ${{ steps.parse.outputs.pr }}' '          PR: ${{ inputs.pr_number }}' N2
red "head_ref through an expression in run" '          HEAD_REF: ${{ github.event.merge_group.head_ref }}' '          X: ${{ github.event.merge_group.head_ref }}' SM-08

# ---------- 2. dynamic: the real blocks ----------
extract() { # extract <name> <needle>
  awk -v b="# $1-begin" -v e="# $1-end" 'index($0, b){f=1; next} index($0, e){f=0} f' "$WF" | sed 's/^          //' >"$T/$1.sh"
  if ! grep -q "$2" "$T/$1.sh"; then
    echo "COULD NOT MEASURE: the $1 block was not found in $WF" >&2
    exit 2
  fi
}
extract route 'EVENT_NAME'
extract prpath 'E_INPUT_SHA'
extract parse BASH_REMATCH
extract verify 'gh api'

mkdir -p "$T/bin"
cat >"$T/bin/gh" <<'STUB'
#!/usr/bin/env bash
echo "$2" >>"$STUB_CALLS"
case "$2" in
  repos/*/pulls/*)
    [ -z "${STUB_PULL_FAIL:-}" ] || exit 1
    printf '%s\n' "$STUB_PULL"
    ;;
  *) exit 2 ;;
esac
STUB
chmod +x "$T/bin/gh"

MAIN=956687f0123456789abcdef0123456789abcdef0   # what a live queue ref carries: main, not the PR head
HEAD=c0ed21d90123456789abcdef0123456789abcdef  # a PR head
OTHER=1111111123456789abcdef0123456789abcdef01
GOOD="refs/heads/gh-readonly-queue/main/pr-1067-$MAIN"
MARK=ZZSECRETREFZZ

# route <event>: sets RC, PATH_OUT.
route() {
  : >"$T/out"
  EVENT_NAME="$1" GITHUB_OUTPUT="$T/out" bash "$T/route.sh" >"$T/log" 2>&1
  RC=$?
  PATH_OUT=$(sed -n 's/^path=//p' "$T/out")
}
route pull_request; check "event pull_request routes" "$RC:$PATH_OUT" "0:pull_request"
route merge_group; check "event merge_group routes" "$RC:$PATH_OUT" "0:merge_group"
for ev in push workflow_dispatch pull_request_target schedule merge_group_x "" "pull_request merge_group"; do
  route "$ev"
  check "an unknown event [$ev] is refused" "$RC" "1"
  check "an unknown event [$ev] writes no path" "$PATH_OUT" ""
  check "an unknown event [$ev] reports E_EVENT" "$(grep -c 'E_EVENT' "$T/log")" "1"
done

# parse <ref>: sets RC, PR.
parse() {
  : >"$T/out"
  HEAD_REF="$1" GITHUB_OUTPUT="$T/out" bash "$T/parse.sh" >"$T/log" 2>&1
  RC=$?
  PR=$(sed -n 's/^pr=//p' "$T/out")
}
parse "$GOOD"; check "the live ref shape parses to N" "$RC:$PR" "0:1067"
check "the parse block outputs no sha" "$(grep -c '^sha=' "$T/out")" "0"
parse "refs/heads/gh-readonly-queue/release/1.x/pr-7-$MAIN"; check "a base with a slash parses" "$RC:$PR" "0:7"
parse "refs/heads/gh-readonly-queue/main/pr-999999999-$MAIN"; check "nine digits parse" "$RC:$PR" "0:999999999"

refuse_ref() {
  parse "$2"
  check "$1: refused" "$RC" "1"
  check "$1: writes no output" "$(wc -c <"$T/out" | tr -d ' ')" "0"
  check "$1: reports E_REF" "$(grep -c 'E_REF' "$T/log")" "1"
}
refuse_ref "an empty ref" ""
refuse_ref "a plain branch" "refs/heads/main"
refuse_ref "a ref without a number" "refs/heads/gh-readonly-queue/main/pr--$MAIN"
refuse_ref "a non-numeric number" "refs/heads/gh-readonly-queue/main/pr-abc-$MAIN"
refuse_ref "number zero" "refs/heads/gh-readonly-queue/main/pr-0-$MAIN"
refuse_ref "a leading zero" "refs/heads/gh-readonly-queue/main/pr-01-$MAIN"
refuse_ref "ten digits" "refs/heads/gh-readonly-queue/main/pr-1234567890-$MAIN"
refuse_ref "39 hex" "refs/heads/gh-readonly-queue/main/pr-1-${MAIN%?}"
refuse_ref "41 hex" "refs/heads/gh-readonly-queue/main/pr-1-${MAIN}0"
refuse_ref "upper case hex" "refs/heads/gh-readonly-queue/main/pr-1-$(printf '%s' "$MAIN" | tr 'a-f' 'A-F')"
refuse_ref "text after the sha" "refs/heads/gh-readonly-queue/main/pr-1-$MAIN-x"
refuse_ref "a command after the sha" "refs/heads/gh-readonly-queue/main/pr-1-$MAIN; echo pwned"
refuse_ref "a newline then a forged line" "refs/heads/gh-readonly-queue/main/pr-1-$MAIN
pr=999"
refuse_ref "a missing base" "refs/heads/gh-readonly-queue/pr-1-$MAIN"
refuse_ref "a wrong queue name" "refs/heads/gh-readonly-queue-x/main/pr-1-$MAIN"
refuse_ref "no refs/heads prefix" "gh-readonly-queue/main/pr-1-$MAIN"
refuse_ref "a pull ref" "refs/pull/1/merge"

# SM-11: a refusal never echoes the ref.
parse "refs/heads/$MARK/pr-x"
check "a refusal does not echo the ref" "$(grep -c "$MARK" "$T/log")" "0"
parse "refs/heads/gh-readonly-queue/$MARK/pr-01-$MAIN"
check "a refusal does not echo a ref with a marker in the base" "$(grep -c "$MARK" "$T/log")" "0"

# verify <pull> [VAR=value ...]: sets RC, SHA_OUT, CALLS.
verify() {
  local pull="$1"
  shift
  : >"$T/out"; : >"$T/calls"
  env PATH="$T/bin:$PATH" GH_TOKEN=x REPO=skyphusion-labs/pilot PR=1067 \
    STUB_PULL="$pull" STUB_CALLS="$T/calls" GITHUB_OUTPUT="$T/out" "$@" \
    bash "$T/verify.sh" >"$T/log" 2>&1
  RC=$?
  SHA_OUT=$(sed -n 's/^sha=//p' "$T/out")
  CALLS=$(tr '\n' ' ' <"$T/calls")
}
verify "open $HEAD"
check "an open PR passes" "$RC" "0"
check "the judged sha is the PR head from the API" "$SHA_OUT" "$HEAD"
check "the judged sha is not the sha in the queue ref" "$([ "$SHA_OUT" = "$MAIN" ] && echo same || echo different)" "different"
check "only the PR is read" "$CALLS" "repos/skyphusion-labs/pilot/pulls/1067 "
# inputs are not read on this path: another PR named in the environment changes nothing.
verify "open $HEAD" IN_PR=2 IN_SHA="$OTHER" PR_NUMBER=2 MG_SHA="$OTHER"
check "merge_group with inputs for another PR still judges N" "$RC:$SHA_OUT:$CALLS" "0:$HEAD:repos/skyphusion-labs/pilot/pulls/1067 "
verify "open $HEAD" MG_SHA=nope
check "a malformed merge_group head_sha is never a gate" "$RC:$SHA_OUT" "0:$HEAD"

refuse_verify() {
  verify "$2" "${3}"
  check "$1: refused" "$RC" "1"
  check "$1: outputs no sha" "$SHA_OUT" ""
  check "$1: reports $4" "$(grep -c "$4" "$T/log")" "1"
}
refuse_verify "a closed PR" "closed $HEAD" X=1 E_PR_STATE
refuse_verify "a merged PR" "merged $HEAD" X=1 E_PR_STATE
refuse_verify "a head that is not hex" "open zzzz" X=1 E_HEAD
refuse_verify "an empty head" "open " X=1 E_HEAD
refuse_verify "a 39 hex head" "open ${HEAD%?}" X=1 E_HEAD
refuse_verify "a 41 hex head" "open ${HEAD}0" X=1 E_HEAD
refuse_verify "the pulls API failing" "open $HEAD" STUB_PULL_FAIL=1 E_API

# prpath <pr> <sha> <in_pr> <in_sha>: sets RC, PR, SHA_OUT.
prpath() {
  : >"$T/out"
  EV_PR="$1" EV_SHA="$2" IN_PR="$3" IN_SHA="$4" GITHUB_OUTPUT="$T/out" bash "$T/prpath.sh" >"$T/log" 2>&1
  RC=$?
  PR=$(sed -n 's/^pr=//p' "$T/out"); SHA_OUT=$(sed -n 's/^sha=//p' "$T/out")
}
prpath 7 "$HEAD" 0 ""; check "pull_request with absent inputs takes the event" "$RC:$PR:$SHA_OUT" "0:7:$HEAD"
prpath 7 "$HEAD" "" ""; check "pull_request with empty inputs takes the event" "$RC:$PR:$SHA_OUT" "0:7:$HEAD"
prpath 7 "$HEAD" 7 "$HEAD"; check "pull_request with matching inputs passes" "$RC:$PR:$SHA_OUT" "0:7:$HEAD"
prpath 7 "$HEAD" 8 "$HEAD"; check "pull_request with another PR input is refused" "$RC:$(grep -c E_INPUT_PR "$T/log")" "1:1"
prpath 7 "$HEAD" 7 "$OTHER"; check "pull_request with an input sha that is not the event's is refused" "$RC:$(grep -c E_INPUT_SHA "$T/log")" "1:1"
check "a refused pull_request path outputs nothing" "$PR$SHA_OUT" ""
prpath 7 "" 0 ""; check "an empty event head is refused" "$RC:$(grep -c E_HEAD "$T/log")" "1:1"
prpath 7 "${HEAD%?}" 0 ""; check "a 39 hex event head is refused" "$RC" "1"
prpath "" "$HEAD" 0 ""; check "an empty event PR number is refused" "$RC:$(grep -c E_PR_NUM "$T/log")" "1:1"
prpath 07 "$HEAD" 0 ""; check "a leading zero event PR number is refused" "$RC" "1"
prpath 7 "$HEAD" 0 "$(printf '%s' "$HEAD" | tr 'a-f' 'A-F')"; check "an upper case input sha is refused" "$RC" "1"

# the judge reads what the active path produced, and the event routes the steps.
check "the judge takes pr from parse or prpath" "$(grep -c 'pr-number: ${{ steps.parse.outputs.pr || steps.prpath.outputs.pr }}' "$WF")" "1"
check "the judge takes the head from verify or prpath" "$(grep -c 'head-sha: ${{ steps.verify.outputs.sha || steps.prpath.outputs.sha }}' "$WF")" "1"
check "prpath runs only on pull_request" "$(grep -c "if: steps.route.outputs.path == 'pull_request'" "$WF")" "1"
check "parse and verify run only on merge_group" "$(grep -c "if: steps.route.outputs.path == 'merge_group'" "$WF")" "2"

echo "assertions=$ASSERTIONS"
if [ "$FAILS" -ne 0 ]; then
  echo "$FAILS failed"
  exit 1
fi
echo "approval-at-head-reusable self-test: OK"
