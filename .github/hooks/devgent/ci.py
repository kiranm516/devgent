"""Server-side gates, run on every pull request. Also usable locally."""
import os
import re
import subprocess

from . import config, install, ticket as tk

PASS, FAIL, OVERRIDDEN, SKIP = "pass", "FAIL", "overridden", "skipped"


class Report:
    def __init__(self):
        self.rows = []

    def add(self, gate, errors, overrides=None, note="", waived=()):
        """`waived` are errors a human override for one slice (`gate:S-nn`) already covers."""
        if errors and overrides and gate in overrides:
            self.rows.append((gate, OVERRIDDEN, ["override by " + overrides[gate]] + errors + list(waived)))
        elif errors:
            self.rows.append((gate, FAIL, errors + list(waived)))
        elif waived:
            self.rows.append((gate, OVERRIDDEN, list(waived)))
        else:
            self.rows.append((gate, PASS, [note] if note else []))

    def skip(self, gate, why):
        self.rows.append((gate, SKIP, [why]))

    @property
    def failed(self):
        return any(status == FAIL for _, status, _ in self.rows)

    def text(self):
        out = []
        for gate, status, details in self.rows:
            out.append("%-14s %s" % (gate, status))
            out += ["    - " + d for d in details]
        return "\n".join(out)

    def markdown(self, title):
        out = ["### %s" % title, "", "| Gate | Result | Details |", "| --- | --- | --- |"]
        for gate, status, details in self.rows:
            out.append("| %s | %s | %s |" % (gate, status, "<br>".join(d.replace("|", "\\|") for d in details)))
        return "\n".join(out) + "\n"


def _changes(root, base, head):
    """[(path, is_new_file, is_deleted)] for the final diff. Deleting a file counts as touching it."""
    out = tk.git(root, "diff", "--name-status", "--no-renames", "%s...%s" % (base, head))
    changes = []
    for line in out.splitlines():
        status, path = line.split("\t", 1)
        changes.append((path, status == "A", status == "D"))
    return changes


def _numstat(text):
    stats = []
    for line in text.splitlines():
        parts = line.split("\t", 2)
        if len(parts) == 3:
            added, deleted, path = parts
            stats.append((path, 0 if added == "-" else int(added) + int(deleted)))
    return stats


def _commit_stats(root, sha):
    """[(path, changed_lines)] for one commit. For a merge commit: only what the
    merge itself changed beyond the automatic merge (conflict resolutions, extras)."""
    if len(tk.git(root, "rev-list", "--parents", "-n", "1", sha).split()) > 2:
        return _numstat(tk.git(root, "show", "--remerge-diff", "--numstat", "--no-renames", "--format=", sha))
    return _numstat(tk.git(root, "show", "--numstat", "--no-renames", "--format=", sha))


def check_slices(root, settings, plan, base, head):
    """Messages only: (size_errors, path_errors). See `slice_findings`."""
    size, paths = slice_findings(root, settings, plan, base, head)
    return [m for _, m in size], [m for _, m in paths]


def scoped(gate, findings, overrides):
    """Split a slice gate's findings into (errors, waived): a finding is waived when a
    human override names its slice (`slice-size:S-03`)."""
    errors, waived = [], []
    for slice_id, message in findings:
        by = overrides.get("%s:%s" % (gate, slice_id)) if slice_id else None
        if by:
            waived.append("%s (override by %s)" % (message, by))
        else:
            errors.append(message)
    return errors, waived


def slice_errors(root, settings, plan, log, base, slice_id, head="HEAD"):
    """What the slice gates would say about `slice_id` right now, overrides applied:
    its own findings plus commits that carry no trailer at all."""
    out = []
    for gate, findings in zip(("slice-size", "slice-paths"), slice_findings(root, settings, plan, base, head)):
        if gate in log.overrides:
            continue
        out += scoped(gate, [f for f in findings if f[0] in (None, slice_id)], log.overrides)[0]
    return out


