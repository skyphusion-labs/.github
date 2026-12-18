#!/usr/bin/env python3
"""Fixture builder and fixture API server for codeql-merge-gate.test.sh (fleet-chezmoi#2921).

  codeql-merge-gate-fixtures.py cases                 print every case name
  codeql-merge-gate-fixtures.py expect CASE           print "rc VERDICT CODE|-"
  codeql-merge-gate-fixtures.py mkcase DIR CASE       write DIR/routes.json (and DIR/meta.json)
  codeql-merge-gate-fixtures.py serve DIR PORTFILE    serve DIR/routes.json on 127.0.0.1
  codeql-merge-gate-fixtures.py exec DIR PORT CASE CHECKER   run CHECKER under the case env

The server answers ONLY the exact path+query a route names and 404s anything else, so a
checker that asks the wrong question (no tool_name, a ?sha= filter, a wrong ref) gets an
error rather than a convenient answer. Every request is appended to DIR/requests.log.
Case data lives here so one table holds the input, the routes and the expected verdict.
"""
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

REPO = "skyphusion-labs/pilot"
PR = 7
REF = "refs/pull/7/merge"
MAIN = "refs/heads/main"
SHA = "9a7690b9fbf603aaa35f988f647ae7ea6eedf2d1"
OLD = "0883d0d3c1a2b4e5f60718293a4b5c6d7e8f9012"
MAINSHA = "5b7e4f0c1d2a3b4c5d6e7f8091a2b3c4d5e6f708"
KEY = ".github/workflows/codeql.yml:analyze"
DYN = "dynamic/github-code-scanning/codeql:analyze"
LANGS = "go,javascript-typescript"
QUEUE = "refs/heads/gh-readonly-queue/main/pr-7-" + SHA
TOKEN = "TOKEN_CANARY_0123456789"
CANARY = "RULE_TEXT_CANARY"
USER = {"login": "skyphusion-mackaye", "type": "User"}
BOT = {"login": "github-actions[bot]", "type": "Bot"}

BASE_ENV = {
    "CMG_REPO": REPO, "CMG_EVENT": "pull_request", "CMG_REF": REF, "CMG_SHA": SHA,
    "CMG_PR": str(PR), "CMG_BASE_SHA": MAINSHA, "CMG_LANGUAGES": LANGS, "CMG_NEEDS": "success",
    "CMG_WORKFLOW_REF": f"{REPO}/.github/workflows/codeql.yml@{REF}", "CMG_JOB": "analyze",
    "GH_TOKEN": TOKEN,
}


def an(lang, ref=REF, sha=SHA, key=KEY, error="", tool="CodeQL", cat=None, created="2026-12-18T10:00:00Z"):
    return {"ref": ref, "commit_sha": sha, "analysis_key": key, "error": error,
            "category": cat if cat is not None else f"/language:{lang}",
            "tool": {"name": tool, "version": "2.20.0"}, "created_at": created}


def main_an(lang, **kw):
    kw.setdefault("ref", MAIN)
    kw.setdefault("sha", MAINSHA)
    return an(lang, **kw)


def alert(n, state="open", mri="open", ssl="high", sev="error", by=None, key=KEY, commit=SHA, rule=None):
    a = {"number": n, "state": state, "tool": {"name": "CodeQL"},
         "rule": rule if rule is not None else {"security_severity_level": ssl, "severity": sev,
                                                 "description": CANARY},
         "most_recent_instance": {"state": mri, "analysis_key": key, "commit_sha": commit}}
    if by is not None:
        a["dismissed_by"] = by
    return a


def rule(ssl=None, sev=None):
    return {"security_severity_level": ssl, "severity": sev, "description": CANARY}


def clean():
    return {"an": [an("go"), an("javascript-typescript")],
            "man": [main_an("go"), main_an("javascript-typescript")],
            "al": [], "mal": []}


CASES = {}


def case(name, rc, verdict, code="-", data=None, env=None, noreq=False, has=(), **x):
    d = clean()
    d.update(data or {})
    CASES[name] = {"want": (rc, verdict, code), "data": d, "env": env or {}, "noreq": noreq,
                   "has": list(has), "x": x}


PASS, FIND, CNM = "PASS", "FINDING", "COULD_NOT_MEASURE"

