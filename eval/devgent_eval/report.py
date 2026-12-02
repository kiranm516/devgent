"""One HTML page for a run: the totals, a row per case, and each case in full.
The page stands alone (no scripts, no network), so it can be attached or opened from a share.
`--summary` leaves out ticket text, diffs and plans, for readers outside the team."""
import html
import json
import os

MAX_LINES = 3000  # of one diff shown on the page

CSS = """
:root { --bg:#fff; --fg:#1c2024; --muted:#60646c; --line:#e0e3e8; --soft:#f6f7f9;
  --good:#18794e; --good-bg:#e6f6ec; --bad:#b42318; --bad-bg:#fdecea; --warn:#8a5a00; --warn-bg:#fdf3d8;
  --add:#e6f6ec; --del:#fdecea; }
@media (prefers-color-scheme: dark) { :root { --bg:#15171a; --fg:#e6e8eb; --muted:#9ba1a9; --line:#2c3036;
  --soft:#1c1f23; --good:#5fd39a; --good-bg:#12301f; --bad:#ff8f85; --bad-bg:#3a1512; --warn:#f0c463;
  --warn-bg:#33270a; --add:#12301f; --del:#3a1512; } }
* { box-sizing: border-box; }
body { margin:0 auto; padding:24px; max-width:1280px; background:var(--bg); color:var(--fg);
  font:15px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; }
h1 { font-size:24px; margin:0 0 4px; } h2 { font-size:18px; margin:32px 0 8px; }
h3 { font-size:15px; margin:20px 0 6px; } p { margin:6px 0; max-width:80ch; }
.muted { color:var(--muted); } code, pre { font:13px/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.scroll { overflow-x:auto; }
table { border-collapse:collapse; width:100%; } th, td { padding:6px 10px; border-bottom:1px solid var(--line);
  text-align:left; vertical-align:top; } th { font-weight:600; color:var(--muted); white-space:nowrap; }
td.num, th.num { text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
table.totals { width:auto; } table.totals td:first-child { color:var(--muted); padding-right:32px; }
.pill { display:inline-block; padding:1px 8px; border-radius:10px; font-size:13px; white-space:nowrap; }
.good { background:var(--good-bg); color:var(--good); } .bad { background:var(--bad-bg); color:var(--bad); }
.warn { background:var(--warn-bg); color:var(--warn); } .none { background:var(--soft); color:var(--muted); }
details { border:1px solid var(--line); border-radius:6px; margin:8px 0; }
details > summary { cursor:pointer; padding:8px 12px; font-weight:600; }
details > div { padding:0 12px 12px; } details details { border-color:var(--line); }
pre { margin:0; padding:10px; background:var(--soft); border-radius:6px; overflow:auto; max-height:560px;
  white-space:pre; } pre.wrap { white-space:pre-wrap; }
.diffs { display:grid; grid-template-columns:1fr 1fr; gap:12px; } .diffs > div { min-width:0; }
@media (max-width: 900px) { .diffs { grid-template-columns:1fr; } }
.a { background:var(--add); display:block; } .d { background:var(--del); display:block; }
.h { color:var(--muted); display:block; } .f { font-weight:700; display:block; }
ul { margin:4px 0; padding-left:20px; }
"""

GOOD = ("COMPLETED",)


def e(value):
    return html.escape("" if value is None else str(value))


def pill(text, kind):
    return '<span class="pill %s">%s</span>' % (kind, e(text))


def passed(block):
    """A pill for a tests block of a result."""
    if not block:
        return pill("not run", "none")
    if block.get("ran") is False:
        return pill("none", "none")
    return pill("pass", "good") if block.get("passed") else pill("fail", "bad")


