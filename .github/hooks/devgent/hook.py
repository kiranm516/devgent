"""Copilot CLI hooks: preToolUse gate and postToolUse audit log.

A local hook is a guard rail, not the boundary: it can be disabled on a
developer machine and it cannot see what a shell command writes. CI and
branch protection are the boundary.

Contract (Copilot CLI hooks reference): the hook reads one JSON object on
stdin and may print {"permissionDecision": "deny", "permissionDecisionReason"}.
A crash is treated by the CLI as a denial; a timeout is not.
"""
import json
import os
import re
import sys
import tempfile
import time

from . import config, onboard, ticket as tk

# Tool names differ by host. Copilot CLI, and an IDE session whose target is Copilot, send the
# CLI's names (bash, edit, create, str_replace, insert, apply_patch, ...). VS Code's older Local
# sessions and JetBrains send the longer ones (run_in_terminal, replace_string_in_file, ...).
SHELL_WORDS = ("bash", "powershell", "shell", "execute", "terminal")
# Tools that run a command held somewhere inside their arguments, as `command` plus `args`.
TASK_TOOLS = {"create_and_run_task"}
WRITE_TOOLS = {"edit", "create", "write", "multiedit", "str_replace_editor", "apply_patch", "str_replace",
               "insert", "git_apply_patch",
               "replace_string_in_file", "multi_replace_string_in_file", "create_file", "insert_edit_into_file",
               "edit_file", "edit_files", "write_file", "edit_notebook_file", "create_directory", "editfiles"}
PATH_KEYS = ("path", "file_path", "filePath", "filename", "file", "target_file", "dirPath")

_SEG = r"[^|;&\n]*"
_PUSH = r"\bgit\b%s\bpush\b%s" % (_SEG, _SEG)
_GH_WRITE = (r"(\s-X\s*(POST|PUT|PATCH|DELETE)|\s--method[\s=]+(POST|PUT|PATCH|DELETE)"
             r"|\s-[fF]\b|\s--(raw-)?field\b|\s--input\b)")
# the kit's command line however it is spelled (`./devgent`, `devgent.cmd`, `python -m devgent`,
# `python -m devgent.__main__`), up to its subcommand, which may be quoted
_DEVGENT = r"\bdevgent(\.cmd|\.__main__)?[\"']?\s+[\"']?"
# the same, only where it is the command being run: first on the line or after ; & | ( or
# `python -m`, with or without a path in front
_DEVGENT_CMD = (r"(?:^|[;&|(`\n]\s*|\bpython[\d.]*\s+-m\s+|\bpy\s+-m\s+)(?:\w+=\S*\s+)*(?:[\"']?[^\s\"';&|]*[\\/])?"
                r"devgent(?:\.cmd|\.__main__)?[\"']?\s+[\"']?")
