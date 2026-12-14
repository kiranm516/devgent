"""Install or update the kit in a target repository.

Shared files are replaced on every run; per-repository files are created once
and never overwritten. A manifest records what was installed, from where, and
each shared file's hash, so `doctor` can spot local edits and `update` knows
where to fetch from.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile

from . import config, ticket as tk

# No `.json` extension: Copilot reads every JSON file under `.github/hooks/` as a hook
# configuration and reports the manifest as an invalid one.
MANIFEST = ".github/hooks/devgent/MANIFEST"
LEGACY_MANIFEST = ".github/hooks/devgent/MANIFEST.json"  # where installs up to v0.1.0 wrote it
MANIFESTS = (MANIFEST, LEGACY_MANIFEST)
AGENTS_MARKER = "devgent:agents-md"

# Replaced on every install. Directories are replaced whole.
KIT_OWNED = (
    "devgent",
    "devgent.cmd",
    ".github/hooks/devgent.json",
    ".github/hooks/devgent",
    ".github/agents/scout.agent.md",
    ".github/agents/architect.agent.md",
    ".github/agents/implementer.agent.md",
    ".github/agents/reviewer.agent.md",
    ".github/agents/investigator.agent.md",
    ".github/agents/onboarder.agent.md",
    ".github/agents/refiner.agent.md",
    ".github/skills/spring-rest-api-design",
    ".github/skills/spring-boot-testing",
    ".github/skills/secure-api-review",
    ".github/skills/minimal-change",
    ".github/skills/log-investigation",
    ".github/skills/repo-onboarding",
    ".github/skills/story-readiness",
    ".github/skills/ticket-references",
    ".github/workflows/agent-gates.yml",
    "docs/agent-work/_templates",
)
# Created if missing, then left alone: each repository tunes these.
REPO_OWNED = (
    ".github/devgent.yml",
    ".github/copilot-instructions.md",
    ".github/CODEOWNERS",
)
# Where a repository-owned file comes from in the kit, when not the same path. The conventions
# template lives with the other templates, so every install also keeps a current copy of it
# for `./devgent onboard` to compare against, and the kit's own Copilot does not read it.
REPO_OWNED_SOURCE = {".github/copilot-instructions.md": "docs/agent-work/_templates/copilot-instructions.md"}


MODEL_LINE = re.compile(r"(?m)^#? ?model:[^\r\n]*")
MODEL_UNSET = "# model: <set per your Copilot plan>"
FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)^---\r?$", re.S | re.M)


class InstallError(Exception):
    pass


def _agent_path(role):
    return ".github/agents/%s.agent.md" % role


def _with_model(text, model):
    """`text` of an agent file with its front matter's model line set, or back to the
    comment when `model` is empty."""
    found = FRONT_MATTER.match(text)
    if not found:
        return text
    head = MODEL_LINE.sub(lambda m: "model: %s" % model if model else MODEL_UNSET, found.group(1), count=1)
    return text[:found.start(1)] + head + text[found.end(1):]


def _agent_text(root, role):
    """The agent file as it is on disk, line endings included, or None."""
    try:
        with open(os.path.join(root, _agent_path(role)), encoding="utf-8", newline="") as fh:
            return fh.read()
    except OSError:
        return None


def models_pending(root, models):
    """Roles whose agent file does not carry the model the settings name."""
    out = []
    for role in config.ROLES:
        text = _agent_text(root, role)
        if text is not None and _with_model(text, models.get(role)) != text:
            out.append(role)
    return out


def models_unwritable(root, models):
    """Roles the settings name a model for whose agent file is missing or has no model line
    in its front matter, so the model cannot be written."""
    out = []
    for role in config.ROLES:
        if models.get(role):
            found = FRONT_MATTER.match(_agent_text(root, role) or "")
            if not found or not MODEL_LINE.search(found.group(1)):
                out.append(role)
    return out


def apply_models(root, models):
    """Write the `models` setting into the agent files. Returns the roles changed."""
    changed = models_pending(root, models)
    for role in changed:
        text = _agent_text(root, role)
        with open(os.path.join(root, _agent_path(role)), "w", encoding="utf-8", newline="") as fh:
            fh.write(_with_model(text, models.get(role)))
    return changed


# --------------------------------------------------------------------------
# A repository's own additions to the kit's agents. The agent files are replaced on every
# update, so what a team adds to one lives in a file of its own and is written into the agent
# file, between markers, by install, update and `./devgent additions`.
# --------------------------------------------------------------------------

ADDITIONS_DIR = ".github/agent-additions"
ADDITIONS_BLOCK = re.compile(r"(?:\r?\n)*<!-- devgent:additions\b.*?<!-- /devgent:additions -->\r?\n?", re.S)
ADDITIONS_MAX = 4000  # characters: every request of that agent carries them


def additions(root):
    """{role: text} for each kit agent the repository has a non-empty additions file for."""
    out = {}
    for role in config.ROLES:
        try:
            with open(os.path.join(root, ADDITIONS_DIR, role + ".md"), encoding="utf-8") as fh:
                text = fh.read().strip()
        except OSError:
            continue
        if text:
            out[role] = text
    return out


def additions_ignored(root):
    """Files in the additions folder that name no kit agent, or are too long to write."""
    out = []
    try:
        names = sorted(os.listdir(os.path.join(root, ADDITIONS_DIR)))
    except OSError:
        return out
    found = additions(root)
    for name in names:
        role = name[:-3] if name.endswith(".md") else None
        if name.lower() == "readme.md" or name.startswith("."):
            continue  # the team's own note on the folder
        if role not in config.ROLES:
            out.append((name, "no kit agent has that name (%s)" % ", ".join(config.ROLES)))
        elif len(found.get(role, "")) > ADDITIONS_MAX:
            out.append((name, "%d characters; the limit is %d, since every request of that agent carries them: "
                              "move the detail into a skill" % (len(found[role]), ADDITIONS_MAX)))
    return out


def _with_additions(text, role, extra):
    """`text` of an agent file with the repository's additions as its last section, or without
    one when `extra` is empty or too long."""
    eol = "\r\n" if "\r\n" in text else "\n"
    wanted = bool(extra) and len(extra) <= ADDITIONS_MAX
    if not wanted and not ADDITIONS_BLOCK.search(text):
        return text  # nothing to add and nothing to take out: the kit's file as it is
    base = ADDITIONS_BLOCK.sub("", text).rstrip("\r\n") + eol
    if not wanted:
        return base
    extra = re.sub(r"<!--\s*/?devgent:additions\b.*?-->", "", extra)  # the markers are the kit's
    block = ["", "<!-- devgent:additions (written from %s/%s.md; edit that file, then run `./devgent additions`) -->"
             % (ADDITIONS_DIR, role),
             "## This repository's additions", "",
             "These add to everything above. They never relax a rule above, a gate or `AGENTS.md`: where one",
             "seems to, the rule above holds and you tell the driver.", ""]
    block += extra.splitlines() + ["<!-- /devgent:additions -->"]
    return base + eol.join(block) + eol


def additions_pending(root):
    """Roles whose agent file does not carry what the additions folder says."""
    found, out = additions(root), []
    for role in config.ROLES:
        text = _agent_text(root, role)
        if text is not None and _with_additions(text, role, found.get(role)) != text:
            out.append(role)
    return out


def apply_additions(root):
    """Write the additions into the agent files. Returns the roles changed."""
    found, changed = additions(root), additions_pending(root)
    for role in changed:
        text = _agent_text(root, role)
        with open(os.path.join(root, _agent_path(role)), "w", encoding="utf-8", newline="") as fh:
            fh.write(_with_additions(text, role, found.get(role)))
    return changed


def set_additions(root):
    """`devgent additions`: write the additions into the agent files of an installed repository
    and record the new hashes, so the agent files still count as unchanged."""
    manifest = read_manifest(root)
    if manifest is None:
        raise InstallError("no install manifest here: `additions` is for a repository the kit is installed in")
    edited = {rel for rel, _ in modified_shared_files(root)}
    changed = apply_additions(root)
    for role in changed:
        if _agent_path(role) not in edited:
            manifest["files"][_agent_path(role)] = sha256(os.path.join(root, _agent_path(role)))
    if changed:
        _write_manifest(root, manifest)
    found = additions(root)
    for role in config.ROLES:
        note = "%d characters from %s/%s.md" % (len(found[role]), ADDITIONS_DIR, role) if role in found else "none"
        if role in changed:
            note += "   updated"
        if _agent_path(role) in edited:
            note += "   (this file was edited locally: `./devgent doctor`)"
        print("%-13s %s" % (role, note))
    for name, why in additions_ignored(root):
        print("not written: %s/%s: %s" % (ADDITIONS_DIR, name, why))
    if not found:
        print("\nTo add to what a kit agent does in this repository, write %s/<agent>.md (plain markdown: rules, "
              "not explanations) and run this again. Install and update write it too." % ADDITIONS_DIR)
    return changed


# --------------------------------------------------------------------------
# Presets: a starting point for the settings, by how the team works
# --------------------------------------------------------------------------

# name -> (who approves the plan, whether CI and guardrail files still need a second person, for whom)
PRESETS = {
    "solo": ("driver", False, "one developer: you approve your own plans, for every file"),
    "small-team": ("driver", True, "a small team: the driver approves the plan; CI, deployment and the kit's own "
                                   "files still need a second person's approval first"),
    "reviewed": ("second-person", True, "a second person approves every plan on the draft pull request"),
}


def preset_of(settings):
    """The preset the settings match, or None when they are a mix of the team's own."""
    first = all(config.plan_first_rule(rule) for rule in settings.tier_rules if rule["name"] in config.PLAN_FIRST_RULES)
    none = not any(config.plan_first_rule(rule) for rule in settings.tier_rules)
    for name, (approver, plan_first, _) in PRESETS.items():
        if settings.plan_approver == approver and (first if plan_first else none):
            return name
    return None


