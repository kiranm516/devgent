"""Compare what the agents left in the case repository with what was merged.

Four measures, from the most to the least certain:
  tests        the service's tests on the agent's change, then again with the merged pull
               request's test files laid over it
  files        which files each side changed, and how many lines
  judge        a model reads the ticket and both diffs, not knowing which is which, and marks
               each acceptance criterion met, partial or missed for each
  process      in the result already: outcome, gates, sessions, what a person would have been asked
"""
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import time

from . import cases
from .cases import git

BASE_TAG = "eval-base"
MAX_DIFF = 200000  # characters of one diff given to the judge and kept for the report

JUDGE = """You are grading code changes made for one ticket. In the current folder are ticket.md and
{files}. Read them. Change nothing and run nothing.

1. List the ticket's acceptance criteria, at most eight, from the ticket alone. If it states none,
   derive them from what it asks for.
2. For each criterion and each change, say `met`, `partial` or `missed`, and name the file in that
   change's diff that shows it. A criterion is `met` only if the diff implements it; tests alone do
   not meet it.
3. For each change, name anything it does that the ticket did not ask for, or write "none".

Reply with one JSON object and nothing after it:
{{"criteria": [{{"criterion": "...", {marks}}}], {extras}, "summary": "two sentences"}}"""


def glob_re(pattern):
    """A path glob as a regular expression: `**` crosses folders, `*` does not."""
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def changed(repo, old, new, skip):
    """{path: (status, added, deleted)} between two commits, without the folders in `skip`."""
    out = {}
    for line in git(repo, "diff", "--no-renames", "--numstat", old, new).splitlines():
        added, deleted, path = line.split("\t", 2)
        if not any(path == s or path.startswith(s + "/") for s in skip):
            out[path] = ["M", 0 if added == "-" else int(added), 0 if deleted == "-" else int(deleted)]
    for line in git(repo, "diff", "--no-renames", "--name-status", old, new).splitlines():
        status, path = line.split("\t", 1)
        if path in out:
            out[path][0] = status[0]
    return out


def diff_text(repo, old, new, paths):
    if not paths:
        return ""
    text = git(repo, "diff", "--no-renames", old, new, "--", *sorted(paths))
    return text if len(text) <= MAX_DIFF else text[:MAX_DIFF] + "\n[diff cut here: %d characters in all]\n" % len(text)


def summary(files, is_test):
    lines = lambda keep: sum(a + d for p, (_, a, d) in files.items() if keep(p))
    return {"files": len(files), "production_lines": lines(lambda p: not is_test(p)), "test_lines": lines(is_test)}


def run_tests(cfg, repo):
    started = time.time()
    code, out = cases.run(cfg.test_cmd, repo, shell=True, timeout=cfg.test_timeout_min * 60)
    return {"passed": code == 0, "exit": code, "seconds": round(time.time() - started),
            "tail": "\n".join(out.strip().splitlines()[-40:])}


def human_tests(cfg, case, repo, human, is_test):
    """The service's tests with the merged pull request's test files laid over the agent's change.
    A failure can be a wrong change or a test that names something only the human's code has;
    the output tail tells them apart."""
    tests = {p: v[0] for p, v in human.items() if is_test(p)}
    if not tests:
        return {"ran": False, "why": "the pull request changed no test files"}
    branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    git(repo, "checkout", "-q", "-B", "eval-human-tests")
    try:
        for path, status in tests.items():
            dest = os.path.join(repo, path)
            if status == "D":
                if os.path.exists(dest):
                    os.remove(dest)
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with open(dest, "wb") as fh:
                subprocess.run(["git", "-C", cfg.repo, "show", "%s:%s" % (case["merged_sha"], path)],
                                     stdout=fh, check=True)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "--allow-empty", "-m", "eval: the pull request's tests over the agent's change")
        result = run_tests(cfg, repo)
        result.update(ran=True, files=sorted(tests))
        return result
    finally:
        git(repo, "checkout", "-q", "-f", branch, check=False)


