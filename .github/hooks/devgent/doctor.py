"""`devgent doctor`: find what is wrong or unfinished in a repository's setup."""
import json
import os
import shutil
import subprocess
import sys

from . import config, install, onboard, ticket as tk

OK, WARN, FAIL, INFO = "ok", "warn", "FAIL", "info"
REQUIRED_CHECK = "gates"  # the job id in .github/workflows/agent-gates.yml
GATES_WORKFLOW = "agent-gates.yml"
# Settings that stop an approval from covering commits pushed after it. Any one is enough.
CLASSIC_FRESH_APPROVAL = ("dismiss_stale_reviews", "require_last_push_approval")
RULESET_FRESH_APPROVAL = ("dismiss_stale_reviews_on_push", "require_last_push_approval",
                          "require_extra_approval_for_unattributed_changes")


class Doctor:
    def __init__(self, root, offline=False):
        self.root, self.offline = root, offline
        self.results = []  # (section, level, message, fix)
        self.section = ""

    def add(self, level, message, fix=None):
        self.results.append((self.section, level, message, fix))

    def _run(self, argv, stdin=None, timeout=15):
        try:
            proc = subprocess.run(argv, cwd=self.root, input=stdin, timeout=timeout,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace")
            return proc.returncode, proc.stdout, proc.stderr
        except (OSError, subprocess.TimeoutExpired) as exc:
            return -1, "", str(exc)

    # ---- checks -----------------------------------------------------------

    def kit(self):
        self.section = "Kit"
        manifest = install.read_manifest(self.root)
        if manifest is None:
            if os.path.isdir(os.path.join(self.root, ".github/hooks/tests")):
                self.add(INFO, "this is the kit's own repository (no install manifest)")
            else:
                self.add(FAIL, "no install manifest found", "run the kit's `./devgent install <this repo>`")
            return
        self.add(OK, "devgent %s installed" % manifest.get("version"))
        changed = install.modified_shared_files(self.root)
        for rel, what in changed:
            self.add(FAIL if what == "missing" else WARN, "shared file %s: %s" % (what, rel),
                     "run `./devgent update --force` to restore it; change shared files in the kit, not here")
        if not changed:
            self.add(OK, "%d shared files match the installed version" % len(manifest.get("files", {})))
        if manifest.get("ref"):
            self.add(INFO, "pinned to %s; `./devgent update --ref <tag>` moves it" % manifest["ref"])
            return
        if self.offline or not manifest.get("commit") or os.path.isdir(manifest.get("source") or ""):
            return
        code, out, _ = self._run(["git", "ls-remote", manifest["source"], "HEAD"], timeout=10)
        latest = out.split()[0] if code == 0 and out.split() else None
        if latest is None:
            self.add(WARN, "cannot reach the kit at %s to check for updates" % manifest["source"])
        elif latest != manifest["commit"]:
            self.add(WARN, "a newer kit version is available (%s)" % latest[:10], "run `./devgent update`")
        else:
            self.add(OK, "kit is up to date")

    def settings(self):
        self.section = "Configuration"
        try:
            loaded = config.load_settings(self.root)
            self.add(OK, "%s loads (slice cap %d, %d tier rules)"
                     % (config.SETTINGS_PATH, loaded.slice_cap, len(loaded.tier_rules)))
        except config.ConfigError as exc:
            self.add(FAIL, str(exc), "fix %s; the kit's default is a working example" % config.SETTINGS_PATH)
            loaded = None
        if loaded:
            if loaded.unknown:
                self.add(WARN, "%s has keys the kit does not read: %s"
                         % (config.SETTINGS_PATH, ", ".join(sorted(loaded.unknown))),
                         "check the spelling against the kit's default file, or remove them")
            if loaded.defaulted:
                self.add(INFO, "%s leaves out %s; the kit's defaults apply"
                         % (config.SETTINGS_PATH, ", ".join(sorted(loaded.defaulted))))
            if loaded.version not in (None, config.SUPPORTED_VERSION):
                self.add(WARN, "%s says version %s; this kit reads version %s"
                         % (config.SETTINGS_PATH, loaded.version, config.SUPPORTED_VERSION),
                         "run `./devgent update`, or set `version: %s`" % config.SUPPORTED_VERSION)
            if loaded.artifact_root != config.DEFAULTS["artifact_root"]:
                self.add(WARN, "artifact_root is %s, but the templates, agent files and CODEOWNERS use %s"
                         % (loaded.artifact_root, config.DEFAULTS["artifact_root"]),
                         "set `artifact_root: %s`; another folder is not supported" % config.DEFAULTS["artifact_root"])
        if loaded and install.read_manifest(self.root) and install.models_pending(self.root, loaded.models):
            self.add(WARN, "the agent files' model lines differ from the `models` setting: %s"
                     % ", ".join(install.models_pending(self.root, loaded.models)),
                     "run `./devgent models` to write the setting into them; a model set by hand in an agent "
                     "file belongs in the setting")
        if install.read_manifest(self.root) and install.additions_pending(self.root):
            self.add(WARN, "the agent files do not carry what %s says: %s"
                     % (install.ADDITIONS_DIR, ", ".join(install.additions_pending(self.root))),
                     "run `./devgent additions` to write the additions into them")
        for name, why in install.additions_ignored(self.root):
            self.add(WARN, "%s/%s is not written into an agent file: %s" % (install.ADDITIONS_DIR, name, why))
        if loaded and install.read_manifest(self.root) and install.models_unwritable(self.root, loaded.models):
            self.add(WARN, "`models` names a model for %s, but the agent file is missing or has no model line"
                     % ", ".join(install.models_unwritable(self.root, loaded.models)),
                     "run `./devgent update --force` to restore the agent files, then `./devgent models`")
        if loaded and loaded.ticket_source == "atlassian-mcp":
            self.add(INFO, "tracker.source is atlassian-mcp: configure the Atlassian MCP server in Copilot "
                           "under the name `atlassian`; the scout only reads tickets through it")
            if not loaded.tracker_site:
                self.add(WARN, "tracker.site is empty, so the agents do not know which Jira site to read from",
                         "set `tracker.site` in %s, e.g. yourcompany.atlassian.net" % config.SETTINGS_PATH)
        if loaded and not loaded.production_hosts:
            self.add(WARN, "production_hosts is empty, so no production endpoint is blocked",
                     "list your production host names in %s" % config.SETTINGS_PATH)
        self.conventions()
        # GitHub uses the first CODEOWNERS it finds, in this order
        place = next((p for p in install.CODEOWNERS_PLACES if self._read(p) is not None), None)
        owners = self._read(place) if place else ""
        active = [l for l in owners.splitlines() if l.strip() and not l.lstrip().startswith("#")]
        shadowed = [p for p in install.CODEOWNERS_PLACES if p != place and self._read(p) is not None]
        if shadowed:
            self.add(WARN, "%s takes precedence, so GitHub ignores %s" % (place, ", ".join(shadowed)),
                     "keep one CODEOWNERS file")
        if not active:
            self.add(WARN, "CODEOWNERS has no active rules (needed for T2 code-owner approval, Phase 2)",
                     "replace the placeholders in %s and uncomment the rules" % (place or ".github/CODEOWNERS"))
        elif any("@your-org/" in l for l in active):
            self.add(FAIL, "CODEOWNERS still names the placeholder @your-org teams", "replace them with real owners")
        else:
            self.add(OK, "CODEOWNERS has %d active rules" % len(active))
        return loaded

    def conventions(self):
        path = onboard.CONVENTIONS
        text = self._read(path)
        if text is None:
            self.add(FAIL, "%s is missing" % path, "run `./devgent onboard`")
            return
        template = self._read(onboard.TEMPLATE)
        missing = onboard.missing_sections(text, template) if template else []
        required = [h for h in missing if h in onboard.REQUIRED_SECTIONS]
        if required:
            self.add(WARN, "%s has no %s section: the template's place for the build command agents run "
                           "and the `Slice: S-nn` commit trailer the gates check"
                     % (path, ", ".join("`## %s`" % h for h in required)),
                     "run `./devgent onboard`, then the onboarder agent; if your file has them under "
                     "another heading, rename it")
        if onboard.todo_count(text):
            self.add(WARN, "%s still has %d TODO placeholders" % (path, onboard.todo_count(text)),
                     "run `./devgent onboard`, then the onboarder agent, or fill them in")
        elif not required:
            self.add(OK, "%s is filled in" % path)
        if len(text) > onboard.LARGE_CHARS:
            self.add(INFO, "%s is %d characters, sent with every Copilot request; the onboarder can propose "
                           "a split into path-specific instructions, skills and docs; `./devgent context` measures "
                           "before and after" % (path, len(text)))

    def investigation(self, settings):
        """Optional setup for investigating reported issues from logs. Only notes: a repository
        that never investigates should not see warnings for it."""
        self.section = "Investigations (optional)"
        corr = settings.correlation
        if corr.get("field") or corr.get("pattern"):
            self.add(OK, "correlation id%s is read from %s" % (
                " " + corr["name"] if corr.get("name") else "", "field `%s`" % corr["field"] if corr.get("field") else "the message text"))
        else:
            self.add(INFO, "investigation.correlation is not set, so the digest cannot follow one request across "
                           "services; set `field` or `pattern` in %s" % config.SETTINGS_PATH)
        if settings.app_packages:
            self.add(OK, "application packages: %s" % ", ".join(settings.app_packages))
        else:
            self.add(INFO, "investigation.app_packages is empty, so stack traces do not mark your own code; "
                           "set it to your base package, e.g. [com.acme]")
        self.add(INFO, "log times without a zone are read as %s (investigation.timezone)" % settings.log_timezone)
        text = self._read(".github/copilot-instructions.md") or ""
        if "observability" not in tk.sections(text):
            self.add(INFO, ".github/copilot-instructions.md has no `## Observability` section; the onboarder "
                           "agent adds it, so the investigator knows where the correlation id is lost")
        if settings.log_source == "dynatrace-mcp":
            self.add(INFO, "investigation.source is dynatrace-mcp: configure the Dynatrace MCP server in Copilot "
                           "under the name `dynatrace`, with a read-only token (see the kit's README)")

    def hook(self):
        self.section = "Local hook"
        path = ".github/hooks/devgent.json"
        try:
            entries = json.loads(self._read(path) or "")["hooks"]["preToolUse"]
            command = entries[0]["bash"]
        except (ValueError, KeyError, IndexError, TypeError):
            self.add(FAIL, "%s is missing or invalid" % path, "run `./devgent update --force`")
            return
        if os.name == "nt":
            self.add(INFO, "hook is registered (live test skipped on Windows)")
            return
        payload = json.dumps({"toolName": "bash", "cwd": self.root,
                              "toolArgs": json.dumps({"command": "git push --force origin main"})})
        code, out, err = self._run(["bash", "-c", command], stdin=payload)
        try:
            denied = json.loads(out).get("permissionDecision") == "deny"
        except ValueError:
            denied = False
        if code == 0 and denied:
            self.add(OK, "preToolUse hook runs and blocks a force push")
        else:
            self.add(FAIL, "preToolUse hook did not block a test force push (exit %d) %s" % (code, err.strip()[-200:]),
                     "run the hook command from %s by hand to see the error" % path)

    def tools(self):
        self.section = "Developer machine"
        if sys.version_info < (3, 8):
            self.add(FAIL, "Python %d.%d is too old" % sys.version_info[:2], "install Python 3.8 or newer")
        else:
            self.add(OK, "Python %d.%d" % sys.version_info[:2])
        if not shutil.which("copilot"):
            self.add(WARN, "Copilot CLI (`copilot`) is not on PATH", "install GitHub Copilot CLI")
        else:
            self.add(OK, "Copilot CLI found")
        if not shutil.which("gh"):
            self.add(FAIL, "the gh CLI is not installed; sending a ticket to GitHub and a second person's plan approval cannot work",
                     "install it from https://cli.github.com and run `gh auth login`")
            return False
        if self.offline:
            self.add(OK, "gh CLI found (login not checked: offline)")
            return False
        code, _, _ = self._run(["gh", "auth", "status"])
        if code != 0:
            self.add(FAIL, "gh is not logged in; sending a ticket to GitHub and a second person's plan approval cannot work",
                     "run `gh auth login`")
            return False
        self.add(OK, "gh CLI is logged in")
        return True

    def github(self):
        self.section = "GitHub"
        code, out, err = self._run(["gh", "repo", "view", "--json", "nameWithOwner,defaultBranchRef,viewerPermission"])
        if code != 0:
            self.add(WARN, "this repository has no GitHub remote gh can see; branch protection not checked",
                     "push the repository to GitHub")
            return
        info = json.loads(out)
        repo, branch = info["nameWithOwner"], (info.get("defaultBranchRef") or {}).get("name") or "main"
        # Only repository admins can change branch protection. A gap someone else must close
        # is a warning for everyone else, so doctor's exit code stays about what they can fix.
        admin = info.get("viewerPermission") == "ADMIN"
        self.gap = FAIL if admin else WARN
        self.ask = "" if admin else " (a repository admin has to do this)"
        found = self._protection(repo, branch)
        if found is None:
            return
        label = "default branch `%s`" % branch
        where = "repository Settings > Branches (or Rules)"
        checks = (
            (found["reviews"] >= 1, "requires a pull request with an approving review",
             "code can reach `%s` without a review" % branch,
             "require a pull request with at least 1 approval"),
            (found["dismiss_stale"], "makes new commits need a fresh approval",
             "commits pushed after an approval merge unreviewed",
             "turn on 'Dismiss stale pull request approvals when new commits are pushed' "
             "(or 'Require approval of the most recent reviewable push')"),
            (REQUIRED_CHECK in found["checks"], "requires the `%s` status check" % REQUIRED_CHECK,
             "a pull request can merge with failing gates",
             "add `%s` to the required status checks (it appears after the workflow has run once); "
             "an org 'Require workflows to pass' rule does not count unless it lists "
             ".github/workflows/agent-gates.yml" % REQUIRED_CHECK),
            (found["no_force_push"], "blocks force pushes", "history on `%s` can be rewritten" % branch,
             "block force pushes"),
        )
        for passed, text, consequence, fix in checks:
            if passed:
                self.add(OK, "%s %s" % (label, text))
            else:
                self.add(self.gap, "%s does not: %s (%s)" % (label, text, consequence),
                         "%s: %s%s" % (where, fix, self.ask))
        if not admin and found["classic_hidden"]:
            self.add(INFO, "classic branch protection is visible only to admins; this reads rulesets only, "
                     "so a setting made there is missed", "ask a repository admin to run `./devgent doctor`")

    def labels(self, settings):
        """The pull request labels the settings ask for exist: `gh pr create --label` fails otherwise."""
        if not settings.pr_labels:
            return
        self.section = "GitHub"
        code, out, _ = self._run(["gh", "label", "list", "--limit", "1000", "--json", "name"])
        if code != 0:
            return  # no GitHub remote: `github` has said so
        have = {l["name"].lower() for l in json.loads(out)}
        for label in settings.pr_labels:
            if label.lower() in have:
                self.add(OK, "label `%s` exists" % label)
            else:
                self.add(WARN, "label `%s` (pr.labels) does not exist, so `gh pr create --label` fails" % label,
                         "run `gh label create \"%s\"`" % label)

    def _protection(self, repo, branch):
        """Merged view of classic branch protection and rulesets."""
        found = {"reviews": 0, "dismiss_stale": False, "checks": set(), "no_force_push": False,
                 "classic_hidden": False}
        seen = False
        code, out, err = self._run(["gh", "api", "repos/%s/branches/%s/protection" % (repo, branch)])
        if code == 0:
            seen = True
            data = json.loads(out)
            reviews = data.get("required_pull_request_reviews") or {}
            found["reviews"] = reviews.get("required_approving_review_count") or 0
            found["dismiss_stale"] = any(reviews.get(k) for k in CLASSIC_FRESH_APPROVAL)
            status = data.get("required_status_checks") or {}
            found["checks"] |= set(status.get("contexts") or [])
            found["checks"] |= {c.get("context") for c in status.get("checks") or []}
            found["no_force_push"] = not (data.get("allow_force_pushes") or {}).get("enabled", False)
        classic_unreadable = code != 0 and "Branch not protected" not in err + out
        found["classic_hidden"] = classic_unreadable
        code, out, _ = self._run(["gh", "api", "repos/%s/rules/branches/%s" % (repo, branch)])
        if code == 0:
            for rule in json.loads(out):
                seen = True
                params = rule.get("parameters") or {}
                if rule.get("type") == "pull_request":
                    found["reviews"] = max(found["reviews"], params.get("required_approving_review_count") or 0)
                    found["dismiss_stale"] |= any(params.get(k) for k in RULESET_FRESH_APPROVAL)
                elif rule.get("type") == "required_status_checks":
                    found["checks"] |= {c.get("context") for c in params.get("required_status_checks") or []}
                elif rule.get("type") == "workflows":
                    if any((w.get("path") or "").endswith("/" + GATES_WORKFLOW)
                           for w in params.get("workflows") or []):
                        found["checks"].add(REQUIRED_CHECK)
                elif rule.get("type") == "non_fast_forward":
                    found["no_force_push"] = True
        if not seen and classic_unreadable:
            # Without admin rights GitHub hides the protection settings. The branch
            # summary still says whether it is protected and which checks it requires.
            code, out, _ = self._run(["gh", "api", "repos/%s/branches/%s" % (repo, branch)])
            summary = json.loads(out) if code == 0 else {}
            if summary.get("protected"):
                required = ((summary.get("protection") or {}).get("required_status_checks") or {}).get("contexts") or []
                if REQUIRED_CHECK in required:
                    self.add(OK, "default branch `%s` is protected; `%s` check is required" % (branch, REQUIRED_CHECK))
                else:
                    self.add(self.gap, "default branch `%s` is protected; `%s` check is not required "
                             "(a pull request can merge with failing gates)" % (branch, REQUIRED_CHECK),
                             "add `%s` to the required status checks%s" % (REQUIRED_CHECK, self.ask))
                self.add(WARN, "cannot read the review and force-push rules for `%s` (needs admin access)" % branch,
                         "ask a repository admin to run `./devgent doctor`")
                return None
        if not seen:
            self.add(self.gap, "default branch `%s` is not protected: CI and reviews are not enforced" % branch,
                     "protect it in repository Settings > Branches: require a pull request with 1 approval, "
                     "dismiss stale approvals, require the `%s` check, block force pushes%s" % (REQUIRED_CHECK, self.ask))
            return None
        return found

    def ticket(self, settings):
        self.section = "Current ticket"
        branch = tk.git(self.root, "rev-parse", "--abbrev-ref", "HEAD", check=False) or "(none)"
        active = tk.resolve_ticket(self.root, settings)
        if active is None:
            self.add(INFO, "branch `%s` has no ticket" % branch)
            return
        plan, log = active.plan(), active.log()
        errors = ["plan.md is missing"] if plan is None else tk.check_front_matter(plan, active.id)
        if log.state not in tk.STATES:
            errors.append("log.md line 1 must be `state: <STATE>`")
        for error in errors:
            self.add(WARN, "%s: %s" % (active.id, error), "see docs/agent-work/_templates")
        if not errors:
            self.add(OK, "%s is %s, state %s" % (active.id, plan.tier, log.state))

    def _read(self, rel):
        try:
            with open(os.path.join(self.root, rel), encoding="utf-8", errors="replace") as fh:
                return fh.read()
        except OSError:
            return None

    # ---- driver -----------------------------------------------------------

    def run(self):
        self.kit()
        settings = self.settings()
        self.hook()
        if self.tools():
            self.github()
            if settings:
                self.labels(settings)
        elif not self.offline:
            self.section = "GitHub"
            self.add(WARN, "branch protection not checked (gh is unavailable)")
        if settings:
            self.investigation(settings)
            self.ticket(settings)
        return self

    def count(self, level):
        return sum(1 for _, lvl, _, _ in self.results if lvl == level)

    def text(self):
        out, section = [], None
        for sec, level, message, fix in self.results:
            if sec != section:
                out.append("\n%s" % sec)
                section = sec
            out.append("  %-5s %s" % (level, message))
            if fix and level in (WARN, FAIL):
                out.append("        fix: %s" % fix)
        out.append("\n%d problems, %d warnings" % (self.count(FAIL), self.count(WARN)))
        return "\n".join(out).lstrip("\n")

    def todo(self):
        """Numbered list of what is left to do, problems first."""
        items = [(lvl, msg, fix) for _, lvl, msg, fix in self.results if lvl == FAIL]
        items += [(lvl, msg, fix) for _, lvl, msg, fix in self.results if lvl == WARN]
        return "\n".join("  %d. %s\n     %s" % (i, msg, fix or "") for i, (_, msg, fix) in enumerate(items, 1))
