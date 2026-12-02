"""The eval set: its settings (`eval.json`), its cases, and the shell helpers the rest uses.

An eval set is a folder a team owns, outside the kit:

  eval.json                 settings: the service repository, how to start an agent, the test command
  overlay/                  optional files laid over the installed kit (the team's devgent.yml, conventions)
  cases/<KEY>/case.json     ticket key, base commit, merged commit
  cases/<KEY>/ticket.md     the ticket as the agent sees it
  runs/<run-id>/            one folder per run: a result per case and report.html
"""
import base64
import json
import os
import re
import signal
import subprocess
import urllib.error
import urllib.request

SETTINGS = "eval.json"
DEFAULTS = {
    # A local clone of the service repository that holds the cases' commits.
    "repo": "",
    # Files copied over the kit after it is installed at the old commit, relative to the eval set.
    "overlay": "overlay",
    # How one unattended agent session is started. {prompt} becomes the prompt.
    "agent_cmd": ["copilot", "-p", "{prompt}", "--allow-all-tools"],
    # How the judge is started; empty: the same as agent_cmd.
    "judge_cmd": [],
    # Builds and tests the service, run from the repository root. Empty: tests are not run.
    "test_cmd": "",
    # Which changed files are tests (the human pull request's tests are replayed on the agent's change).
    "test_paths": ["**/src/test/**"],
    "session_timeout_min": 30,
    "case_timeout_min": 120,
    "test_timeout_min": 30,
    "max_sessions": 25,
    # Review rounds after the first in which `fix` findings go back to the implementer.
    "fix_rounds": 1,
    # Only for `add`: where to read a ticket from. The token comes from JIRA_TOKEN
    # (and JIRA_USER for Jira Cloud); it is never stored.
    "jira": {"base_url": "", "acceptance_field": ""},
}


class EvalError(Exception):
    pass


class Config:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        path = os.path.join(self.root, SETTINGS)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except OSError:
            raise EvalError("%s not found: run `devgent-eval init %s` first, or pass --set <folder>" % (path, root))
        except ValueError as exc:
            raise EvalError("%s is not valid JSON: %s" % (path, exc))
        unknown = sorted(set(data) - set(DEFAULTS))
        if unknown:
            raise EvalError("%s has keys the harness does not read: %s" % (path, ", ".join(unknown)))
        for key, default in DEFAULTS.items():
            setattr(self, key, data.get(key, default))
        self.repo = os.path.abspath(os.path.join(self.root, os.path.expanduser(self.repo))) if self.repo else ""
        self.overlay = os.path.join(self.root, self.overlay) if self.overlay else ""

    def need_repo(self):
        if not self.repo or not os.path.isdir(self.repo):
            raise EvalError("`repo` in %s must name a local clone of the service repository (got %r)"
                            % (SETTINGS, self.repo))
        return self.repo

    def case_dir(self, key):
        return os.path.join(self.root, "cases", key)

    def keys(self):
        base = os.path.join(self.root, "cases")
        try:
            return sorted(k for k in os.listdir(base) if os.path.isfile(os.path.join(base, k, "case.json")))
        except OSError:
            return []

    def case(self, key):
        folder = self.case_dir(key)
        try:
            with open(os.path.join(folder, "case.json"), encoding="utf-8") as fh:
                case = json.load(fh)
        except OSError:
            raise EvalError("no case %s (known: %s). Add it with `devgent-eval add %s --pr <number>`"
                            % (key, ", ".join(self.keys()) or "none", key))
        try:
            with open(os.path.join(folder, "ticket.md"), encoding="utf-8") as fh:
                case["ticket_text"] = fh.read()
        except OSError:
            case["ticket_text"] = ""
        if not case["ticket_text"].strip() or PLACEHOLDER in case["ticket_text"]:
            raise EvalError("%s has no ticket text yet: paste the ticket into %s"
                            % (key, os.path.join(folder, "ticket.md")))
        return case