def parse_judge(text, labels):
    """The judge's last JSON object that has criteria, as {criteria, score per label, extras, summary}."""
    decoder, found = json.JSONDecoder(), None
    for at in [m.start() for m in re.finditer(r"\{", text)]:
        try:
            value, _ = decoder.raw_decode(text[at:])
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("criteria"), list):
            found = value
    if not found:
        return None
    points = {"met": 1.0, "partial": 0.5, "missed": 0.0}
    out = {"criteria": [], "summary": str(found.get("summary", "")), "score": {}, "extra": {}}
    for row in found["criteria"]:
        if isinstance(row, dict):
            out["criteria"].append(dict(
                {"criterion": str(row.get("criterion", ""))},
                **{who: {"mark": str(row.get("change_%d" % n, "")).lower(),
                         "evidence": str(row.get("evidence_%d" % n, ""))} for n, who in labels.items()}))
    for n, who in labels.items():
        marks = [c[who]["mark"] for c in out["criteria"] if c[who]["mark"] in points]
        out["score"][who] = round(sum(points[m] for m in marks) / len(marks), 2) if marks else None
        out["extra"][who] = str(found.get("extra_%d" % n, ""))
    return out


def judge(cfg, case, diffs):
    """Ask a model to grade the diffs against the ticket. `diffs` is {"agent": text, "human": text};
    it sees them as change 1 and change 2 in random order."""
    order = [who for who in diffs if diffs[who].strip()]
    if "agent" not in order:
        return {"ran": False, "why": "the agent changed nothing to grade"}
    random.shuffle(order)
    labels = {n: who for n, who in enumerate(order, 1)}
    folder = tempfile.mkdtemp(prefix="devgent-eval-judge-")
    try:
        with open(os.path.join(folder, "ticket.md"), "w", encoding="utf-8") as fh:
            fh.write(case["ticket_text"])
        for n, who in labels.items():
            with open(os.path.join(folder, "change-%d.diff" % n), "w", encoding="utf-8") as fh:
                fh.write(diffs[who])
        prompt = JUDGE.format(
            files=" and ".join("change-%d.diff" % n for n in labels),
            marks=", ".join('"change_%d": "met|partial|missed", "evidence_%d": "file"' % (n, n) for n in labels),
            extras=", ".join('"extra_%d": "..."' % n for n in labels))
        command = [part.replace("{prompt}", prompt) for part in (cfg.judge_cmd or cfg.agent_cmd)]
        env = {k: v for k, v in os.environ.items() if not k.startswith("DEVGENT_")}
        try:
            code, out = cases.run(command, folder, env=env, timeout=cfg.session_timeout_min * 60)
        except OSError as exc:
            return {"ran": False, "why": "could not start the judge: %s" % exc}
    finally:
        shutil.rmtree(folder, True)
    parsed = parse_judge(out or "", labels)
    if not parsed:
        return {"ran": False, "why": "the judge gave no result that could be read (exit %s)" % code,
                "output": (out or "")[-2000:]}
    parsed.update(ran=True, order=[labels[n] for n in sorted(labels)])
    return parsed


def score(cfg, case, repo, work, info, with_judge=True, with_tests=True, say=print):
    """Everything measured after the run, as a dict merged into the case's result."""
    patterns = [glob_re(p) for p in cfg.test_paths]
    is_test = lambda path: any(p.match(path) for p in patterns)
    skip = [info["artifact_root"], info["scratch"]]
    out = {}
    agent = changed(repo, BASE_TAG, "HEAD", skip)
    diffs = {"agent": diff_text(repo, BASE_TAG, "HEAD", agent), "human": ""}
    out["agent"] = dict(summary(agent, is_test), paths=sorted(agent))
    human = {}
    if case.get("merged_sha"):
        human = changed(cfg.repo, case["base_sha"], case["merged_sha"], skip)
        diffs["human"] = diff_text(cfg.repo, case["base_sha"], case["merged_sha"], human)
        out["human"] = dict(summary(human, is_test), paths=sorted(human))
        # production files only: the two sides rarely name their tests alike
        mine, theirs = ({p for p in files if not is_test(p)} for files in (agent, human))
        both = mine & theirs
        out["overlap"] = {"shared": sorted(both), "only_agent": sorted(mine - theirs),
                          "only_human": sorted(theirs - mine),
                          "recall": round(len(both) / len(theirs), 2) if theirs else None,
                          "precision": round(len(both) / len(mine), 2) if mine else None}
    for who, text in diffs.items():
        with open(os.path.join(work, who + ".diff"), "w", encoding="utf-8") as fh:
            fh.write(text)
    if with_tests and cfg.test_cmd and agent:
        say("  %-12s %s" % ("tests", cfg.test_cmd))
        out["tests"] = run_tests(cfg, repo)
        if human:
            out["human_tests"] = human_tests(cfg, case, repo, human, is_test)
    if with_judge:
        say("  %-12s %s" % ("judge", "grading the change against the ticket"))
        out["judge"] = judge(cfg, case, diffs)
    return out