def duration(seconds):
    seconds = int(seconds or 0)
    return "%dh %02dm" % (seconds // 3600, seconds % 3600 // 60) if seconds >= 3600 else \
        "%dm %02ds" % (seconds // 60, seconds % 60)


def pct(value):
    return "–" if value is None else "%d%%" % round(value * 100)


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def diff_html(text):
    lines = text.splitlines()
    out = []
    for line in lines[:MAX_LINES]:
        kind = ("f" if line.startswith(("diff --git", "+++", "---")) else "h" if line.startswith("@@") else
                "a" if line.startswith("+") else "d" if line.startswith("-") else "")
        out.append('<span class="%s">%s</span>' % (kind, e(line) or " ") if kind else e(line) + "\n")
    if len(lines) > MAX_LINES:
        out.append('<span class="h">[%d more lines not shown]</span>' % (len(lines) - MAX_LINES))
    return "<pre>%s</pre>" % "".join(out) if lines else '<p class="muted">No changes.</p>'


def asked(result):
    """What a person would have been asked, without the tier confirmation every ticket has."""
    return [h for h in result.get("asked", []) if h["kind"] != "tier"]


def judge_score(result, who):
    judge = result.get("judge") or {}
    return (judge.get("score") or {}).get(who) if judge.get("ran") else None


def totals(results):
    n = len(results)
    count = lambda keep: sum(1 for r in results if keep(r))
    ran = lambda key: [r for r in results if r.get(key) and r[key].get("ran") is not False]
    rows = [("Cases", str(n)),
            ("Finished the flow", "%d of %d" % (count(lambda r: r["end"] in GOOD), n)),
            ("Changed production code", "%d of %d" % (count(lambda r: (r.get("agent") or {}).get("production_lines")), n))]
    for key, label in (("tests", "Service tests pass on the agent's change"),
                       ("human_tests", "The pull request's tests pass on the agent's change")):
        if ran(key):
            rows.append((label, "%d of %d run" % (sum(1 for r in ran(key) if r[key].get("passed")), len(ran(key)))))
    if any(judge_score(r, "agent") is not None for r in results):
        rows.append(("Acceptance criteria met, by the judge",
                     "agent %s, merged pull request %s" % (pct(mean(judge_score(r, "agent") for r in results)),
                                                           pct(mean(judge_score(r, "human") for r in results)))))
    recall = mean((r.get("overlap") or {}).get("recall") for r in results)
    if recall is not None:
        rows.append(("Production files of the pull request the agent also changed", pct(recall)))
    rows += [("Points where a person would have been asked, per case", "%.1f" % (mean(len(asked(r)) for r in results) or 0)),
             ("Agent sessions per case", "%.1f" % (mean(r.get("sessions") for r in results) or 0)),
             ("Agent time per case", duration(mean(r.get("agent_seconds") for r in results)))]
    return rows


def case_row(r):
    agent, human = r.get("agent") or {}, r.get("human") or {}
    judge = "–"
    if judge_score(r, "agent") is not None:
        judge = pct(judge_score(r, "agent")) + (" / " + pct(judge_score(r, "human")) if human else "")
    lines = str(agent.get("production_lines", "–")) + (" / %s" % human.get("production_lines") if human else "")
    cells = ['<a href="#%s">%s</a>' % (e(r["ticket"]), e(r["ticket"])), e(r.get("tier") or "–"),
             pill(r["end"].replace("_", " ").lower(), "good" if r["end"] in GOOD else "bad"),
             passed(r.get("tests")), passed(r.get("human_tests"))]
    nums = [judge, pct((r.get("overlap") or {}).get("recall")), lines, str(len(asked(r))),
            str(r.get("sessions", 0)), duration(r.get("seconds"))]
    return "<tr>%s%s</tr>" % ("".join("<td>%s</td>" % c for c in cells),
                              "".join('<td class="num">%s</td>' % e(c) for c in nums))


def fold(title, body, open_=False):
    return "<details%s><summary>%s</summary><div>%s</div></details>" % (" open" if open_ else "", e(title), body)


def case_section(r, run_dir, summary):
    key = r["ticket"]
    out = ['<h2 id="%s">%s %s</h2>' % (e(key), e(key), e(r.get("title") or ""))]
    line = "Outcome: %s" % pill(r["end"].replace("_", " ").lower(), "good" if r["end"] in GOOD else "bad")
    if r.get("gates"):
        line += " &nbsp; Gates: %s" % (pill("pass", "good") if r["gates"]["passed"] else pill("fail", "bad"))
    out.append("<p>%s</p>" % line)
    if r.get("detail"):
        out.append('<pre class="wrap">%s</pre>' % e(r["detail"]))
    if r.get("uncommitted"):
        out.append("<p>%s %d files were left uncommitted at the end; they are counted in the agent's change.</p>"
                   % (pill("note", "warn"), len(r["uncommitted"])))

    people = asked(r)
    if people:
        out.append("<h3>Where a person would have been asked</h3><div class='scroll'><table><tr><th>What</th>"
                   "<th>Question</th><th>What the harness did</th></tr>%s</table></div>" % "".join(
                       "<tr><td>%s %s</td><td>%s</td><td>%s</td></tr>"
                       % (e(h["kind"]), e(h["id"]), e("" if summary else h["question"]), e(h["answer"])) for h in people))

    judge = r.get("judge") or {}
    if judge.get("ran"):
        sides = judge.get("order") and sorted(judge["score"], key=lambda who: who != "agent")
        names = {"agent": "Agent", "human": "Merged pull request"}
        head = "".join("<th>%s</th>" % names[s] for s in sides)
        rows = "".join("<tr><td>%s</td>%s</tr>" % (e(c["criterion"]), "".join(
            "<td>%s <span class='muted'>%s</span></td>" % (
                pill(c[s]["mark"] or "?", {"met": "good", "partial": "warn", "missed": "bad"}.get(c[s]["mark"], "none")),
                e(c[s]["evidence"])) for s in sides)) for c in judge["criteria"])
        extra = "".join("<li>%s: %s</li>" % (names[s], e(judge["extra"].get(s) or "none")) for s in sides)
        out.append("<h3>Acceptance criteria, by the judge</h3><p>%s</p><div class='scroll'><table><tr>"
                   "<th>Criterion</th>%s</tr>%s</table></div><p class='muted'>Beyond the ticket:</p><ul>%s</ul>"
                   % (e(judge.get("summary")), head, rows, extra))
    elif judge:
        out.append("<h3>Acceptance criteria, by the judge</h3><p class='muted'>%s</p>" % e(judge.get("why")))

    overlap = r.get("overlap")
    if overlap:
        listing = lambda paths: "<ul>%s</ul>" % "".join("<li><code>%s</code></li>" % e(p) for p in paths) \
            if paths else '<p class="muted">None.</p>'
        out.append("<h3>Production files changed</h3><div class='diffs'><div><p class='muted'>Both (%d)</p>%s"
                   "<p class='muted'>Only the agent (%d)</p>%s</div><div><p class='muted'>Only the merged pull "
                   "request (%d)</p>%s</div></div>"
                   % (len(overlap["shared"]), listing(overlap["shared"]), len(overlap["only_agent"]),
                      listing(overlap["only_agent"]), len(overlap["only_human"]), listing(overlap["only_human"])))

    for key_, label in (("tests", "Service tests on the agent's change"),
                        ("human_tests", "The pull request's tests on the agent's change")):
        block = r.get(key_)
        if block and block.get("ran") is not False:
            out.append(fold("%s: %s" % (label, "pass" if block.get("passed") else "fail"),
                            '<pre>%s</pre>' % e(block.get("tail"))))
    if r.get("gates") and not r["gates"]["passed"]:
        out.append(fold("Gates (`./devgent check`)", "<pre>%s</pre>" % e(r["gates"]["output"])))
    if r.get("denials"):
        out.append("<p class='muted'>Hook refusals: %s</p>"
                   % e(", ".join("%s %d" % kv for kv in sorted(r["denials"].items()))))

    steps = "".join("<tr><td class='num'>%d</td><td>%s</td><td>%s</td><td class='num'>%s</td></tr>"
                    % (s["n"], e(s["who"]), e(s["what"].splitlines()[0][:160]), duration(s["seconds"]))
                    for s in r.get("steps", []))
    out.append(fold("Steps (%d, of which %d agent sessions)" % (len(r.get("steps", [])), r.get("sessions", 0)),
                    "<div class='scroll'><table><tr><th class='num'>#</th><th>Who</th><th>What</th>"
                    "<th class='num'>Time</th></tr>%s</table></div>" % steps))
    if summary:
        return "\n".join(out)

    def read(name):
        try:
            with open(os.path.join(run_dir, key, name), encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return ""
    out.append(fold("Changes side by side", "<div class='diffs'><div><p class='muted'>Agent</p>%s</div><div>"
                    "<p class='muted'>Merged pull request</p>%s</div></div>"
                    % (diff_html(read("agent.diff")), diff_html(read("human.diff")))))
    for name, text in sorted((r.get("artifacts") or {}).items()):
        if text.strip():
            out.append(fold(name, '<pre class="wrap">%s</pre>' % e(text)))
    return "\n".join(out)


def build(run_dir, summary=False):
    """Write report.html (or report-summary.html) for a run folder. Returns its path."""
    with open(os.path.join(run_dir, "run.json"), encoding="utf-8") as fh:
        run = json.load(fh)
    results = []
    for key in run["cases"]:
        try:
            with open(os.path.join(run_dir, key, "result.json"), encoding="utf-8") as fh:
                results.append(json.load(fh))
        except (OSError, ValueError):
            continue
    body = ["<h1>devgent replay: %s</h1>" % e(run["id"]),
            "<p class='muted'>%s &nbsp;·&nbsp; kit %s &nbsp;·&nbsp; %d of %d cases have a result</p>"
            % (e(run["started"]), e(run.get("kit") or "unknown"), len(results), len(run["cases"])),
            "<p>Each case is a merged pull request replayed from the commit before it: the agents get the "
            "ticket and nothing else, and nobody answers their questions. The harness takes each decision's "
            "recommendation, accepts each plan objection and approves the plan. One run per case, so a "
            "difference of a case or two is noise. The judge is a model and has not been checked against "
            "human grading; read its figure for the merged pull request as its error bar.</p>"]
    if results:
        body.append("<div class='scroll'><table class='totals'>%s</table></div>" % "".join(
            "<tr><td>%s</td><td>%s</td></tr>" % (e(k), e(v)) for k, v in totals(results)))
        body.append("<h2>Cases</h2><div class='scroll'><table><tr><th>Ticket</th><th>Tier</th><th>Outcome</th>"
                    "<th>Tests</th><th>PR's tests</th><th class='num'>Criteria met<br>agent / PR</th>"
                    "<th class='num'>PR files<br>also changed</th><th class='num'>Production lines<br>agent / PR</th>"
                    "<th class='num'>Asked</th><th class='num'>Sessions</th><th class='num'>Time</th></tr>%s</table></div>"
                    % "".join(case_row(r) for r in results))
        body += [case_section(r, run_dir, summary) for r in results]
    page = ("<!DOCTYPE html>\n<html lang='en'><head><meta charset='utf-8'>"
            "<meta name='viewport' content='width=device-width, initial-scale=1'>"
            "<title>devgent replay %s</title><style>%s</style></head><body>%s</body></html>\n"
            % (e(run["id"]), CSS, "\n".join(body)))
    path = os.path.join(run_dir, "report-summary.html" if summary else "report.html")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(page)
    return path
