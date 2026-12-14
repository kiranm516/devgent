"""Ticket artifacts (plan.md, log.md, review.md), git helpers and plan approval."""
import hashlib
import json
import os
import re
import subprocess
import time

from . import config

STATES = (
    "TRIAGED", "PLANNING", "PLAN_APPROVED", "IMPLEMENTING", "IN_REVIEW",
    "APPROVED", "DONE", "BLOCKED", "ABANDONED",
)
GATES = ("ticket", "tier-floor", "plan-approval", "slice-paths", "slice-size", "structure", "review")


class GitError(Exception):
    pass


def git(root, *args, check=True):
    proc = subprocess.run(
        ["git", "-C", root, "-c", "core.quotePath=false"] + list(args),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
    )
    if check and proc.returncode != 0:
        raise GitError("git %s: %s" % (" ".join(args), proc.stderr.strip()))
    return proc.stdout.strip() if proc.returncode == 0 else ""


def repo_root(cwd):
    try:
        return git(cwd or ".", "rev-parse", "--show-toplevel") or None
    except (GitError, OSError):
        return None


def git_exclude(root, entry, comment):
    """Add `entry` to the repository's local exclude file (.git/info/exclude) once. Keeps
    local-only folders out of git without changing a tracked file."""
    rel = git(root, "rev-parse", "--git-path", "info/exclude")
    path = rel if os.path.isabs(rel) else os.path.join(root, rel)
    try:
        with open(path, encoding="utf-8") as fh:
            if entry in fh.read().split("\n"):
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n# devgent: %s\n%s\n" % (comment, entry))


def keep_record_out(root, settings):
    """Where ticket folders are not committed, keep them out of `git status` and `git add -A`.
    The kit's templates in the same folder stay tracked."""
    git_exclude(root, "/%s/*/" % settings.artifact_root, "ticket folders (`record.commit: false`); never commit them")
    git_exclude(root, "!/%s/_templates/" % settings.artifact_root, "the kit's templates stay in git")


def state_dir(root):
    """Local, never-committed directory for the approval cache and audit log.
    It lives in the main checkout's .git, so every worktree of the repository shares it."""
    common = git(root, "rev-parse", "--git-common-dir")
    path = os.path.join(common if os.path.isabs(common) else os.path.join(root, common), "devgent")
    os.makedirs(path, exist_ok=True)
    return path


# --------------------------------------------------------------------------
# Worktrees: one checkout per ticket, so a developer can work several tickets at once
# --------------------------------------------------------------------------


def worktrees(root):
    """[(path, branch or None)] for every checkout of this repository, the main one first."""
    out, path, branch = [], None, None
    for line in git(root, "worktree", "list", "--porcelain", check=False).splitlines() + [""]:
        if line.startswith("worktree "):
            path, branch = line[len("worktree "):], None
        elif line.startswith("branch "):
            branch = line[len("branch "):]
            branch = branch[len("refs/heads/"):] if branch.startswith("refs/heads/") else branch
        elif not line and path:
            out.append((path, branch))
            path = None
    return out


def main_worktree(root):
    """Root of the main checkout, the one that owns .git; `root` itself unless it is a linked worktree."""
    listed = worktrees(root)
    return listed[0][0] if listed else root


def is_linked_worktree(root):
    return os.path.realpath(main_worktree(root)) != os.path.realpath(root)


def worktree_path(root, settings, ticket_id):
    """Where `start` puts the ticket's checkout: `worktrees.dir` from the settings (relative to
    the main checkout), else a `<repo>.worktrees` folder next to it; the ticket id names the folder."""
    main = main_worktree(root)
    base = settings.worktrees_dir or os.path.join("..", os.path.basename(main) + ".worktrees")
    return os.path.normpath(os.path.join(main, base, ticket_id))


def ticket_worktrees(root, settings):
    """[(ticket_id, path, state)] for the tickets checked out in this repository's other worktrees."""
    out = []
    for path, branch in worktrees(root):
        if not branch or os.path.realpath(path) == os.path.realpath(root):
            continue
        try:
            other = resolve_ticket(path, settings, branch=branch)
        except GitError:
            other = None
        if other is not None:
            out.append((other.id, path, other.log().state))
    return out


