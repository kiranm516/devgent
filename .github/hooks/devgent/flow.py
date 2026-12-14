"""Driver and approver commands: start a ticket, move slices and state, record overrides and
answers, send the ticket to GitHub, and show where the ticket stands and what to do next."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

from . import ci, config, hook, refs, sanity as sanity_run, stats, ticket as tk, view

# structure errors only the approver can clear: the plan is ready to send while these are open
APPROVER_OWNED = re.compile(r"has no approver's answer|needs a disposition|rejected without a reason"
                            r"|deferred without a named person")


class FlowError(Exception):
    pass


def _active(root):
    settings = tk.load_settings(root)
    ticket = tk.resolve_ticket(root, settings)
    if ticket is None:
        raise FlowError("no active ticket: the branch name must contain the ticket id. Start one with "
                        "`./devgent start <ticket-id> --tier T1` and work inside the worktree it creates; "
                        "`./devgent status` lists the tickets already open in worktrees")
    if ticket.read("log.md") is None:
        raise FlowError("%s is missing" % ticket.rel("log.md"))
    return settings, ticket


def _set_state(ticket, state, reason):
    path = os.path.join(ticket.root, ticket.rel("log.md"))
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().split("\n")
    old = ticket.log().state or "?"
    if old == state:
        return
    if lines[0].startswith("state:"):
        lines[0] = "state: %s" % state
    else:
        lines.insert(0, "state: %s" % state)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    ticket.append_log("state %s -> %s%s" % (old, state, ": " + reason if reason else ""))


def _triage_tier(root, settings, tier, paths):
    """The tier a new ticket starts at: the path floor for `paths` (the files the scout listed),
    or `tier` when it is higher. A tier below the floor is raised, never taken."""
    if not paths:
        if not tier:
            raise FlowError("a new ticket needs a tier: pass `--paths <files the scout listed>` to take the "
                            "path floor, or `--tier T0|T1|T2`")
        return tier
    changes = [(p.replace(os.sep, "/"), not os.path.exists(os.path.join(root, p))) for p in paths]
    floor, reasons = settings.tier_floor(changes)
    chosen = tier if tier and config.tier_at_least(tier, floor) else floor
    print("tier %s (path floor %s)" % (chosen, floor))
    print("\n".join("  " + r for r in reasons) or "  no path rule matches these files")
    if tier and tier != chosen:
        print("  --tier %s is below the floor: only a human lowers a tier, with "
              "`./devgent override tier-floor <reason>`" % tier)
    return chosen


def triage_report(root, settings, ticket_id):
    """The scout's saved report for a ticket as (file, text, proposed tier or None, files likely
    to change), or None when there is none. The scout writes it in the scratch folder of the
    checkout it ran in, which is where `start` runs too."""
    rel = "%s/triage-%s.md" % (settings.scratch_dir, ticket_id)
    try:
        with open(os.path.join(root, rel), encoding="utf-8") as fh:
            text = fh.read().strip()
    except OSError:
        return None
    tier = re.search(r"(?im)^\W*Proposed tier\W+(T[012])\b", text)
    files, listing = [], False
    for line in text.splitlines():
        bullet = re.match(r"\s*[-*]\s+`?([^`\s]+)", line)
        if re.match(r"\W*Files likely to change\b", line, flags=re.I):
            listing = True
        elif listing and bullet:
            files.append(bullet.group(1).split(":")[0])
        elif listing and line.strip():
            listing = False
    return rel, text, tier.group(1) if tier else None, files


ROUTES = ("ticket", "refine", "idea", "investigate")


def triage_route(text):
    """(route, why) from the `Route:` line of the scout's report: what the scout suggests doing
    with the work before a ticket is started. A report without the line is a normal ticket."""
    m = re.search(r"(?im)^[ \t>*_#-]*Route[*_]*[ \t]*:[ \t*_]*(%s)\b[ \t:,.()-]*(.*?)\)?[ \t]*$" % "|".join(ROUTES),
                  text or "")
    return (m.group(1).lower(), m.group(2).strip()) if m else ("ticket", "")


# How much an agent explains and how it asks: the driver's own preference, kept out of git.
# It changes prompts only: no gate, check or rule reads it.
GUIDES = {
    "brief": "The driver asked for brief guidance: ask only what they alone can answer, put the questions that "
             "remain in one list, each with the answer you recommend, so one reply accepts or changes them, and "
             "report in a few lines. Nothing counts as confirmed that they did not confirm, and every check and "
             "rule applies as always. Where this differs from how your own instructions say to ask or report, "
             "this is the driver's choice for asking and reporting, and for nothing else.",
    "full": "The driver asked for full guidance: before a question, say in a sentence why it matters and what "
            "you would choose; when you stop or a gate refuses you, say what happened, why the rule is there "
            "and the exact command that comes next; end by saying what happens next and who does it. Where this "
            "differs from how your own instructions say to ask or report, this is the driver's choice for asking "
            "and reporting, and for nothing else.",
}


def guide(root):
    """The driver's guidance level, `brief` or `full`, or None: DEVGENT_GUIDE, else what
    `./devgent guide` saved for this repository (in .git, shared by its worktrees)."""
    level = os.environ.get("DEVGENT_GUIDE", "").strip().lower()
    if not level:
        try:
            with open(os.path.join(tk.state_dir(root), "guide"), encoding="utf-8") as fh:
                level = fh.read().strip().lower()
        except (OSError, tk.GitError):
            level = ""
    return level if level in GUIDES else None


def set_guide(root, level=None):
    """`./devgent guide [brief|full|off]`: show or save the driver's guidance level."""
    path = os.path.join(tk.state_dir(root), "guide")
    if level in GUIDES:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(level + "\n")
    elif level == "off":
        if os.path.exists(path):
            os.remove(path)
    elif level:
        raise FlowError("guidance is one of: %s, off" % ", ".join(sorted(GUIDES)))
    now = guide(root)
    print("guidance: %s" % (now or "off (each agent asks and reports as its own file says)"))
    if now:
        print("  every agent `./devgent go` starts is told: %s" % GUIDES[now])
    if os.environ.get("DEVGENT_GUIDE", "").strip():
        print("  DEVGENT_GUIDE is set in this shell and comes first")
    if not level:
        print("  `./devgent guide brief` for fewer, batched questions; `full` for the reasons and the next "
              "command spelled out; `off` for neither. It is yours alone: kept in .git, never committed, and "
              "no gate reads it")
    return 0


def _paste_triage(root, ticket, text):
    """Put the scout's report under `## Triage` in a scaffolded plan.md, in place of the comment."""
    path = os.path.join(root, ticket.rel("plan.md"))
    with open(path, encoding="utf-8") as fh:
        plan = fh.read()
    new = re.sub(r"(?s)(\n## Triage\n\n)<!--.*?-->\n", lambda m: m.group(1) + text + "\n", plan, count=1)
    if new == plan:
        return False
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new)
    return True


def _carry_notes(root, dest, settings, ticket_id):
    """Copy the driver's notes, the refinement and the references for a ticket from this checkout's
    scratch folder into the new worktree's, where the ticket's agents run. Scratch files are not
    committed, so nothing else brings them along. A file already there is left alone."""
    carried = []
    for name in ("notes-%s.md" % ticket_id, "refinement-%s.md" % ticket_id):
        src = os.path.join(root, settings.scratch_dir, name)
        to = os.path.join(dest, settings.scratch_dir, name)
        if os.path.isfile(src) and not os.path.exists(to):
            os.makedirs(os.path.dirname(to), exist_ok=True)
            shutil.copyfile(src, to)
            carried.append(name)
    if refs.carry(root, dest, settings, ticket_id):
        carried.append("its references (%s)" % refs.folder(settings, ticket_id))
    if carried:
        print("copied %s into %s/%s for the ticket's agents" % (" and ".join(carried), dest, settings.scratch_dir))


def _who(root):
    return tk.git(root, "config", "user.name", check=False) or os.environ.get("USER", "unknown")


def _scaffold(where, settings, ticket_id, tier, report, idea=False):
    ci.new_ticket(where, ticket_id, tier, idea)
    ticket = tk.Ticket(where, settings, ticket_id)
    ticket.append_log("ticket started, tier %s,%s by %s" % (tier, " idea mode," if idea else "", _who(where)))
    if report and _paste_triage(where, ticket, report[1]):
        print("put the scout's report (%s) under `## Triage` in %s" % (report[0], ticket.rel("plan.md")))
    if not ticket.committed:
        tk.keep_record_out(where, settings)
        print("%s is kept out of git (`record.commit: false`): nothing commits it" % ticket.dir)
        return
    # committed at once: the tier the ticket started at is then on record, and the hook and CI
    # refuse a plan.md that later declares a lower one without a human override
    try:
        _commit_record(where, ticket, ticket.plan(), "ticket started, tier %s" % tier)
    except tk.GitError as exc:
        print("note: the ticket folder is not committed (%s): commit it before an agent starts" % exc)


def _idea_tier(tier):
    """An idea ticket has slices and a true-up, so it is never T0."""
    if tier == "T0":
        print("idea mode starts at T1: a T0 change needs no plan (start it without --idea)")
        return "T1"
    return tier


