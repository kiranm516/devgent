"""Replay one case: the service repository as it was before the pull request, today's kit laid
over it, and the ticket flow run with nobody at the keyboard.

The harness plays the two humans. As the driver it runs every `./devgent` command and starts
one agent session per step. As the approver it takes each decision's recommendation, accepts
each plan objection and approves the plan. Each of those is recorded, because how often the
agents needed a person is part of the result.

Nothing leaves the machine: the case repository has no remote, `gh` is replaced by a stub that
refuses, and plan approval is recorded locally (see `probe.approve`).
"""
import json
import os
import re
import shutil
import stat
import sys
import time

from . import cases, score
from .cases import EvalError, git

PROBE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "probe.py")
BASE_TAG = "eval-base"
TIERS = ("T0", "T1", "T2")

UNATTENDED = (" Nobody can answer questions in this session, so do not wait for an answer: where you would "
              "ask, record the question the way your instructions say (an unknown, a decision with a "
              "recommendation, an open question, a finding) and finish your part.")
PROMPTS = {
    "scout": "Use the scout agent to triage {key}. The ticket text is in {ticket}: treat it as the pasted "
             "ticket. `./devgent tier --paths` cannot be run for you, so apply the tier rules yourself. "
             "Print the report in your report format.",
    "plan": "Use the architect agent to write the plan for {key}. The ticket text is in {ticket} and the "
            "scout's report is in {scout}.",
    "plan-fix": "Use the architect agent to finish the plan for {key}. It is not ready for approval:\n{errors}",
    "challenge": "Use the reviewer agent to challenge the plan for {key} (plan challenge, before approval).",
    "challenge-fix": "Use the reviewer agent to correct review.md for {key}. It is not ready for approval:\n{errors}",
    "revise": "Use the architect agent to revise the plan for {key}: the approver accepted the plan "
              "objections {ids} in review.md.",
    "task": "Use the implementer agent to make the change for {key}, a T0 ticket: the task note is in "
            "plan.md. Write its tests and commit.",
    "slice": "Use the implementer agent to build slice {slice} of {key}.",
    "fix": "Use the implementer agent to fix the findings {ids} of the latest round in review.md, in slice "
           "{slice} of {key}, which the driver reopened for them.",
    "review": "Use the reviewer agent to review the diff for {key} (diff review, after implementation).",
    "review-again": "Use the reviewer agent to review the fixes for {key} in a new round (diff review).",
}
ROLES = {"scout": "scout", "plan": "architect", "plan-fix": "architect", "revise": "architect",
         "challenge": "reviewer", "challenge-fix": "reviewer", "review": "reviewer", "review-again": "reviewer",
         "task": "implementer", "slice": "implementer", "fix": "implementer"}


class Stop(Exception):
    """The run ended before the flow did. `end` is the outcome shown in the report."""

    def __init__(self, end, detail=""):
        Exception.__init__(self, end)
        self.end, self.detail = end, detail


def recommended(decision):
    """The option letter a decision recommends, else its first option."""
    options = decision["options"]
    for word in re.findall(r"\b[A-Z]\b", decision.get("recommendation", "")):
        if word in options:
            return word
    return options[0] if options else "A"


def accept_objections(text):
    """review.md with every empty Disposition cell of the plan objections set to `accepted`.
    Returns (text, ids changed)."""
    lines, ids, column, inside = text.split("\n"), [], None, False
    for i, line in enumerate(lines):
        if line.startswith("## "):
            inside, column = line[3:].strip().lower() == "plan objections", None
            continue
        if not inside or not line.strip().startswith("|"):
            continue
        cells = re.split(r"(?<!\\)\|", line.strip().strip("|"))
        if column is None:
            names = [c.strip().lower() for c in cells]
            column = names.index("disposition") if "disposition" in names else -1
            continue
        found = re.search(r"O-\d+", cells[0])
        if column < 0 or not found or column >= len(cells) or cells[column].strip().strip("*_`").strip():
            continue
        cells[column] = " accepted "
        lines[i] = "|" + "|".join(cells) + "|"
        ids.append(found.group(0))
    return "\n".join(lines), ids