DANGEROUS = [
    ("force push", _PUSH + r"(--force|--force-with-lease|--mirror|\s-[a-zA-Z]*f\b|\s\+\w)"),
    ("deleting a remote branch", _PUSH + r"(--delete\b|\s-d\b|\s:\w)"),
    ("merging a pull request", r"\bgh\s+pr\s+merge\b|mergePullRequest|enablePullRequestAutoMerge"),
    ("merging a pull request", r"\bgh\s+api\b%s/merge\b" % _SEG),
    ("approving or dismissing a review",
     r"\bgh\s+pr\s+review\b|addPullRequestReview|submitPullRequestReview|dismissPullRequestReview"),
    ("writing a review", r"\bgh\s+api\b%s/(reviews|dismissals)\b%s%s" % (_SEG, _SEG, _GH_WRITE)),
    ("changing branch protection", r"\bgh\s+api\b%s/(protection|rulesets)\b%s%s" % (_SEG, _SEG, _GH_WRITE)),
    ("deploy", r"\bkubectl\s+(apply|delete|create|replace|patch|rollout|scale|set|edit|exec)\b"),
    ("deploy", r"\bhelm\s+(install|upgrade|uninstall|rollback|delete)\b"),
    ("deploy", r"\bterraform\s+(apply|destroy)\b"),
    ("deploy", r"\b(gh\s+workflow\s+run|gh\s+release\s+create|docker\s+push)\b"),
    # a Gradle/Maven task named publish*, deploy or release; not a package, project or property value
    ("publish", r"\b(gradlew?|mvnw?)\b%s(?<![\w.=-])(publish(?!ToMavenLocal)\w*|deploy|release)(?![\w.=-])" % _SEG),
    ("secret access", r"\bgh\s+(auth\s+token|secret)\b"),
    ("overriding a gate, accepting a slice, answering a decision or changing the kit",
     _DEVGENT + r"(override|update|install|models|additions|preset\s+[\"']?\w+|answer|dispose)\b"),
    ("stating what was tested for QE, which the driver does", _DEVGENT + r"handoff\b"),
    # an agent runs the sanity scenarios to find what fails; the run that is recorded is a person's
    ("recording a sanity run, which the driver does", _DEVGENT + r"sanity\b[\s\S]*--record\b"),
    # an option may stand between `slice` and its action: `slice -t ABC-1 accept S-01`
    ("accepting a slice", _DEVGENT + r"slice\b%s\baccept\b" % _SEG),
    ("sending the ticket to GitHub or approving it, which a person confirms",
     _DEVGENT + r"(go|next|submit|approve|agree|ready|samples)\b"),
    # these two only where devgent is the command, so `git -C ../devgent add` and a grep for the
    # words pass; `add` alone lists and is allowed
    ("handing the agents a reference, which the driver does", _DEVGENT_CMD + r"add\s+[^\s;&|)]"),
    ("changing the driver's guidance level", _DEVGENT_CMD + r"guide\s+[\"']?(brief|full|off)\b"),
    ("opening onboarding", _DEVGENT + r"onboard\b(?!\s+--report\s*$)"),
    ("reopening an accepted slice", _DEVGENT + r"slice\b%s--reopen\b" % _SEG),
    ("writing a human-only log entry",
     r"\boverride\s+[a-z-]+(:S-\d+)?\s+by\b|\bslice\s+S-\d+\s+accepted\b|\bagreed\s+(idea|plan)\s+by\b"
     r"|\bhandoff\s+(not-tested|risk|exercise|verified)\s+by\s+[^:\n]+:"
     r"|\bcheck\s+S-\d+\s+by\s+[^:\n]+:\s+(passed|failed)\s+at\s+[0-9a-f]+\+?,"
     r"|\bsanity\s+SC-\d+\s+by\s+[^:\n]+:\s+(passed|failed)\s+at\s+[0-9a-f]+"),
]
_SEP = r"[\\/]"
SECRET_PATH = re.compile(
    r"(^|[\s\\/\"'=<>])\.env(\.[\w-]+)*($|[\s\"';|&)])"
    r"|\.ssh%s|\.aws%scredentials|\.kube%sconfig|\.netrc\b|\.gnupg%s" % (_SEP, _SEP, _SEP, _SEP) +
    r"|\bid_(rsa|dsa|ecdsa|ed25519)\b|\.(pem|p12|pfx)\b"
)
_SAFE_ENV = re.compile(r"\.env\.(example|sample|template|dist)\b")
# quoted commit messages are text, not commands (unless they embed a substitution)
_MESSAGE = re.compile(r"(\s-[a-zA-Z]*m|\s--message)(\s+|=)('[^']*'|\"[^\"$`]*\")")
# words an agent may not put into log.md: those entries belong to a human
HUMAN_ONLY_LOG = re.compile(r"override|accepted|agreed (idea|plan)|handoff (not-tested|risk|exercise|verified) by [^:\n]+:"
                            r"|check S-\d+ by [^:\n]+: (passed|failed) at [0-9a-f]+\+?,"
                            r"|sanity SC-\d+ by [^:\n]+: (passed|failed) at [0-9a-f]+", flags=re.I)