def start(root, ticket_id, tier=None, here=False, path=None, paths=None, idea=False):
    """Create the ticket's worktree and branch (unless already on its branch) and scaffold its folder.
    Returns the folder the ticket lives in.

    The default is one git worktree per ticket, so several tickets can be worked on at once:
    the checkout `start` runs in keeps its branch, and the ticket lives in its own folder next to
    the main checkout (`worktrees.dir` in the settings, or `--path`, say where). `here` switches
    this checkout to the new branch instead, as `git switch -c` would. `idea` scaffolds an idea
    plan: the driver agrees to an approach, and the full plan is written before review.
    """
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket_id):
        raise FlowError("invalid ticket id %r: use letters, digits, '.', '_' and '-'" % ticket_id)
    settings = tk.load_settings(root)
    folder = "%s/%s" % (settings.artifact_root, ticket_id)
    if os.path.exists(os.path.join(root, folder)):
        raise FlowError("%s already exists" % folder)
    report = triage_report(root, settings, ticket_id)
    if report and not paths and (report[2] or report[3]):
        # the scout proposes, the path rules set the floor, and --tier still raises it
        paths = report[3] or None
        tier = max([t for t in (tier, report[2]) if t], default=None)  # none named: the path floor decides
        print("from the scout's report %s: proposed tier %s, files likely to change: %d"
              % (report[0], report[2] or "none", len(report[3])))
    if idea and not tier and not paths:
        tier = "T1"  # nobody knows the files yet; the hook raises it when a slice reaches a T2 path
    go_on = "the architect on %s/plan.md" % folder
    if idea:
        go_on = "the architect on the approach, with you; `./devgent agree` once you agree to it"
    # .git/info/exclude is shared by every worktree of the repository
    tk.git_exclude(root, "/%s/" % settings.scratch_dir, "scratch files; never commit them")
    branch = tk.git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    if tk._names(ticket_id, branch) or here:
        tier = _triage_tier(root, settings, tier, paths)
        tier = _idea_tier(tier) if idea else tier
        if not tk._names(ticket_id, branch):
            tk.git(root, "switch", "-c", ticket_id)
            print("switched to new branch %s" % ticket_id)
        _scaffold(root, settings, ticket_id, tier, report, idea)
        print("next: `./devgent go` starts %s; `./devgent status` shows what it still lacks" % go_on)
        return root

    for other, other_branch in tk.worktrees(root):
        if other_branch and tk._names(ticket_id, other_branch):
            raise FlowError("%s is already checked out at %s (branch %s): `cd` there and run `./devgent status`"
                            % (ticket_id, other, other_branch))
    dest = os.path.abspath(path) if path else tk.worktree_path(root, settings, ticket_id)
    if os.path.exists(dest):
        raise FlowError("%s already exists; remove it or pass --path" % dest)
    local = tk.git(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + ticket_id, check=False)
    remote = tk.git(root, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + ticket_id, check=False)
    # joining a ticket whose folder is on its branch already needs no tier: the plan carries it
    if not ((local or remote) and tk.git(root, "ls-tree", "--name-only", local or remote, "--", folder, check=False)):
        tier = _triage_tier(root, settings, tier, paths)
        tier = _idea_tier(tier) if idea else tier
    if local:
        origin = "existing branch %s" % ticket_id
        tk.git(root, "worktree", "add", dest, ticket_id)
    elif remote:
        origin = "origin/%s" % ticket_id
        tk.git(root, "worktree", "add", "--track", "-b", ticket_id, dest, "origin/" + ticket_id)
    else:
        origin = "new branch %s from %s" % (ticket_id, branch if branch != "HEAD" else "detached HEAD")
        tk.git(root, "worktree", "add", "-b", ticket_id, dest, "HEAD")
    print("created worktree %s (%s)" % (dest, origin))
    _carry_notes(root, dest, settings, ticket_id)
    if os.path.exists(os.path.join(dest, folder)):
        print("%s is already there; nothing scaffolded" % folder)
    else:
        _scaffold(dest, settings, ticket_id, tier, report, idea)
    print("next: `cd %s`, then `./devgent go` starts %s; `./devgent status` shows what it still lacks"
          % (dest, go_on))
    return dest


def _pull_request_times(root):
    """(when the branch's pull request was opened, [(when, who) of its approving reviews]) as
    GitHub has them, or None when it cannot be asked."""
    if not tk.git(root, "remote", check=False):
        return None
    out, err = tk._gh(root, "pr", "view", "--json", "createdAt,reviews")
    if err:
        return None
    try:
        data = json.loads(out)
        stamp = lambda text: text[:16] + "Z"
        return stamp(data["createdAt"]), [
            (stamp(r["submittedAt"]), (r.get("author") or {}).get("login") or "unknown")
            for r in data.get("reviews") or [] if r.get("state") == "APPROVED" and r.get("submittedAt")]
    except (ValueError, KeyError, TypeError):
        return None


def _github_marks(root, ticket):
    """Before the first slice starts, write down when the plan was sent and approved, with the
    times GitHub recorded, so `./devgent stats` can time the approval however it was given:
    through `./devgent approve` or in the GitHub UI, on a pull request opened by any means."""
    times = _pull_request_times(root)
    if not times:
        return
    text = ticket.read("log.md") or ""
    if not re.search(r"(?m)^- \S+ ticket sent\b", text):
        ticket.append_log("ticket sent: pull request opened (time from GitHub)", when=times[0])
    if times[1] and not re.search(r"(?m)^- \S+ plan approved\b", text):
        when, who = max(times[1])
        ticket.append_log("plan approved by %s (time from GitHub)" % who, when=when)


def _ready_time(root):
    """When GitHub saw the branch's pull request leave draft, or None."""
    if not tk.git(root, "remote", check=False):
        return None
    number, err = tk._gh(root, "pr", "view", "--json", "number", "-q", ".number")
    if err:
        return None
    out, err = tk._gh(root, "api", "--paginate", "repos/{owner}/{repo}/issues/%s/timeline" % number.strip(),
                      "-q", '.[] | select(.event == "ready_for_review") | .created_at')
    times = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return times[-1][:16] + "Z" if times and not err else None


def _github_review_marks(root, ticket):
    """When the driver records the diff approval, write down when GitHub saw the pull request
    become ready (if `./devgent ready` did not) and when it was approved, for `./devgent stats`."""
    text = ticket.read("log.md") or ""
    if not re.search(r"(?m)^- \S+ ticket ready\b", text):
        when = _ready_time(root)
        if when:
            ticket.append_log("ticket ready for the diff review (time from GitHub)", when=when)
    # the plan's approval is an approving review too: the diff's is one given after the pull
    # request was ready
    readied = re.findall(r"(?m)^- (\S+) ticket ready\b", ticket.read("log.md") or "")
    times = _pull_request_times(root)
    after = [review for review in (times[1] if times else []) if readied and review[0] >= readied[-1]]
    if after:
        when, who = max(after)
        ticket.append_log("diff approved by %s (time from GitHub)" % who, when=when)


def _one_line(text):
    return " ".join((text or "").split())


def _not_ready(root, settings, ticket, plan, log, slice_id):
    """Why `slice_id` cannot go to review yet: uncommitted work, or what the slice gates
    would refuse in CI. Found here, the fix is one more commit; found after a push, it is
    a history rewrite."""
    out = []
    for line in tk.git(root, "status", "--porcelain", "--untracked-files=all", check=False).splitlines():
        # `tk.git` strips its output, so the first line may have lost the leading status blank
        path = (line[3:] if line[2:3] == " " else line[2:]).split(" -> ")[-1].strip('"')
        untracked = line.startswith("??")
        if settings.ticket_of(path) or (untracked and not config.matches(path, plan.slices[slice_id])):
            continue
        out.append("%s is not committed" % path)
    if out:
        out.append("commit the slice with the trailer `Slice: %s` first" % slice_id)
    base = tk.default_base(root)
    if base:
        out += ci.slice_errors(root, settings, plan, log, base, slice_id)
    return out


def _interactive():
    return sys.stdin.isatty()


def _run_check(root, command):
    """Run a slice's exit check in the shell, showing its output as it comes. Returns the exit
    code and the line that says how it ended: the build tool's `BUILD ...` line, else the last one."""
    proc = subprocess.Popen(command, shell=True, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, errors="replace")
    last = verdict = ""
    try:
        with proc.stdout:
            for line in proc.stdout:
                sys.stdout.write(line)
                if line.strip():
                    last = line.strip()
                    if re.search(r"\bBUILD [A-Z]+", line):
                        verdict = last
        return proc.wait(), (verdict or last)[:160]
    except KeyboardInterrupt:
        proc.kill()
        proc.wait()
        raise


def _slice_files(root, slice_id):
    """The files the slice's commits changed."""
    base = tk.default_base(root)
    listed = tk.git(root, "log", "--format=", "--name-only", "--no-renames", "-E", "-i", "--grep",
                    "^Slice: %s[[:space:]]*$" % slice_id, *(["%s..HEAD" % base] if base else []), check=False)
    return {line.strip('"') for line in listed.splitlines()}


def _dirty(root, settings):
    """Whether the working tree holds changes outside the ticket folders."""
    for line in tk.git(root, "status", "--porcelain", "--untracked-files=all", check=False).splitlines():
        path = (line[3:] if line[2:3] == " " else line[2:]).split(" -> ")[-1].strip('"')
        if not settings.ticket_of(path):
            return True
    return False


def _exit_check(root, settings, ticket, plan, slice_id):
    """Before the driver accepts a slice: name the test files the slice deleted or switched
    tests off in, and offer to run the slice's exit check here, as the driver, so that log.md
    holds a result a person saw instead of the implementer's word. A failure is recorded and
    the driver decides; a command the hook would refuse an agent is not offered."""
    facts, mine = view.diff_facts(root, settings) or {}, None
    for label, paths in (("deleted the test file", facts.get("deleted")),
                         ("added `@Disabled` or `@Ignore` in", facts.get("off"))):
        if paths:
            mine = _slice_files(root, slice_id) if mine is None else mine
            for path in sorted(set(paths) & mine):
                print("note: %s %s %s" % (slice_id, label, path))
    found = re.search(r"`([^`]+)`", plan.slice_info.get(slice_id, {}).get("exit check", ""))
    if not found or not _interactive():
        return
    command = "".join(ch for ch in found.group(1).strip() if ch.isprintable())
    try:
        hook.check_shell(command, settings, root)
    except hook.Deny as deny:
        print("exit check `%s` not offered: %s" % (command, deny.reason))
        return
    if _ask("Run %s's exit check now, in this shell? Read it first:\n  %s\n[y/N, Enter skips] "
            % (slice_id, command)).lower() not in ("y", "yes"):
        print("exit check not run; the pull request will say so")
        return
    try:
        code, line = _run_check(root, command)
    except KeyboardInterrupt:
        raise FlowError("exit check stopped; nothing recorded, and %s is still awaiting review" % slice_id)
    result = "passed" if code == 0 else "failed"
    # the check ran on the files on disk: say so when they are more than the commit
    sha = (tk.git(root, "rev-parse", "--short", "HEAD", check=False) or "0") + ("+" if _dirty(root, settings) else "")
    ticket.append_log("check %s by %s: %s at %s, `%s`: %s" % (
        slice_id, _who(root).replace(":", " "), result, sha, command, _one_line(line).replace("`", "'") or "no output"))
    print("\nexit check %s (exit code %d); recorded in %s" % (result, code, ticket.rel("log.md")))
    if code and _ask("Accept %s anyway? [y/N] " % slice_id).lower() not in ("y", "yes"):
        raise FlowError("%s is still awaiting review" % slice_id)