def _preset_text(text, name):
    """The settings file `text` with the preset's values written in; comments and every other
    setting are kept."""
    approver, plan_first, _ = PRESETS[name]
    eol = "\r\n" if "\r\n" in text else "\n"
    lines, out, in_approval, done, rule, rule_at, rule_set = text.splitlines(), [], False, False, None, None, False

    def close_rule():
        # a rule the kit treats as plan-first by its name needs the key written to say otherwise
        if rule in config.PLAN_FIRST_RULES and not rule_set and not plan_first:
            out.insert(rule_at + 1, " " * out[rule_at].index("name:") + "plan_first: false")
    for line in lines:
        top = re.match(r"^([A-Za-z_][\w-]*):", line)
        named = re.match(r"^\s*-\s+name:\s*([\w-]+)", line)
        if top or named:
            close_rule()
            rule, rule_at, rule_set = (named.group(1), len(out), False) if named else (None, None, False)
        if top:
            if in_approval and not done:  # `approval:` with no `plan:` under it
                at = max(i for i, l in enumerate(out) if re.match(r"^approval:", l))
                out.insert(at + 1, "  plan: %s" % approver)
                done = True
            in_approval = top.group(1) == "approval"
        elif in_approval and re.match(r"^\s+plan:", line):
            line, done = re.sub(r"(plan:\s*)[^\s#]*", lambda m: m.group(1) + approver, line, count=1), True
        elif rule and re.match(r"^\s+plan_first:", line):
            rule_set = True
            if rule in config.PLAN_FIRST_RULES or not plan_first:
                line = re.sub(r"(plan_first:\s*)[^\s#]*", lambda m: m.group(1) + ("true" if plan_first else "false"),
                              line, count=1)
        out.append(line)
    close_rule()
    if in_approval and not done:
        out.append("  plan: %s" % approver)
        done = True
    if not done:
        out += ["", "approval:", "  plan: %s" % approver]
    return eol.join(out) + eol