ROLE_RULES = (
    # (role name, predicate(path, ticket_file, settings) -> allowed, description). A role matches
    # when the name stands alone in the agent's name: `reviewer` and `acme:reviewer` are the
    # reviewer, `security-reviewer` is a different agent and gets no rule from here.
    # These are the kit's agents: only they are held to the ticket workflow (see check_write).
    # the scratch folder is open to every agent (see check_write): the scout's report goes there
    ("scout", lambda p, f, s: False, "the scout writes only its triage report, in the scratch folder"),
    ("architect", lambda p, f, s: f is not None, "the architect writes only the ticket's artifact folder"),
    ("reviewer", lambda p, f, s: f == "review.md", "the reviewer writes only review.md"),
    ("implementer", lambda p, f, s: f not in ("plan.md", "review.md"),
     "the implementer may not change plan.md or review.md"),
    ("investigator", lambda p, f, s: s.investigation_of(p) is not None and not s.is_raw_log(p),
     "the investigator writes only in investigation folders, and never into raw/"),
    ("onboarder", lambda p, f, s: onboard.setup_file(p, s),
     "the onboarder writes only the setup files: .github/copilot-instructions.md, .github/devgent.yml, "
     "CODEOWNERS, .github/instructions/, the repository's own skills and docs/"),
    ("refiner", lambda p, f, s: False, "the refiner writes only its refinement and the driver's notes, in the scratch folder"),
)
RAW_LOGS = ("raw logs are not redacted: read them through `./devgent logs digest|show|grep|trace`, "
            "which redact what they print")


def _is_role(agent, name):
    return re.search(r"(?<![a-z0-9_-])%s(?![a-z0-9_-])" % re.escape(name), agent.lower()) is not None


def kit_agent(role):
    """True if `role` is one of the kit's agents. The CLI names the agent only for subagents, so
    the main session (Copilot's default agent) and a repository's own agents are not kit agents:
    they keep the safety checks but are not held to the ticket workflow."""
    return bool(role) and any(_is_role(role, name) for name, _, _ in ROLE_RULES)


class Deny(Exception):
    def __init__(self, gate, reason):
        Exception.__init__(self, reason)
        self.gate, self.reason = gate, reason


def _field(payload, *names):
    for name in names:
        if payload.get(name) is not None:
            return payload[name]
    return None


def _args(payload):
    raw = _field(payload, "toolArgs", "tool_input")
    if isinstance(raw, str):
        try:
            parsed = json.loads(raw)
        except ValueError:
            parsed = None
        return (parsed if isinstance(parsed, dict) else {}), raw
    return (raw if isinstance(raw, dict) else {}), json.dumps(raw)


def _task_commands(value):
    """Every command line inside a task definition: each `command`, joined with its `args`."""
    out = []
    if isinstance(value, dict):
        if isinstance(value.get("command"), str):
            more = value.get("args") if isinstance(value.get("args"), list) else []
            out.append(" ".join([value["command"]] + [str(arg) for arg in more]))
        for inner in value.values():
            out += _task_commands(inner)
    elif isinstance(value, list):
        for inner in value:
            out += _task_commands(inner)
    return out


def write_paths(args, raw):
    direct = [args[k] for k in PATH_KEYS if isinstance(args.get(k), str)]
    paths = list(direct)
    for items in args.values():  # several edits in one call, each naming its file
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict):
                paths += [item[k] for k in PATH_KEYS if isinstance(item.get(k), str)]
    # Patch headers name the targets only when the tool gives no path argument;
    # otherwise a diff quoted inside a document would look like a write.
    for value in ([] if direct else list(args.values()) + [raw]):
        if isinstance(value, str) and ("*** " in value or "+++ " in value):
            paths += re.findall(r"^\*\*\* (?:Add|Update|Delete) File: (.+?)\s*$", value, flags=re.M)
            paths += re.findall(r"^\*\*\* Move to: (.+?)\s*$", value, flags=re.M)
            paths += re.findall(r"^\+\+\+ b/(.+?)\s*$", value, flags=re.M)
    return sorted(set(paths))


_OLD_NEW = (("old_str", "new_str"), ("old_string", "new_string"), ("oldString", "newString"),
            ("old_text", "new_text"), ("oldText", "newText"), ("old", "new"), ("search", "replace"))