# ---- green ------------------------------------------------------------------------------
case("clean", 0, PASS, has=["human_dismissed=0"])
case("human-dismissed", 0, PASS, data={"al": [alert(4, state="dismissed", mri="dismissed", by=USER)]},
     has=["human_dismissed=1"])
case("also-open-on-main", 0, PASS, data={"al": [alert(5)], "mal": [alert(5)]})
case("fixed-alert", 0, PASS, data={"al": [alert(6, state="fixed", mri="fixed")]})
case("baseline-lag", 0, PASS, env={"CMG_BASE_SHA": OLD}, has=["BASELINE_LAG go,javascript-typescript"])
case("no-base-sha", 0, PASS, env={"CMG_BASE_SHA": ""}, has=["not measured"])
case("analyses-paginated", 0, PASS, data={"an": None}, pages={"an": [[an("go")], [an("javascript-typescript")]]})
# B1: the main analyses read stops when every language has a row; it never needs the end
case("main-analyses-paginated", 0, PASS,
     pages={"man": [[main_an("go")], [main_an("javascript-typescript")]]})
case("main-analyses-stop-early", 0, PASS,
     pages={"man": [[main_an("go"), main_an("javascript-typescript")]] + [[]] * 59})
# S6: the judged-ref analyses read stops the same way (it is main's own list on a push to main)
case("analyses-stop-early", 0, PASS,
     pages={"an": [[an("go"), an("javascript-typescript")]] + [[]] * 59})
case("analyses-language-nowhere", 2, CNM, "E_NO_ANALYSIS",
     pages={"an": [[an("go")], [an("go", sha=OLD)], []]})
case("analyses-cap-language-missing", 2, CNM, "E_PAGES", chain={"an": 52})
case("analyses-failed-page-before-stop", 2, CNM, "E_HTTP",
     pages={"an": [[an("go")], [an("javascript-typescript")]]}, fail_page2="an")
case("main-analyses-language-nowhere", 2, CNM, "E_MAIN_NO_ANALYSIS",
     pages={"man": [[main_an("go")], [main_an("go", sha=OLD)], []]})
case("main-analyses-cap-language-missing", 2, CNM, "E_PAGES", chain={"man": 52})
case("main-analyses-failed-page-before-stop", 2, CNM, "E_HTTP",
     pages={"man": [[main_an("go")], [main_an("javascript-typescript")]]}, fail_page2="man")
case("redirect-not-followed", 2, CNM, "E_HTTP", redirect={"an": "/redirected"})
case("bot-dismissed-but-open-on-main", 0, PASS,
     data={"al": [alert(40, state="dismissed", mri="dismissed", by=BOT)], "mal": [alert(40)]})
case("main-alerts-paginated", 0, PASS, data={"al": [alert(3)]}, pages={"mal": [[alert(9)], [alert(3)]]})
q_ref = {"CMG_EVENT": "merge_group", "CMG_REF": QUEUE, "CMG_PR": ""}
case("merge-group-clean", 0, PASS, env=q_ref, data={"an": [an("go", ref=QUEUE), an("javascript-typescript", ref=QUEUE)]})
case("merge-group-new-alert", 1, FIND, "F_NEW_ALERT", env=q_ref,
     data={"an": [an("go", ref=QUEUE), an("javascript-typescript", ref=QUEUE)], "al": [alert(8)]}, has=["F_NEW_ALERT alerts 8"])
disp = {"CMG_EVENT": "workflow_dispatch", "CMG_REF": "refs/heads/mq1219-x", "CMG_PR": ""}
case("dispatch-clean", 0, PASS, env=disp,
     data={"an": [an("go", ref="refs/heads/mq1219-x"), an("javascript-typescript", ref="refs/heads/mq1219-x")]})
case("dispatch-missing-category", 2, CNM, "E_NO_ANALYSIS", env=dict(disp, CMG_LANGUAGES="go,python"),
     data={"an": [an("go", ref="refs/heads/mq1219-x"), an("javascript-typescript", ref="refs/heads/mq1219-x")]})