# --------------------------------------------------------------------------
# Markdown helpers
# --------------------------------------------------------------------------


def strip_comments(text):
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def sections(text, level=2):
    """Map of lower-cased heading -> body for headings of exactly `level`."""
    out, current, in_fence = {}, None, False
    marker = "#" * level + " "
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence and line.startswith(marker):
            current = line[len(marker):].strip().lower()
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def table_rows(text):
    """Rows of the first markdown table in `text`, as dicts keyed by header."""
    header, rows = None, []
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            if header is not None and rows:
                break
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip("|"))]
        if header is None:
            header = [c.lower() for c in cells]
        elif all(re.fullmatch(r":?-+:?", c) for c in cells if c) and not rows:
            continue
        else:
            cells += [""] * (len(header) - len(cells))
            rows.append(dict(zip(header, cells)))
    return rows


def _blank(cell):
    return cell.strip().strip("_*`").strip().lower() in ("", "tbd", "todo", "?", "-", "n/a", "pending")


def decisions(text):
    """`### D-01: question` blocks of a decision list. Each is a dict with id, title,
    options ([(letter, text)] from `- A: ...` bullets) and the other bullets by
    lower-cased key: why a human, recommendation, reversible, answer."""
    out, current, key = [], None, None
    for line in text.splitlines():
        head = re.match(r"###\s+(D-\d+)\b[\s:.-]*(.*)", line)
        bullet = re.match(r"[-*]\s+\**([A-Za-z][A-Za-z' ]{0,30}?)\**\s*:\**\s*(.*)", line)
        if head:
            current = {"id": head.group(1), "title": head.group(2).strip(), "options": []}
            out.append(current)
            key = None
        elif current is None:
            continue
        elif bullet:
            key, value = bullet.group(1).strip().lower(), bullet.group(2).strip()
            if len(key) == 1:
                current["options"].append([key.upper(), value])
            else:
                current[key] = value
        elif key and line.strip():  # continuation of the bullet above
            if len(key) == 1:
                current["options"][-1][1] += " " + line.strip()
            else:
                current[key] += " " + line.strip()
    return out


# --------------------------------------------------------------------------
# Artifacts
# --------------------------------------------------------------------------


class Plan:
    def __init__(self, text):
        self.meta = {}
        body = text
        m = re.match(r"\A---\n(.*?)\n---\n", text, flags=re.S)
        if m:
            body = text[m.end():]
            for line in m.group(1).splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    self.meta[key.strip()] = value.strip().strip("\"'")
        self.body = strip_comments(body)
        self.sections = sections(self.body)
        self.tier = self.meta.get("tier")
        self.version = self.meta.get("plan_version")
        # `mode: idea`: the driver agrees to an approach and slices, the work adapts as it is
        # built, and the full plan is written and approved before review (the true-up)
        self.mode = self.meta.get("mode", "").lower() or None
        self.idea = self.mode == "idea"
        self.slices = self._slices()
        self.decisions = decisions(self.sections.get("decision list", ""))

    def _slices(self):
        """Allowed paths per slice. Also fills `slice_info`: each slice's goal and its
        top-level `- Key: value` bullets (covers, exit check, ...) by lower-cased key."""
        out, self.slice_info = {}, {}
        for title, body in sections(self.sections.get("slices", ""), level=3).items():
            m = re.match(r"(s-\d+)\b[\s:.-]*(.*)", title)
            if not m:
                continue
            paths, indent = [], None
            info = self.slice_info[m.group(1).upper()] = {"goal": m.group(2).strip()}
            for line in body.splitlines():
                bullet = re.match(r"(\s*)[-*]\s+(.*)", line)
                if bullet:
                    lead = len(bullet.group(1))
                    field = re.match(r"\**([A-Za-z][A-Za-z ]{0,20}?)\**\s*:\**\s*(.*)", bullet.group(2))
                    if field and not lead:
                        info[field.group(1).strip().lower()] = field.group(2).strip()
                    if re.match(r"\**paths\**\s*:", bullet.group(2), flags=re.I):
                        indent = lead
                    elif indent is not None and lead <= indent:
                        indent = None
                if indent is not None:
                    paths += re.findall(r"`([^`]+)`", line)
            out[m.group(1).upper()] = paths
        return out