def _strings(value):
    """Every string inside a tool's decoded arguments."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        value = list(value.values())
    return [s for inner in value for s in _strings(inner)] if isinstance(value, list) else []


def _replacements(value):
    """Every (old, new) pair of text an edit tool was asked to swap, in order."""
    out = []
    if isinstance(value, dict):
        for old, new in _OLD_NEW:
            if isinstance(value.get(old), str) and isinstance(value.get(new), str) and value[old]:
                # log.md is read with its line ends normalised, so the edit's text is too
                out.append((value[old].replace("\r\n", "\n"), value[new].replace("\r\n", "\n")))
        value = list(value.values())
    for inner in value if isinstance(value, list) else []:
        out += _replacements(inner)
    return out


def forged_entries(current, args):
    """Human-only log.md entries an edit would create that the file does not hold now. The
    edit is judged by what the file would say afterwards, not by the words in the call: an
    entry put together from two harmless edits is still an agent writing it."""
    before = tk.human_entries(current)
    candidates, swapped = [], current
    for old, new in _replacements(args):
        candidates.append(current.replace(old, new))
        swapped = swapped.replace(old, new)
    candidates.append(swapped)
    for text in _strings(args):
        candidates.append(text)  # the whole file, or lines to add
        candidates.append("\n".join(line[1:] for line in text.splitlines() if line.startswith("+")))  # a patch
    for text in candidates:
        left = list(before)
        for entry in tk.human_entries(text):
            if entry in left:
                left.remove(entry)
            else:
                return [entry]
    return []


def dropped_entries(current, args):
    """Exit-check and handoff entries of log.md that an edit would remove or change, by its
    replacements or by writing the whole file without them. Taking out a failed check leaves
    the pass before it showing, so these stay as the driver wrote them; an override or an
    acceptance gains an agent nothing by going."""
    kept = [e for e in tk.human_entries(current) if e.startswith(("check ", "handoff ", "sanity "))]
    swapped, texts, paired = current, [], set()
    for old, new in _replacements(args):
        texts.append(current.replace(old, new))
        swapped = swapped.replace(old, new)
        paired |= {old, new}
    texts = texts + [swapped] if texts else []
    # the whole file, written anew: it starts with the state line and is not one side of a replacement
    texts += [t for t in (t.replace("\r\n", "\n") for t in _strings(args))
              if t not in paired and re.match(r"state:\s*\w+\s*\n", t)]
    for text in texts:
        after = tk.human_entries(text)
        gone = [e for e in kept if kept.count(e) > after.count(e)]
        if gone:
            return gone
    return []


def comment_marks(current, args):
    """Whether an edit to log.md adds or removes an HTML comment mark. What a comment holds is
    not an entry, so a mark put around a failed check hides it, and one taken from between two
    harmless halves joins them into an entry: an agent's edit leaves the marks as they are."""
    marks = lambda text: (text.count("<!--"), text.count("-->"))
    pairs = _replacements(args)
    if any(marks(old) != marks(new) for old, new in pairs):
        return True
    paired = {text for pair in pairs for text in pair}
    for text in _strings(args):
        text = text.replace("\r\n", "\n")
        # a text that is not one side of a replacement is lines to add, or the whole file
        if text not in paired and marks(text) != (0, 0) and marks(text) != marks(current):
            return True
    return False


def _relative(root, cwd, path):
    full = os.path.realpath(os.path.join(cwd or root, os.path.expanduser(path)))
    rel = os.path.relpath(full, os.path.realpath(root))
    return None if rel.startswith("..") else rel.replace(os.sep, "/")


def _override(gate):
    """Reason if the human driver set DEVGENT_OVERRIDE="<gate>[,<gate>]: reason"."""
    value = os.environ.get("DEVGENT_OVERRIDE", "")
    if ":" not in value:
        return None
    gates, reason = value.split(":", 1)
    names = [g.strip() for g in gates.split(",")]
    return reason.strip() if reason.strip() and (gate in names or "all" in names) else None


