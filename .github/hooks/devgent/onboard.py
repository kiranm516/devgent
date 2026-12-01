"""`devgent onboard`: prepare a repository for the onboarder agent.

The command does the mechanical part: it backs up a team-written conventions file, compares it
with the kit's template and measures it, so the agent starts from facts instead of reading
everything. The agent then reads the code, proposes values with evidence, and asks the driver
before writing anything it is not sure of.
"""
import hashlib
import json
import os
import shutil
import time

from . import config, install, ticket as tk

CONVENTIONS = ".github/copilot-instructions.md"
TEMPLATE = "docs/agent-work/_templates/copilot-instructions.md"
BACKUP_DIR = ".devgent-backup"
PROPOSAL = BACKUP_DIR + "/proposal.md"  # the onboarder's proposal and the driver's answers, between runs
# Sections the kit's own agents rely on; the rest of the template is suggested conventions.
REQUIRED_SECTIONS = ("Commands", "Commits")
# Every Copilot request carries the whole file, whatever the task, and long instructions dilute
# the ones that matter. A heuristic, not a limit: past this size, a split is worth proposing.
LARGE_CHARS = 4000
INSTRUCTION_DIR = ".github/instructions"
# While onboarding is open, any agent (the onboarder as a subagent, or the main session it hands
# back to) may write the setup files without a ticket. Only the driver opens it.
WINDOW_HOURS = 24
WINDOW_FILE = "onboarding.json"