# judged ref == main: both reads hit one URL, so main holds the judged commit AND the baseline
ON_MAIN = [an("go", ref=MAIN), an("javascript-typescript", ref=MAIN), main_an("go"), main_an("javascript-typescript")]
case("schedule-clean", 0, PASS, env={"CMG_EVENT": "schedule", "CMG_REF": MAIN, "CMG_PR": ""},
     data={"an": ON_MAIN, "man": ON_MAIN})
case("push-to-main-clean", 0, PASS, env={"CMG_EVENT": "push", "CMG_REF": MAIN, "CMG_PR": ""},
     data={"an": ON_MAIN, "man": ON_MAIN})

# ---- the threshold table (TM 3.3) ---------------------------------------------------------
for nm, r, want in [
    ("ssl-medium", rule("medium", "error"), FIND), ("ssl-high", rule("high", "note"), FIND),
    ("ssl-critical", rule("critical", None), FIND), ("ssl-low", rule("low", "error"), PASS),
    ("sev-error", rule(None, "error"), FIND), ("sev-warning", rule(None, "warning"), FIND),
    ("sev-note", rule(None, "note"), PASS), ("sev-none", rule(None, "none"), PASS),
    ("ssl-unknown", rule("weird", "note"), FIND), ("sev-unknown", rule(None, "weird"), FIND),
    ("both-null", rule(None, None), FIND),
]:
    case("thr-" + nm, 0 if want == PASS else 1, want, "-" if want == PASS else "F_NEW_ALERT",
         data={"al": [alert(11, rule=r)]})
case("thr-rule-missing", 1, FIND, "F_NEW_ALERT", data={"al": [dict(alert(11), rule=None)]})

# ---- findings ------------------------------------------------------------------------------
case("new-alert", 1, FIND, "F_NEW_ALERT", data={"al": [alert(12)]}, has=["F_NEW_ALERT alerts 12"])
case("new-alert-state-fixed-instance-open", 1, FIND, "F_NEW_ALERT", data={"al": [alert(13, state="fixed", mri="open")]})
case("new-alert-state-open-instance-fixed", 1, FIND, "F_NEW_ALERT", data={"al": [alert(14, state="open", mri="fixed")]})
case("new-alert-old-instance-commit", 1, FIND, "F_NEW_ALERT", data={"al": [alert(15, commit=OLD)]})
case("alerts-page2-new", 1, FIND, "F_NEW_ALERT", data={"al": None},
     pages={"al": [[alert(16, state="fixed", mri="fixed")], [alert(17)]]}, has=["F_NEW_ALERT alerts 17"])
case("main-alert-dynamic-key", 1, FIND, "F_NEW_ALERT",
     data={"al": [alert(18)], "mal": [alert(18, key=DYN)]})
case("main-alert-key-missing", 1, FIND, "F_NEW_ALERT",
     data={"al": [alert(19)], "mal": [dict(alert(19), most_recent_instance={"state": "open"})]})
case("main-alert-instance-fixed", 1, FIND, "F_NEW_ALERT",
     data={"al": [alert(20)], "mal": [alert(20, state="open", mri="fixed")]})
case("bot-dismissed", 1, FIND, "F_BOT_DISMISSED", data={"al": [alert(21, state="dismissed", mri="dismissed", by=BOT)]},
     has=["F_BOT_DISMISSED alerts 21"])
case("dismissed-by-null", 1, FIND, "F_BOT_DISMISSED", data={"al": [alert(22, state="dismissed", mri="dismissed")]})
case("dismissed-by-no-type", 1, FIND, "F_BOT_DISMISSED",
     data={"al": [alert(23, state="dismissed", mri="dismissed", by={"login": "x"})]})
case("new-and-bot", 1, FIND, "F_NEW_ALERT",
     data={"al": [alert(24), alert(25, state="dismissed", mri="dismissed", by=BOT)]},
     has=["F_NEW_ALERT alerts 24", "F_BOT_DISMISSED alerts 25"])