def _secret(text):
    return SECRET_PATH.search(_SAFE_ENV.sub("", text)) is not None


def _protected_branches(root):
    names = {"main", "master"}
    head = tk.git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD", check=False)
    if "/" in head:
        names.add(head.split("/", 1)[1])
    return names


_DEVGENT_LOGS = re.compile(r"\s*(\S*[\\/])?devgent(\.cmd)?\s+(logs|investigate)\b[^;&|`$<>\n]*")


def _raw_logs_shell(command, settings, root, cwd):
    """True if a shell command could read an investigation's raw logs. A guard rail: it stops
    the plain ways (naming the folder, running inside it, `raw/` paths), not a determined script."""
    if _DEVGENT_LOGS.fullmatch(command):
        return False
    folder = settings.investigation_dir
    if root and cwd:
        here = os.path.realpath(cwd)
        top = os.path.realpath(os.path.join(root, folder))
        if here == top or here.startswith(top + os.sep):
            return True
    mention = r"(^|[\s\"'=/\\])%s([\\/\s\"';|&)]|$)" % re.escape(folder).replace("/", r"[\\/]")
    if re.search(mention, command):
        return True
    return bool(re.search(r"(^|[\s\"'=/\\*])raw[\\/]", command)
                and (root is None or os.path.isdir(os.path.join(root, folder))))


def _committed_hosts(root):
    """production_hosts as committed: an uncommitted edit to the settings can add hosts to the
    block list but never remove one."""
    text = tk.git(root, "show", "HEAD:" + config.SETTINGS_PATH, check=False) if root else ""
    try:
        return set(config.load_settings(root, text).production_hosts) if text else set()
    except config.ConfigError:
        return set()


def check_shell(command, settings, root=None, cwd=None):
    command = _MESSAGE.sub(" ", command)
    for label, pattern in DANGEROUS:
        if re.search(pattern, command):
            raise Deny("dangerous-action", "blocked: %s is a human-only action" % label)
    if re.search(_PUSH, command):
        protected = _protected_branches(root) if root else {"main", "master"}
        names = "|".join(re.escape(n) for n in sorted(protected))
        current = tk.git(root, "rev-parse", "--abbrev-ref", "HEAD", check=False) if root else ""
        if re.search(_PUSH + r"(\s|:)(refs/heads/)?(%s)(?![\w./-])" % names, command) or current in protected:
            raise Deny("dangerous-action", "blocked: pushing to the default branch is a human-only action")
    if _secret(command):
        raise Deny("dangerous-action", "blocked: the command touches a credential file")
    if _raw_logs_shell(command, settings, root, cwd):
        raise Deny("raw-logs", "blocked: " + RAW_LOGS)
    for host in set(settings.production_hosts) | _committed_hosts(root):
        if host and host in command:
            raise Deny("dangerous-action", "blocked: %s is a production endpoint" % host)


