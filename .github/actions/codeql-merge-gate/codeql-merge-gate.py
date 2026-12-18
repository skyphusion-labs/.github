#!/usr/bin/env python3
"""codeql-merge-gate.py -- fleet-chezmoi#2921 (TM-MQ1219 delta D1)

WHY. On a merge-queue repo GitHub's `code_scanning` ruleset rule does not apply to merge
queue groups, so a BEHIND pull request can merge with no gate reading a CodeQL analysis of
the merged result. This gate is a REQUIRED check that reads the CodeQL alerts of the exact
commit being judged. It runs the same code path on every event (TM 1.1): there is no
"not a gate event" pass.

WHAT IT JUDGES. REF is github.ref (refs/pull/<N>/merge on pull_request, the queue ref on
merge_group). SHA is github.sha. For every language in the scope:
  * the code-scanning analyses of REF must hold a row with ref exact, commit_sha equal to
    SHA (compared HERE: `?sha=` is not a filter, measured), tool CodeQL, an empty `error`
    and category /language:<lang>. No such row is E_NO_ANALYSIS. An unknown ref reads as
    zero analyses, so it is red through this same check.
  * main must hold an analysis of that category with analysis_key equal to KEY, the
    caller workflow path plus ":" plus the analyze job id. No such row is E_MAIN_NO_ANALYSIS.
The needs result of the analyze job must be `success` (E_NEEDS); a skipped job is not.

ALERTS. Judged alerts are every state on REF, all pages. An alert is OPEN when its `state`
OR its `most_recent_instance.state` is open. There is NO commit_sha filter on the instance
(TM 3.1): freshness comes from the analyses check above. The MAIN SET is the alerts open on
main whose top-level state AND most_recent_instance.state are open AND whose
most_recent_instance.analysis_key equals KEY; an alert from another workflow's key
(default setup writes dynamic/github-code-scanning/codeql:analyze) never whitelists.
  F_NEW_ALERT       open on REF, not in the main set, at threshold.
  F_BOT_DISMISSED   dismissed on REF, not in the main set, dismissed_by missing or not
                    type User. A human dismissal passes; its count is printed.
THRESHOLD. rule.security_severity_level medium, high or critical is at; low is not. With
no such level, rule.severity error or warning is at; note or none is not. Any other value,
or both null, is AT threshold (TM 3.3): unknown fails closed.

PAGING. Both ALERT reads are always complete, all pages (a short alert read is a pass path).
The two ANALYSES reads stop as soon as every in-scope language has a matching row: a found
row cannot be un-found by a later page, and main gains rows with every merge, so a full read
would reach MAX_PAGES and lock the repo (ernst B1, S6). The main read matches a row under KEY;
the judged-ref read matches ref exact, commit_sha equal, tool CodeQL, empty error. On a push,
schedule or dispatch on main the judged ref IS main, so S6 applies there too. If a language is
still missing when pages run out, that is E_NO_ANALYSIS or E_MAIN_NO_ANALYSIS; if the cap is
hit first, E_PAGES. A failed page before the stop is E_HTTP.

BASELINE_LAG (informational). When the base sha is known (CMG_BASE_SHA: the pull request
base, or the merge group base) and main's newest analysis of a category is for another
commit among the rows read (newest seen), the category is listed. It never changes the verdict. With no base sha the
measurement is skipped and the event says so.

EXIT. 0 PASS, 1 FINDING, 2 COULD NOT MEASURE. Both 1 and 2 turn the required check red.
Codes: E_INPUT_REPO E_INPUT_LANG E_INPUT_REF E_INPUT_SHA E_INPUT_KEY E_EVENT E_NEEDS E_HTTP
E_JSON E_SHAPE E_PAGES E_NO_ANALYSIS E_MAIN_NO_ANALYSIS; findings F_NEW_ALERT F_BOT_DISMISSED.
Output carries alert NUMBERS, language names from the closed list and codes. It never
carries a path, a rule text, a ref, a url or the token (SM-11). One structured line:
  @event codeql-merge-gate {json}

INPUTS reach this script through env only (SM-08): CMG_REPO CMG_EVENT CMG_REF CMG_SHA
CMG_PR CMG_BASE_SHA CMG_LANGUAGES CMG_NEEDS CMG_WORKFLOW_REF CMG_JOB, GH_TOKEN (read:
security-events), GITHUB_API_URL (default https://api.github.com).

LIMITS. The baseline ref is the literal refs/heads/main. A repository whose default branch is
named otherwise reads no main analysis and is E_MAIN_NO_ANALYSIS. HTTP redirects are refused
(E_HTTP) so the token never leaves the API origin. A fork pull request's token may not read code scanning; that is E_HTTP, red,
never neutral (TM 2.6). The gate trusts the analyses the caller workflow uploaded; the
judged commit carries its own workflow file, and review of .github/workflows/** is the
control for that (TM 1.1 residual).
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

LANGS = frozenset(
    "actions c-cpp csharp go java-kotlin javascript-typescript python ruby rust swift".split()
)
REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA40 = re.compile(r"[0-9a-f]{40}")
PRNUM = re.compile(r"[1-9][0-9]{0,8}")
HEAD_REF = re.compile(r"refs/heads/[A-Za-z0-9._/-]{1,200}")
QUEUE_REF = re.compile(r"refs/heads/gh-readonly-queue/[A-Za-z0-9._/-]{1,200}/pr-[1-9][0-9]{0,8}-[0-9a-f]{40}")
WF_PATH = re.compile(r"\.github/workflows/[A-Za-z0-9._-]{1,100}\.ya?ml")
JOB_ID = re.compile(r"[A-Za-z_][A-Za-z0-9_-]{0,99}")
NEXT_LINK = re.compile(r'<([^>]+)>;\s*rel="next"')
PUSH_LIKE = {"push", "workflow_dispatch", "schedule"}
STATES = {"open", "dismissed", "fixed"}
MAX_PAGES = 50
MAIN_REF = "refs/heads/main"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A 3xx is an error, never followed: the token must not travel to another origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


class Refusal(Exception):
    """COULD NOT MEASURE. The detail is fixed text and never carries input bytes."""

    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def emit(verdict, **fields):
    rec = {"verdict": verdict}
    rec.update(fields)
    print("@event codeql-merge-gate " + json.dumps(rec, sort_keys=True))


def read_inputs():
    e = os.environ.get
    repo = e("CMG_REPO", "")
    if not REPO_RE.fullmatch(repo):
        raise Refusal("E_INPUT_REPO", "the repository is not OWNER/REPO")
    sha = e("CMG_SHA", "")
    if not SHA40.fullmatch(sha):
        raise Refusal("E_INPUT_SHA", "the sha is not 40 lowercase hex")
    langs = []
    for item in e("CMG_LANGUAGES", "").split(","):
        item = item.strip(" ")
        if item not in LANGS:
            raise Refusal("E_INPUT_LANG", "a language is empty or not in the closed extractor list")
        if item not in langs:
            langs.append(item)
    event = e("CMG_EVENT", "")
    ref = e("CMG_REF", "")
    pr = e("CMG_PR", "")
    if event == "pull_request":
        if not PRNUM.fullmatch(pr):
            raise Refusal("E_INPUT_REF", "the pull request number is not a plain number")
        if ref != f"refs/pull/{pr}/merge":
            raise Refusal("E_INPUT_REF", "the ref is not the merge ref of this pull request")
    elif event == "merge_group":
        if not QUEUE_REF.fullmatch(ref):
            raise Refusal("E_INPUT_REF", "the ref is not a merge queue ref")
    elif event in PUSH_LIKE:
        if not HEAD_REF.fullmatch(ref):
            raise Refusal("E_INPUT_REF", "the ref is not a branch ref")
    else:
        raise Refusal("E_EVENT", "the event is not one this gate judges")
    wf = e("CMG_WORKFLOW_REF", "")
    prefix = repo.casefold() + "/"
    if not wf.casefold().startswith(prefix):
        raise Refusal("E_INPUT_KEY", "the workflow ref is not in this repository")
    wf_path = wf[len(prefix):].split("@", 1)[0]
    job = e("CMG_JOB", "")
    if not WF_PATH.fullmatch(wf_path) or not JOB_ID.fullmatch(job):
        raise Refusal("E_INPUT_KEY", "the workflow path or the analyze job id is not well formed")
    base = e("CMG_BASE_SHA", "")
    return {
        "repo": repo, "sha": sha, "langs": langs, "event": event, "ref": ref,
        "key": f"{wf_path}:{job}", "needs": e("CMG_NEEDS", ""),
        "base": base if SHA40.fullmatch(base) else "",
    }


def fetch(url, token, what):
    req = urllib.request.Request(url)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with OPENER.open(req, timeout=30) as resp:
            body = resp.read()
            link = resp.headers.get("Link", "") or ""
    except urllib.error.HTTPError as exc:
        raise Refusal("E_HTTP", f"{what}: HTTP {exc.code}") from None
    except (urllib.error.URLError, OSError):
        raise Refusal("E_HTTP", f"{what}: no response") from None
    try:
        data = json.loads(body)
    except ValueError:
        raise Refusal("E_JSON", f"{what}: the payload is not JSON") from None
    m = NEXT_LINK.search(link)
    return data, (m.group(1) if m else None)


def iter_pages(api, path, token, what):
    """Yield each page of a list endpoint. A page that is not a JSON array, a failed page, a
    Link that leaves the API origin or repeats, and more than MAX_PAGES pages are all red."""
    origin = urllib.parse.urlsplit(api)[:2]
    url, seen, pages = api + path, set(), 0
    while url:
        pages += 1
        if pages > MAX_PAGES:
            raise Refusal("E_PAGES", f"{what}: more than {MAX_PAGES} pages")
        if url in seen:
            raise Refusal("E_PAGES", f"{what}: a Link target repeats")
        seen.add(url)
        data, nxt = fetch(url, token, f"{what} page {pages}")
        if not isinstance(data, list):
            raise Refusal("E_SHAPE", f"{what} page {pages}: not a JSON array")
        if nxt and urllib.parse.urlsplit(nxt)[:2] != origin:
            raise Refusal("E_PAGES", f"{what}: a Link target left the API origin")
        yield data
        url = nxt


def get_all(api, path, token, what):
    """Every page, to the end."""
    items = []
    for page in iter_pages(api, path, token, what):
        items.extend(page)
    return items


def get_until(api, path, token, what, check, done):
    """Pages until done(rows so far) is true; each page is shape-checked as it is read."""
    items = []
    for page in iter_pages(api, path, token, what):
        check(page)
        items.extend(page)
        if done(items):
            break
    return items


def q(ref):
    return urllib.parse.quote(ref, safe="/")


def tool_is_codeql(row):
    t = row.get("tool")
    return isinstance(t, dict) and t.get("name") == "CodeQL"


def check_analysis_rows(rows, what, need_key):
    for row in rows:
        if not isinstance(row, dict):
            raise Refusal("E_SHAPE", f"{what}: a row is not an object")
        for k in ("ref", "commit_sha", "category", "error") + (("analysis_key",) if need_key else ()):
            if not isinstance(row.get(k), str):
                raise Refusal("E_SHAPE", f"{what}: a row has no string {k}")


def judged_has(rows, ref, sha, lang):
    cat = f"/language:{lang}"
    for row in rows:
        if (row["ref"] == ref
                and row["commit_sha"] == sha
                and tool_is_codeql(row)
                and row["error"] == ""
                and row["category"] == cat):
            return True
    return False


def main_rows_for(rows, key, lang):
    cat = f"/language:{lang}"
    return [row for row in rows
            if row["ref"] == MAIN_REF
            and row["analysis_key"] == key
            and tool_is_codeql(row)
            and row["error"] == ""
            and row["category"] == cat]


def at_threshold(rule):
    """True when the alert counts. Unknown or missing severity counts (fail closed)."""
    if not isinstance(rule, dict):
        return True
    ssl = rule.get("security_severity_level")
    if ssl is not None:
        if ssl in ("medium", "high", "critical"):
            return True
        if ssl == "low":
            return False
        return True
    sev = rule.get("severity")
    if sev in ("error", "warning"):
        return True
    if sev in ("note", "none"):
        return False
    return True


def parse_alerts(rows, what):
    out = []
    for a in rows:
        if not isinstance(a, dict):
            raise Refusal("E_SHAPE", f"{what}: an alert is not an object")
        n = a.get("number")
        if type(n) is not int or n < 1:
            raise Refusal("E_SHAPE", f"{what}: an alert has no positive integer number")
        mri = a.get("most_recent_instance")
        if a.get("state") not in STATES or not isinstance(mri, dict) or mri.get("state") not in STATES:
            raise Refusal("E_SHAPE", f"{what}: an alert has an unreadable state")
        out.append(a)
    return out


def human_dismissed(a):
    db = a.get("dismissed_by")
    return isinstance(db, dict) and db.get("type") == "User"


def judge(cfg, token, api):
    repo, ref, sha, key = cfg["repo"], cfg["ref"], cfg["sha"], cfg["key"]
    base = f"/repos/{repo}/code-scanning"
    judged = get_until(
        api, f"{base}/analyses?ref={q(ref)}&tool_name=CodeQL&per_page=100", token, "analyses",
        lambda page: check_analysis_rows(page, "analyses", False),
        lambda rows: all(judged_has(rows, ref, sha, lg) for lg in cfg["langs"]))
    main_an = get_until(
        api, f"{base}/analyses?ref={q(MAIN_REF)}&tool_name=CodeQL&per_page=100", token, "main analyses",
        lambda page: check_analysis_rows(page, "main analyses", True),
        lambda rows: all(main_rows_for(rows, key, lg) for lg in cfg["langs"]))
    missing = [lg for lg in cfg["langs"] if not judged_has(judged, ref, sha, lg)]
    if missing:
        raise Refusal("E_NO_ANALYSIS", "no clean analysis of this commit for: " + ",".join(missing))
    lag, no_main = [], []
    for lg in cfg["langs"]:
        rows = main_rows_for(main_an, key, lg)
        if not rows:
            no_main.append(lg)
            continue
        stamped = [r for r in rows if isinstance(r.get("created_at"), str)]
        if cfg["base"] and stamped:
            newest = max(stamped, key=lambda r: r["created_at"])
            if newest["commit_sha"] != cfg["base"]:
                lag.append(lg)
    if no_main:
        raise Refusal("E_MAIN_NO_ANALYSIS", "main has no analysis under this key for: " + ",".join(no_main))
    alerts = parse_alerts(
        get_all(api, f"{base}/alerts?ref={q(ref)}&tool_name=CodeQL&per_page=100", token, "alerts"), "alerts")
    main_alerts = parse_alerts(
        get_all(api, f"{base}/alerts?ref={q(MAIN_REF)}&state=open&tool_name=CodeQL&per_page=100",
                token, "main alerts"), "main alerts")
    main_open = {
        a["number"] for a in main_alerts
        if a["state"] == "open"
        and a["most_recent_instance"]["state"] == "open"
        and a["most_recent_instance"].get("analysis_key") == key
    }
    new, bot, human = [], [], 0
    for a in alerts:
        n = a["number"]
        is_open = a["state"] == "open" or a["most_recent_instance"]["state"] == "open"
        if is_open and n not in main_open and at_threshold(a.get("rule")):
            new.append(n)
        if a["state"] == "dismissed" and n not in main_open:
            if human_dismissed(a):
                human += 1
            else:
                bot.append(n)
    return sorted(new), sorted(bot), human, lag


def main():
    base_event = {}
    try:
        cfg = read_inputs()
        base_event = {"event": cfg["event"], "languages": cfg["langs"]}
        if cfg["needs"] != "success":
            raise Refusal("E_NEEDS", "the analyze job result is not success")
        api = os.environ.get("GITHUB_API_URL", "https://api.github.com").rstrip("/")
        new, bot, human, lag = judge(cfg, os.environ.get("GH_TOKEN", ""), api)
    except Refusal as r:
        print(f"codeql-merge-gate: COULD NOT MEASURE {r.code} ({r.detail})")
        emit("COULD_NOT_MEASURE", code=r.code, **base_event)
        return 2
    print(f"human_dismissed={human}")
    if lag:
        print("BASELINE_LAG " + ",".join(lag))
    elif not cfg["base"]:
        print("baseline_lag not measured: no base sha")
    extra = {"baseline_lag": lag, "baseline_lag_measured": bool(cfg["base"]),
             "human_dismissed": human, "new_alerts": new, "bot_dismissed": bot}
    if new or bot:
        codes = (["F_NEW_ALERT"] if new else []) + (["F_BOT_DISMISSED"] if bot else [])
        print("codeql-merge-gate: FINDING " + " ".join(codes))
        if new:
            print("F_NEW_ALERT alerts " + ",".join(map(str, new)))
        if bot:
            print("F_BOT_DISMISSED alerts " + ",".join(map(str, bot)))
        emit("FINDING", codes=codes, **base_event, **extra)
        return 1
    print("codeql-merge-gate: PASS")
    emit("PASS", **base_event, **extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