def run(cmd, cwd, env=None, timeout=None, shell=False):
    """(exit code, output) of a command. On a timeout its whole process group is killed, so a
    build an agent started does not outlive the session, and the exit code is None."""
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, shell=shell, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            universal_newlines=True, errors="replace", start_new_session=True)
    try:
        out, _ = proc.communicate(timeout=timeout)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        out, _ = proc.communicate()
        return None, (out or "") + "\n[stopped: no result after %d minutes]" % (timeout // 60)


def git(repo, *args, check=True):
    proc = subprocess.run(["git", "-C", repo, "-c", "core.quotePath=false"] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, errors="replace")
    if check and proc.returncode != 0:
        raise EvalError("git %s: %s" % (" ".join(args), proc.stderr.strip()))
    return proc.stdout.rstrip("\n") if proc.returncode == 0 else ""


# --------------------------------------------------------------------------
# Creating an eval set and adding cases
# --------------------------------------------------------------------------

PLACEHOLDER = "PASTE THE TICKET HERE"
KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def init(root):
    os.makedirs(os.path.join(root, "cases"), exist_ok=True)
    path = os.path.join(root, SETTINGS)
    if os.path.exists(path):
        raise EvalError("%s already exists" % path)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(DEFAULTS, fh, indent=2)
        fh.write("\n")
    with open(os.path.join(root, ".gitignore"), "a", encoding="utf-8") as fh:
        fh.write("runs/\n")
    return path


def fetch_ticket(cfg, key):
    """The ticket's summary, description and acceptance field as markdown, read from Jira.
    Comments are left out: they are where the solution is discussed."""
    jira = cfg.jira or {}
    base, token = (jira.get("base_url") or "").rstrip("/"), os.environ.get("JIRA_TOKEN")
    if not base or not token:
        return None
    field = jira.get("acceptance_field") or ""
    url = "%s/rest/api/2/issue/%s?fields=summary,description%s" % (base, key, "," + field if field else "")
    user = os.environ.get("JIRA_USER")
    auth = ("Basic " + base64.b64encode(("%s:%s" % (user, token)).encode()).decode()) if user else "Bearer " + token
    request = urllib.request.Request(url, headers={"Authorization": auth, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            fields = json.loads(response.read().decode("utf-8"))["fields"]
    except (urllib.error.URLError, ValueError, KeyError) as exc:
        raise EvalError("could not read %s from Jira (%s); paste the ticket by hand instead" % (key, exc))
    text = "# %s: %s\n\n%s\n" % (key, fields.get("summary") or "", fields.get("description") or "")
    if field and fields.get(field):
        text += "\n## Acceptance criteria\n\n%s\n" % fields[field]
    return text


def add(cfg, key, pr=None, merged=None, base=None, ticket_file=None):
    """Write cases/<KEY>/case.json and ticket.md. Returns (folder, notes for the person)."""
    if not KEY.fullmatch(key):
        raise EvalError("invalid ticket key %r" % key)
    repo, notes, title = cfg.need_repo(), [], ""
    if pr:
        code, out = run(["gh", "pr", "view", str(pr), "--json", "mergeCommit,title"], repo, timeout=60)
        try:
            data = json.loads(out) if code == 0 else {}
        except ValueError:
            data = {}
        merged = (data.get("mergeCommit") or {}).get("oid")
        title = data.get("title") or ""
        if not merged:
            raise EvalError("could not find the merge commit of pull request %s with `gh` (%s). "
                            "Pass --merged <commit> instead" % (pr, (out or "").strip().splitlines()[-1:] or "no output"))
    if merged:
        full = git(repo, "rev-parse", "--verify", "--quiet", merged + "^{commit}", check=False)
        if not full:
            raise EvalError("commit %s is not in %s; fetch it first" % (merged, repo))
        merged = full
        if not base:
            # the first parent: right for a merge commit and for a squash merge
            base = git(repo, "rev-parse", merged + "^1")
            if len(git(repo, "rev-list", "--parents", "-n", "1", merged).split()) == 2:
                notes.append("base is the commit before %s. If the pull request was rebase-merged as several "
                             "commits, pass --base <the commit before its first one>" % merged[:10])
        title = title or git(repo, "log", "-1", "--format=%s", merged)
    if not base:
        raise EvalError("pass --pr <number>, --merged <commit>, or --base <commit> for a ticket with no merged work")
    base = git(repo, "rev-parse", "--verify", base + "^{commit}")
    folder = cfg.case_dir(key)
    os.makedirs(folder, exist_ok=True)
    case = {"ticket": key, "title": title, "pr": pr, "base_sha": base, "merged_sha": merged}
    with open(os.path.join(folder, "case.json"), "w", encoding="utf-8") as fh:
        json.dump(case, fh, indent=2)
        fh.write("\n")
    ticket = os.path.join(folder, "ticket.md")
    if ticket_file:
        with open(ticket_file, encoding="utf-8") as fh:
            text = fh.read()
    elif os.path.exists(ticket):
        text = None
    else:
        text = fetch_ticket(cfg, key)
        if text:
            notes.append("ticket.md is the ticket as Jira has it today, without comments. Read it and remove "
                         "anything written after work began or that gives the solution away")
        else:
            text = "# %s: %s\n\n%s: summary, description and acceptance criteria as they were before work began.\n" \
                   % (key, title, PLACEHOLDER)
            notes.append("paste the ticket into %s (as it was before work began; no comments that discuss the fix)"
                         % ticket)
    if text is not None:
        with open(ticket, "w", encoding="utf-8") as fh:
            fh.write(text)
    if not merged:
        notes.append("no merged commit: the run is reported without a comparison")
    return folder, notes