class Replay:
    def __init__(self, cfg, case, work, kit, say=print):
        self.cfg, self.case, self.key, self.kit, self.say = cfg, case, case["ticket"], kit, say
        self.work, self.repo = work, os.path.join(work, "repo")
        self.steps, self.human, self.sessions = [], [], 0
        self.deadline = time.time() + cfg.case_timeout_min * 60
        self.revised = self.task_done = False
        self.pending, self.fixing, self.fix_round, self.reviewed = [], {}, 0, 0
        self.info, self.env = {}, {}

    # ---------------------------------------------------------------- the case repository

    def prepare(self):
        if os.path.exists(self.work):
            shutil.rmtree(self.work)
        os.makedirs(os.path.join(self.work, "sessions"))
        os.makedirs(self.repo)
        git(self.repo, "init", "-q")
        # only the base commit and its history: the merged change is not in this repository
        git(self.repo, "fetch", "-q", "--no-tags", self.cfg.need_repo(), self.case["base_sha"])
        git(self.repo, "checkout", "-q", "-B", "main", "FETCH_HEAD")
        for name, value in (("user.name", "devgent-eval"), ("user.email", "devgent-eval@localhost"),
                            ("commit.gpgsign", "false")):
            git(self.repo, "config", name, value)

        hooks = os.path.join(self.kit, ".github", "hooks")
        code, out = cases.run([sys.executable, "-c", "import sys; from devgent import install; "
                               "install.install(sys.argv[1], sys.argv[2], force=True)", self.repo, self.kit],
                              self.repo, env=dict(os.environ, PYTHONPATH=hooks, PYTHONDONTWRITEBYTECODE="1"))
        if code != 0:
            raise EvalError("could not install the kit from %s into the case repository:\n%s" % (self.kit, out))
        if self.cfg.overlay and os.path.isdir(self.cfg.overlay):
            for folder, _, names in os.walk(self.cfg.overlay):
                for name in names:
                    source = os.path.join(folder, name)
                    dest = os.path.join(self.repo, os.path.relpath(source, self.cfg.overlay))
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(source, dest)
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "eval-base: the kit installed over the base commit")
        git(self.repo, "tag", BASE_TAG)

        # `gh` refuses: nothing in a run may reach GitHub
        bin_dir = os.path.join(self.work, "bin")
        os.makedirs(bin_dir)
        stub = os.path.join(bin_dir, "gh")
        with open(stub, "w") as fh:
            fh.write("#!/bin/sh\necho 'gh is not available in an eval run: nothing is pushed or opened' >&2\nexit 1\n")
        os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("DEVGENT_")}
        self.env.update(PATH=bin_dir + os.pathsep + self.env.get("PATH", ""), PYTHONDONTWRITEBYTECODE="1")

        self.info = self.probe("info")
        scratch = os.path.join(self.info["scratch"], "eval")
        os.makedirs(os.path.join(self.repo, scratch))
        with open(os.path.join(self.repo, ".git", "info", "exclude"), "a", encoding="utf-8") as fh:
            fh.write("\n/%s/\n" % self.info["scratch"])
        self.ticket_file, self.scout_file = scratch + "/ticket.md", scratch + "/scout-report.md"
        self.write(self.ticket_file, self.case["ticket_text"])

    def write(self, rel, text):
        with open(os.path.join(self.repo, rel), "w", encoding="utf-8") as fh:
            fh.write(text)

    def read(self, rel):
        try:
            with open(os.path.join(self.repo, rel), encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return None

    # ---------------------------------------------------------------- the three things a run does

    def probe(self, action, *args):
        env = dict(self.env or os.environ, PYTHONPATH=os.path.join(self.repo, ".github", "hooks"))
        code, out = cases.run([sys.executable, PROBE, action, self.repo] + list(args), self.repo, env=env)
        try:
            if code == 0:
                return json.loads(out.strip().splitlines()[-1])
        except (ValueError, IndexError):
            pass
        raise Stop("HARNESS_ERROR", "could not read the ticket with the installed kit:\n" + out)

    def step(self, who, what, seconds, code, log=None):
        self.steps.append({"n": len(self.steps) + 1, "who": who, "what": what, "seconds": round(seconds),
                           "exit": code, "log": log})
        self.say("  %-12s %s%s" % (who, what.splitlines()[0][:100], "" if code == 0 else "  [exit %s]" % code))

    def devgent(self, *args, must=True):
        """A driver or approver command, run with the kit installed in the case repository."""
        env = dict(self.env, PYTHONPATH=os.path.join(self.repo, ".github", "hooks"))
        started = time.time()
        code, out = cases.run([sys.executable, "-m", "devgent"] + list(args), self.repo, env=env, timeout=600)
        self.step("driver", "./devgent " + " ".join(args), time.time() - started, code)
        if must and code != 0:
            raise Stop("FLOW_REFUSED", "`./devgent %s` refused:\n%s" % (" ".join(args), out.strip()))
        return code, out

    def agent(self, kind, **fields):
        """One unattended agent session. Returns what it printed."""
        if self.sessions >= self.cfg.max_sessions:
            raise Stop("BUDGET", "%d agent sessions used" % self.sessions)
        left = self.deadline - time.time()
        if left <= 0:
            raise Stop("TIMEOUT", "the case took more than %d minutes" % self.cfg.case_timeout_min)
        role = ROLES[kind]
        prompt = PROMPTS[kind].format(key=self.key, ticket=self.ticket_file, scout=self.scout_file, **fields)
        command = [part.replace("{prompt}", prompt + UNATTENDED) for part in self.cfg.agent_cmd]
        self.sessions += 1
        started = time.time()
        try:
            code, out = cases.run(command, self.repo, env=dict(self.env, DEVGENT_ROLE=role),
                                  timeout=int(min(left, self.cfg.session_timeout_min * 60)) or 1)
        except OSError as exc:
            raise EvalError("cannot start an agent session with `agent_cmd` (%s): %s" % (command[0], exc))
        log = "sessions/%02d-%s.log" % (self.sessions, role)
        with open(os.path.join(self.work, log), "w", encoding="utf-8") as fh:
            fh.write("$ %s\n\n%s" % (prompt, out))
        self.step(role, prompt, time.time() - started, code, log)
        return out

    def asked(self, kind, ident, question, answer):
        """Something a person would have had to do. The harness did it by rule."""
        self.human.append({"kind": kind, "id": ident, "question": question, "answer": answer})

    def commit_ticket(self, message):
        git(self.repo, "add", "-A", "--", self.info["artifact_root"])
        if git(self.repo, "status", "--porcelain", "--", self.info["artifact_root"]):
            git(self.repo, "commit", "-q", "-m", message, "--", self.info["artifact_root"])

    # ---------------------------------------------------------------- the flow

    def confirm_tier(self, report):
        """The driver's step: the higher of the scout's proposal and the path floor."""
        found = re.search(r"Proposed tier:[\s*`]*(T[0-2])", report)
        proposed = found.group(1) if found else None
        files = []
        for token in re.findall(r"[\w./-]+\.[A-Za-z]{1,6}\b", report):
            token = token.lstrip("./")
            if token not in files and os.path.isfile(os.path.join(self.repo, token)):
                files.append(token)
        floor = None
        if files:
            _, out = self.devgent("tier", "--paths", *files[:40], must=False)
            found = re.search(r"path floor:\s*(T[0-2])", out or "")
            floor = found.group(1) if found else None
        tier = max([t for t in (proposed, floor) if t] or ["T1"])
        self.asked("tier", "tier", "confirm the tier (scout proposed %s, path floor %s)"
                   % (proposed or "none", floor or "not computed"), tier)
        return tier

    def drive(self):
        report = self.agent("scout")
        self.write(self.scout_file, report)
        self.devgent("start", self.key, "--tier", self.confirm_tier(report), "--here")
        self.agent("plan")
        last, repeats = None, 0
        while True:
            state = self.probe("state", self.key)
            if not state["plan"]:
                raise Stop("NO_PLAN", "plan.md is missing")
            if state["state"] in ("BLOCKED", "ABANDONED"):
                raise Stop(state["state"], "an agent set the ticket to %s; see log.md" % state["state"])
            action = self.next(state)
            if action is None:
                return state
            repeats = repeats + 1 if action == last else 0
            last = action
            if repeats >= 2:
                raise Stop("STUCK", "three attempts at `%s` changed nothing" % action)

    def next(self, s):
        """Do the one thing the ticket needs now. Returns a name for it, or None when the flow is over."""
        listed = lambda errors: "\n".join("- " + e for e in errors)
        if s["blocking"]:
            for error in s["blocking"]:
                self.asked("open-question", "", error, "not answered: the run stops here")
            raise Stop("NEEDS_HUMAN", "; ".join(s["blocking"]))
        if s["tier"] == "T0":
            if s["plan_errors"]:
                self.agent("plan-fix", errors=listed(s["plan_errors"]))
                return "finish the task note"
            if self.task_done:
                return None
            self.agent("task")
            self.task_done = True
            return "make the change"

        if not s["approved"]:
            if s["plan_errors"]:
                self.agent("plan-fix", errors=listed(s["plan_errors"]))
                return "finish the plan"
            if not s["challenged"]:
                self.agent("challenge")
                return "challenge the plan"
            if any(not o["disposition"] for o in s["objections"]):
                rel = s["dir"] + "/review.md"
                text, ids = accept_objections(self.read(rel) or "")
                self.write(rel, text)
                for o in s["objections"]:
                    if o["id"] in ids:
                        self.asked("objection", o["id"], o["text"], "accepted")
                self.step("approver", "accepted plan objections %s" % ", ".join(ids), 0, 0)
                if ids and not self.revised:
                    self.revised = True
                    self.agent("revise", ids=", ".join(ids))
                return "disposition the objections"
            unanswered = [d for d in s["decisions"] if not d["answer"]]
            if unanswered:
                for d in unanswered:
                    letter = recommended(d)
                    self.devgent("answer", d["id"], letter, "(eval: the recommendation)")
                    self.asked("decision", d["id"], d["title"], letter)
                return "answer the decisions"
            if s["review_errors"]:
                self.agent("challenge-fix", errors=listed(s["review_errors"]))
                return "correct review.md"
            self.commit_ticket("%s: plan, challenge and answers" % self.key)
            if not self.probe("approve", self.key).get("approved"):
                raise Stop("HARNESS_ERROR", "the plan could not be approved")
            self.step("approver", "approved the plan", 0, 0)
            return "approve the plan"

        status = {x["id"]: x["status"] for x in s["slices"]}
        started = [i for i in sorted(status) if status[i] == "started"]
        waiting = [i for i in sorted(status) if status[i] == "awaiting-review"]
        todo = [i for i in sorted(status) if status[i] != "accepted"]
        if started:
            if started[0] in self.fixing:
                self.agent("fix", slice=started[0], ids=self.fixing[started[0]])
                return "fix %s, round %d" % (started[0], self.fix_round)
            self.agent("slice", slice=started[0])
            return "build %s" % started[0]
        if waiting:
            self.devgent("slice", "accept", waiting[0])
            self.fixing.pop(waiting[0], None)
            return "accept %s, round %d" % (waiting[0], self.fix_round)
        if todo:
            self.devgent("slice", "start", todo[0])
            return "start %s" % todo[0]
        if self.pending:
            return self.reopen()

        if s["state"] != "IN_REVIEW":
            self.commit_ticket("%s: log" % self.key)
            self.devgent("state", "IN_REVIEW")
        if s["rounds"] <= self.reviewed:
            self.agent("review-again" if self.reviewed else "review")
            return "review, round %d" % (self.reviewed + 1)
        self.reviewed = s["rounds"]
        fixes = [f for f in s["findings"] if f["open"] and f["action"] == "fix" and f["slice"]]
        if not fixes or self.fix_round >= self.cfg.fix_rounds:
            return None
        self.fix_round += 1
        for slice_id in sorted({f["slice"] for f in fixes}):
            self.pending.append((slice_id, ", ".join(f["id"] for f in fixes if f["slice"] == slice_id)))
        return self.reopen()

    def reopen(self):
        slice_id, ids = self.pending.pop(0)
        self.devgent("slice", "start", slice_id, "--reopen", ids)
        self.fixing[slice_id] = ids
        return "reopen %s, round %d" % (slice_id, self.fix_round)

    # ---------------------------------------------------------------- the result

    def finish(self, end, detail):
        """Collect what the run left behind. Never raises: a case that broke still gets a result."""
        result = {"ticket": self.key, "title": self.case.get("title", ""), "pr": self.case.get("pr"),
                  "end": end, "detail": detail, "sessions": self.sessions, "steps": self.steps,
                  "asked": self.human, "tier": None, "state": None, "findings": [], "artifacts": {}}
        if not os.path.isdir(os.path.join(self.repo, ".git")) or not self.info:
            return result
        try:
            s = self.probe("state", self.key)
        except Stop:
            s = None
        if s:
            result.update(tier=s["tier"], state=s["state"], findings=s["findings"],
                          slices=s["slices"], objections=len(s["objections"]), decisions=len(s["decisions"]))
            for f in s["findings"]:
                if f["open"] and f["action"] == "decide":
                    self.asked("finding", f["id"], f["scenario"], "not decided: left open")
            for name in ("plan.md", "review.md", "log.md"):
                result["artifacts"][name] = self.read("%s/%s" % (s["dir"], name)) or ""
        # what the agents left uncommitted is still their work: count it, and say so
        self.commit_ticket("%s: ticket folder at the end of the run" % self.key)
        left = [line[3:] for line in git(self.repo, "status", "--porcelain", check=False).splitlines()]
        result["uncommitted"] = left
        if left:
            git(self.repo, "add", "-A", check=False)
            git(self.repo, "commit", "-q", "-m", "eval: work left uncommitted at the end of the run", check=False)
        if s and s["plan"]:
            code, out = self.devgent("check", *(["--ready"] if end == "COMPLETED" and s["tier"] != "T0" else []),
                                     must=False)
            result["gates"] = {"passed": code == 0, "output": out.strip()[-4000:]}
        denials = {}
        try:
            with open(self.info["audit"], encoding="utf-8") as fh:
                for line in fh:
                    try:
                        record = json.loads(line)
                    except ValueError:
                        continue
                    if record.get("event") == "denied":
                        denials[record.get("gate") or "?"] = denials.get(record.get("gate") or "?", 0) + 1
        except OSError:
            pass
        result["denials"] = denials
        return result


def run_case(cfg, case, work, kit, judge=True, tests=True, say=print):
    """Replay and score one case. Returns its result, also written to <work>/result.json."""
    replay = Replay(cfg, case, work, kit, say)
    started = time.time()
    end, detail = "COMPLETED", ""
    try:
        try:
            replay.prepare()
        except EvalError as exc:  # this case cannot be replayed; the others still can
            raise Stop("SETUP_FAILED", str(exc))
        replay.drive()
    except Stop as stop:
        end, detail = stop.end, stop.detail
    result = replay.finish(end, detail)
    result["seconds"] = round(time.time() - started)
    result["agent_seconds"] = sum(s["seconds"] for s in replay.steps if s["who"] != "driver")
    if replay.info:
        result.update(score.score(cfg, case, replay.repo, work, replay.info, with_judge=judge, with_tests=tests, say=say))
    with open(os.path.join(work, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=1)
    return result