def slice_step(root, action, slice_id, message=None, reopen=None):
    settings, ticket = _active(root)
    slice_id = slice_id.upper()
    plan, log = ticket.plan(), ticket.log()
    if plan is None or slice_id not in plan.slices:
        raise FlowError("%s is not defined in plan.md (defined: %s)"
                        % (slice_id, ", ".join(sorted(plan.slices)) if plan and plan.slices else "none"))
    current = log.slice_status.get(slice_id)
    if action == "start":
        others = [s for s in log.active_slices() if s != slice_id]
        waiting = [s for s in log.awaiting_review() if s != slice_id]
        if others:
            raise FlowError("%s is still in progress; one slice at a time" % others[0])
        if waiting:
            raise FlowError("%s is awaiting review; accept it before starting another" % waiting[0])
        if current == "started":
            raise FlowError("%s is already started" % slice_id)
        entry = "slice %s started" % slice_id
        if current == "accepted":
            # a fix round after the diff review: a human reopens the slice and says which findings
            if not _one_line(reopen):
                raise FlowError("%s is already accepted. For a fix round the driver reopens it and names the "
                                "findings: `./devgent slice start %s --reopen \"F-01, F-02\"`" % (slice_id, slice_id))
            entry += ": reopened for %s" % _one_line(reopen)
        elif reopen:
            raise FlowError("%s is not accepted (status: %s); --reopen is for a fix round on an accepted slice"
                            % (slice_id, current or "not started"))
        # the first slice: the plan was sent and approved before this, unless the driver approves
        # it, in which case log.md has the agreement and there may be no pull request yet
        if not log.slice_status and settings.plan_approver != "driver":
            _github_marks(root, ticket)
        ticket.append_log(entry)
        if log.state in ("TRIAGED", "PLANNING", "PLAN_APPROVED", "IN_REVIEW", None):
            _set_state(ticket, "IMPLEMENTING", "")
    elif action == "review":
        if current != "started":
            raise FlowError("%s is not in progress (status: %s)" % (slice_id, current or "not started"))
        problems = _not_ready(root, settings, ticket, plan, log, slice_id)
        if problems:
            raise FlowError("%s is not ready for review:\n  - %s" % (slice_id, "\n  - ".join(problems)))
        if _one_line(message):
            ticket.append_log("report %s: %s" % (slice_id, _one_line(message)))
        ticket.append_log("slice %s awaiting-review" % slice_id)
    else:
        if current != "awaiting-review":
            raise FlowError("%s is not awaiting review (status: %s)" % (slice_id, current or "not started"))
        _exit_check(root, settings, ticket, plan, slice_id)
        ticket.append_log("slice %s accepted" % slice_id)
    expected = {"start": "started", "review": "awaiting-review", "accept": "accepted"}[action]
    now = ticket.log().slice_status.get(slice_id)
    if now != expected:
        raise FlowError("log.md did not take the entry (%s is %s, expected %s); check the end of %s"
                        % (slice_id, now, expected, ticket.rel("log.md")))
    print("%s: %s" % (slice_id, now))
    if action == "accept" and not ticket.log().work_left(plan):
        if plan.idea and (tk.check_plan_structure(plan) or not tk.approval(root, settings, ticket)[0]):
            print("every slice in the plan is accepted. More to build: the architect adds a slice. Done "
                  "building: the architect trues up the plan (`./devgent go`), and it is approved before review")
            return
        _set_state(ticket, "IN_REVIEW", "all slices accepted")
        print("all slices are accepted: state IN_REVIEW. Run the reviewer on the diff, in a new session")
        for hint in filter(None, [_handoff_hint(ticket)]):
            print(hint)


def _slices(plan):
    for slice_id in sorted(plan.slices):
        print("%s: %s\n  paths  %s" % (slice_id, plan.slice_info[slice_id].get("goal", ""),
                                       ", ".join(plan.slices[slice_id])))


def _second_person_slices(settings, plan):
    """[(slice, tier rule)] for the slices whose paths reach files under a `plan_first` rule:
    the driver's agreement does not cover those files, so a second person approves first."""
    out = []
    for slice_id, paths in sorted(plan.slices.items()):
        for path in paths:
            probe = path.replace("**", "x").replace("*", "x")
            rule = settings.plan_first(path) or settings.plan_first(probe) or settings.plan_first(probe, True)
            if rule:
                out.append((slice_id, rule))
                break
    return out


def _typed_yes(what):
    """An agreement is a person's, at a terminal: `_ask` refuses without one."""
    return _ask("Agree to %s? [y/N] " % what).lower() in ("y", "yes")


def agree(root):
    """The driver's agreement, recorded in log.md; only a person runs it. In idea mode it is to
    the approach and the slices of the idea plan, and stands in for the plan approval while the
    ticket is built. Where the driver approves plans (`approval.plan: driver`) it is the plan
    approval itself: the driver answers the open decisions and objections, and the entry names
    the plan.md agreed to, so a later change to the plan needs a new agreement."""
    settings, ticket, plan = _ticket_with_plan(root)
    log = ticket.log()
    by_driver = settings.plan_approver == "driver"
    if plan.idea and (not log.agreed or log.work_left(plan)):
        lacks = tk.check_idea_structure(plan)
        if lacks:
            raise FlowError("nothing to agree to yet:\n  - %s" % "\n  - ".join(lacks))
        _slices(plan)
        if not _typed_yes("the idea plan v%s" % plan.version):
            print("not agreed: nothing was recorded")
            return 1
        ticket.append_log("agreed idea by %s [plan v%s]" % (_who(root), plan.version))
        print("agreed to the idea plan v%s (tier %s). Slices are built and accepted one at a time; the plan may "
              "change between them. Before review the architect trues it up and %s."
              % (plan.version, plan.tier, "you agree to the full plan" if by_driver else "it is approved on GitHub"))
        print("next: `./devgent go`")
        return 0
    if plan.tier == "T0":
        raise FlowError("a T0 ticket has no plan to agree to: the pull request's normal review covers it")
    if not by_driver:
        raise FlowError("a second person approves this repository's plans (`approval.plan: second-person` in %s): "
                        "`./devgent submit`, then the approver's `./devgent approve`. `./devgent agree` is for "
                        "idea mode, and for repositories where the driver approves" % config.SETTINGS_PATH)
    authors, _ = _open_items(settings, ticket)
    if authors:
        raise FlowError("nothing to agree to yet: the plan or its challenge is not complete (`./devgent go` "
                        "starts whoever is due):\n  - %s" % "\n  - ".join(authors))
    if tk.driver_agreement(root, ticket)[0]:
        print("plan v%s is already agreed, and plan.md has not changed since\nnext: `./devgent go`" % plan.version)
        return 0
    _answer_open(root, ticket, plan)
    _, left = _open_items(settings, ticket)
    if left:
        raise FlowError("not agreed, %d still open (what you entered is saved, not committed):\n  - %s\n"
                        "Run `./devgent agree` again" % (len(left), "\n  - ".join(left)))
    plan = ticket.plan()
    _slices(plan)
    if not _typed_yes("plan v%s" % plan.version):
        print("not agreed: nothing was recorded (answers you entered are saved in the ticket folder)")
        return 1
    ticket.append_log("agreed plan by %s [plan v%s %s]" % (_who(root), plan.version, tk.plan_digest(root, ticket)))
    if not tk.driver_agreement(root, ticket)[0]:
        raise FlowError("log.md did not take the agreement; check the end of %s" % ticket.rel("log.md"))
    try:
        _commit_record(root, ticket, plan, "plan v%s, agreed" % plan.version)
    except tk.GitError as exc:
        print("note: the ticket folder is not committed (%s); `./devgent ready` commits it" % exc)
    print("agreed to plan v%s (tier %s). Slices are built and accepted one at a time. Any change to plan.md "
          "from here needs your agreement again." % (plan.version, plan.tier))
    for slice_id, rule in _second_person_slices(settings, plan):
        print("note: %s reaches files under the tier rule %s, which your agreement does not cover: a second "
              "person approves the plan before that slice (`./devgent submit`, then their `./devgent approve`)"
              % (slice_id, rule))
    print("next: `./devgent go`")
    return 0


def _approval(root, settings, ticket, plan, log):
    """(approved, reason) as `next_action` needs it, without asking GitHub when it cannot matter."""
    if plan.tier not in ("T1", "T2"):
        return True, "not needed for T0"
    if plan.idea and (not log.agreed or log.work_left(plan)):
        return False, "idea mode: the plan is approved once it is trued up, before review"
    return tk.approval(root, settings, ticket)


def set_state(root, state, reason):
    _, ticket = _active(root)
    state = state.upper()
    if state == "APPROVED" and ticket.log().state != "APPROVED":
        _github_review_marks(root, ticket)
    if state not in tk.STATES:
        raise FlowError("unknown state %s (one of: %s)" % (state, ", ".join(tk.STATES)))
    if state in ("BLOCKED", "ABANDONED") and not reason:
        raise FlowError("%s needs a reason: name the question and its owner, or why the ticket stopped" % state)
    if state == "PLANNING":  # which plan went back: a later version, once approved, resumes the work
        plan = ticket.plan()
        reason = ("%s [plan v%s]" % (reason, plan.version if plan else "?")).strip()
    _set_state(ticket, state, reason)
    print("state: %s" % state)


def override(root, gate, reason):
    _, ticket = _active(root)
    name, _, scope = gate.partition(":")
    if name not in tk.GATES:
        raise FlowError("unknown gate %s (one of: %s)" % (name, ", ".join(tk.GATES)))
    if scope:  # one slice only, so the gate keeps checking the others
        plan, scope = ticket.plan(), scope.upper()
        if name not in ("slice-size", "slice-paths"):
            raise FlowError("only slice-size and slice-paths can be overridden for one slice (`slice-size:S-03`)")
        if plan is None or scope not in plan.slices:
            raise FlowError("%s is not defined in plan.md" % scope)
        gate = "%s:%s" % (name, scope)
    if not reason.strip():
        raise FlowError("an override needs a reason")
    who = tk.git(root, "config", "user.name", check=False) or os.environ.get("USER", "unknown")
    ticket.append_log("override %s by %s: %s" % (gate, who, reason.strip()))
    print("recorded in %s; commit it so CI sees it. It will be reviewed in the retrospective."
          % ticket.rel("log.md"))


# what `./devgent handoff` asks at a terminal, per field
HANDOFF_ASKS = {
    "not-tested": "What did you not test, and why? (say \"nothing\" and why, if so)",
    "risk": "Where could this break? (the part you trust least)",
    "exercise": "How does QE try it? (environment, flag, test data, one request)",
    "verified": "What did you check by hand, and where?",
}


def _unstated(ticket):
    stated = ticket.log().handoff
    return [name for name, _ in tk.HANDOFF if name not in stated]


def _handoff_hint(ticket):
    """One line that sends the driver to `handoff` while a field is unstated, else nothing."""
    left = _unstated(ticket)
    return ("for QE: `./devgent handoff` asks what you did not test and how to try the change "
            "(%d of %d not stated yet)" % (len(left), len(tk.HANDOFF))) if left else ""


def _handoff_prompt(root, ticket):
    """Ask the driver each field in turn; Enter keeps what is there."""
    stated = ticket.log().handoff
    print("For QE, in the pull request. Enter keeps what is there.\n")
    for name, label in tk.HANDOFF:
        now = stated.get(name, (None, None))[1]
        said = _ask("%s\n%s> " % (HANDOFF_ASKS[name], "  now: %s\n" % now if now else ""))
        if said.strip():
            ticket.append_log("handoff %s by %s: %s" % (name, _who(root).replace(":", " "), _one_line(said)))
        print("")
    left = _unstated(ticket)
    print("%s. `./devgent submit` or `ready` commits it and puts it in the pull request"
          % ("still not stated: %s" % ", ".join(left) if left else "all four are stated"))