# What the driver states for QE with `./devgent handoff`: (field, what the pull request calls it)
HANDOFF = (
    ("not-tested", "Not tested, and why"),
    ("risk", "Where it could break"),
    ("exercise", "How to exercise it"),
    ("verified", "Checked by hand"),
)


class Log:
    # the commands write the time too (UTC); an entry written by hand may carry the date alone
    ENTRY = re.compile(r"^- (\d{4}-\d{2}-\d{2})(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)? (\w[\w-]*) (.*)$")

    def __init__(self, text):
        lines = strip_comments(text).splitlines()
        m = re.match(r"state:\s*(\w+)\s*$", lines[0]) if lines else None
        self.state = m.group(1) if m else None
        self.slice_status = {}
        self.overrides = {}  # gate, or gate:S-nn for one slice -> "who: reason"
        self.reports = {}  # slice -> its latest one-line report
        self.agreed = None  # idea mode: who agreed to the idea plan, and which version
        self.plan_agreed = None  # `approval.plan: driver`: (who, digest of the plan.md agreed to), the latest
        self.handoff = {}  # HANDOFF field -> (who stated it, the text), the latest
        # scenario -> (who ran the sanity run that recorded it, passed or failed, commit, what differed,
        # the mark of the sample it was held to)
        self.sanity = {}
        # slice -> (who ran its exit check at `slice accept`, passed or failed, commit, command, result line)
        self.checks = {}
        for line in lines[1:]:
            m = self.ENTRY.match(line)
            if not m:
                continue
            kind, rest = m.group(2), m.group(3)
            if kind == "slice":
                sm = re.match(r"(S-\d+) (started|awaiting-review|accepted)\b", rest)
                if sm:
                    self.slice_status[sm.group(1)] = sm.group(2)
                    if sm.group(2) == "started":
                        self.checks.pop(sm.group(1), None)  # a check from before this round proves nothing now
            elif kind == "override":
                om = re.match(r"([a-z-]+(?::S-\d+)?) by ([^:]+): (\S.*)$", rest)
                if om:
                    self.overrides[om.group(1)] = "%s: %s" % (om.group(2).strip(), om.group(3))
            elif kind == "report":
                rm = re.match(r"(S-\d+): (\S.*)$", rest)
                if rm:
                    self.reports[rm.group(1)] = rm.group(2)
            elif kind == "agreed":
                am = re.match(r"idea by (\S.*)$", rest)
                if am:
                    self.agreed = am.group(1)
                pm = re.match(r"plan by (\S.*?) \[plan v.*? ([0-9a-f]{12})\]\s*$", rest)
                if pm:
                    self.plan_agreed = (pm.group(1), pm.group(2))
            elif kind == "check":
                cm = re.match(r"(S-\d+) by ([^:]+): (passed|failed) at ([0-9a-f]+\+?), `([^`]+)`: (.*)$", rest)
                if cm:
                    self.checks[cm.group(1)] = (cm.group(2).strip(),) + cm.groups()[2:]
            elif kind == "sanity":
                nm = re.match(r"(SC-\d+) by ([^:]+): (passed|failed) at ([0-9a-f]+\+?)(?: sample ([0-9a-f]+))?"
                              r"(?:: (.*))?$", rest)
                if nm:
                    self.sanity[nm.group(1)] = (nm.group(2).strip(), nm.group(3), nm.group(4), nm.group(6) or "",
                                                nm.group(5) or "")
            elif kind == "handoff":
                hm = re.match(r"([a-z-]+) by ([^:]+): (\S.*)$", rest)
                if hm and hm.group(1) in dict(HANDOFF):
                    self.handoff[hm.group(1)] = (hm.group(2).strip(), hm.group(3).strip())

    def active_slices(self):
        return [s for s, st in self.slice_status.items() if st == "started"]

    def awaiting_review(self):
        return [s for s, st in self.slice_status.items() if st == "awaiting-review"]

    def work_left(self, plan):
        """True while a slice of `plan` is not accepted yet."""
        return any(self.slice_status.get(s) != "accepted" for s in plan.slices)


