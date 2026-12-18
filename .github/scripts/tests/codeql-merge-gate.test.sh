#!/usr/bin/env bash
# codeql-merge-gate.test.sh -- fleet-chezmoi#2921 (TM-MQ1219 delta D1, section 4 and 7.6)
#
# Drives codeql-merge-gate.py against a local fixture API (codeql-merge-gate-fixtures.py).
# The gate's real HTTP, Link and pagination code runs; only the server is fake. The server
# answers only the exact path+query it was given and 404s anything else.
#
# Every case asserts the EXIT BAND, the verdict on the structured channel
# (@event codeql-merge-gate {"verdict": ...}) and the fixed code, never prose alone. Green
# cases run in the same suite as red ones, so a gate that refuses everything cannot pass and
# a gate that passes everything cannot either. Every case also asserts: stderr is empty (a
# crash is exit 1, which would pass for a FINDING), and no output carries the token, a rule
# text or a ref (SM-11).
#
# A second section checks the SHAPE of codeql-merge-gate-reusable.yml and action.yml, each
# rule run against the real file (must pass) and against a deliberately broken copy (must
# fail). The caller's `if: always()` lives in the CALLER, so no test here can see it; the
# E_NEEDS cases prove the gate is red for every non-success needs result once it runs.
#
# Mutants run in CI only (codeql-merge-gate-mutants.sh). CMG_CHECKER points the suite at a
# mutated copy of the script; CMG_FAILFAST=1 stops at the first failed assertion.
#
# Exit 0 all passed, 1 an assertion failed, 2 COULD NOT MEASURE.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
for marker in .github/scripts/tests profile; do
  [ -d "$ROOT/$marker" ] || { echo "REFUSED: ROOT=$ROOT does not look like the skyphusion-labs/.github tree (missing $marker)."; exit 2; }
done
CHECKER="${CMG_CHECKER:-$ROOT/.github/actions/codeql-merge-gate/codeql-merge-gate.py}"
ACTION="$ROOT/.github/actions/codeql-merge-gate/action.yml"
REUSABLE="$ROOT/.github/workflows/codeql-merge-gate-reusable.yml"
FX="$HERE/codeql-merge-gate-fixtures.py"
for f in "$CHECKER" "$ACTION" "$REUSABLE" "$FX"; do
  [ -f "$f" ] || { echo "COULD NOT MEASURE: $f not found" >&2; exit 2; }
done

SCRATCH="$(mktemp -d)"
SRV_PID=""
cleanup() { [ -n "$SRV_PID" ] && kill "$SRV_PID" 2>/dev/null; rm -rf "$SCRATCH"; }
trap cleanup EXIT

ASSERTIONS=0
CASES_RUN=0
FAILS=0
ok()  { ASSERTIONS=$((ASSERTIONS + 1)); }
bad() {
  echo "FAIL: $*"; FAILS=$((FAILS + 1))
  if [ "${CMG_FAILFAST:-}" = 1 ]; then echo "codeql-merge-gate self-test: FAILFAST stop"; exit 1; fi
}

start_server() {
  local d="$1" i=0
  rm -f "$d/port"
  python3 "$FX" serve "$d" "$d/port" &
  SRV_PID=$!
  while [ ! -s "$d/port" ]; do
    i=$((i + 1))
    [ "$i" -le 100 ] || { echo "COULD NOT MEASURE: fixture server did not start" >&2; exit 2; }
    python3 -c 'import time; time.sleep(0.05)'
  done
  PORT="$(cat "$d/port")"
}
stop_server() { kill "$SRV_PID" 2>/dev/null; wait "$SRV_PID" 2>/dev/null; SRV_PID=""; }