def handoff(root, field=None, text=""):
    """What the driver states for QE, as entries in log.md that the pull request description
    shows. Without a field: asks each in turn at a terminal, else lists what each says now."""
    _, ticket = _active(root)
    names = dict(tk.HANDOFF)
    if field is None:
        if _interactive():
            return _handoff_prompt(root, ticket)
        stated = ticket.log().handoff
        for name, label in tk.HANDOFF:
            who, said = stated.get(name, (None, None))
            print("%-11s %s: %s" % (name, label, "%s (%s)" % (said, who) if said else "not stated"))
        print('\nstate one with `./devgent handoff <field> "<text>"`, or run `./devgent handoff` at a terminal '
              "to be asked each; `./devgent view --md` shows them as the pull request will")
        return
    field = field.lower().replace("_", "-")
    field = {"nottested": "not-tested", "untested": "not-tested", "risks": "risk"}.get(field, field)
    if field not in names:
        raise FlowError("unknown field %s (one of: %s)" % (field, ", ".join(n for n, _ in tk.HANDOFF)))
    if not text.strip():
        raise FlowError('say it in words: `./devgent handoff %s "<text>"`; where there is nothing, say so and why'
                        % field)
    ticket.append_log("handoff %s by %s: %s" % (field, _who(root).replace(":", " "), _one_line(text)))
    left = _unstated(ticket)
    print("%s: recorded.%s `./devgent submit` or `ready` commits it and puts it in the pull request"
          % (names[field], " Still not stated: %s." % ", ".join(left) if left else ""))


def answer(root, decision_id, text, quiet=False):
    """Write the approver's answer on a decision's `- Answer:` line in plan.md."""
    _, ticket = _active(root)
    decision_id = decision_id.upper()
    if not text.strip():
        raise FlowError("an answer needs text: an option letter, optionally with a note")
    path = os.path.join(root, ticket.rel("plan.md"))
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().split("\n")
    start = end = slot = None
    in_comment = False
    for i, line in enumerate(lines):
        if in_comment or "<!--" in line:  # the template's example block is not a decision
            in_comment = "-->" not in line.split("<!--")[-1]
            continue
        if start is None:
            if re.match(r"###\s+%s\b" % re.escape(decision_id), line):
                start = i
        elif line.startswith("#"):
            end = i
            break
        elif re.match(r"[-*]\s+\**answer\**\s*:", line, flags=re.I):
            slot = i
    if start is None:
        plan = ticket.plan()
        raise FlowError("%s is not a decision in plan.md (defined: %s)" % (
            decision_id, ", ".join(d["id"] for d in plan.decisions) if plan and plan.decisions else "none"))
    entry = "- Answer: %s" % " ".join(text.split())
    if slot is not None:
        lines[slot] = entry + ("\r" if lines[slot].endswith("\r") else "")
    else:
        end = len(lines) if end is None else end
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, entry)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write("\n".join(lines))
    print("%s: %s" % (decision_id, entry[len("- Answer: "):]))
    if not quiet:
        print("commit plan.md before approving: any change to it cancels an earlier approval "
              "(`./devgent approve` does both)")


DISCUSS = ("Go through what is open for the driver in ticket %s, one item at a time: each decision without an "
           "answer, each open question and each plan objection without a disposition. For each, say what it is "
           "about, the options and what each costs, and what you recommend and why; discuss it, let the driver "
           "decide, and write down only what they confirm.")


def _lacks(errors, limit=6):
    """The first few structure errors as one line an agent without a shell can work from."""
    more = len(errors) - limit
    return "; ".join(errors[:limit]) + ("; and %d more" % more if more > 0 else "")


def _to_discuss(settings, ticket, plan):
    """What waits for the driver's own word before the agreement: decisions without an answer,
    objections without a disposition, and questions still open."""
    _, approver = _open_items(settings, ticket)
    for row in tk.table_rows(plan.sections.get("open questions", "")):
        if row.get("status", "").strip().lower() not in ("answered", "closed", "risk-accepted"):
            approver.append("Open question %s is not answered" % (row.get("id") or "?"))
    return approver


def _how(turn):
    """How the driver starts the agent whose turn it is: `go`, or the same task typed by hand."""
    return "`./devgent go` starts it, or in a new session: \"Use the %s agent. %s\"" % turn


def next_action(root, settings, ticket, plan, log, approval):
    """(action, text). `text` is one sentence on what to do now. `action` is None when only a
    person can say what comes next, else a tuple: ("submit",), ("slice-start", id),
    ("state", STATE) or ("ready",) are the mechanical steps `./devgent next` runs;
    ("agent", role, task) is an agent's turn, ("accept", id) the driver's read of a slice and
    ("agree",) the driver's agreement to the plan, which `./devgent go` starts and asks for."""
    if plan is None:
        return None, "plan.md is missing; restore it or start again with `./devgent start`"
    if log.state in ("BLOCKED", "ABANDONED", "DONE", "APPROVED"):
        text = {"BLOCKED": "blocked: resolve the question in log.md, then `./devgent state <STATE>`",
                "ABANDONED": "nothing: the ticket was abandoned",
                "APPROVED": "merge through the normal process, then write the retrospective in log.md "
                            "and run `./devgent state DONE`",
                "DONE": "nothing: the ticket is done"}[log.state]
        if log.state in ("DONE", "ABANDONED") and tk.is_linked_worktree(root):
            text += ("; its worktree can go: `git -C %s worktree remove %s`"
                     % (tk.main_worktree(root), root))
            if not ticket.committed:
                text += (" (%s is not in git and goes with it: copy it first if you want to keep the plan "
                         "and the log)" % ticket.dir)
        return None, text
    if plan.tier not in config.TIERS:
        return None, "plan.md has no valid tier: its front matter needs `tier: T0`, `T1` or `T2`"
    errors = tk.check_plan_structure(plan)
    if plan.tier == "T0":
        if errors:
            return None, "fill in the task note (%s)" % "; ".join(errors)
        return None, ("make the change and commit it, then `./devgent submit` pushes the branch and opens "
                      "the pull request for normal review")
    if plan.idea and not log.agreed:
        lacks = tk.check_idea_structure(plan)
        if lacks:
            return ("agent", "architect", "Work out the approach for idea ticket %s with the driver and write "
                                          "the idea plan." % ticket.id), (
                "the idea plan is not ready to agree to (%d open): the architect's turn, with you. First: %s"
                % (len(lacks), lacks[0]))
        return None, ("read plan.md: the approach, the slices and what is left open. If you agree, "
                      "`./devgent agree`, then `./devgent go` starts the first slice")
    # idea mode: the slices are built on the driver's agreement; the full plan and its approval
    # come once they are all accepted (the true-up)
    building = plan.idea and log.work_left(plan)
    errors += tk.check_review_structure(ticket.read("review.md"), settings)
    if not approval[0] and not building:
        authors = [e for e in errors if not APPROVER_OWNED.search(e)]
        if authors:
            # the plan comes first; the challenge is the reviewer's, in a session of its own
            turn = ("reviewer", "Challenge the plan of ticket %s." % ticket.id)
            if any(not e.startswith("review.md") for e in authors):
                turn = ("architect", "Write the plan for ticket %s. `## Triage` is empty: put the scout's "
                                     "report from %s/triage-%s.md under it first."
                        % (ticket.id, settings.scratch_dir, ticket.id))
                if triage_report(root, settings, ticket.id) is None:
                    # started without a report: the scout comes first, and `go` pastes what it saves
                    turn = ("scout", "Triage ticket %s and save your report as %s/triage-%s.md."
                            % (ticket.id, settings.scratch_dir, ticket.id))
                if plan.sections.get("triage"):
                    turn = ("architect", "Write the plan for ticket %s from the scout's report under "
                                         "`## Triage`." % ticket.id)
                if plan.idea:
                    turn = ("architect", "True up the plan of idea ticket %s: ask the driver whether anything "
                                         "is left to build, then write the full plan for what was built."
                            % ticket.id)
            if turn[0] != "scout":
                # these agents have no shell to run `status` with: the task names what is missing
                mine = [e for e in authors if e.startswith("review.md") == (turn[0] == "reviewer")]
                turn = (turn[0], "%s `./devgent status` says it still lacks: %s. Where one of these needs "
                                 "the driver's word, ask them." % (turn[1], _lacks(mine)))
            if plan.idea:
                return ("agent",) + turn, (
                    "every slice is accepted: the plan is trued up and approved before review (%d open). More "
                    "to build instead: ask the architect for another slice. The %s's turn. First: %s. %s"
                    % (len(authors), turn[0], authors[0], _how(turn)))
            return ("agent",) + turn, (
                "the plan is not ready for approval (%d issues; `./devgent check` lists them%s): the %s's turn. "
                "First: %s. %s"
                % (len(authors), " once the ticket folder is committed" if ticket.committed else "",
                   turn[0], authors[0], _how(turn)))
        if settings.plan_approver == "driver":
            return ("agree",), ("the plan is complete: read plan.md (`./devgent view --open` draws it as a page), "
                                "then `./devgent agree` asks you for each open decision and objection and records "
                                "your agreement. Detail: %s" % approval[1])
        return ("submit",), ("`./devgent submit` commits the plan and opens the draft PR. The approver then runs "
                             "`./devgent approve`, or answers with `./devgent answer`, pushes and approves on "
                             "GitHub. Detail: %s" % approval[1])
    active, waiting = log.active_slices(), log.awaiting_review()
    if active:
        mismatch = _mismatch(settings, ticket, plan, log, active[0])
        if mismatch:
            return mismatch
        task = "Build slice %s of ticket %s." % (active[0], ticket.id)
        reopened = re.findall(r"(?m)^- \S+ slice %s started: reopened for (.+)$" % active[0],
                              ticket.read("log.md") or "")
        if reopened:  # only an accepted slice is reopened, so this is a fix round
            task = "Fix %s in slice %s of ticket %s." % (reopened[-1], active[0], ticket.id)
        return ("agent", "implementer", task), (
                      "the implementer is on %s (\"Use the implementer agent to build %s\"). When its commit "
                      "is in: `./devgent slice review %s`" % (active[0], active[0], active[0]))
    if waiting:
        return ("accept", waiting[0]), ("review %s, then `./devgent slice accept %s` (or `./devgent slice start %s` for a fix round)"
                      % (waiting[0], waiting[0], waiting[0]))
    todo = [s for s in sorted(plan.slices) if log.slice_status.get(s) != "accepted"]
    if todo:
        return ("slice-start", todo[0]), "`./devgent slice start %s`, then hand it to the implementer" % todo[0]
    if log.state != "IN_REVIEW":
        return ("state", "IN_REVIEW"), ("all slices are accepted: `./devgent state IN_REVIEW`, then run the "
                                        "reviewer on the diff")
    reopen = "`./devgent slice start S-nn --reopen \"<finding ids>\"`, then the implementer"
    base = tk.default_base(root)
    open_items = ci.check_diff_review(root, ticket, base, "HEAD", settings.max_fix_rounds) if base else []
    if any(re.search(r"no diff review|not a commit on this branch|changed after the reviewed", e)
           for e in open_items):
        return ("agent", "reviewer", "Review the diff of ticket %s." % ticket.id), (
                      "run the reviewer in a new session (\"Use the reviewer agent to review the diff\") and let "
                      "it commit review.md. Findings marked `fix` go back with " + reopen)
    if open_items:
        return None, ("the review leaves %d open (%s). A `fix` finding: %s. A `decide` finding: write the "
                      "decision in its Status cell in review.md"
                      % (len(open_items), open_items[0], reopen))
    if _ready_marked(ticket):
        return None, ("the pull request is ready: %s. After approval `./devgent state APPROVED`"
                      % _diff_review(settings))
    if settings.plan_approver == "driver":
        return ("ready",), ("`./devgent ready` runs the gates, opens the pull request if there is none and marks "
                            "it ready, then %s; after approval `./devgent state APPROVED`" % _diff_review(settings))
    return ("ready",), ("`./devgent ready` runs the gates and marks the PR ready, then the approver reviews the "
                        "diff; after approval `./devgent state APPROVED`")