def human_entries(text):
    """The entries of a log.md that only a person writes, as a list: overrides, accepted slices,
    agreements, exit checks the driver ran and what the driver states for QE. The hook compares it before and after an
    agent's edit."""
    out = []
    for line in strip_comments(text or "").splitlines():
        m = Log.ENTRY.match(line.rstrip("\r"))
        if m and (m.group(2) in ("override", "agreed")
                  or (m.group(2) == "handoff" and re.match(r"(%s) by [^:]+:" % "|".join(dict(HANDOFF)), m.group(3)))
                  or (m.group(2) == "sanity" and re.match(r"SC-\d+ by [^:]+: (passed|failed) at [0-9a-f]+", m.group(3)))
                  or (m.group(2) == "check" and re.match(r"S-\d+ by [^:]+: (passed|failed) at [0-9a-f]+\+?,", m.group(3)))
                  or (m.group(2) == "slice" and re.match(r"S-\d+ accepted\b", m.group(3)))):
            out.append("%s %s" % (m.group(2), " ".join(m.group(3).split())))
    return out


class Ticket:
    def __init__(self, root, settings, ticket_id):
        self.root, self.id = root, ticket_id
        self.dir = "%s/%s" % (settings.artifact_root, ticket_id)
        # False where the ticket folder is kept out of git (`record.commit: false`): nothing
        # commits it, and what reads it reads the working tree
        self.committed = settings.commit_record

    def rel(self, name):
        return "%s/%s" % (self.dir, name)

    def read(self, name, rev=None):
        if rev:
            text = git(self.root, "show", "%s:%s" % (rev, self.rel(name)), check=False) or None
        else:
            try:
                with open(os.path.join(self.root, self.rel(name)), encoding="utf-8", newline="") as fh:
                    text = fh.read()
            except OSError:
                return None
        return text.replace("\r\n", "\n") if text else text

    def plan(self, rev=None):
        text = self.read("plan.md", rev)
        return Plan(text) if text is not None else None

    def log(self, rev=None):
        return Log(self.read("log.md", rev) or "")

    def append_log(self, entry, when=None):
        """Append one entry, stamped now, or with `when` (`2026-12-02T14:05Z`) for something
        that happened elsewhere at a known time."""
        path = os.path.join(self.root, self.rel("log.md"))
        existing = self.read("log.md") or ""
        with open(path, "a", encoding="utf-8") as fh:
            if existing and not existing.endswith("\n"):
                fh.write("\n")  # never glue an entry onto an unterminated line
            fh.write("- %s %s\n" % (when or time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime()), entry))

    def highest_declared_tier(self, revs):
        """Highest tier plan.md declared in any of `revs` (commits)."""
        best = None
        for rev in revs:
            plan = self.plan(rev)
            if plan and plan.tier in ("T0", "T1", "T2") and (best is None or plan.tier > best):
                best = plan.tier
        return best

    def plan_history(self, base=None, head="HEAD"):
        """Commits that changed plan.md, on this branch only when `base` is given."""
        span = "%s..%s" % (base, head) if base else head
        return git(self.root, "log", "--format=%H", span, "--", self.rel("plan.md"), check=False).split()


def list_tickets(root, settings):
    base = os.path.join(root, settings.artifact_root)
    try:
        return sorted(
            d for d in os.listdir(base)
            if not d.startswith(("_", ".")) and os.path.isdir(os.path.join(base, d))
        )
    except OSError:
        return []


