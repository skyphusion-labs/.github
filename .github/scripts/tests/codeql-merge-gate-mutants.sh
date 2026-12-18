#!/usr/bin/env bash
# codeql-merge-gate-mutants.sh -- fleet-chezmoi#2921 (TM-MQ1219 D1, section 7.7)
#
# CI ONLY (codeql-merge-gate-test.yml). Never run on a laptop: each mutant runs the whole
# suite. Each mutant breaks ONE guard in a copy of codeql-merge-gate.py and runs
# codeql-merge-gate.test.sh against the copy with CMG_FAILFAST=1. The suite must exit 1
# (an assertion failed). Exit 0 is STAYED GREEN, a test gap, and fails this script. Exit 2
# is COULD NOT MEASURE, which also fails: a mutant that only broke the harness proves nothing.
#
# PROOF THE EDIT LOADED: every edit asserts its anchor text occurs exactly once, the copy
# must differ from the original (cmp), and a CONTROL run of an unmutated copy through the
# same path must pass, so a suite that fails on the copy path alone cannot kill a mutant.
#
# NOT COVERED HERE: the caller's `if: always()` (TM 7.7). The caller job lives in each
# repo's workflow, not in this repo. The E_NEEDS cases show the gate is red for every
# non-success needs result once the job runs; whether the job runs when analyze is skipped
# is the caller's `if: always()`, which the rollout script renders and its audit checks.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../.." && pwd)"
SRC="$ROOT/.github/actions/codeql-merge-gate/codeql-merge-gate.py"
SUITE="$HERE/codeql-merge-gate.test.sh"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
[ -f "$SRC" ] && [ -f "$SUITE" ] || { echo "COULD NOT MEASURE: script or suite missing" >&2; exit 2; }

# EXPECTED is the exact mutant count. A deleted mutant is red, not a smaller green. The
# workflow floor holds the same number; change both when a mutant is added.
EXPECTED=27
TOTAL=0; KILLED=0; STAYED=0

run_suite() { CMG_CHECKER="$1" CMG_FAILFAST=1 bash "$SUITE" > "$2" 2>&1; }

# control: an unmutated copy, same path shape as a mutant
cp "$SRC" "$T/control.py"
run_suite "$T/control.py" "$T/control.out"; rc=$?
if [ "$rc" -ne 0 ]; then echo "CONTROL FAILED rc=$rc: the unmutated copy does not pass"; tail -20 "$T/control.out"; exit 2; fi
echo "control: the unmutated copy passes the suite"

# mutant <name> <anchor text> <replacement>
mutant() {
  local name="$1" old="$2" new="$3" f="$T/$1.py"
  TOTAL=$((TOTAL + 1))
  python3 - "$SRC" "$f" "$old" "$new" <<'PY' || { echo "COULD NOT MEASURE: mutant $name anchor did not match exactly once"; exit 2; }
import sys
src, dst, old, new = sys.argv[1:5]
s = open(src).read()
if s.count(old) != 1:
    sys.exit(1)
open(dst, "w").write(s.replace(old, new))
PY
  if cmp -s "$SRC" "$f"; then echo "COULD NOT MEASURE: mutant $name is identical to the original"; exit 2; fi
  run_suite "$f" "$T/$name.out"; rc=$?
  case "$rc" in
    1) KILLED=$((KILLED + 1)); echo "mutant $name: KILLED ($(grep -m1 '^FAIL' "$T/$name.out" | cut -c1-90))";;
    0) STAYED=$((STAYED + 1)); echo "mutant $name: STAYED GREEN";;
    *) echo "mutant $name: COULD NOT MEASURE rc=$rc"; tail -5 "$T/$name.out"; exit 2;;
  esac
}