def _diff_review(settings):
    """Who reads the diff once the pull request is ready, in a few words."""
    if settings.plan_approver == "driver":
        return "your team's pull request review covers the diff"
    return "the approver reviews the diff"


def _mismatch(settings, ticket, plan, log, slice_id):
    """The next step when the slice in progress ran into a plan mismatch, as (action, text), or
    None when it did not. The implementer logs the mismatch and stops; a person sends the ticket
    back to planning; the architect revises; once the new version is approved, work resumes."""
    rows = stats.entries(ticket.read("log.md"))
    # a mismatch stands from its entry until the work is resumed: the slice started again, or
    # the ticket went back to IMPLEMENTING on an approved revision
    resumed = max([i for i, row in enumerate(rows) if row[2].startswith("slice %s started" % slice_id)
                   or re.match(r"state \w+ -> IMPLEMENTING\b", row[2])] or [-1])
    logged = [row for row in rows[resumed + 1:] if row[2].startswith("mismatch %s" % slice_id)]
    if log.state != "PLANNING":
        if not logged:
            return None
        return None, ("the implementer logged a plan mismatch for %s (%s). Read it in log.md, then "
                      "`./devgent state PLANNING \"mismatch %s\"` sends the ticket back to the architect"
                      % (slice_id, logged[-1][2], slice_id))
    back = [row[2] for row in rows if re.match(r"state \w+ -> PLANNING\b", row[2])]
    was = re.search(r"\[plan v([^\]]+)\]", back[-1]) if back else None
    if was is None:  # sent back by an older kit or by hand: nothing says which version was wrong
        return None, ("%s waits on a plan revision. Once the revised plan is approved: `./devgent state "
                      "IMPLEMENTING`, then the implementer continues" % slice_id)
    if str(plan.version) != was.group(1):  # revised; outside idea mode only reached with it approved
        return ("state", "IMPLEMENTING"), ("the revised plan (v%s) is %s: `./devgent state IMPLEMENTING`, "
                                           "then the implementer continues %s"
                                           % (plan.version, "in place" if plan.idea else "approved", slice_id))
    return ("agent", "architect", "Revise the plan of ticket %s for the mismatch logged for slice %s, and raise "
                                  "plan_version." % (ticket.id, slice_id)), (
        "the plan does not match the code (%s): the architect revises it (\"Use the architect agent to revise "
        "the plan for the %s mismatch\"), then %s" % (
            slice_id, slice_id, "you agree to the new version (`./devgent agree`)"
            if settings.plan_approver == "driver" else "the approver approves the new version"))


def _ready_marked(ticket):
    """True when the log says the pull request was made ready since the ticket last went into review."""
    entries = [line for line in (ticket.read("log.md") or "").splitlines() if line.startswith("- ")]
    marked = max([i for i, line in enumerate(entries) if "ticket ready for the diff review" in line] or [-1])
    return marked > max([i for i, line in enumerate(entries) if "-> IN_REVIEW" in line] or [-1])


def next_step(root, settings, ticket, plan, log, approval):
    """One sentence: what the driver should do now."""
    return next_action(root, settings, ticket, plan, log, approval)[1]


def status(root):
    """One screen a new session, or a human, can resume from."""
    settings = tk.load_settings(root)
    ticket = tk.resolve_ticket(root, settings)
    trailer = ("ai trailer    %s on every commit an agent writes"
               % " and ".join("`%s`" % line for line in settings.ai_trailers()))
    if ticket is None:
        print("no active ticket on this branch")
        print(trailer)
        others = tk.ticket_worktrees(root, settings)
        if others:
            print("\ntickets in other worktrees of this repository:")
            for ticket_id, path, state in others:
                print("  %-14s %-14s %s" % (ticket_id, state or "unknown", path))
        print("\nnext: `./devgent start <ticket-id> --tier T0|T1|T2` creates the ticket's worktree "
              "(`./devgent tier` shows the floor for work already on the branch)")
        print("work nobody will commit (a question, an analysis, a report, a throwaway experiment) "
              "needs no ticket: carry on without one")
        return 1
    plan, log = ticket.plan(), ticket.log()
    print("ticket        %s" % ticket.id)
    print("state         %s" % (log.state or "unknown (line 1 of log.md must be `state: ...`)"))
    print("tier          %s   plan version %s" % (plan and plan.tier, plan and plan.version))
    if not ticket.committed:
        print("record        %s is kept out of git (`record.commit: false`): do not commit it; the gates "
              "read it from disk" % ticket.dir)
    print(trailer)
    if guide(root):
        print("guidance      %s (`./devgent guide`)" % guide(root))
    if refs.summary(root, settings, ticket.id):
        print("references    %s" % refs.summary(root, settings, ticket.id))
    approval = (True, "not needed for T0")
    if plan and plan.tier in ("T1", "T2"):
        approval = _approval(root, settings, ticket, plan, log)
        if plan.idea:
            print("mode          idea: %s" % ("agreed by %s; the plan may change between slices" % log.agreed
                                              if log.agreed else "not agreed yet (`./devgent agree`)"))
        if "approval.plan" in settings.tightened:
            print("              %s here says the driver approves, but the default branch does not yet: a second "
                  "person approves until that change is merged" % config.SETTINGS_PATH)
        if settings.plan_approver == "driver":
            for slice_id, rule in _second_person_slices(settings, plan):
                print("              %s also needs a second person's approval of the plan (tier rule %s)"
                      % (slice_id, rule))
        print("plan approval %s%s" % ("yes" if approval[0] else
                                      "at the true-up, before review" if plan.idea and approval[1].startswith("idea")
                                      else "no",
                                      " (the driver's: `./devgent agree`)" if settings.plan_approver == "driver" else ""))
        print("slice cap     %d production lines per slice (net; test code does not count)" % settings.slice_cap)
        have, total = _sampled(plan)
        if total:
            print("samples       %d of %d scenarios have a sample request and response%s" % (
                have, total, "" if have == total
                else " (`./devgent samples` starts the architect on the rest, for an endpoint)"))
        for slice_id in sorted(plan.slices):
            print("slice %-7s %s" % (slice_id, log.slice_status.get(slice_id, "not started")))
        for slice_id in (log.active_slices() or log.awaiting_review())[:1]:
            # the slice being worked on, so a resumed session need not search the plan for it
            info = plan.slice_info.get(slice_id, {})
            print("\n%s: %s" % (slice_id, info.get("goal", "")))
            for key in ("covers", "exit check"):
                if info.get(key):
                    print("  %-11s %s" % (key, info[key]))
            print("  %-11s %s" % ("paths", ", ".join(plan.slices.get(slice_id, []))))
            if slice_id in log.reports:
                print("  %-11s %s" % ("report", log.reports[slice_id]))
    for gate, text in sorted(log.overrides.items()):
        print("override      %s by %s" % (gate, text))
    print("\nnext: %s" % next_step(root, settings, ticket, plan, log, approval))
    if log.state in ("IN_REVIEW", "APPROVED") or (plan and plan.tier == "T0" and log.state not in ("DONE", "ABANDONED")):
        for hint in filter(None, [_handoff_hint(ticket)]):
            print(hint)
    return 0


# --------------------------------------------------------------------------
# Sending the ticket to GitHub. Committing is local and needs no question; everything that
# reaches the remote (a push, a pull request, an approving review) is listed first and waits
# for a person's yes.
# --------------------------------------------------------------------------


def _ask(prompt):
    if not sys.stdin.isatty():
        raise FlowError("this step asks a person and needs a terminal; nothing was sent")
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def _confirm(operations):
    print("\nThis will, on GitHub:")
    for op in operations:
        print("  - " + op)
    if _ask("Go ahead? [y/N] ").lower() not in ("y", "yes"):
        raise FlowError("stopped: nothing was sent")