# ---------------------------------------------------------------------------------------
# 1. every fixture case against the real script
# ---------------------------------------------------------------------------------------
GREEN=0; FIND=0; CNM=0
while IFS= read -r name; do
  d="$SCRATCH/$name"; mkdir -p "$d"
  read -r want_rc want_verdict want_code want_noreq want_has < <(python3 "$FX" expect "$name") || true
  has_raw="$(python3 "$FX" expect "$name" | cut -d' ' -f5-)"
  python3 "$FX" mkcase "$d" "$name" || { echo "COULD NOT MEASURE: mkcase $name" >&2; exit 2; }
  start_server "$d"
  python3 "$FX" exec "$d" "$PORT" "$name" "$CHECKER" > "$d/out" 2> "$d/err"
  rc=$?
  stop_server
  CASES_RUN=$((CASES_RUN + 1))
  case "$want_verdict" in PASS) GREEN=$((GREEN + 1));; FINDING) FIND=$((FIND + 1));; *) CNM=$((CNM + 1));; esac

  if [ "$rc" -eq "$want_rc" ]; then ok; else bad "$name: rc=$rc want $want_rc"; sed 's/^/    /' "$d/out" "$d/err"; fi
  if grep -q "^@event codeql-merge-gate {.*\"verdict\": \"$want_verdict\"" "$d/out"; then ok
  else bad "$name: no @event verdict $want_verdict"; sed 's/^/    /' "$d/out"; fi
  if [ "$want_code" != "-" ]; then
    if grep -q "^@event codeql-merge-gate {.*\"$want_code\"" "$d/out"; then ok
    else bad "$name: no code $want_code on the @event line"; sed 's/^/    /' "$d/out"; fi
  fi
  if [ -s "$d/err" ]; then bad "$name: stderr is not empty (a crash reads as exit 1)"; sed 's/^/    /' "$d/err"; else ok; fi
  if grep -qE 'TOKEN_CANARY|RULE_TEXT_CANARY|refs/' "$d/out" "$d/err"; then
    bad "$name: output carries a token, a rule text or a ref (SM-11)"; sed 's/^/    /' "$d/out"
  else ok; fi
  if [ "$want_noreq" = 1 ]; then
    if [ -s "$d/requests.log" ]; then bad "$name: an input refusal still made a request: $(cat "$d/requests.log")"; else ok; fi
  fi
  if [ "$has_raw" != "-" ]; then
    IFS='|' read -ra needles <<< "$has_raw"
    for n in "${needles[@]}"; do
      if grep -qF -- "$n" "$d/out"; then ok; else bad "$name: output lacks [$n]"; sed 's/^/    /' "$d/out"; fi
    done
  fi
  echo "case $name: rc=$rc verdict=$want_verdict code=$want_code"
done < <(python3 "$FX" cases)

# ---- the instrument asked the right questions (and never ?sha=) ------------------------
RL="$SCRATCH/clean/requests.log"
B=/repos/skyphusion-labs/pilot/code-scanning
for want in "$B/analyses?ref=refs/pull/7/merge&tool_name=CodeQL&per_page=100" \
            "$B/analyses?ref=refs/heads/main&tool_name=CodeQL&per_page=100" \
            "$B/alerts?ref=refs/pull/7/merge&tool_name=CodeQL&per_page=100" \
            "$B/alerts?ref=refs/heads/main&state=open&tool_name=CodeQL&per_page=100"; do
  if grep -qxF "$want" "$RL"; then ok; else bad "clean: the request [$want] was not made"; cat "$RL"; fi
done
if grep -q 'sha=' "$RL"; then bad "clean: a ?sha= filter was sent (it is not a filter)"; else ok; fi
for c in analyses-paginated main-analyses-paginated alerts-page2-new main-alerts-paginated main-analyses-language-nowhere; do
  if grep -q 'page=2' "$SCRATCH/$c/requests.log"; then ok; else bad "$c: page 2 was never requested"; fi