# ---- could not measure: the analyses -----------------------------------------------------------
SA = [an("go", sha=OLD), an("javascript-typescript", sha=OLD)]
case("stale-sha-analysis", 2, CNM, "E_NO_ANALYSIS", data={"an": SA})
case("stale-sha-one-language", 2, CNM, "E_NO_ANALYSIS", data={"an": [an("go"), an("javascript-typescript", sha=OLD)]})
case("unknown-ref-zero-rows", 2, CNM, "E_NO_ANALYSIS", data={"an": [], "al": []})
case("one-language-missing", 2, CNM, "E_NO_ANALYSIS", data={"an": [an("go")]})
case("analysis-error", 2, CNM, "E_NO_ANALYSIS", data={"an": [an("go"), an("javascript-typescript", error="boom")]})
case("analysis-wrong-tool", 2, CNM, "E_NO_ANALYSIS", data={"an": [an("go"), an("javascript-typescript", tool="Other")]})
case("analysis-wrong-ref", 2, CNM, "E_NO_ANALYSIS",
     data={"an": [an("go"), an("javascript-typescript", ref="refs/pull/8/merge")]})
case("analysis-wrong-category", 2, CNM, "E_NO_ANALYSIS",
     data={"an": [an("go"), an("javascript-typescript", cat="/language:python")]})
case("analysis-no-category-suffix", 2, CNM, "E_NO_ANALYSIS",
     data={"an": [an("go"), an("javascript-typescript", cat="javascript-typescript")]})
case("main-no-analysis", 2, CNM, "E_MAIN_NO_ANALYSIS", data={"man": []})
case("main-dynamic-key-only", 2, CNM, "E_MAIN_NO_ANALYSIS",
     data={"man": [main_an("go", key=DYN), main_an("javascript-typescript", key=DYN)]})
case("main-one-language-missing", 2, CNM, "E_MAIN_NO_ANALYSIS", data={"man": [main_an("go")]})
case("main-analysis-error", 2, CNM, "E_MAIN_NO_ANALYSIS",
     data={"man": [main_an("go"), main_an("javascript-typescript", error="boom")]})
case("main-analysis-wrong-ref", 2, CNM, "E_MAIN_NO_ANALYSIS",
     data={"man": [main_an("go"), main_an("javascript-typescript", ref="refs/heads/other")]})

# ---- could not measure: the transport and the shapes ---------------------------------------------
for nm, key in [("analyses", "an"), ("main-analyses", "man"), ("alerts", "al"), ("main-alerts", "mal")]:
    case(f"http-500-{nm}", 2, CNM, "E_HTTP", status={key: 500})
case("http-403-alerts", 2, CNM, "E_HTTP", status={"al": 403})
case("page2-failed", 2, CNM, "E_HTTP", data={"al": None}, pages={"al": [[alert(30, state="fixed", mri="fixed")], []]},
     fail_page2="al")
case("unreachable-api", 2, CNM, "E_HTTP", env={"GITHUB_API_URL": "http://127.0.0.1:9"})
case("truncated-json", 2, CNM, "E_JSON", raw={"al": '[{"number": 1, "state": "op'})
case("not-json", 2, CNM, "E_JSON", raw={"an": "<html>nope</html>"})
case("analyses-object-not-array", 2, CNM, "E_SHAPE", data={"an": {"message": "x"}})
case("alert-no-number", 2, CNM, "E_SHAPE", data={"al": [dict(alert(1), number=None)]})
case("alert-bad-state", 2, CNM, "E_SHAPE", data={"al": [alert(1, state="weird")]})
case("alert-no-instance", 2, CNM, "E_SHAPE", data={"al": [dict(alert(1), most_recent_instance=None)]})
case("analysis-row-no-sha", 2, CNM, "E_SHAPE",
     data={"an": [an("go"), {"ref": REF, "category": "/language:javascript-typescript", "error": "", "tool": {"name": "CodeQL"}}]})
case("main-analysis-row-no-key", 2, CNM, "E_SHAPE",
     data={"man": [main_an("go"), {"ref": MAIN, "commit_sha": MAINSHA, "category": "/language:javascript-typescript",
                                   "error": "", "tool": {"name": "CodeQL"}}]})
case("page-cap", 2, CNM, "E_PAGES", data={"al": None}, chain={"al": 52})
case("link-loop", 2, CNM, "E_PAGES", data={"al": None}, loop="al")
case("link-leaves-origin", 2, CNM, "E_PAGES", data={"al": None}, pages={"al": [[]]}, next_abs={"al": "http://example.invalid/x"})