def _run(root, argv, stdin=None):
    """Run a git or gh command that talks to the remote; its output, or a FlowError with why it failed."""
    name = " ".join(argv[:3])
    try:
        proc = subprocess.run(argv, cwd=root, input=stdin, timeout=180, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FlowError("`%s` did not run (%s)" % (name, type(exc).__name__))
    if proc.returncode:
        raise FlowError("`%s` failed: %s" % (name, proc.stderr.strip() or proc.stdout.strip()))
    return proc.stdout.strip()


def _pull_request(root):
    """The branch's pull request as {number, url, isDraft}, or None when it has none."""
    out, err = tk._gh(root, "pr", "view", "--json", "number,url,isDraft")
    if err:
        if err.startswith("gh unavailable"):
            raise FlowError("this step needs the `gh` CLI, installed and logged in: %s" % err)
        return None
    return json.loads(out)


def _branch(root):
    branch = tk.git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    default = (tk.default_base(root) or "").split("/")[-1]
    if branch in ("HEAD", "main", "master", default):
        raise FlowError("this checkout is on %s, not on a ticket's branch" % branch)
    return branch


def _unpushed(root):
    if not tk.git(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}", check=False):
        return True
    return tk.git(root, "rev-list", "--count", "@{u}..HEAD", check=False) not in ("", "0")


def _commit_record(root, ticket, plan, what=None):
    """Commit what changed in the ticket folder, and nothing else. True if there was something.
    Never where the ticket folder is kept out of git (`record.commit: false`)."""
    if not ticket.committed:
        return False
    dirty = tk.git(root, "status", "--porcelain", "--untracked-files=all", "--", ticket.dir, check=False)
    if not dirty:
        return False
    if what is None:
        what = "ticket record"
        if "plan.md" in dirty:
            what = "task note" if plan.tier == "T0" else "plan v%s" % plan.version
    tk.git(root, "add", "--", ticket.dir)
    tk.git(root, "commit", "-q", "-m", "%s: %s" % (ticket.id, what), "--", ticket.dir)
    print("committed %s (%s: %s)" % (ticket.dir, ticket.id, what))
    return True


def _mark(root, ticket, plan, branch, entry):
    """Record a step that has just succeeded on GitHub in log.md, where `./devgent stats` reads
    it, and push that one commit: it belongs to the send the person already agreed to."""
    ticket.append_log(entry)
    _commit_record(root, ticket, plan, "ticket record")
    _run(root, ["git", "push", "-u", "origin", branch])


def _gates(root, ready=False):
    base = tk.default_base(root)
    if not base:
        raise FlowError("no base ref found to run the gates against")
    report = ci.run(root, base, "HEAD", ready=ready, local=True)
    print(report.text())
    return report


def _ticket_with_plan(root):
    settings, ticket = _active(root)
    plan = ticket.plan()
    if plan is None:
        raise FlowError("%s is missing" % ticket.rel("plan.md"))
    return settings, ticket, plan


def _open_pull_request(root, settings, body, draft):
    argv = ["gh", "pr", "create", "--fill", "--body-file", "-"] + (["--draft"] if draft else [])
    for label in settings.pr_labels:
        argv += ["--label", label]
    print(_run(root, argv, stdin=body))


def _sampled(plan):
    """(scenarios that have a sample under `### SC-nn`, scenarios) of a plan."""
    contract = plan.sections.get("scenarios and api contract", "")
    ids = {m.group(0) for row in tk.table_rows(contract) for m in [re.search(r"SC-\d+", row.get("id", ""))] if m}
    sampled = {m.group(1).upper() for title, body in tk.sections(contract, level=3).items()
               for m in [re.match(r"(sc-\d+)\b", title)] if m and body.strip()}
    return len(ids & sampled), len(ids)


SAMPLES = (
    "Add the missing samples to plan.md of ticket %s, and change nothing else in it except `plan_version`, "
    "which goes up by one. These scenarios have no sample: %s. For each one that is a request to this service, "
    "add under the scenario table a `### SC-nn` heading with one fenced `http` block for the request (method, "
    "path, the headers that matter, the body) and one for the response expected (`HTTP/1.1 <status>`, the "
    "headers that matter, the body), as the plan template shows. Take what the response must be from the "
    "requirement and the scenario's \"Expected result\", and the shape (paths, field names, the error format) "
    "from the service's code and its existing tests; cite the file you copied a format from. %s"
    "Write a value the plan cannot know as `{{name}}` in the request and as `\"<any>\"` in the expected body. "
    "A scenario that is not a request to this service (a job, a message) gets no sample: say which and why. "
    "Then tell the driver which samples you wrote, which values they must supply, and that the plan changed, so "
    "they agree to it again before `./devgent sanity`."
)


def samples(root, show_only=False):
    """Start the architect on the samples the plan lacks: the request and expected response of
    each endpoint scenario, which the tests send, `./devgent sanity` sends and QE reads."""
    settings, ticket = _active(root)
    plan = ticket.plan()
    if plan is None or plan.tier == "T0":
        raise FlowError("%s has no plan with scenarios: a T0 task note carries no samples" % ticket.id)
    model = view.Model(settings, ticket)
    if not model.scenarios:
        raise FlowError("plan.md has no scenarios yet: the architect writes them with the plan (`./devgent go`)")
    missing = [sid for sid, _, _ in model.scenarios if sid not in model.examples]
    if not missing:
        print("every scenario has a sample (%d); `./devgent sanity` sends them" % len(model.scenarios))
        return 0
    # once code exists, what it answers is not what it should: the sample comes from the plan
    built = any(status in ("awaiting-review", "accepted") for status in ticket.log().slice_status.values())
    caution = ("The code is built already: do not copy what it answers. Where it answers something else than the "
               "scenario asks, write what the scenario asks and tell the driver the difference. " if built else "")
    code = _launch(root, settings, "architect", SAMPLES % (ticket.id, ", ".join(missing), caution)
                   + refs.hint(root, settings, ticket.id), show_only)
    if not show_only:
        left = [sid for sid, _, _ in view.Model(settings, ticket).scenarios
                if sid not in view.Model(settings, ticket).examples]
        print("\n%d of %d scenarios have a sample now%s" % (
            len(model.scenarios) - len(left), len(model.scenarios),
            " (without one: %s)" % ", ".join(left) if left else ""))
        if len(left) < len(missing):
            print("next: read them in plan.md; the plan changed, so `./devgent agree` (or the approver's approval) "
                  "comes again; then `./devgent sanity`")
    return code


def sanity(root, only=None, record=False, pairs=None):
    """Send the plan's sample request of each scenario to the service on this machine and compare
    the answer with the sample response. Anyone runs it to see what fails; with `record` the
    driver's run goes into log.md, for the pull request. Returns 1 when a scenario failed."""
    settings, ticket = _active(root)
    plan = ticket.plan()
    if plan is None:
        raise FlowError("%s has no plan.md" % ticket.id)
    model = view.Model(settings, ticket)
    known = [sid for sid, _, _ in model.scenarios]
    only = [s.upper() for s in only or []]
    unknown = [s for s in only if s not in known]
    if unknown:
        raise FlowError("%s is not a scenario in plan.md (defined: %s)" % (unknown[0], ", ".join(known) or "none"))
    if not model.examples:
        raise FlowError("plan.md has no sample to send: a scenario's sample is a request and a response under "
                        "`### SC-01` in \"Scenarios and API contract\" (the plan template shows one)")
    if settings.sanity_start:
        try:
            hook.check_shell(settings.sanity_start, settings, root)
        except hook.Deny as deny:
            raise FlowError("`sanity.start` is not run: %s" % deny.reason)
    try:
        results = sanity_run.run(root, settings, [(sid, text) for sid, text, _ in model.scenarios], model.examples,
                                 only, sanity_run.variables(pairs))
    except sanity_run.SanityError as error:
        raise FlowError(str(error))
    print("")
    for sid, text, result, detail in results:
        print("%-6s %-8s %s%s" % (sid, result, _one_line(text)[:60], "\n         %s" % detail if detail else ""))
    count = lambda kind: sum(1 for r in results if r[2] == kind)
    print("\n%d passed, %d failed, %d not sent" % (count("passed"), count("failed"), count("skipped")))
    if count("failed"):
        print("a failure is the code's or the sample's: when the sample is wrong, the plan changes, not the test")
    if record:
        sha = (tk.git(root, "rev-parse", "--short", "HEAD", check=False) or "0") + ("+" if _dirty(root, settings) else "")
        sent = [r for r in results if r[2] != "skipped"]
        for sid, _, result, detail in sent:
            # what the service answered is its text, not ours: no markup of it reaches log.md
            detail = _one_line(detail).replace("<", "&lt;").replace("`", "'")[:240]
            ticket.append_log("sanity %s by %s: %s at %s sample %s%s" % (
                sid, _who(root).replace(":", " "), result, sha, sanity_run.digest(model.examples[sid]),
                ": " + detail if detail else ""))
        print("recorded in %s" % ticket.rel("log.md") if sent else "nothing was sent, so nothing is recorded")
    else:
        print("not recorded: the run in the pull request is the one `./devgent ready` makes, or "
              "`./devgent sanity --record`")
    return 1 if count("failed") else 0


def _offer_sanity(root, ticket):
    """Before the pull request is written: offer to run the sanity scenarios in front of the
    driver and record the result. Whatever comes of it, the driver decides whether to go on."""
    settings = tk.load_settings(root)
    model = view.Model(settings, ticket)
    if not model.examples or not _interactive():
        return
    if _ask("\nRun the plan's %d sample request%s against the service on this machine and record the result "
            "for the pull request? A {{variable}} in a sample is read from DEVGENT_SANITY_<NAME>. [y/N] "
            % (len(model.examples), "" if len(model.examples) == 1 else "s")).lower() not in ("y", "yes"):
        print("sanity run skipped; the pull request will say which scenarios were not tried")
        return
    try:
        failed = sanity(root, record=True)
    except FlowError as error:
        print("sanity run did not happen: %s" % error)
        failed = 1
    if failed and _ask("Go on to the pull request all the same? [y/N] ").lower() not in ("y", "yes"):
        raise FlowError("stopped: nothing was sent")
    _commit_record(root, ticket, ticket.plan(), "sanity run")


def _offer_handoff(root, ticket, commit=True):
    """Before the pull request is written: where the driver left a handoff field unstated, ask
    for them now at a terminal, or say so. A no sends the pull request as it is."""
    left = _unstated(ticket)
    if not left:
        return
    print("\nnote: the pull request will tell QE these are not stated: %s" % ", ".join(left))
    if _interactive() and _ask("State them now? [y/N] ").lower() in ("y", "yes"):
        _handoff_prompt(root, ticket)
        if commit:
            _commit_record(root, ticket, ticket.plan(), "handoff for QE")


def submit(root):
    """Commit the ticket folder, run the gates, push the branch and open the pull request (a draft
    for T1 and T2), with the ticket's summary as its description."""
    settings, ticket, plan = _ticket_with_plan(root)
    branch = _branch(root)
    if plan.tier == "T0":  # a T0 ticket never runs `ready`: this is its pull request
        _offer_handoff(root, ticket, commit=False)  # the commit below takes it with the task note
    _commit_record(root, ticket, plan)
    report = _gates(root)
    pr, push = _pull_request(root), _unpushed(root)
    draft = plan.tier != "T0"
    operations = ["push branch %s to origin" % branch] if push else []
    if pr is None:
        labels = "".join(', labelled "%s"' % l for l in settings.pr_labels)
        operations.append("open a %spull request for it%s" % ("draft " if draft else "", labels))
        operations.append("record that in log.md and push the entry")
    elif push:
        operations.append("rewrite the description of pull request #%s from the ticket" % pr["number"])
    if not operations:
        print("\nnothing to send: %s is up to date" % pr["url"])
    else:
        if report.failed:
            print("\nnote: gates fail above. Before plan approval the approver's answers and dispositions "
                  "are expected to be open; anything else is yours to fix.")
        _confirm(operations)
        if push:
            _run(root, ["git", "push", "-u", "origin", branch])
        body = view.markdown(settings, ticket)
        if pr is None:
            _open_pull_request(root, settings, body, draft)
            _mark(root, ticket, plan, branch, "ticket sent: pull request opened%s"
                  % (" for plan approval" if draft and settings.plan_approver != "driver" else ""))
        elif push:
            _run(root, ["gh", "pr", "edit", "--body-file", "-"], stdin=body)
            print("updated %s" % pr["url"])
    if draft and settings.plan_approver == "driver":
        needs = _second_person_slices(settings, plan)
        if needs and not tk.plan_approval(root, ticket)[0]:
            print("next: you agree to this plan with `./devgent agree`, and because %s reaches files under the "
                  "tier rule %s, a second person also approves it: `./devgent approve` in a checkout of %s, or "
                  "on GitHub" % (", ".join(s for s, _ in needs), needs[0][1], branch))
        else:
            print("next: `./devgent go` (the draft pull request is there to share; you approve this plan, "
                  "with `./devgent agree`)")
    elif draft and not tk.plan_approval(root, ticket)[0]:
        print("next: the approver runs `./devgent approve` in a checkout of %s (`./devgent start %s` makes "
              "one), or answers with `./devgent answer`, commits, pushes and approves on GitHub"
              % (branch, ticket.id))
    return 0


def ready(root):
    """Run the gates as CI will for a pull request that is ready, then push, refresh the
    description and take the pull request out of draft. Where the driver approves the plan
    nothing was sent before the code, so the pull request is opened here if there is none."""
    settings, ticket, plan = _ticket_with_plan(root)
    branch = _branch(root)
    pr = _pull_request(root)
    if pr is None and (settings.plan_approver != "driver" or plan.tier == "T0"):
        raise FlowError("this branch has no pull request yet: `./devgent submit` opens it")
    _commit_record(root, ticket, plan)
    failing = _gates(root, ready=True).failed
    if settings.plan_approver == "driver" and plan.tier != "T0" and not tk.driver_agreement(root, ticket)[0]:
        print("\nnote: %s" % tk.driver_agreement(root, ticket)[1])
    _offer_sanity(root, ticket)
    _offer_handoff(root, ticket)
    if failing:
        print("\nnote: gates fail above, and CI will fail the pull request the same way until they are "
              "fixed or a person overrides them (`./devgent override <gate> <reason>`).")
    operations = ["push branch %s to origin" % branch]
    if pr is None:
        operations.append("open a pull request for it, ready for review%s%s" % (
            "".join(', labelled "%s"' % l for l in settings.pr_labels), ", with gates failing" if failing else ""))
    else:
        operations.append("rewrite the description of pull request #%s from the ticket" % pr["number"])
        if pr.get("isDraft"):
            operations.append("mark pull request #%s ready for review%s"
                              % (pr["number"], ", with gates failing" if failing else ""))
    if not _ready_marked(ticket):
        operations.append("record that in log.md and push the entry")
    _confirm(operations)
    _run(root, ["git", "push", "-u", "origin", branch])
    body = view.markdown(settings, ticket)
    if pr is None:
        _open_pull_request(root, settings, body, draft=False)
        pr = _pull_request(root) or {"url": "the pull request on branch %s" % branch}
    else:
        _run(root, ["gh", "pr", "edit", "--body-file", "-"], stdin=body)
        if pr.get("isDraft"):
            _run(root, ["gh", "pr", "ready"])
    if not _ready_marked(ticket):  # also after a fix round on a pull request that was ready already
        _mark(root, ticket, plan, branch, "ticket ready for the diff review")
    print("ready: %s\nnext: %s; after approval `./devgent state APPROVED`" % (pr["url"], _diff_review(settings)))
    return 0


def dispose(root, objection_id, disposition, note=""):
    """Write the approver's disposition of a plan objection into its row in review.md."""
    _, ticket = _active(root)
    objection_id, note = objection_id.upper(), " ".join(note.split())
    matches = [d for d in tk.DISPOSITIONS if disposition and d.startswith(disposition.lower())]
    if len(matches) != 1:
        raise FlowError("a disposition is one of: %s" % ", ".join(tk.DISPOSITIONS))
    disposition = matches[0]
    if disposition == "rejected" and not note:
        raise FlowError("a rejected objection needs a reason")
    if disposition == "deferred" and not note:
        raise FlowError("a deferred objection needs a named person")
    path = os.path.join(root, ticket.rel("review.md"))
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            lines = fh.read().split("\n")
    except OSError:
        raise FlowError("%s is missing" % ticket.rel("review.md"))
    header = None
    for i, line in enumerate(lines):
        if not line.strip().startswith("|"):
            header = None
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]
        if header is None:
            header = [c.lower() for c in cells]
        elif "disposition" in header and re.fullmatch(r"\W*%s\W*" % re.escape(objection_id), cells[0]):
            cells += [""] * (len(header) - len(cells))
            cells[header.index("disposition")] = disposition
            if note and "reason or owner" not in header:
                raise FlowError("the objections table in review.md has no `Reason or owner` column to take "
                                "the note; restore the template's header")
            if note:
                cells[header.index("reason or owner")] = note.replace("|", "\\|")
            lines[i] = "| %s |" % " | ".join(cells) + ("\r" if line.endswith("\r") else "")
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write("\n".join(lines))
            print("%s: %s%s" % (objection_id, disposition, " (%s)" % note if note else ""))
            return
    raise FlowError("%s is not an objection in the `## Plan objections` table of review.md" % objection_id)