def apply_preset(root, name):
    """Write a preset into the repository's settings file. Returns True if it changed."""
    if name not in PRESETS:
        raise InstallError("a preset is one of: %s" % ", ".join(PRESETS))
    path = os.path.join(root, config.SETTINGS_PATH)
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            text = fh.read()
    except OSError:
        raise InstallError("%s is missing: install the kit first" % config.SETTINGS_PATH)
    new = _preset_text(text, name)
    if preset_of(config.load_settings(root, new)) != name:  # also proves the file still parses
        raise InstallError("could not write the %s preset into %s: set `approval.plan` and the rules' "
                           "`plan_first` by hand" % (name, config.SETTINGS_PATH))
    if new == text:
        return False
    with open(path, "w", encoding="utf-8", newline="") as fh:
        fh.write(new)
    return True


def set_models(root):
    """`devgent models`: apply the setting in an installed repository and record the
    new file hashes, so the agent files still count as unchanged."""
    manifest = read_manifest(root)
    if manifest is None:
        raise InstallError("no install manifest here: `models` is for a repository the kit is installed in")
    models = config.load_settings(root).models
    edited = {rel for rel, _ in modified_shared_files(root)}
    changed = apply_models(root, models)
    for role in changed:
        if _agent_path(role) not in edited:  # an agent file edited by hand stays reported as modified
            manifest["files"][_agent_path(role)] = sha256(os.path.join(root, _agent_path(role)))
    if changed:
        _write_manifest(root, manifest)
    unwritable = models_unwritable(root, models)
    for role in config.ROLES:
        note = "   updated" if role in changed else ""
        if role in unwritable:
            note = "   NOT written: the agent file is missing or has no model line (`./devgent update --force`)"
        elif _agent_path(role) in edited:
            note += "   (this file was edited locally: `./devgent doctor`)"
        print("%-13s %s%s" % (role, models.get(role) or "(the CLI's default)", note))
    return changed


