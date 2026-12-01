"""Driver commands: start a ticket, move slices and state, record overrides,
and show where the ticket stands and what to do next."""
import os
import re
import time

from . import ci, config, ticket as tk


class FlowError(Exception):
    pass


def _active(root):
    settings = config.load_settings(root)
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


def start(root, ticket_id, tier, here=False, path=None):
    """Create the ticket's worktree and branch (unless already on its branch) and scaffold its folder.

    The default is one git worktree per ticket, so several tickets can be worked on at once:
    the checkout `start` runs in keeps its branch, and the ticket lives in its own folder next to
    the main checkout (`worktrees.dir` in the settings, or `--path`, say where). `here` switches
    this checkout to the new branch instead, as `git switch -c` would.
    """
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket_id):
        raise FlowError("invalid ticket id %r: use letters, digits, '.', '_' and '-'" % ticket_id)
    settings = config.load_settings(root)
    folder = "%s/%s" % (settings.artifact_root, ticket_id)
    if os.path.exists(os.path.join(root, folder)):
        raise FlowError("%s already exists" % folder)
    # .git/info/exclude is shared by every worktree of the repository
    tk.git_exclude(root, "/%s/" % settings.scratch_dir, "scratch files; never commit them")
    branch = tk.git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    if tk._names(ticket_id, branch) or here:
        if not tk._names(ticket_id, branch):
            tk.git(root, "switch", "-c", ticket_id)
            print("switched to new branch %s" % ticket_id)
        ci.new_ticket(root, ticket_id, tier)
        print("next: have the scout and architect fill %s/plan.md, then run `./devgent status`" % folder)
        return

    for other, other_branch in tk.worktrees(root):
        if other_branch and tk._names(ticket_id, other_branch):
            raise FlowError("%s is already checked out at %s (branch %s): `cd` there and run `./devgent status`"
                            % (ticket_id, other, other_branch))
    dest = os.path.abspath(path) if path else tk.worktree_path(root, settings, ticket_id)
    if os.path.exists(dest):
        raise FlowError("%s already exists; remove it or pass --path" % dest)
    if tk.git(root, "rev-parse", "--verify", "--quiet", "refs/heads/" + ticket_id, check=False):
        origin = "existing branch %s" % ticket_id
        tk.git(root, "worktree", "add", dest, ticket_id)
    elif tk.git(root, "rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + ticket_id, check=False):
        origin = "origin/%s" % ticket_id
        tk.git(root, "worktree", "add", "--track", "-b", ticket_id, dest, "origin/" + ticket_id)
    else:
        origin = "new branch %s from %s" % (ticket_id, branch if branch != "HEAD" else "detached HEAD")
        tk.git(root, "worktree", "add", "-b", ticket_id, dest, "HEAD")
    print("created worktree %s (%s)" % (dest, origin))
    if os.path.exists(os.path.join(dest, folder)):
        print("%s is already there; nothing scaffolded" % folder)
    else:
        ci.new_ticket(dest, ticket_id, tier)
    print("next: `cd %s`, have the scout and architect fill %s/plan.md, then run `./devgent status`"
          % (dest, folder))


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
        ticket.append_log("slice %s accepted" % slice_id)
    expected = {"start": "started", "review": "awaiting-review", "accept": "accepted"}[action]
    now = ticket.log().slice_status.get(slice_id)
    if now != expected:
        raise FlowError("log.md did not take the entry (%s is %s, expected %s); check the end of %s"
                        % (slice_id, now, expected, ticket.rel("log.md")))
    print("%s: %s" % (slice_id, now))


def set_state(root, state, reason):
    _, ticket = _active(root)
    state = state.upper()
    if state not in tk.STATES:
        raise FlowError("unknown state %s (one of: %s)" % (state, ", ".join(tk.STATES)))
    if state in ("BLOCKED", "ABANDONED") and not reason:
        raise FlowError("%s needs a reason: name the question and its owner, or why the ticket stopped" % state)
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


def answer(root, decision_id, text):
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
    print("commit plan.md before approving: any change to it cancels an earlier approval")


def next_step(root, settings, ticket, plan, log, approval):
    """One sentence: what the driver should do now."""
    if plan is None:
        return "plan.md is missing; restore it or start again with `./devgent start`"
    if log.state in ("BLOCKED", "ABANDONED", "DONE", "APPROVED"):
        text = {"BLOCKED": "blocked: resolve the question in log.md, then `./devgent state <STATE>`",
                "ABANDONED": "nothing: the ticket was abandoned",
                "APPROVED": "merge through the normal process, then write the retrospective in log.md "
                            "and run `./devgent state DONE`",
                "DONE": "nothing: the ticket is done"}[log.state]
        if log.state in ("DONE", "ABANDONED") and tk.is_linked_worktree(root):
            text += ("; its worktree can go: `git -C %s worktree remove %s`"
                     % (tk.main_worktree(root), root))
        return text
    errors = tk.check_plan_structure(plan)
    if plan.tier == "T0":
        if errors:
            return "fill in the task note (%s)" % "; ".join(errors)
        return "make the change, commit, and open a pull request for normal review (`%s`)" % pr_create(settings, "")
    errors += tk.check_review_structure(ticket.read("review.md"), settings)
    if not approval[0]:
        if errors:
            return ("the plan is not ready for approval (%d issues; `./devgent check` lists them once "
                    "the ticket folder is committed). First: %s" % (len(errors), errors[0]))
        return ("commit the plan, open a draft PR (`%s`) and ask the approver "
                "for an approving review. Detail: %s" % (pr_create(settings), approval[1]))
    active, waiting = log.active_slices(), log.awaiting_review()
    if active:
        return ("the implementer is on %s. When its commit is in: `./devgent slice review %s`"
                % (active[0], active[0]))
    if waiting:
        return ("review %s, then `./devgent slice accept %s` (or `./devgent slice start %s` for a fix round)"
                % (waiting[0], waiting[0], waiting[0]))
    todo = [s for s in sorted(plan.slices) if log.slice_status.get(s) != "accepted"]
    if todo:
        return "`./devgent slice start %s`, then hand it to the implementer" % todo[0]
    if log.state != "IN_REVIEW":
        return "all slices are accepted: `./devgent state IN_REVIEW`, then run the reviewer on the diff"
    return ("run `./devgent check`, mark the PR ready and ask the approver to review the diff; "
            "after approval `./devgent state APPROVED`. If the reviewer left findings to fix: "
            "`./devgent slice start S-nn --reopen \"<finding ids>\"`, then the implementer")


def pr_create(settings, draft=" --draft"):
    """The command that opens the ticket's pull request, with the labels the settings ask for."""
    return "gh pr create%s --fill%s" % (draft, "".join(' --label "%s"' % l for l in settings.pr_labels))


def status(root):
    """One screen a new session, or a human, can resume from."""
    settings = config.load_settings(root)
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
        return 1
    plan, log = ticket.plan(), ticket.log()
    print("ticket        %s" % ticket.id)
    print("state         %s" % (log.state or "unknown (line 1 of log.md must be `state: ...`)"))
    print("tier          %s   plan version %s" % (plan and plan.tier, plan and plan.version))
    print(trailer)
    approval = (True, "not needed for T0")
    if plan and plan.tier in ("T1", "T2"):
        approval = tk.plan_approval(root, ticket)
        print("plan approval %s" % ("yes" if approval[0] else "no"))
        print("slice cap     %d production lines per slice (net; test code does not count)" % settings.slice_cap)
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
    return 0