def default_base(root):
    for ref in ("origin/HEAD", "origin/main", "origin/master", "main", "master"):
        if git(root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", check=False):
            return ref
    return None


def load_settings(root):
    """The settings as the hook and the driver's commands apply them: the working tree's,
    with who approves a plan and the plan-first rules never looser than on the default branch
    (`Settings.tighten`). CI goes further and reads every setting from the base branch."""
    settings = config.load_settings(root)
    base = default_base(root)
    text = git(root, "show", "%s:%s" % (base, config.SETTINGS_PATH), check=False) if base else ""
    if text:
        try:
            settings.tighten(config.load_settings(root, text))
        except config.ConfigError:
            pass  # the default branch's file does not parse: nothing to hold to
    return settings


def changed_tickets(root, settings, base, head="HEAD", added_only=False):
    """Tickets whose folder the branch touches; with `added_only`, only those
    whose plan.md the branch adds, so an old ticket's folder cannot be reused."""
    args = ["diff", "--name-only", "--no-renames", "%s...%s" % (base, head)]
    if added_only:
        args.insert(2, "--diff-filter=A")
    names = git(root, *args, check=False).splitlines()
    if added_only:
        names = [n for n in names if n.endswith("/plan.md")]
    return sorted({t for t in (settings.ticket_of(n) for n in names) if t})


def _names(ticket_id, branch):
    """True if `branch` contains `ticket_id` as a whole token (ABC-12 is not in ABC-123)."""
    return re.search(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(ticket_id), branch, flags=re.I) is not None


def resolve_ticket(root, settings, branch=None):
    """Active ticket for a local session: env, then branch name, then branch diff.
    `branch` names the checked-out branch when the caller knows it already (another worktree);
    the DEVGENT_TICKET shortcut then does not apply, since it describes this session only."""
    tickets = list_tickets(root, settings)
    env = os.environ.get("DEVGENT_TICKET")
    if env and branch is None:
        return Ticket(root, settings, env) if env in tickets else None
    if branch is None:
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False)
    named = [t for t in tickets if _names(t, branch)
             and Ticket(root, settings, t).log().state not in ("DONE", "ABANDONED")]
    if named:
        return Ticket(root, settings, max(named, key=len))
    base = default_base(root)
    if base and branch not in ("main", "master", "HEAD"):
        changed = changed_tickets(root, settings, base, added_only=True)
        if len(changed) == 1 and changed[0] in tickets:
            return Ticket(root, settings, changed[0])
    return None


# --------------------------------------------------------------------------
# Plan approval: a human GitHub approving review on the current plan.md
# --------------------------------------------------------------------------