def slice_findings(root, settings, plan, base, head):
    """Each commit that changes files carries a `Slice:` trailer naming a planned
    slice and stays inside that slice's paths; each slice's production change
    stays within the cap. Returns (size_findings, path_findings), each a list of
    (slice id or None, message)."""
    size_errors, path_errors = [], []
    commits = []  # (sha, slice or None, production_lines, is_merge)
    for sha in tk.git(root, "rev-list", "--reverse", "%s..%s" % (base, head)).split():
        merge = len(tk.git(root, "rev-list", "--parents", "-n", "1", sha).split()) > 2
        stats = [(p, n) for p, n in _commit_stats(root, sha) if not settings.ticket_of(p)]
        production = sum(n for p, n in stats if settings.is_production(p))
        short = sha[:10]
        trailer = tk.git(root, "log", "-1", "--format=%(trailers:key=Slice,valueonly)", sha).strip().upper()
        commits.append((sha, trailer or None, production, merge))
        if not stats:
            continue
        if not trailer:
            if production:
                path_errors.append((None, "%s changes production code without a `Slice: S-nn` trailer" % short))
                if production > settings.slice_cap:
                    size_errors.append((None, "%s changes %d production lines; the cap is %d"
                                        % (short, production, settings.slice_cap)))
            continue
        allowed = plan.slices.get(trailer)
        if allowed is None:
            path_errors.append((None, "%s names slice %s, which the plan does not define" % (short, trailer)))
            continue
        for path, _ in stats:
            if not config.matches(path, allowed):
                path_errors.append((trailer, "%s (%s) touches %s, outside the slice's paths" % (short, trailer, path)))

    for slice_id in sorted({c[1] for c in commits if c[1]}):
        mine = [i for i, c in enumerate(commits) if c[1] == slice_id and c[2]]
        if not mine:
            continue
        span = commits[mine[0]:mine[-1] + 1]
        if all(c[1] == slice_id or (not c[2] and not c[3]) for c in span):
            # contiguous: measure the slice's net change, so a fix round is not counted twice
            diff = tk.git(root, "diff", "--numstat", "--no-renames", span[0][0] + "^", span[-1][0])
            total = sum(n for p, n in _numstat(diff) if settings.is_production(p))
        else:
            total = sum(commits[i][2] for i in mine)
        if total > settings.slice_cap:
            size_errors.append((slice_id, "slice %s changes %d production lines; the cap is %d"
                                % (slice_id, total, settings.slice_cap)))
    return size_errors, path_errors