def _open_items(settings, ticket):
    """(author's, approver's) open structure errors of the plan and its challenge."""
    errors = tk.check_plan_structure(ticket.plan())
    errors += tk.check_review_structure(ticket.read("review.md"), settings)
    return ([e for e in errors if not APPROVER_OWNED.search(e)],
            [e for e in errors if APPROVER_OWNED.search(e)])


def _answer_open(root, ticket, plan):
    """Ask the person at the terminal for each decision without an answer and each plan objection
    without a disposition, and write what they enter into plan.md and review.md."""
    for d in plan.decisions:
        if not tk._blank(d.get("answer", "")):
            continue
        print("\n%s: %s" % (d["id"], d["title"]))
        if d.get("why a human"):
            print("  why a human: %s" % d["why a human"])
        for letter, text in d["options"]:
            print("  %s: %s" % (letter, text))
        print("  recommendation: %s" % d.get("recommendation", "none"))
        text = _ask("Answer for %s (an option letter, then any note; Enter leaves it open): " % d["id"])
        if text:
            answer(root, d["id"], text, quiet=True)
    review = tk.sections(tk.strip_comments(ticket.read("review.md") or "")).get("plan objections", "")
    for row in tk.table_rows(review):
        oid = re.search(r"O-\d+", row.get("id", ""))
        if not oid or row.get("disposition", "").strip().strip("*_`").lower() in tk.DISPOSITIONS:
            continue
        print("\n%s: %s" % (oid.group(0), row.get("objection", "")))
        while True:
            text = _ask("Disposition for %s (accepted | rejected <reason> | deferred <person>; "
                        "Enter leaves it open): " % oid.group(0))
            if not text:
                break
            word, _, note = text.partition(" ")
            try:
                dispose(root, oid.group(0), word, note)
                break
            except FlowError as exc:
                print("  %s" % exc)


def approve(root):
    """The approver's step in one command: answer each open decision, give each objection a
    disposition, commit, push, and submit the approving review. Approving on GitHub by hand,
    after `./devgent answer`, stays equally valid."""
    settings, ticket, plan = _ticket_with_plan(root)
    if plan.tier == "T0":
        raise FlowError("a T0 ticket has no plan approval: the pull request's normal review covers it")
    branch = _branch(root)
    pr = _pull_request(root)
    if pr is None:
        raise FlowError("this branch has no pull request yet: the driver runs `./devgent submit` first")
    # approve what is in front of you: GitHub puts the review on the pull request's newest commit
    tk.git(root, "fetch", "-q", "origin", branch, check=False)
    behind = tk.git(root, "rev-list", "--count", "HEAD..origin/%s" % branch, check=False)
    if behind not in ("", "0"):
        raise FlowError("origin/%s has %s newer commits than this checkout, so the plan here may not be the "
                        "one the pull request shows: `git pull`, then `./devgent approve` again" % (branch, behind))
    authors, _ = _open_items(settings, ticket)
    if authors:
        print("note: the plan has %d open issues its author owns; `structure` fails in CI until they are "
              "fixed, and fixing them changes plan.md, which cancels an approval:" % len(authors))
        print("\n".join("  - " + e for e in authors[:5]))
    _answer_open(root, ticket, plan)
    _, left = _open_items(settings, ticket)
    if left:
        raise FlowError("not approved, %d still open (what you entered is saved, not committed):\n  - %s\n"
                        "Run `./devgent approve` again" % (len(left), "\n  - ".join(left)))
    _commit_record(root, ticket, plan, "answers and dispositions")
    push = _unpushed(root)
    operations = ["push branch %s to origin" % branch] if push else []
    operations.append("submit your approving review on pull request #%s" % pr["number"])
    _confirm(operations)
    if push:
        _run(root, ["git", "push", "-u", "origin", branch])
    try:
        _run(root, ["gh", "pr", "review", "--approve", "--body",
                    "Plan v%s approved; the decisions are answered in plan.md." % ticket.plan().version])
    except FlowError as exc:
        if "own pull request" in str(exc):
            raise FlowError("%s\nGitHub does not let a pull request's author approve it. The answers are "
                            "pushed, so the second person can approve on GitHub." % exc)
        raise
    print("approved: %s\nnext: the driver runs `./devgent go` (or `next`) to carry on" % pr["url"])
    return 0


def advance(root):
    """`./devgent next`: run the mechanical step that is due, or say whose turn it is."""
    settings, ticket, plan = _ticket_with_plan(root)
    approval = _approval(root, settings, ticket, plan, ticket.log())
    action, text = next_action(root, settings, ticket, plan, ticket.log(), approval)
    if action is None or action[0] in ("agent", "accept", "agree"):
        print("next: %s" % text)
        return 0
    if action[0] == "submit":
        return submit(root)
    if action[0] == "ready":
        return ready(root)
    if action[0] == "slice-start":
        slice_step(root, "start", action[1])
    else:
        set_state(root, action[1], "")
    plan = ticket.plan()
    print("next: %s" % next_step(root, settings, ticket, plan, ticket.log(), _approval(root, settings, ticket, plan, ticket.log())))
    return 0


def _turn(plan, log):
    """A few words on where a ticket's work stands, from its files alone (no network)."""
    if plan is None:
        return "plan.md is missing"
    active, waiting = log.active_slices(), log.awaiting_review()
    if active:
        return "implementer on %s" % active[0]
    if waiting:
        return "%s waits for your read" % waiting[0]
    if plan.slices:
        done = sum(1 for s in plan.slices if log.slice_status.get(s) == "accepted")
        return "%d of %d slices accepted" % (done, len(plan.slices))
    return ""