done
# B1: the stop is real: page 1 held every language, so page 2 was never asked for
if grep -q 'page=2' "$SCRATCH/main-analyses-stop-early/requests.log"; then bad "main-analyses-stop-early: page 2 was requested after every language was found"; else ok; fi
if [ "$(grep -c 'ref=refs/heads/main&tool_name=CodeQL&per_page=100$' "$SCRATCH/main-analyses-stop-early/requests.log")" = 1 ]; then ok; else bad "main-analyses-stop-early: the main analyses page 1 was not read exactly once"; fi
if grep -q 'page=2' "$SCRATCH/analyses-stop-early/requests.log"; then bad "analyses-stop-early: page 2 was requested after every language was found"; else ok; fi
if grep -q 'page=2' "$SCRATCH/analyses-language-nowhere/requests.log"; then ok; else bad "analyses-language-nowhere: page 2 was never requested"; fi
# the alert reads stay complete: a short read of the judged ref is a pass path
if grep -q 'page=2' "$SCRATCH/alerts-page2-new/requests.log"; then ok; else bad "alerts-page2-new: the alerts read stopped early"; fi
if [ "$(grep -c 'page=' "$SCRATCH/page-cap/requests.log")"  -le 52 ]; then ok; else bad "page-cap: more pages read than the cap allows"; fi

# ---- the floors: green, finding and could-not-measure each ran many times ---------------
[ "$GREEN" -ge 15 ] && ok || bad "only $GREEN green cases"
[ "$FIND" -ge 20 ] && ok || bad "only $FIND finding cases"
[ "$CNM" -ge 65 ] && ok || bad "only $CNM could-not-measure cases"

# ---- a fixture the table defines but this suite did not run is not a test ---------------
n_defined="$(python3 "$FX" cases | wc -l | tr -d ' ')"
if [ "$n_defined" = "$CASES_RUN" ]; then ok; else bad "defined $n_defined cases, ran $CASES_RUN"; fi

# ---------------------------------------------------------------------------------------
# 2. static shape of the reusable and the action
# ---------------------------------------------------------------------------------------
# static_check <reusable> <action>: prints the first broken rule and returns 1, else 0.
static_check() {
  local w="$1" a="$2" n job
  n=$(awk '/^jobs:/{j=1; next} j && /^  [A-Za-z0-9_-]+:[[:space:]]*$/{c++} END{print c+0}' "$w")
  [ "$n" = "1" ] || { echo "N1 jobs=$n, want exactly 1"; return 1; }
  awk '/^jobs:/{j=1; next} j && /^  gate:[[:space:]]*$/{f=1} END{exit !f}' "$w" || { echo "N1 the one job is not gate"; return 1; }
  if grep -Eq '^    (needs|if):' "$w"; then echo "N1 gate has a job-level needs or if"; return 1; fi
  grep -qx 'permissions: {}' "$w" || { echo "SM-07 top-level permissions is not {}"; return 1; }
  job=$(awk '/^    permissions:/{p=1; next} p && /^      [a-z-]+:/{sub(/^      /,""); print; next} p{exit}' "$w")
  [ "$job" = "security-events: read" ] || { echo "SM-07 gate permissions are not exactly security-events: read"; return 1; }
  if grep -Eq 'checkout|contents:' "$w"; then echo "SM-09 the gate checks out or holds contents"; return 1; fi
  [ "$(grep -cE '^[[:space:]]+(- )?uses:' "$w")" = "1" ] || { echo "SM-09 not exactly one uses:"; return 1; }
  grep -Eq '^[[:space:]]+uses: skyphusion-labs/\.github/\.github/actions/codeql-merge-gate@[0-9a-f]{40}( |$)' "$w" || { echo "SM-09 the judge uses: is not a 40 hex pin"; return 1; }
  grep -Eq '^    timeout-minutes: 5$' "$w" || { echo "M3 gate timeout-minutes is not 5"; return 1; }
  awk '/^      languages:/{f=1} f&&/required: true/{ok=1} /^      needs-result:/{f=0} END{exit !ok}' "$w" || { echo "SM-08 languages is not required"; return 1; }
  awk '/^      needs-result:/{f=1} f&&/required: true/{ok=1} /^      analysis-job:/{f=0} END{exit !ok}' "$w" || { echo "N1 needs-result is not required"; return 1; }
  if grep -Eq '^[[:space:]]+(- )?run:' "$w"; then echo "SM-08 the reusable has a run: step"; return 1; fi
  if awk '/^      run: \|/{r=1; next} /^    - /{r=0} r' "$a" | grep -q '\${{'; then echo "SM-08 an expression inside run: of the action"; return 1; fi
  for v in CMG_LANGUAGES CMG_NEEDS CMG_REF CMG_SHA CMG_EVENT CMG_WORKFLOW_REF CMG_JOB; do
    grep -Eq "^        $v: \\$\\{\\{ [a-z._|' -]+\\}\\}$" "$a" || { echo "SM-08 $v does not enter through env"; return 1; }
  done
  return 0
}