def _own_changes(root, ticket, base, rev):
    """Patch id of what `rev` changes against `base`, outside the ticket folder.
    Line numbers do not count, so merging the base branch in keeps it stable."""
    diff = tk.git(root, "diff", "%s...%s" % (base, rev), "--", ".", ":(exclude)" + ticket.dir)
    proc = subprocess.run(["git", "-C", root, "patch-id", "--stable"], input=diff + "\n",
                          stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
    return proc.stdout.split()[:1]


def check_diff_review(root, ticket, base, head, max_fix_rounds=None):
    """review.md names the commit the reviewer read, the code has not changed since,
    and the latest round leaves no blocker, major or undecided finding standing."""
    text = ticket.read("review.md", head if ticket.committed else None)
    sec = tk.sections(tk.strip_comments(text or ""))
    errors = []
    reviewed = re.findall(r"(?im)^\s*Reviewed head:\s*`?([0-9a-f]{7,40})\b", sec.get("diff findings", ""))
    if not reviewed:
        errors.append("review.md has no diff review: the reviewer writes `Reviewed head: <commit>` "
                      "under each round in `## Diff findings`")
    else:
        sha = tk.git(root, "rev-parse", "--verify", "--quiet", reviewed[-1] + "^{commit}", check=False)
        if not sha or tk.git(root, "merge-base", sha, head, check=False) != sha:
            errors.append("reviewed head %s is not a commit on this branch" % reviewed[-1])
        elif _own_changes(root, ticket, base, sha) != _own_changes(root, ticket, base, head):
            errors.append("the code changed after the reviewed commit %s; run the reviewer again" % reviewed[-1])
    rounds = tk.review_rounds(text)
    if rounds:
        errors += tk.open_findings(rounds[-1][2])
    if max_fix_rounds is not None and len(rounds) - 1 > max_fix_rounds:
        errors.append("review.md has %d fix rounds; the limit is %d. The open findings go to a human, "
                      "who decides them or overrides this gate" % (len(rounds) - 1, max_fix_rounds))
    if not sec.get("review brief"):
        errors.append("review.md has no review brief for the human diff review")
    return errors


def base_settings(root, base, head):
    """Settings as they are on the base branch, so a pull request cannot relax
    the rules it is judged by. Falls back to the branch's copy on first install."""
    fork = tk.git(root, "merge-base", base, head, check=False) or base
    text = tk.git(root, "show", "%s:%s" % (fork, config.SETTINGS_PATH), check=False)
    return config.load_settings(root, text) if text else config.load_settings(root)


def run(root, base, head="HEAD", breaking_api_change=False, ready=False, local=False):
    """The gates for the branch. `local` is a run on the driver's machine (`./devgent check`,
    `submit`, `ready`): there the working tree's `record.commit` counts as well as the base
    branch's. CI reads the base branch's alone, so a pull request cannot switch its gates off."""
    settings = base_settings(root, base, head)
    report = Report()

    committed = settings.commit_record and not (local and not config.load_settings(root).commit_record)
    if not committed:
        # the ticket folder is not in git: read it from the working tree, where there is one
        ticket = tk.resolve_ticket(root, settings)
        if ticket is None:
            report.skip("gates", "ticket folders are not committed in this repository (`record.commit: false` in "
                                 "%s) and this checkout has none: the gates run on the driver's machine, in "
                                 "`./devgent check` and `./devgent ready`" % config.SETTINGS_PATH)
            return report
        ticket.committed, rev = False, None
    else:
        tickets = tk.changed_tickets(root, settings, base, head, added_only=True)
        if len(tickets) != 1:
            report.add("ticket", [
                "a pull request must add exactly one ticket folder under %s/ with its plan.md (found: %s)"
                % (settings.artifact_root, ", ".join(tickets) or "none")
            ])
            return report
        ticket, rev = tk.Ticket(root, settings, tickets[0]), head
    plan = ticket.plan(rev)
    log = ticket.log(rev)
    overrides = log.overrides
    errors = ["plan.md is missing"] if plan is None else tk.check_front_matter(plan, ticket.id)
    report.add("ticket", errors, note="%s, declared %s" % (ticket.id, plan.tier if plan else "?"))
    if errors:
        return report

    changes = _changes(root, base, head)
    floor, reasons = settings.tier_floor(changes, breaking_api_change)
    errors = []
    if not config.tier_at_least(plan.tier, floor):
        errors = ["the diff needs at least %s but the ticket declares %s; re-triage it" % (floor, plan.tier)] + reasons
        if any(install.owned(path) for path, *_ in changes):
            errors.append("the kit's own files are in this diff, as after a `./devgent update` committed on this "
                          "branch: update the kit on %s and merge that in, and they stop counting as this "
                          "ticket's change" % base)
    declared = ticket.highest_declared_tier(ticket.plan_history(base, head))
    if declared and declared > plan.tier:
        errors.append("plan.md declared %s earlier on this branch and now says %s; only a human may lower a tier"
                      % (declared, plan.tier))
    report.add("tier-floor", errors, overrides, note="path floor is %s" % floor)

    if plan.tier == "T0":
        report.skip("slice-size", "T0 has no slices")
        report.skip("slice-paths", "T0 has no slices")
    else:
        for gate, findings in zip(("slice-size", "slice-paths"), slice_findings(root, settings, plan, base, head)):
            errors, waived = scoped(gate, findings, overrides)
            report.add(gate, errors, overrides, waived=waived)

    if plan.idea and not ready and log.state not in ("IN_REVIEW", "APPROVED", "DONE"):
        # still being built: the full plan and its challenge are due at the true-up
        report.add("structure", tk.check_idea_structure(plan), overrides,
                   note="idea mode: the full plan and its challenge are checked once the state is "
                        "IN_REVIEW or the pull request is ready")
    else:
        errors = tk.check_plan_structure(plan)
        if plan.tier != "T0":
            errors += tk.check_review_structure(ticket.read("review.md", rev), settings)
        report.add("structure", errors, overrides)

    if plan.tier == "T0":
        report.skip("review", "T0 is covered by normal pull request review")
    elif all(settings.ticket_of(change[0]) for change in changes):
        report.skip("review", "nothing changed outside the ticket folder yet")
    elif not ready and log.state not in ("IN_REVIEW", "APPROVED", "DONE"):
        report.skip("review", "checked once the state is IN_REVIEW or the pull request is ready for review")
    else:
        report.add("review", check_diff_review(root, ticket, base, head, settings.max_fix_rounds), overrides)
    return report


def publish(report, title="Agent workflow gates"):
    print(report.text())
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(report.markdown(title))


def new_ticket(root, ticket_id, tier, idea=False):
    settings = config.load_settings(root)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", ticket_id):
        raise SystemExit("invalid ticket id: %s" % ticket_id)
    templates = os.path.join(root, settings.artifact_root, "_templates")
    target = os.path.join(root, settings.artifact_root, ticket_id)
    if os.path.exists(target):
        raise SystemExit("%s already exists" % target)
    os.makedirs(target)
    names = {"plan.md": "task-note.md" if tier == "T0" else "idea.md" if idea else "plan.md", "log.md": "log.md"}
    if tier != "T0":
        names["review.md"] = "review.md"
    for name, template in names.items():
        with open(os.path.join(templates, template), encoding="utf-8") as fh:
            text = fh.read()
        for key, value in (("TICKET", ticket_id), ("TIER", tier)):
            text = text.replace("{{%s}}" % key, value)
        with open(os.path.join(target, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    print("created %s/%s (%s)" % (settings.artifact_root, ticket_id, ", ".join(sorted(names))))