def check_write(root, settings, rel, raw, role, approval=tk.plan_approval, waive=lambda gate: None, args=None):
    """Raise Deny unless writing repo-relative `rel` is allowed right now.

    `waive(gate)` returns a reason when a human override covers that gate; the
    remaining gates are still checked.
    """
    def deny(gate, reason):
        if gate not in tk.GATES or not waive(gate):
            raise Deny(gate, reason)

    if _secret("/" + rel):
        deny("dangerous-action", "blocked: %s looks like a credential file" % rel)
    if rel == ".git" or rel.startswith(".git/"):
        deny("dangerous-action", "blocked: agents do not write inside .git")
    if settings.is_scratch(rel):
        try:
            tk.git_exclude(root, "/%s/" % settings.scratch_dir, "scratch files; never commit them")
        except (tk.GitError, OSError):
            pass
        return  # nobody's product: no ticket, no role rule
    owner = settings.ticket_of(rel)
    ticket_file = rel.rsplit("/", 1)[-1] if owner else None
    if ticket_file == "log.md":
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                current = fh.read()
        except OSError:
            current = ""
        if forged_entries(current, args or {}):
            deny("override", (
                "this edit would leave log.md with an override, slice-accepted, agreed, check or handoff entry it "
                "does not hold now. Those are written by a human (`./devgent override`, `./devgent slice "
                "accept`, `./devgent agree`, `./devgent handoff`): stop and tell the driver"
            ))
        if dropped_entries(current, args or {}):
            deny("override", (
                "this edit would remove or change an exit-check, sanity or handoff entry in log.md. The driver "
                "wrote those (`./devgent slice accept`, `./devgent ready`, `./devgent handoff`): leave them as "
                "they are"
            ))
        if comment_marks(current, args or {}):
            deny("override", (
                "this edit would add or remove an HTML comment mark (`<!--`, `-->`) in log.md, and what a "
                "comment holds is not an entry. Append your line as plain text"
            ))
    if ticket_file == "log.md" and any(HUMAN_ONLY_LOG.search(text) for text in [raw or ""] + _strings(args or {})):
        deny("override", (
            "override, slice-accepted, agreed, check, sanity and handoff entries are written by a human (`./devgent "
            "override`, `./devgent slice accept`, `./devgent agree`, `./devgent handoff`). An agent edit to "
            "log.md may not contain the words 'override', 'accepted', 'agreed idea', 'agreed plan', "
            "'check S-nn by <name>: passed', 'sanity SC-nn by <name>: passed' or 'handoff <field> by <name>:': append your own line without "
            "quoting existing ones"
        ))
    if not kit_agent(role):
        return  # the ticket workflow binds the kit's agents only; CI still gates the pull request

    for name, allowed, text in ROLE_RULES:
        if role and _is_role(role, name) and not allowed(rel, ticket_file, settings):
            deny("role", "%s (tried to write %s)" % (text, rel))
    if settings.investigation_of(rel):
        return  # an investigation is not a ticket: no plan, no slices, never committed
    if onboard.setup_file(rel, settings):
        if onboard.is_open(root):
            return  # the driver opened onboarding; reviewed in the onboarding pull request
        if role and _is_role(role, "onboarder"):
            deny("ticket", "onboarding is not open: the driver runs `./devgent onboard` to open it")
            return

    if owner:
        return

    ticket = tk.resolve_ticket(root, settings)
    plan = ticket.plan() if ticket else None
    if ticket is None:
        deny("ticket", (
            "no ticket in this checkout. The driver runs `./devgent start <ticket-id> --tier <tier>`, "
            "which creates the ticket's worktree with %s/<ticket-id>/plan.md; work there"
        ) % settings.artifact_root)
        return
    if plan is None or plan.tier not in config.TIERS:
        deny("ticket", "%s is missing or has no valid `tier`" % ticket.rel("plan.md"))
        return

    floor, reasons = settings.tier_floor([(rel, not os.path.exists(os.path.join(root, rel)))])
    if not config.tier_at_least(plan.tier, floor):
        deny("tier-floor", (
            "%s requires at least %s but the ticket is %s. Stop and re-triage; "
            "only a human may lower a tier"
        ) % (reasons[0], floor, plan.tier))
    declared = ticket.highest_declared_tier(ticket.plan_history())
    if declared and declared > plan.tier and "tier-floor" not in ticket.log().overrides:
        deny("tier-floor", (
            "plan.md declared %s earlier and now says %s. Only a human may lower a tier: "
            "`./devgent override tier-floor <reason>`"
        ) % (declared, plan.tier))
    if plan.tier == "T0":
        return

    log = ticket.log()
    # a file under a `plan_first` tier rule acts before anyone reviews it, so the driver's own
    # agreement never covers it: a second person approves the plan first
    first = settings.plan_first(rel, not os.path.exists(os.path.join(root, rel)))
    if plan.idea:
        # the driver's agreement stands in for the plan approval until the true-up
        if not log.agreed:
            deny("plan-approval", "no source edits before the driver agrees to the idea plan: the driver "
                                  "reads plan.md and runs `./devgent agree`")
        if first and not approval(root, ticket)[0]:
            deny("plan-approval", (
                "idea mode does not cover %s (tier rule %s): these files need an approved plan first. "
                "Stop and tell the driver: the architect writes the full plan, then `./devgent submit` "
                "and the approver's `./devgent approve`"
            ) % (rel, first))
    elif settings.plan_approver == "driver":
        ok, reason = tk.driver_agreement(root, ticket)
        if not ok:
            deny("plan-approval", "no source edits before the driver agrees to the plan: " + reason)
        if first and not approval(root, ticket)[0]:
            deny("plan-approval", (
                "the driver's agreement does not cover %s (tier rule %s): these files need a second "
                "person's approval of the plan first. Stop and tell the driver: %s"
            ) % (rel, first, "`./devgent submit`, then the approver's `./devgent approve`" if ticket.committed
                 else "with `record.commit: false` the plan is not on GitHub for anyone to approve, so either "
                      "the rule gets `plan_first: false` or the repository commits its ticket folders"))
    else:
        ok, reason = approval(root, ticket)
        if not ok:
            deny("plan-approval", "no source edits before plan approval: " + reason)

    active = log.active_slices()
    if len(active) != 1:
        waiting = log.awaiting_review()
        if waiting and not active:
            why = "slice %s is awaiting review; do not start the next one" % waiting[0]
        else:
            why = "log.md must show exactly one slice as started (found %s)" % (", ".join(active) or "none")
        deny("slice-paths", why)
        return
    allowed = plan.slices.get(active[0])
    if allowed is None:
        deny("slice-paths", "slice %s is not defined in the approved plan" % active[0])
    elif not config.matches(rel, allowed):
        deny("slice-paths", (
            "%s is outside the paths of active slice %s. If the plan is wrong, "
            "stop and log the mismatch; do not widen the slice yourself"
        ) % (rel, active[0]))