# mutate <name> <old> <new> <file>: write a broken copy of FILE; the edit must have LOADED.
mutate() {
  python3 - "$4" "$SCRATCH/broken-$1" "$2" "$3" <<'PY' || { echo "COULD NOT MEASURE: mutation $1 did not load" >&2; exit 2; }
import sys
src, dst, old, new = sys.argv[1:5]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(1)
open(dst, "w").write(s.replace(old, new))
PY
}

msg="$(static_check "$REUSABLE" "$ACTION")" && ok || bad "the real reusable and action break a shape rule: $msg"
echo "static: real files OK"
expect_broken() {
  local name="$1" file="$2" w="$REUSABLE" a="$ACTION"
  if [ "$file" = reusable ]; then w="$SCRATCH/broken-$name"; else a="$SCRATCH/broken-$name"; fi
  if static_check "$w" "$a" > /dev/null; then bad "static: a broken copy [$name] passed the shape check"; else ok; echo "static: [$name] refused"; fi
}
mutate needs "    timeout-minutes: 5" "    timeout-minutes: 5
    needs: other" "$REUSABLE"; expect_broken needs reusable
mutate jobif "    timeout-minutes: 5" "    timeout-minutes: 5
    if: github.event_name == 'merge_group'" "$REUSABLE"; expect_broken jobif reusable
mutate contents "      security-events: read
    steps:" "      security-events: read
      contents: read
    steps:" "$REUSABLE"; expect_broken contents reusable
mutate toplevel "permissions: {}" "permissions:
  contents: read" "$REUSABLE"; expect_broken toplevel reusable
mutate unpin "codeql-merge-gate@$(grep -oE 'codeql-merge-gate@[0-9a-f]{40}' "$REUSABLE" | cut -d@ -f2)" "codeql-merge-gate@main" "$REUSABLE"; expect_broken unpin reusable
mutate timeout "timeout-minutes: 5" "timeout-minutes: 30" "$REUSABLE"; expect_broken timeout reusable
mutate checkout "    steps:
" "    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
" "$REUSABLE"; expect_broken checkout reusable
mutate runstep "    steps:
" "    steps:
      - run: echo hi
" "$REUSABLE"; expect_broken runstep reusable
mutate langopt "        required: true
        type: string
      needs-result:" "        required: false
        type: string
      needs-result:" "$REUSABLE"; expect_broken langopt reusable
mutate envinline "        CMG_LANGUAGES: \${{ inputs.languages }}" "        CMG_LANGUAGES: x" "$ACTION"; expect_broken envinline action

# ---------------------------------------------------------------------------------------
echo "cases_run=$CASES_RUN green=$GREEN finding=$FIND could_not_measure=$CNM"
echo "assertions=$ASSERTIONS"
if [ "$FAILS" -ne 0 ]; then
  echo "codeql-merge-gate self-test: $FAILS FAILURE(S)"
  exit 1
fi
echo "codeql-merge-gate self-test: OK"