def tickets(root):
    """Every ticket checked out in one of the repository's worktrees, and how to pick one up."""
    settings = tk.load_settings(root)
    rows, here = [], tk.resolve_ticket(root, settings)
    if here is not None:
        rows.append((here, root, "*"))
    for ticket_id, path, _ in tk.ticket_worktrees(root, settings):
        rows.append((tk.Ticket(path, settings, ticket_id), path, " "))
    if not rows:
        print("no ticket is checked out. `./devgent start <ticket-id> --paths <files>` starts one; "
              "`./devgent stats --all` covers the finished ones")
        return 1
    for ticket, path, mark in rows:
        plan, log = ticket.plan(), ticket.log()
        print("%s %-14s %-3s %-13s %-26s %s" % (mark, ticket.id, (plan and plan.tier) or "?", log.state or "?",
                                                 _turn(plan, log), path))
    print("\n%sResume one from anywhere in the repository with `-t`: `./devgent next -t %s`"
          % ("* this checkout. " if here is not None else "", rows[-1][0].id))
    return 0


def _runnable(argv, windows=os.name == "nt"):
    """`argv` with its program resolved on PATH. Windows starts only an .exe from a bare name, and
    an npm-installed CLI is a `copilot.cmd`, so the name is looked up the way a shell would. A
    batch file gets its arguments through cmd.exe, which cannot carry a double quote or a line
    break inside one: those become a single quote and a space."""
    found = shutil.which(argv[0])
    if not found:
        return argv
    rest = argv[1:]
    if windows and found.lower().endswith((".cmd", ".bat")):
        rest = [re.sub(r"\s*[\r\n]+\s*", " ", part).replace('"', "'") for part in rest]
    return [found] + rest


def _launch(root, settings, role, task, show_only=False):
    """Start `role` on `task` in its own session, in the ticket's worktree. DEVGENT_ROLE makes
    the hook hold that session to the role even when the CLI does not report the agent."""
    level = guide(root)
    task = task + (" " + GUIDES[level] if level else "")
    argv = [part.replace("{agent}", role).replace("{prompt}", task) for part in settings.launch_command]
    print("\n%s: %s\n  cd %s && DEVGENT_ROLE=%s %s"
          % (role, task, root, role, " ".join(shlex.quote(part) for part in argv)))
    if show_only:
        return 0
    try:
        return subprocess.call(_runnable(argv), cwd=root, env=dict(os.environ, DEVGENT_ROLE=role))
    except OSError as exc:
        raise FlowError("cannot start `%s` (%s). Set `launch.command` in %s to how an agent session starts "
                        "on this machine, or hand the task above to the %s agent yourself"
                        % (argv[0], type(exc).__name__, config.SETTINGS_PATH, role))


def _route(root, settings, ticket_id, report):
    """Offer the route the scout suggests for work that is not a plain ticket yet. Returns
    "idea" to start the ticket in idea mode, "start" to start it as it is, "ask" to carry on to
    the usual start question, None when the driver stops here. The scout suggests; each step is
    the driver's yes."""
    route, why = triage_route(report[1])
    why = " (%s)" % why if why else ""
    yes = lambda prompt: _ask(prompt).lower() in ("y", "yes")
    if route == "investigate":
        print("\nthe scout reads this as an issue to diagnose before anything is changed%s. `./devgent "
              "investigate %s` finds the cause from logs and code, with no code change; the fix is a ticket "
              "after that." % (why, ticket_id))
        if not yes("Start a ticket for it now anyway? [y/N] "):
            print("next: `./devgent investigate %s`" % ticket_id)
            return None
        return "start"
    elif route == "refine" and not os.path.exists(
            os.path.join(root, settings.scratch_dir, "refinement-%s.md" % ticket_id)):
        print("\nthe scout suggests making the story clear before it is planned%s. The refiner asks you what "
              "is missing and writes down what you confirm; it needs no ticket and changes no code." % why)
        if yes("Refine %s with the refiner first? [y/N] " % ticket_id):
            _launch(root, settings, "refiner", "Refine story %s.%s" % (ticket_id, refs.hint(root, settings, ticket_id)))
    elif route == "idea":
        print("\nthe scout suggests idea mode%s: you agree to an approach and the first slices, the details "
              "are found while building, and the full plan is written before review." % why)
        if yes("Start %s in idea mode? [y/N] (no: a normal ticket is offered next) " % ticket_id):
            return "idea"
    return "ask"


def _slice_commits(root, slice_id, patch=False):
    """Show what the slice's commits changed: the files and line counts, or the whole diff
    (through git's pager when there is a terminal)."""
    base = tk.default_base(root)
    args = ["log", "--reverse", "-E", "-i", "--grep", "^Slice: %s[[:space:]]*$" % slice_id,
            "-p" if patch else "--stat", "--format=%n%h %s"] + (["%s..HEAD" % base] if base else [])
    if not patch:
        print(tk.git(root, *args, check=False) or "  no commit carries `Slice: %s` yet" % slice_id)
        return
    try:
        subprocess.call(["git"] + args, cwd=root)
    except OSError:
        print("  its commits: git log --grep 'Slice: %s' -p" % slice_id)


def go(root, ticket_id=None, show_only=False):
    """Carry the ticket forward until a person is needed: run each mechanical step, start the
    agent whose turn it is in a session of its own, and ask the driver for each slice. With
    `show_only`, print the first agent command instead of running it."""
    settings = tk.load_settings(root)
    here = tk.resolve_ticket(root, settings)
    if here is not None and ticket_id and here.id.lower() != ticket_id.lower():
        raise FlowError("this checkout is on ticket %s, not %s: run `./devgent go %s` from the main checkout "
                        "(%s) to start it" % (here.id, ticket_id, ticket_id, tk.main_worktree(root)))
    if here is None and ticket_id:
        # no ticket yet: triage comes first, and the scout needs no ticket folder
        if show_only or triage_report(root, settings, ticket_id) is None:
            _launch(root, settings, "scout", "Triage ticket %s and save your report as %s/triage-%s.md.%s"
                    % (ticket_id, settings.scratch_dir, ticket_id, refs.hint(root, settings, ticket_id)), show_only)
        report = None if show_only else triage_report(root, settings, ticket_id)
        if report is None:
            print("\nnext: `./devgent start %s` once the scout's report is saved (or `--paths <files>` "
                  "without one), then `./devgent go` in the worktree it creates" % ticket_id)
            return 0
        print("\nthe scout's report is in %s: proposed tier %s, files likely to change: %d. The path rules "
              "set the floor." % (report[0], report[2] or "none", len(report[3])))
        route = _route(root, settings, ticket_id, report)
        if route is None:
            return 0
        if route == "ask" and _ask("Start %s from it? [y/N] " % ticket_id).lower() not in ("y", "yes"):
            print("next: read the report, then `./devgent start %s` (`--tier` raises the tier)" % ticket_id)
            return 0
        root = start(root, ticket_id, idea=route == "idea")
        print("the ticket lives in %s: run later commands there, or with `-t %s`" % (root, ticket_id))
    settings, ticket, plan = _ticket_with_plan(root)
    last = discussed = None
    for _ in range(50):  # a ticket has far fewer steps; this only stops a loop that cannot end
        plan, log = ticket.plan(), ticket.log()
        report = triage_report(root, settings, ticket.id)
        if (report and plan is not None and not plan.sections.get("triage") and not show_only
                and _paste_triage(root, ticket, report[1])):
            print("put the scout's report (%s) under `## Triage` in %s" % (report[0], ticket.rel("plan.md")))
            plan = ticket.plan()
        approval = _approval(root, settings, ticket, plan, log)
        action, text = next_action(root, settings, ticket, plan, log, approval)
        if action is None or action == last:  # a person's turn, or the last step moved nothing
            if action is not None and action[0] == "agent":
                print("\nthe %s's session ended and its step is still open. `./devgent go` starts it again; "
                      "`./devgent status` lists what is missing." % action[1])
            print("\nnext: %s" % text)
            return 0
        last = action
        if show_only and action[0] not in ("agent", "accept", "agree"):
            print("\nwould run now, and did not: %s" % text)
            return 0
        if action[0] == "agent":
            if not show_only:
                print("\nstarting the %s in its own session. When it is done, leave the session (`/exit`): "
                      "this command then carries on with the next step." % action[1])
            _launch(root, settings, action[1], action[2] + refs.hint(root, settings, ticket.id), show_only)
            if show_only:
                return 0
        elif action[0] == "accept":
            slice_id = action[1]
            print("\n%s is ready for your read: %s" % (slice_id, plan.slice_info.get(slice_id, {}).get("goal", "")))
            if slice_id in log.reports:
                print("  report: %s" % log.reports[slice_id])
            reply = ""
            if not show_only:
                _slice_commits(root, slice_id)
                reply = _ask("Accept %s and go on? [y/N/d: read the diff first] " % slice_id).lower()
                while reply in ("d", "diff"):
                    _slice_commits(root, slice_id, patch=True)
                    reply = _ask("Accept %s and go on? [y/N/d] " % slice_id).lower()
            if reply not in ("y", "yes"):
                print("  its commits: git log --grep 'Slice: %s' -p" % slice_id)
                print("\nnext: %s" % text)
                return 0
            slice_step(root, "accept", slice_id)
        elif action[0] == "agree":
            print("\nplan v%s of %s is complete and waits for your agreement: %s (`./devgent view --open` draws "
                  "it as a page)" % (plan.version, ticket.id, ticket.rel("plan.md")))
            open_items = [] if discussed else _to_discuss(settings, ticket, plan)
            if open_items:
                print("%d open for you to decide:\n  - %s" % (len(open_items), "\n  - ".join(open_items)))
                if show_only:
                    print("`./devgent go` offers to go through them with the architect, one at a time")
                elif _ask("Go through them with the architect, one at a time, with its recommendation? "
                          "[Y/n: answer them here instead] ").lower() in ("", "y", "yes"):
                    print("\nstarting the architect in its own session. When every item has your answer, leave "
                          "the session (`/exit`): this command then asks for your agreement.")
                    _launch(root, settings, "architect", DISCUSS % ticket.id + refs.hint(root, settings, ticket.id))
                    discussed, last = True, None
                    continue  # the plan may have changed: see what is due now
            if show_only or agree(root):  # it asks for each open answer, then for the agreement
                print("\nnext: %s" % text)
                return 0
        elif action[0] == "submit":
            return submit(root)  # it ends by saying whose turn it is: the approver's
        elif action[0] == "ready":
            return ready(root)
        elif action[0] == "slice-start":
            slice_step(root, "start", action[1])
        else:
            set_state(root, action[1], "")
    return 0