def _read(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None
    except UnicodeDecodeError:
        raise SystemExit("%s is not UTF-8: save it as UTF-8 and run this again" % path)


def todo_count(text):
    """TODO placeholders outside HTML comments (the template's guidance comment says TODO too)."""
    return tk.strip_comments(text).count("TODO")


def setup_file(rel, settings):
    """Files onboarding may write: the repository's own setup and docs, never the kit's files."""
    low = rel.lower()  # macOS and Windows file systems ignore case
    if any(low == p.lower() or low.startswith(p.lower() + "/") for p in install.KIT_OWNED):
        return False
    if rel in (CONVENTIONS, config.SETTINGS_PATH, PROPOSAL) + install.CODEOWNERS_PLACES:
        return True
    if rel.startswith(INSTRUCTION_DIR + "/") and rel.endswith(".instructions.md"):
        return True
    if rel.startswith(".github/skills/") and rel.count("/") >= 3:
        return True
    return (rel.startswith("docs/") and rel.endswith(".md")
            and not (rel + "/").startswith(settings.artifact_root.rstrip("/") + "/"))


def _window(root):
    return os.path.join(tk.state_dir(root), WINDOW_FILE)


def is_open(root):
    try:
        with open(_window(root), encoding="utf-8") as fh:
            opened = json.load(fh)["opened"]
        return time.time() - float(opened) < WINDOW_HOURS * 3600
    except (OSError, ValueError, KeyError, TypeError, tk.GitError):
        return False


def done(root):
    try:
        os.remove(_window(root))
    except OSError:
        pass
    print("onboarding closed: setup files need a ticket again")
    return 0


def _digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def outline(text):
    """[(heading, characters)] for the preamble and each `## ` section, in order."""
    out, heading, size, in_fence = [], "(before the first heading)", 0, False
    for line in text.splitlines(True):
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        if not in_fence and line.startswith("## "):
            out.append((heading, size))
            heading, size = line[3:].strip(), 0
        size += len(line)
    out.append((heading, size))
    return [(h, n) for h, n in out if n]


def missing_sections(text, template):
    """Template headings the file lacks (compared case-insensitively)."""
    have = set(tk.sections(text))
    return [h for h in (l[3:].strip() for l in template.splitlines() if l.startswith("## "))
            if h.lower() not in have]


def backup(root, text):
    """Copy the team's file into BACKUP_DIR (excluded from git), unless the newest backup is
    already this content. Returns the backup's repo-relative path."""
    folder = os.path.join(root, BACKUP_DIR)
    os.makedirs(folder, exist_ok=True)
    existing = sorted(n for n in os.listdir(folder) if n.startswith("copilot-instructions-"))
    if existing and _digest(_read(os.path.join(folder, existing[-1])) or "") == _digest(text):
        return "%s/%s" % (BACKUP_DIR, existing[-1])
    name = time.strftime("copilot-instructions-%Y%m%d-%H%M%S.md")
    shutil.copyfile(os.path.join(root, CONVENTIONS), os.path.join(folder, name))
    return "%s/%s" % (BACKUP_DIR, name)


def prepare(root, report_only=False):
    template = _read(os.path.join(root, TEMPLATE))
    if template is None:
        raise SystemExit("%s is missing: run `./devgent update` first" % TEMPLATE)
    path = os.path.join(root, CONVENTIONS)
    text = _read(path)
    out = ["Conventions: %s" % CONVENTIONS]
    if not report_only:  # before the backup is written, so it is never visible to git
        tk.git_exclude(root, "/%s/" % BACKUP_DIR, "onboarding backups and proposal; git history keeps the originals")
    if text is None and report_only:
        out.append("  missing (`./devgent onboard` creates it from the kit's template)")
        text = ""
    elif text is None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copyfile(os.path.join(root, TEMPLATE), path)
        out.append("  created from the kit's template")
        text = template
    elif _digest(text) == _digest(template):
        out.append("  the kit's template, not filled in yet (nothing to back up)")
    elif report_only:
        out.append("  written by your team")
    else:
        out.append("  written by your team; backed up to %s" % backup(root, text))
    missing = missing_sections(text, template)
    required = [h for h in missing if h in REQUIRED_SECTIONS]
    if required:
        out.append("  missing sections the kit's agents rely on: %s" % ", ".join(required))
    others = [h for h in missing if h not in REQUIRED_SECTIONS]
    if others:
        out.append("  template sections it does not have: %s" % ", ".join(others))
    if todo_count(text):
        out.append("  TODO placeholders: %d" % todo_count(text))
    size = len(text)
    out.append("  size: %d characters, %d lines%s" % (
        size, len(text.splitlines()),
        " (over %d: worth splitting; largest sections below)" % LARGE_CHARS
        if size > LARGE_CHARS else ""))
    if size > LARGE_CHARS:
        for heading, n in sorted(outline(text), key=lambda x: -x[1])[:10]:
            out.append("    %6d  %s" % (n, heading))
    split = sorted(os.path.relpath(os.path.join(b, f), root).replace(os.sep, "/")
                   for b, _, files in os.walk(os.path.join(root, INSTRUCTION_DIR))
                   for f in files if f.endswith(".instructions.md"))
    if split:
        out.append("Path-specific instructions already here: %s" % ", ".join(split))
    if not os.path.exists(os.path.join(root, config.SETTINGS_PATH)):
        out.append("%s is missing: run `./devgent update`" % config.SETTINGS_PATH)
    if report_only:
        out.append("Onboarding is %s." % ("open" if is_open(root) else
                                          "not open: the driver runs `./devgent onboard` to open it"))
        print("\n".join(out))
        return 0
    with open(_window(root), "w", encoding="utf-8") as fh:
        json.dump({"opened": time.time()}, fh)
    out += [
        "",
        "Onboarding is open for %d hours, or until `./devgent onboard --done`: agents may write the" % WINDOW_HOURS,
        "setup files (conventions, .github/devgent.yml, CODEOWNERS, .github/instructions/, your own",
        "skills, docs/) without a ticket.",
        "",
        "Next, in Copilot CLI: `Use the onboarder agent to onboard this repository`.",
        "It reads the code, shows you every value it proposes with its evidence, asks about",
        "anything it is not sure of, and proposes a split if the file is large. It writes only",
        "after you confirm. Then review `git diff`, run `./devgent doctor` and `./devgent onboard --done`.",
    ]
    if os.path.isdir(os.path.join(root, BACKUP_DIR)):
        out.append("Once the change is merged, delete %s/ (git history keeps the original)." % BACKUP_DIR)
    print("\n".join(out))
    return 0