def _audit(root, record):
    try:
        with open(os.path.join(tk.state_dir(root), "audit.jsonl"), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True) + "\n")
    except (OSError, tk.GitError):
        pass


def _context(root, settings, payload):
    """Audit fields. Never includes prompt, command or file content."""
    record = {
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "session": _field(payload, "sessionId", "session_id"),
        "role": _field(payload, "agentName", "agentType", "agent_type") or os.environ.get("DEVGENT_ROLE"),
        "model": os.environ.get("COPILOT_MODEL"),
        "tool": _field(payload, "toolName", "tool_name"),
    }
    try:
        ticket = tk.resolve_ticket(root, settings)
        if ticket:
            plan = ticket.plan()
            record.update(ticket=ticket.id, tier=plan and plan.tier, plan_version=plan and plan.version)
    except tk.GitError:
        pass
    return record


def pre_tool_use(payload):
    """Returns a decision dict to print, or None for the CLI's default behaviour."""
    cwd = payload.get("cwd") or os.getcwd()
    root = tk.repo_root(cwd)
    if not root or not os.path.exists(os.path.join(root, config.SETTINGS_PATH)):
        return None
    settings = tk.load_settings(root)
    tool = str(_field(payload, "toolName", "tool_name") or "").lower()
    args, raw = _args(payload)
    role = _field(payload, "agentName", "agentType", "agent_type") or os.environ.get("DEVGENT_ROLE")

    paths = []
    try:
        if tool in TASK_TOOLS:
            for command in _task_commands(args) or [raw]:
                check_shell(command, settings, root, cwd)
        elif any(word in tool for word in SHELL_WORDS):
            check_shell(str(args.get("command") or args.get("input") or raw), settings, root, cwd)
        elif tool not in WRITE_TOOLS or (tool == "str_replace_editor" and args.get("command") == "view"):
            # every other tool (view, grep, glob, ...): no credential files as targets
            targets = [args.get(k) for k in PATH_KEYS + ("paths", "glob")]
            flat = [t for v in targets for t in (v if isinstance(v, list) else [v]) if isinstance(t, str)]
            if any(_secret("/" + t) for t in flat):
                raise Deny("dangerous-action", "blocked: reading a credential file")
            rels = [_relative(root, cwd, t) for t in flat]
            # a search tool pointed at an investigation folder (or the folder of all of them) reaches raw/
            search = tool not in ("view", "read", "str_replace_editor")
            if any(r and (settings.is_raw_log(r) or search and settings.holds_raw_logs(r)) for r in rels):
                raise Deny("raw-logs", "blocked: " + RAW_LOGS)
        else:
            paths = write_paths(args, raw)
            if not paths:
                raise Deny("unknown-write", "cannot tell which file `%s` would write; refusing" % tool)
            for path in paths:
                rel = _relative(root, cwd, path)
                if rel is None:
                    if _secret(path):
                        raise Deny("dangerous-action", "blocked: %s looks like a credential file" % path)
                    if not kit_agent(role):
                        continue  # a report or scratch file outside the repository
                    tmp = os.path.realpath(tempfile.gettempdir())
                    if not os.path.realpath(os.path.join(cwd, path)).startswith(tmp + os.sep):
                        raise Deny("outside-repo", "writes outside the repository are not allowed: %s" % path)
                    continue
                def waive(gate):
                    reason = _override(gate)
                    if reason:
                        _record_override(root, settings, gate, reason)
                    return reason
                check_write(root, settings, rel, raw, role, waive=waive, args=args)
    except Deny as deny:
        record = _context(root, settings, payload)
        record.update(event="denied", gate=deny.gate, paths=paths)
        _audit(root, record)
        return _deny(payload, "[devgent:%s] %s" % (deny.gate, deny.reason))
    return None