# ---- refused before any request (the inputs) ---------------------------------------------------------
for nm, key, val, code in [
    ("lang-empty", "CMG_LANGUAGES", "", "E_INPUT_LANG"),
    ("lang-unknown", "CMG_LANGUAGES", "go,cobol", "E_INPUT_LANG"),
    ("lang-partial", "CMG_LANGUAGES", "javascript", "E_INPUT_LANG"),
    ("lang-case", "CMG_LANGUAGES", "Go", "E_INPUT_LANG"),
    ("lang-trailing-comma", "CMG_LANGUAGES", "go,", "E_INPUT_LANG"),
    ("lang-injection", "CMG_LANGUAGES", "go;rm -rf /", "E_INPUT_LANG"),
    ("ref-other-pr", "CMG_REF", "refs/pull/8/merge", "E_INPUT_REF"),
    ("ref-main-on-pr", "CMG_REF", MAIN, "E_INPUT_REF"),
    ("ref-trailing-newline", "CMG_REF", REF + "\n", "E_INPUT_REF"),
    ("ref-head-of-pr", "CMG_REF", "refs/pull/7/head", "E_INPUT_REF"),
    ("pr-missing", "CMG_PR", "", "E_INPUT_REF"),
    ("pr-not-number", "CMG_PR", "7x", "E_INPUT_REF"),
    ("sha-short", "CMG_SHA", SHA[:7], "E_INPUT_SHA"),
    ("sha-upper", "CMG_SHA", SHA.upper(), "E_INPUT_SHA"),
    ("sha-empty", "CMG_SHA", "", "E_INPUT_SHA"),
    ("repo-bad", "CMG_REPO", "nope", "E_INPUT_REPO"),
    ("event-unknown", "CMG_EVENT", "issue_comment", "E_EVENT"),
    ("event-empty", "CMG_EVENT", "", "E_EVENT"),
    ("workflow-other-repo", "CMG_WORKFLOW_REF", f"evil/other/.github/workflows/codeql.yml@{REF}", "E_INPUT_KEY"),
    ("workflow-bad-path", "CMG_WORKFLOW_REF", f"{REPO}/scripts/codeql.sh@{REF}", "E_INPUT_KEY"),
    ("job-bad", "CMG_JOB", "an alyze", "E_INPUT_KEY"),
    ("job-empty", "CMG_JOB", "", "E_INPUT_KEY"),
    ("needs-failure", "CMG_NEEDS", "failure", "E_NEEDS"),
    ("needs-skipped", "CMG_NEEDS", "skipped", "E_NEEDS"),
    ("needs-cancelled", "CMG_NEEDS", "cancelled", "E_NEEDS"),
    ("needs-empty", "CMG_NEEDS", "", "E_NEEDS"),
]:
    case(nm, 2, CNM, code, env={key: val}, noreq=True)
case("merge-group-with-pr-ref", 2, CNM, "E_INPUT_REF", env={"CMG_EVENT": "merge_group"}, noreq=True)
case("dispatch-with-tag-ref", 2, CNM, "E_INPUT_REF", env=dict(disp, CMG_REF="refs/tags/v1"), noreq=True)
case("job-id-in-key", 0, PASS, env={"CMG_JOB": "scan", "CMG_WORKFLOW_REF": f"{REPO}/.github/workflows/sec.yml@{REF}"},
     data={"man": [main_an("go", key=".github/workflows/sec.yml:scan"),
                   main_an("javascript-typescript", key=".github/workflows/sec.yml:scan")]})


def env_of(name):
    c = CASES[name]
    e = dict(BASE_ENV)
    e.update(c["env"])
    return e


def api_paths(e):
    ref = e["CMG_REF"].replace("\n", "")
    b = f"/repos/{REPO}/code-scanning"
    return {"an": f"{b}/analyses?ref={ref}&tool_name=CodeQL&per_page=100",
            "man": f"{b}/analyses?ref={MAIN}&tool_name=CodeQL&per_page=100",
            "al": f"{b}/alerts?ref={ref}&tool_name=CodeQL&per_page=100",
            "mal": f"{b}/alerts?ref={MAIN}&state=open&tool_name=CodeQL&per_page=100"}