def _write_manifest(root, manifest):
    with open(os.path.join(root, MANIFEST), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")
    legacy = os.path.join(root, LEGACY_MANIFEST)
    if os.path.isfile(legacy):
        os.remove(legacy)


def kit_root():
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))


def sha256(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def read_manifest(root):
    for rel in MANIFESTS:
        try:
            with open(os.path.join(root, rel), encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            continue
    return None


def _kit_files(kit):
    """Relative paths of every shared file in the kit."""
    out = []
    for path in KIT_OWNED:
        full = os.path.join(kit, path)
        if os.path.isfile(full):
            out.append(path)
        for base, dirs, files in os.walk(full):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for name in files:
                rel = os.path.relpath(os.path.join(base, name), kit).replace(os.sep, "/")
                if rel not in MANIFESTS and not name.endswith(".pyc"):
                    out.append(rel)
    return sorted(out)


def _origin(kit):
    """Where this kit came from: carried over from its own manifest when the
    kit is itself an installed copy, otherwise read from git."""
    own = read_manifest(kit)
    if own:
        return own.get("source"), own.get("commit"), own.get("version")
    source = tk.git(kit, "remote", "get-url", "origin", check=False) or kit
    source = re.sub(r"^(\w+://)[^/@]+@", r"\1", source)  # never record credentials
    commit = tk.git(kit, "rev-parse", "HEAD", check=False) or None
    version = tk.git(kit, "describe", "--tags", "--always", "--dirty", check=False) or "unknown"
    return source, commit, version


CODEOWNERS_PLACES = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")


def _owned(rel):
    """True if `rel` is a safe, kit-owned path: the only kind install may delete."""
    if os.path.isabs(rel) or ".." in rel.split("/"):
        return False
    return rel == "AGENTS.md" or any(rel == p or rel.startswith(p + "/") for p in KIT_OWNED)


def conflicts(target, kit, previous):
    """Files install would destroy that the kit did not put there: on a first
    install, anything already at a kit-owned path with different content; on any
    install, files the repository added inside a kit-owned directory."""
    known = set((previous or {}).get("files", {}))
    shipped = set(_kit_files(kit))
    out = []
    for path in KIT_OWNED:
        full = os.path.join(target, path)
        if os.path.islink(full):
            out.append((path, "is a symbolic link"))
            continue
        found = [path] if os.path.isfile(full) else []
        for base, dirs, files in os.walk(full):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            found += [os.path.relpath(os.path.join(base, n), target).replace(os.sep, "/")
                      for n in files if not n.endswith(".pyc")]
        for rel in found:
            if rel in MANIFESTS or rel in known:
                continue
            if rel not in shipped:
                out.append((rel, "not part of the kit; it would be deleted"))
            elif sha256(os.path.join(target, rel)) != sha256(os.path.join(kit, rel)):
                out.append((rel, "already exists with different content; it would be replaced"))
    return sorted(out)


def install(target, kit=None, force=False):
    """Copy the kit into `target`. Returns a summary dict."""
    kit = kit or kit_root()
    top = tk.repo_root(target) if os.path.isdir(target) else None
    if not top:
        raise InstallError("%s is not a git repository" % target)
    target = top
    if os.path.realpath(target) == os.path.realpath(kit):
        raise InstallError("the target is the kit itself")

    previous = read_manifest(target)
    clashes = conflicts(target, kit, previous)
    if clashes and not force:
        raise InstallError(
            "these files in %s are not the kit's and would be lost:\n%s\n"
            "Move or commit them elsewhere, or rerun with --force to let the kit replace them."
            % (target, "\n".join("  %s (%s)" % c for c in clashes)))
    old_hashes = {}
    for rel in set(_kit_files(kit)) | set((previous or {}).get("files", {})):
        full = os.path.join(target, rel)
        if os.path.isfile(full):
            old_hashes[rel] = sha256(full)

    for path in KIT_OWNED:
        dest = os.path.join(target, path)
        if os.path.islink(dest) or os.path.isfile(dest):
            os.remove(dest)
        elif os.path.isdir(dest):
            shutil.rmtree(dest)
    for rel in (previous or {}).get("files", {}):  # files the kit no longer ships
        full = os.path.join(target, rel)
        if _owned(rel) and rel != "AGENTS.md" and os.path.isfile(full):
            os.remove(full)

    files = {}
    for rel in _kit_files(kit):
        dest = os.path.join(target, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(os.path.join(kit, rel), dest)
        files[rel] = sha256(dest)

    summary = {"created": [], "kept": [], "agents_md": "installed"}
    for rel in REPO_OWNED:
        dest = os.path.join(target, rel)
        if rel.endswith("CODEOWNERS") and not os.path.exists(dest):
            # GitHub reads the first of .github/, root, docs/: never shadow an existing one
            existing = [p for p in CODEOWNERS_PLACES if os.path.exists(os.path.join(target, p))]
            if existing:
                summary["codeowners"] = existing[0]
                continue
        source = os.path.join(kit, REPO_OWNED_SOURCE.get(rel, rel))
        if os.path.exists(dest):
            if sha256(dest) != sha256(source):
                summary["kept"].append(rel)
        else:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copy2(source, dest)
            summary["created"].append(rel)

    # AGENTS.md is shared only if the kit wrote it (it carries the marker).
    agents = os.path.join(target, "AGENTS.md")
    existing = None
    if os.path.exists(agents):
        with open(agents, encoding="utf-8") as fh:
            existing = fh.read()
    if existing is None or AGENTS_MARKER in existing:
        shutil.copy2(os.path.join(kit, "AGENTS.md"), agents)
        files["AGENTS.md"] = sha256(agents)
    else:
        summary["agents_md"] = "kept"

    # The repository's own model choices go back into the fresh agent files.
    try:
        models = config.load_settings(target).models
    except config.ConfigError:
        models = {}
    for role in apply_models(target, models):
        files[_agent_path(role)] = sha256(os.path.join(target, _agent_path(role)))
    # So do its additions to the agents.
    for role in apply_additions(target):
        files[_agent_path(role)] = sha256(os.path.join(target, _agent_path(role)))

    source, commit, version = _origin(kit)
    manifest = {"version": version, "source": source, "commit": commit, "files": files}
    ref = os.environ.get("DEVGENT_KIT_REF")  # set by `update --ref`: the tag or branch to stay on
    if ref:
        manifest["ref"] = ref
    _write_manifest(target, manifest)

    summary.update(
        target=target, version=version,
        previous=previous and previous.get("version"),
        added=sorted(f for f in files if f not in old_hashes),
        updated=sorted(f for f in files if f in old_hashes and old_hashes[f] != files[f]),
        removed=sorted(f for f in old_hashes if f not in files),
    )
    return summary


def describe(summary, kit=None):
    kit = kit or kit_root()
    out = []
    if summary["previous"]:
        out.append("Updated devgent %s -> %s in %s" % (summary["previous"], summary["version"], summary["target"]))
    else:
        out.append("Installed devgent %s in %s" % (summary["version"], summary["target"]))
    out.append("  shared files: %d added, %d updated, %d removed"
               % (len(summary["added"]), len(summary["updated"]), len(summary["removed"])))
    for rel in summary["updated"] + summary["removed"]:
        out.append("    %s %s" % ("updated" if rel in summary["updated"] else "removed", rel))
    for rel in summary["created"]:
        out.append("  created %s (yours from now on)" % rel)
    for rel in summary["kept"]:
        out.append("  kept    %s (yours; it differs from the kit's default)" % rel)
    if summary.get("codeowners"):
        out.append("  kept    %s (yours; add owners for the paths listed in %s)"
                   % (summary["codeowners"], os.path.join(kit, ".github/CODEOWNERS")))
    if summary["agents_md"] == "kept":
        out.append("  kept    AGENTS.md (not written by the kit; merge in the rules from %s)"
                   % os.path.join(kit, "AGENTS.md"))
    return "\n".join(out)


def fetch_kit(source, ref=None):
    """Directory holding the kit at `source` (a local path or a git URL), and a
    cleanup callable. `ref` is a tag or branch to fetch instead of the default
    branch; a local path is then cloned too, so the working copy is left alone."""
    if os.path.isdir(source) and not ref:
        return os.path.abspath(source), lambda: None
    tmp = tempfile.mkdtemp(prefix="devgent-")
    command = ["git", "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1"]
    if ref:
        command += ["--branch", ref]
    if os.path.isdir(source):
        source = "file://" + os.path.abspath(source)  # a plain path ignores --depth
    proc = subprocess.run(command + [source, tmp], stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        shutil.rmtree(tmp, ignore_errors=True)
        raise InstallError("cannot fetch the kit from %s%s: %s"
                           % (source, " at %s" % ref if ref else "", proc.stderr.strip()))
    return tmp, lambda: shutil.rmtree(tmp, ignore_errors=True)


def modified_shared_files(root):
    """Shared files edited or deleted since the kit was installed."""
    manifest = read_manifest(root) or {}
    out = []
    for rel, digest in sorted(manifest.get("files", {}).items()):
        if not _owned(rel):
            continue
        full = os.path.join(root, rel)
        if not os.path.isfile(full):
            out.append((rel, "missing"))
        elif sha256(full) != digest:
            out.append((rel, "modified"))
    return out