def _deny(payload, reason):
    """The decision to print. A host that sent snake_case input (an event registered as
    `PreToolUse`) reads the nested form; Copilot CLI and the IDEs read the top-level one."""
    decision = {"permissionDecision": "deny", "permissionDecisionReason": reason}
    if isinstance(payload, dict) and payload.get("hook_event_name"):
        decision["hookSpecificOutput"] = dict(decision, hookEventName=payload["hook_event_name"])
    return decision


def _record_override(root, settings, gate, reason):
    who = tk.git(root, "config", "user.name", check=False) or os.environ.get("USER", "unknown")
    _audit(root, {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": "override", "gate": gate,
                  "by": who, "reason": reason})
    ticket = tk.resolve_ticket(root, settings)
    if ticket and ticket.read("log.md") is not None and gate not in ticket.log().overrides:
        ticket.append_log("override %s by %s: %s" % (gate, who, reason))


def post_tool_use(payload, failed=False):
    cwd = payload.get("cwd") or os.getcwd()
    root = tk.repo_root(cwd)
    if not root or not os.path.exists(os.path.join(root, config.SETTINGS_PATH)):
        return
    settings = tk.load_settings(root)
    args, raw = _args(payload)
    record = _context(root, settings, payload)
    result = _field(payload, "toolResult", "tool_result") or {}
    record["event"] = "tool"
    record["result"] = "failure" if failed else (result.get("resultType") or result.get("result_type"))
    tool = str(record["tool"] or "").lower()
    if any(word in tool for word in SHELL_WORDS):
        status = tk.git(root, "status", "--porcelain", check=False).splitlines()
        record["changed_files"] = [line[3:] for line in status][:200]
    elif tool in WRITE_TOOLS:
        record["paths"] = [p for p in (_relative(root, cwd, p) for p in write_paths(args, raw)) if p]
    _audit(root, record)


def main(event):
    if event == "pre":
        payload = None
        try:
            payload = json.load(sys.stdin)
            if not isinstance(payload, dict):
                raise ValueError("hook input is not a JSON object")
            decision = pre_tool_use(payload)
        except Exception as exc:  # fail closed, with a reason the agent can read
            decision = _deny(payload, "[devgent:hook-error] %s: %s. Run `./devgent doctor`."
                             % (type(exc).__name__, exc))
        if decision:
            print(json.dumps(decision))
        return 0
    if event in ("post", "post-failure"):
        try:
            post_tool_use(json.load(sys.stdin), failed=event == "post-failure")
        except Exception:  # the audit log must never break a session
            pass
    return 0