def _gh(root, *args):
    try:
        proc = subprocess.run(
            ["gh"] + list(args), cwd=root, timeout=8,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, "gh unavailable (%s)" % type(exc).__name__
    if proc.returncode != 0:
        return None, (proc.stderr.strip().splitlines() or ["gh failed"])[-1]
    return proc.stdout, None


def approving_reviews(root):
    """Commit ids of standing approvals on the current branch's PR, or (None, error)."""
    number, err = _gh(root, "pr", "view", "--json", "number", "-q", ".number")
    if err:
        return None, "no pull request found for this branch (%s)" % err
    out, err = _gh(
        root, "api", "--paginate",
        "repos/{owner}/{repo}/pulls/%s/reviews" % number.strip(),
        "-q", ".[] | {state, commit_id, user: .user.login}",
    )
    if err:
        return None, "could not list reviews (%s)" % err
    latest = {}
    for line in out.splitlines():
        if line.strip():
            review = json.loads(line)
            if review["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[review["user"]] = review
    return [r["commit_id"] for r in latest.values() if r["state"] == "APPROVED"], None


def plan_approval(root, ticket, fetch=approving_reviews, cache_ttl=600):
    """(approved, reason). Approved means a standing approving review exists on a
    commit whose plan.md is byte-identical to the committed, unmodified plan.md.
    Any later change to plan.md therefore cancels the approval."""
    plan_rel = ticket.rel("plan.md")
    if git(root, "status", "--porcelain", "--", plan_rel, check=False):
        return False, "%s has uncommitted changes; commit it and get it approved" % plan_rel
    blob = git(root, "rev-parse", "--verify", "--quiet", "HEAD:" + plan_rel, check=False)
    if not blob:
        return False, "%s is not committed" % plan_rel

    # one cache file per ticket: worktrees share the state directory, and a lookup for one
    # ticket must not evict another's entry
    cache_file = os.path.join(state_dir(root), "approval-%s.json" % ticket.id)
    try:
        with open(cache_file) as fh:
            cache = json.load(fh)
        if cache.get("blob") == blob and time.time() - cache.get("ts", 0) < cache_ttl:
            return True, "approved (cached)"
    except (OSError, ValueError):
        pass

    commits, err = fetch(root)
    if err:
        return False, "cannot verify plan approval: " + err
    for commit in commits:
        reviewed = git(root, "rev-parse", "--verify", "--quiet", "%s:%s" % (commit, plan_rel), check=False)
        if not reviewed:
            out, _ = _gh(root, "api", "repos/{owner}/{repo}/contents/%s?ref=%s" % (plan_rel, commit), "-q", ".sha")
            reviewed = (out or "").strip()
        if reviewed == blob:
            with open(cache_file, "w") as fh:
                json.dump({"blob": blob, "ts": time.time()}, fh)
            return True, "approved at %s" % commit[:10]
    return False, (
        "no approving review covers the current %s. Open a draft PR and ask the "
        "approver to answer the decision list and submit an approving review" % plan_rel
    )


def plan_digest(root, ticket):
    """What a driver's agreement names: a digest of plan.md as it is on disk, the same whatever
    line endings the checkout uses. None when there is no plan.md."""
    try:
        with open(os.path.join(root, ticket.rel("plan.md")), "rb") as fh:
            return hashlib.sha256(fh.read().replace(b"\r\n", b"\n")).hexdigest()[:12]
    except OSError:
        return None


def driver_agreement(root, ticket):
    """(approved, reason) where the driver approves the plan (`approval.plan: driver`). Approved
    means the latest `agreed plan` entry in log.md names the plan.md that is on disk now, so
    any later change to plan.md cancels it, as it cancels an approving review."""
    agreed = ticket.log().plan_agreed
    if agreed is None:
        return False, "the driver has not agreed to the plan: the driver reads it and runs `./devgent agree`"
    if agreed[1] != plan_digest(root, ticket):
        return False, ("%s changed after %s agreed to it: the driver reads the change and runs "
                       "`./devgent agree` again" % (ticket.rel("plan.md"), agreed[0]))
    return True, "agreed by %s" % agreed[0]


def approval(root, settings, ticket):
    """(approved, reason) by whoever `approval.plan` names: the driver or a second person."""
    if settings.plan_approver == "driver":
        return driver_agreement(root, ticket)
    return plan_approval(root, ticket)


# --------------------------------------------------------------------------
# Structure checks ("ready for approval")
# --------------------------------------------------------------------------

CORE_SECTIONS = (
    "problem and outcome", "requirements", "scenarios and api contract",
    "design", "test matrix", "slices", "decision list",
)
TASK_NOTE_SECTIONS = ("goal", "files", "checks")
# what an idea plan needs before the driver can agree to it; the core sections come at the true-up
IDEA_SECTIONS = ("problem and outcome", "approach", "slices")
# The classes of scenario a plan considers, with the words that name each in a scenario's
# `Class` cell or on a `- Not applicable:` line. `other: <what>` is the way out for a change
# these do not describe.
SCENARIO_CLASSES = (
    ("happy path", ("happy",)),
    ("validation failure", ("valid",)),
    ("authorization failure", ("auth", "forbidden", "permission")),
    ("unknown resource", ("unknown", "not found", "missing resource")),
    ("downstream error or timeout", ("downstream", "upstream", "timeout")),
    ("duplicate request", ("duplicate", "idempot", "retry", "retries")),
)


def scenario_class(text):
    """The name of the class a cell or line names; `other: <what>` as written, in lower case;
    None when it names no class."""
    low = " ".join((text or "").strip().strip("*_`").lower().split())
    if re.match(r"other\b\W*\w", low):
        return low
    for name, words in SCENARIO_CLASSES:
        if any(w in low for w in words):
            return name
    return None
DISPOSITIONS = ("accepted", "rejected", "deferred")


def check_front_matter(plan, ticket_id):
    errors = []
    for key in ("ticket", "tier", "plan_version"):
        if not plan.meta.get(key):
            errors.append("plan.md front matter is missing `%s`" % key)
    if plan.meta.get("ticket") and plan.meta["ticket"] != ticket_id:
        errors.append("plan.md `ticket` (%s) does not match its folder (%s)" % (plan.meta["ticket"], ticket_id))
    if plan.tier and plan.tier not in ("T0", "T1", "T2"):
        errors.append("plan.md `tier` must be T0, T1 or T2")
    if plan.mode and not plan.idea:
        errors.append("plan.md `mode` must be `idea` or left out")
    if plan.idea and plan.tier == "T0":
        errors.append("plan.md is in idea mode at T0: an idea ticket is T1 or T2, and a T0 change needs no plan")
    return errors


def check_idea_structure(plan):
    """What an idea plan still lacks before the driver can agree to it and building can start."""
    errors = ["plan.md is missing a non-empty `## %s` section" % s.capitalize()
              for s in IDEA_SECTIONS if not plan.sections.get(s)]
    if errors:
        return errors
    if not plan.slices:
        errors.append("Slices: no slice defined (`### S-01: goal`)")
    for slice_id, paths in sorted(plan.slices.items()):
        if not paths:
            errors.append("Slice %s lists no allowed paths (`- Paths: `...``)" % slice_id)
    return errors


def check_plan_structure(plan):
    errors = []
    sec = plan.sections
    if plan.tier == "T0":
        return ["task note is missing a `## %s` section" % s.capitalize()
                for s in TASK_NOTE_SECTIONS if not sec.get(s)]

    for name in CORE_SECTIONS:
        if not sec.get(name):
            errors.append("plan.md is missing a non-empty `## %s` section" % name.capitalize())
    if errors:
        return errors

    reqs = sorted(set(re.findall(r"^\s*[-*]\s+\**(R-\d+)\b", sec["requirements"], flags=re.M)))
    if not reqs:
        errors.append("Requirements: no numbered criteria (`- R-01: ...`)")
    scenarios, unclassed = {}, []
    for row in table_rows(sec["scenarios and api contract"]):
        m = re.search(r"SC-\d+", row.get("id", ""))
        if m:
            scenarios[m.group(0)] = set(re.findall(r"R-\d+", " ".join(row.values())))
            if not scenario_class(row.get("class", "")):
                unclassed.append(m.group(0))
    if not scenarios:
        errors.append("Scenarios: no scenario table rows with an `SC-nn` id")
    if unclassed:
        allowed = "happy path, validation, authorization, unknown resource, downstream, duplicate, or `other: <what>`"
        if len(unclassed) == len(scenarios):
            errors.append("Scenarios: the table needs a `Class` column naming each row's class: " + allowed)
        else:
            errors.append("Scenarios: %s %s no class in the `Class` column. Write one of: %s" % (
                ", ".join(sorted(unclassed)), "names" if len(unclassed) == 1 else "name", allowed))
    tested = set()
    for row in table_rows(sec["test matrix"]):
        ids = set(re.findall(r"SC-\d+", row.get("scenario", "")))
        if ids and not _blank(row.get("level", "")) and not _blank(row.get("test", "")):
            tested |= ids
    for sc in sorted(set(scenarios) - tested):
        errors.append("Test matrix: scenario %s has no test level and named test" % sc)
    for req in reqs:
        covering = {sc for sc, covered in scenarios.items() if req in covered}
        if not covering:
            errors.append("Requirement %s maps to no scenario" % req)
        elif not covering & tested:
            errors.append("Requirement %s maps to no test" % req)

    change_map = sections(sec["design"], level=3).get("change map", "")
    if not table_rows(change_map) and not re.search(r"^\s*[-*]\s+\S", change_map, flags=re.M):
        errors.append("Design: `### Change map` is missing or empty")

    if not plan.slices:
        errors.append("Slices: no slice defined (`### S-01: goal`)")
    for slice_id, paths in sorted(plan.slices.items()):
        if not paths:
            errors.append("Slice %s lists no allowed paths (`- Paths: `...``)" % slice_id)
    # a slice covers a requirement by naming it, or by naming a scenario that covers it
    sliced = set()
    for info in plan.slice_info.values():
        ids = set(re.findall(r"(?:R|SC)-\d+", info.get("covers", "")))
        sliced |= {i for i in ids if i.startswith("R-")}
        for sc in ids & set(scenarios):
            sliced |= scenarios[sc]
    for req in reqs if plan.slices else []:
        if req not in sliced:
            errors.append("Requirement %s is covered by no slice (`- Covers: ...`)" % req)

    if not plan.decisions and re.search(r"^\s*\|.*\bD-\d+", sec["decision list"], flags=re.M):
        errors.append("Decision list: write each decision as a block (`### D-01: question`), not a table row")
    for d in plan.decisions:
        if len(d["options"]) < 2:
            errors.append("Decision %s needs at least two options (`- A: ...`, `- B: ...`)" % d["id"])
        if _blank(d.get("recommendation", "")):
            errors.append("Decision %s has no recommendation and rationale" % d["id"])
        if _blank(d.get("answer", "")):
            errors.append("Decision %s has no approver's answer" % d["id"])

    for row in table_rows(sec.get("open questions", "")):
        blocking = row.get("blocking", "").strip().lower().startswith("y")
        status = row.get("status", "").strip().lower()
        if blocking and status not in ("answered", "closed", "risk-accepted"):
            errors.append("Open question %s is blocking and unresolved" % (row.get("id") or "?"))

    if plan.tier == "T2" and not sec.get("alternatives"):
        errors.append("T2 plan needs a non-empty `## Alternatives` section")
    return errors


def review_rounds(text):
    """[(title, reviewed head or None, finding rows)] for each `### Round n` of review.md, oldest first."""
    sec = sections(strip_comments(text or ""))
    out = []
    for title, body in sections(sec.get("diff findings", ""), level=3).items():
        head = re.search(r"(?im)^\s*Reviewed head:\s*`?([0-9a-f]{7,40})\b", body)
        out.append((title, head.group(1) if head else None, table_rows(body)))
    return out


def open_findings(rows):
    """What still stands in the way in one round's finding rows, as messages.
    A finding is settled once its Status says `fixed` or `won't fix`. Until then a
    blocker or major finding blocks, and so does any finding a human has to decide."""
    out = []
    for row in rows:
        ident = re.search(r"[A-Za-z]+-\d+", row.get("id", ""))
        if not ident:
            continue
        clean = lambda key: row.get(key, "").strip().strip("*_`").strip().lower()
        status, severity = clean("status"), clean("severity")
        if status.startswith("fixed") or re.match(r"won'?t fix", status):
            continue
        if clean("action") == "decide" and status in ("", "open"):
            out.append("finding %s waits for a human decision (`fix` or `won't fix: reason` in its Status cell)"
                       % ident.group(0))
        elif clean("action") == "decide" or severity in ("blocker", "major"):
            out.append("finding %s (%s) is not fixed yet; the reviewer marks it `fixed` in a new round"
                       % (ident.group(0), severity or "decide"))
    return out


def check_review_structure(text, settings):
    if text is None:
        return ["review.md is missing: the reviewer must challenge the plan before approval"]
    sec = sections(strip_comments(text))
    if "plan objections" not in sec:
        return ["review.md is missing a `## Plan objections` section"]
    errors = []
    rows = [r for r in table_rows(sec["plan objections"]) if re.search(r"O-\d+", r.get("id", ""))]
    if not rows and not re.search(r"\bno objections\b", sec["plan objections"], flags=re.I):
        errors.append("review.md has no plan challenge yet: the reviewer records objections "
                      "or writes \"No objections.\"")
    if len(rows) > settings.max_objections:
        errors.append("review.md has %d plan objections; the limit is %d" % (len(rows), settings.max_objections))
    for row in rows:
        oid = re.search(r"O-\d+", row["id"]).group(0)
        disposition = row.get("disposition", "").strip().strip("*_`").lower()
        note = row.get("reason or owner", "")
        if disposition not in DISPOSITIONS:
            errors.append("Objection %s needs a disposition: accepted, rejected or deferred" % oid)
        elif disposition == "rejected" and _blank(note):
            errors.append("Objection %s is rejected without a reason" % oid)
        elif disposition == "deferred" and _blank(note):
            errors.append("Objection %s is deferred without a named person" % oid)
    return errors