# the four named in the dispatch
mutant sha-compare-removed      'row["commit_sha"] == sha' 'True'
mutant page1-only               'm = NEXT_LINK.search(link)' 'm = None'
mutant main-analysis-key-removed 'row["analysis_key"] == key' 'True'
mutant main-alert-key-removed   'a["most_recent_instance"].get("analysis_key") == key' 'True'
# a refusal turned into a pass, each way a refusal leaves the script
mutant needs-check-removed      'if cfg["needs"] != "success":' 'if False:'
mutant cnm-exits-zero           'emit("COULD_NOT_MEASURE", code=r.code, **base_event)
        return 2' 'emit("COULD_NOT_MEASURE", code=r.code, **base_event)
        return 0'
mutant finding-exits-zero       'emit("FINDING", codes=codes, **base_event, **extra)
        return 1' 'emit("FINDING", codes=codes, **base_event, **extra)
        return 0'
mutant http-error-reads-empty   'raise Refusal("E_HTTP", f"{what}: HTTP {exc.code}") from None' 'return [], None'
mutant page-cap-removed         'if pages > MAX_PAGES:' 'if False:'
mutant link-origin-unchecked    'if nxt and urllib.parse.urlsplit(nxt)[:2] != origin:' 'if False:'
mutant language-unchecked       'if item not in LANGS:' 'if False:'
# the alert rules
mutant bot-dismissal-ignored    'bot.append(n)' 'pass'
mutant unknown-level-passes     '        return True
    sev = rule.get("severity")' '        return False
    sev = rule.get("severity")'
mutant unknown-severity-passes  '    return True


def parse_alerts' '    return False


def parse_alerts'
mutant instance-state-ignored   'a["state"] == "open" or a["most_recent_instance"]["state"] == "open"' 'a["state"] == "open"'
mutant main-requires-one-state  'and a["most_recent_instance"]["state"] == "open"
        and a["most_recent_instance"].get' 'and a["most_recent_instance"].get'

# B1: the main analyses stop (ernst review at 39a42d18)
mutant main-stop-unconditional  'lambda rows: all(main_rows_for(rows, key, lg) for lg in cfg["langs"])' 'lambda rows: True'
mutant main-stop-any-language   'lambda rows: all(main_rows_for(rows, key, lg) for lg in cfg["langs"])' 'lambda rows: any(main_rows_for(rows, key, lg) for lg in cfg["langs"])'
mutant main-stop-never          'if done(items):' 'if False:'
# S6: the judged-ref analyses stop
mutant judged-stop-unconditional 'lambda rows: all(judged_has(rows, ref, sha, lg) for lg in cfg["langs"])' 'lambda rows: True'
mutant judged-stop-any-language  'lambda rows: all(judged_has(rows, ref, sha, lg) for lg in cfg["langs"])' 'lambda rows: any(judged_has(rows, ref, sha, lg) for lg in cfg["langs"])'
# S2: guards that had cases but no mutant
mutant analysis-ref-unchecked   'row["ref"] == ref' 'True'
mutant analysis-error-unchecked 'and row["error"] == ""
                and row["category"] == cat):' 'and True
                and row["category"] == cat):'
mutant analysis-tool-unchecked  'and tool_is_codeql(row)
                and row["error"]' 'and True
                and row["error"]'
mutant human-means-any-dict     'return isinstance(db, dict) and db.get("type") == "User"' 'return isinstance(db, dict)'
mutant dismissal-ignores-main   'if a["state"] == "dismissed" and n not in main_open:' 'if a["state"] == "dismissed":'
# S3: a redirect is an error, never followed
mutant redirect-followed        'with OPENER.open(req, timeout=30) as resp:' 'with urllib.request.urlopen(req, timeout=30) as resp:'

echo "mutants=$TOTAL killed=$KILLED stayed_green=$STAYED"
if [ "$TOTAL" -ne "$EXPECTED" ]; then echo "codeql-merge-gate mutants: ran $TOTAL, expected exactly $EXPECTED"; exit 1; fi
if [ "$STAYED" -ne 0 ] || [ "$KILLED" -ne "$TOTAL" ]; then
  echo "codeql-merge-gate mutants: $STAYED STAYED GREEN"
  exit 1
fi
echo "codeql-merge-gate mutants: OK"