def mkcase(d, name):
    c = CASES[name]
    x = c["x"]
    paths = api_paths(env_of(name))
    routes = {}
    for key, path in paths.items():
        body = c["data"].get(key)
        if x.get("status", {}).get(key):
            routes[path] = {"status": x["status"][key], "body": {"message": "boom"}}
        elif key in x.get("redirect", {}):
            routes[path] = {"status": 302, "location": x["redirect"][key]}
            routes[x["redirect"][key]] = {"body": [an("go"), an("javascript-typescript")]}
        elif key in x.get("raw", {}):
            routes[path] = {"raw": x["raw"][key]}
        elif key in x.get("pages", {}):
            pg = x["pages"][key]
            routes[path] = {"body": pg[0], "next": path + "&page=2"} if len(pg) > 1 else {"body": pg[0]}
            if key in x.get("next_abs", {}):
                routes[path]["next_abs"] = x["next_abs"][key]
            for i in range(1, len(pg)):
                p = f"{path}&page={i + 1}"
                nxt = {"next": f"{path}&page={i + 2}"} if i + 1 < len(pg) else {}
                if x.get("fail_page2") == key and i == 1:
                    routes[p] = {"status": 500, "body": {"message": "boom"}}
                else:
                    routes[p] = dict({"body": pg[i]}, **nxt)
        elif x.get("chain", {}).get(key):
            n = x["chain"][key]
            routes[path] = {"body": [], "next": path + "&page=2"}
            for i in range(2, n + 1):
                routes[f"{path}&page={i}"] = {"body": [], "next": f"{path}&page={i + 1}"}
        elif x.get("loop") == key:
            routes[path] = {"body": [], "next": path}
        elif body is not None:
            routes[path] = {"body": body}
        else:
            routes[path] = {"body": []}
    with open(f"{d}/routes.json", "w") as fh:
        json.dump(routes, fh)


def serve(d, portfile):
    with open(f"{d}/routes.json") as fh:
        routes = json.load(fh)

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            with open(f"{d}/requests.log", "a") as log:
                log.write(self.path + "\n")
            r = routes.get(self.path)
            if r is None:
                self.send_response(404)
                self.end_headers()
                self.wfile.write(b'{"message":"Not Found"}')
                return
            self.send_response(r.get("status", 200))
            # The Link target comes from the route file or this server's own bound address,
            # never from request data (the Host header was py/http-response-splitting in the
            # approval-at-head fixture). CR/LF in a route value is refused.
            if "location" in r:
                if "\r" in r["location"] or "\n" in r["location"]:
                    raise ValueError("fixture location carries CR or LF")
                self.send_header("Location", r["location"])
            nxt = r.get("next_abs")
            if nxt is None and "next" in r:
                nxt = f"http://127.0.0.1:{self.server.server_address[1]}{r['next']}"
            if nxt is not None:
                if "\r" in nxt or "\n" in nxt:
                    raise ValueError("fixture next link carries CR or LF")
                self.send_header("Link", f'<{nxt}>; rel="next"')
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            if "raw" in r:
                self.wfile.write(r["raw"].encode())
            elif r.get("body") is not None:
                self.wfile.write(json.dumps(r["body"]).encode())

    srv = HTTPServer(("127.0.0.1", 0), H)
    with open(portfile + ".tmp", "w") as fh:
        fh.write(str(srv.server_address[1]))
    os.replace(portfile + ".tmp", portfile)
    srv.serve_forever()


def run(d, port, name, checker):
    e = env_of(name)
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("CMG_") or k in ("GH_TOKEN", "GITHUB_API_URL"):
            del env[k]
    env.update(e)
    env.setdefault("GITHUB_API_URL", f"http://127.0.0.1:{port}")
    if "GITHUB_API_URL" not in e:
        env["GITHUB_API_URL"] = f"http://127.0.0.1:{port}"
    os.execvpe("python3", ["python3", "-I", checker], env)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "cases":
        print("\n".join(CASES))
    elif cmd == "expect":
        c = CASES[sys.argv[2]]
        print(" ".join(map(str, c["want"])), int(c["noreq"]), "|".join(c["has"]) or "-")
    elif cmd == "mkcase":
        mkcase(sys.argv[2], sys.argv[3])
    elif cmd == "serve":
        serve(sys.argv[2], sys.argv[3])
    elif cmd == "exec":
        run(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5])
    else:
        sys.exit(2)
