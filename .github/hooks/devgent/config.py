"""Settings loader, glob matching and tier path rules.

Standard library only: hooks run on developer machines where PyYAML may be
missing, so `.github/devgent.yml` is read with a small parser that
accepts the subset of YAML the settings file uses and rejects anything else.
"""
import datetime
import os
import re
import shlex

SETTINGS_PATH = ".github/devgent.yml"
TIERS = ("T0", "T1", "T2")
SUPPORTED_VERSION = 1
# Used when the settings file leaves a key out, so a kit update that adds a setting
# does not break repositories whose file predates it. `tier_rules` has no default:
# a missing rule set would silently remove every tier floor.
DEFAULTS = {
    "artifact_root": "docs/agent-work",
    "slice": {"max_production_lines": 100, "production_paths": ["**/src/main/**"],
              "test_paths": ["**/src/test/**"]},
    "review": {"max_plan_objections": 5, "max_fix_rounds": 2},
    "investigation": {"dir": ".investigations", "source": "manual"},
    "ai_share": {"trailer": "AI-Codegen: true"},
    "scratch": {"dir": ".scratch"},
    "tracker": {"source": "manual"},
    "launch": {"command": "copilot --agent {agent} -i {prompt}"},
    # a settings file from before the key existed keeps the approval it was installed with
    "approval": {"plan": "driver"},
    # false: a ticket's folder stays out of git, and the gates read it from the working tree
    "record": {"commit": True},
    # `./devgent sanity`: where the service answers once it runs on this machine
    "sanity": {"base_url": "http://localhost:8080", "ready_path": "/actuator/health", "timeout": 120},
}
LOG_SOURCES = ("manual", "dynatrace-mcp")
TICKET_SOURCES = ("manual", "atlassian-mcp")
# Who approves a T1 or T2 plan before code: the driver, with `./devgent agree`, or a second
# person, with an approving review on the draft pull request.
PLAN_APPROVERS = ("driver", "second-person")
# The kit's agents: the names `models` may set a model for.
ROLES = ("scout", "architect", "implementer", "reviewer", "investigator", "onboarder", "refiner")
# Tier rules idea mode does not cover unless the rule says otherwise (`plan_first: false`): a
# pushed workflow runs before review, and the kit's own files are the agents' guardrails.
PLAN_FIRST_RULES = ("ci-and-deployment", "workflow-gates")
CORRELATION_KEYS = ("name", "field", "pattern", "header", "example")
# Every key the kit reads; None means the value is not a map with fixed keys.
KNOWN = {
    "version": None, "artifact_root": None, "production_hosts": None, "tier_rules": None, "wip": None,
    "worktrees": ("dir",),
    "slice": ("max_production_lines", "production_paths", "test_paths"),
    "review": ("max_plan_objections", "max_fix_rounds"),
    "ai_share": ("trailer", "source_trailer"), "pr": ("labels",), "models": ROLES, "scratch": ("dir",),
    "tracker": ("source", "site", "acceptance_field"), "launch": ("command",),
    "approval": ("plan",), "record": ("commit",),
    "sanity": ("start", "base_url", "ready_path", "timeout"),
    "investigation": ("dir", "source", "timezone", "correlation", "app_packages", "redact"),
}


class ConfigError(Exception):
    pass


# --------------------------------------------------------------------------
# YAML subset: nested maps, block lists, flow lists of scalars, scalars.
# --------------------------------------------------------------------------

_KEY = re.compile(r"^([A-Za-z_][\w-]*):(?:\s+(.*))?$")


def _strip_comment(line):
    quote = None
    for i, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            return line[:i]
    return line


def _scalar(text):
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        return text[1:-1]
    if text.startswith("[") and text.endswith("]"):
        inner = text[1:-1].strip()
        return [_scalar(p) for p in _split_flow(inner)] if inner else []
    if text and text[0] in "[{&*!|>":
        raise ConfigError("unsupported YAML syntax: %r" % text)
    if text in ("true", "false"):
        return text == "true"
    if text in ("null", "~", ""):
        return None
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def _split_flow(inner):
    parts, cur, quote = [], "", None
    for ch in inner:
        if quote:
            cur += ch
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            cur += ch
        elif ch == ",":
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    return parts


def parse_yaml(text):
    lines = []
    for raw in text.splitlines():
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ConfigError("tabs are not allowed for indentation")
        body = _strip_comment(raw).rstrip()
        if body.strip():
            lines.append([len(body) - len(body.lstrip()), body.strip()])
    if not lines:
        return {}
    value, i = _block(lines, 0, lines[0][0])
    if i != len(lines):
        raise ConfigError("unexpected indentation near %r" % lines[i][1])
    return value


def _block(lines, i, indent):
    if lines[i][1] == "-" or lines[i][1].startswith("- "):
        return _list(lines, i, indent)
    return _map(lines, i, indent)


def _list(lines, i, indent):
    out = []
    while i < len(lines) and lines[i][0] == indent and (
        lines[i][1] == "-" or lines[i][1].startswith("- ")
    ):
        text = lines[i][1]
        rest = text[1:].lstrip()
        if not rest:
            if i + 1 >= len(lines) or lines[i + 1][0] <= indent:
                raise ConfigError("empty list item")
            value, i = _block(lines, i + 1, lines[i + 1][0])
        elif _KEY.match(rest):
            lines[i] = [indent + len(text) - len(rest), rest]
            value, i = _map(lines, i, lines[i][0])
        else:
            value, i = _scalar(rest), i + 1
        out.append(value)
    return out, i


def _map(lines, i, indent):
    out = {}
    while i < len(lines) and lines[i][0] == indent:
        m = _KEY.match(lines[i][1])
        if not m:
            raise ConfigError("expected 'key: value', got %r" % lines[i][1])
        key, rest = m.group(1), m.group(2)
        if key in out:
            raise ConfigError("duplicate key %r" % key)
        if rest is None or not rest.strip():
            nxt = lines[i + 1] if i + 1 < len(lines) else None
            if nxt and nxt[0] > indent:
                out[key], i = _block(lines, i + 1, nxt[0])
            elif nxt and nxt[0] == indent and (nxt[1] == "-" or nxt[1].startswith("- ")):
                out[key], i = _list(lines, i + 1, indent)
            else:
                out[key], i = None, i + 1
        else:
            out[key], i = _scalar(rest), i + 1
    return out, i


# --------------------------------------------------------------------------
# Globs: `**` crosses directories, `*` and `?` do not.
# --------------------------------------------------------------------------

_glob_cache = {}


def glob_regex(pattern):
    rx = _glob_cache.get(pattern)
    if rx is None:
        source, out, i = pattern, "", 0
        if pattern.endswith("/"):  # a directory means everything under it
            pattern += "**"
        while i < len(pattern):
            if pattern.startswith("**/", i):
                out += "(?:.*/)?"
                i += 3
            elif pattern.startswith("**", i):
                out += ".*"
                i += 2
            elif pattern[i] == "*":
                out += "[^/]*"
                i += 1
            elif pattern[i] == "?":
                out += "[^/]"
                i += 1
            else:
                out += re.escape(pattern[i])
                i += 1
        rx = _glob_cache[source] = re.compile(out + r"\Z")
    return rx


def matches(path, patterns):
    return any(glob_regex(p).match(path) for p in patterns)


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


class Settings:
    def __init__(self, data):
        data = dict(data)
        self.defaulted = []  # keys the file leaves out, filled from DEFAULTS
        self.tightened = []  # what the default branch's settings hold stricter: see `tighten`
        self.base_plan_first = []
        self.unknown = []    # keys the kit does not read: usually a typo
        for key, default in DEFAULTS.items():
            if not isinstance(default, dict):
                if data.get(key) is None:
                    data[key] = default
                    self.defaulted.append(key)
                continue
            section = data.get(key) or {}
            if not isinstance(section, dict):
                raise ConfigError("invalid %s: `%s` must be a map" % (SETTINGS_PATH, key))
            data[key] = section = dict(section)
            for name, value in default.items():
                if section.get(name) is None:
                    section[name] = value
                    self.defaulted.append("%s.%s" % (key, name))
        for key, value in data.items():
            if key not in KNOWN:
                self.unknown.append(key)
            elif KNOWN[key] and isinstance(value, dict):
                self.unknown += ["%s.%s" % (key, name) for name in value if name not in KNOWN[key]]
        self.version = data.get("version")
        try:
            self.artifact_root = str(data["artifact_root"]).strip("/")
            self.slice_cap = int(data["slice"]["max_production_lines"])
            self.production_paths = data["slice"]["production_paths"]
            self.test_paths = data["slice"]["test_paths"]
            # the commit trailer that marks a commit an agent wrote, as (key, value)
            key, _, value = str(data["ai_share"]["trailer"]).partition(":")
            self.ai_trailer = (key.strip(), value.strip())
            # an optional second line agents add, e.g. which tool or mode wrote the commit
            key, _, value = str(data["ai_share"].get("source_trailer") or "").partition(":")
            self.ai_source = (key.strip(), value.strip()) if key.strip() else None
            pr, models, tracker = data.get("pr") or {}, data.get("models") or {}, data["tracker"]
            if not isinstance(pr, dict) or not isinstance(models, dict):
                raise TypeError("pr and models must be maps")
            self.pr_labels = pr.get("labels") or []
            # how `./devgent go` starts an agent session, as an argument list
            self.launch_command = shlex.split(str(data["launch"]["command"]))
            if not any("{prompt}" in part for part in self.launch_command):
                raise ValueError("launch.command needs a {prompt} placeholder")
            self.models = {role: str(model).strip() for role, model in models.items()
                           if role in ROLES and model is not None and str(model).strip()}
            self.ticket_source = tracker["source"]
            self.scratch_dir = str(data["scratch"]["dir"]).strip().rstrip("/")
            self.acceptance_field = str(tracker.get("acceptance_field") or "").strip() or None
            self.tracker_site = str(tracker.get("site") or "").strip() or None
            self.plan_approver = str(data["approval"]["plan"]).strip()
            if self.plan_approver not in PLAN_APPROVERS:
                raise ValueError("approval.plan must be one of: %s" % ", ".join(PLAN_APPROVERS))
            if not isinstance(data["record"]["commit"], bool):
                raise ValueError("record.commit must be true or false")
            self.commit_record = data["record"]["commit"]
            sanity = data["sanity"]
            # the command that starts the service on this machine for `./devgent sanity`, if any
            self.sanity_start = str(sanity.get("start") or "").strip() or None
            self.sanity_url = str(sanity["base_url"]).strip().rstrip("/")
            self.sanity_ready = "/" + str(sanity["ready_path"]).strip().lstrip("/")
            if not str(sanity["timeout"]).strip().isdigit() or int(sanity["timeout"]) < 1:
                raise ValueError("sanity.timeout must be a number of seconds, 1 or more")
            self.sanity_timeout = int(sanity["timeout"])
            host = re.match(r"https?://(localhost|127\.0\.0\.1|\[::1\])(:\d+)?(/|$)", self.sanity_url)
            if not host:
                raise ValueError("sanity.base_url must be on this machine (http://localhost:<port>): the sanity "
                                 "run sends the plan's sample requests, and they go to no shared environment")
            if not self.commit_record and self.plan_approver == "second-person":
                raise ValueError("approval.plan: second-person needs record.commit: true (the second person "
                                 "reads and approves the plan on the pull request)")
            self.max_objections = int(data["review"]["max_plan_objections"])
            self.max_fix_rounds = int(data["review"]["max_fix_rounds"])
            self.wip = dict(data.get("wip") or {})
            self.production_hosts = data.get("production_hosts") or []
            self.tier_rules = data["tier_rules"]
            if not isinstance(self.tier_rules, list):
                raise TypeError("tier_rules")
            worktrees = data.get("worktrees") or {}
            if not isinstance(worktrees, dict):
                raise TypeError("worktrees")
            # where `devgent start` puts a ticket's checkout; None means next to the main checkout
            self.worktrees_dir = str(worktrees.get("dir") or "").strip() or None
            inv = data["investigation"]
            self.investigation_dir = str(inv["dir"]).strip()
            self.log_source = inv["source"]
            self.correlation = dict(inv.get("correlation") or {})
            self.app_packages = inv.get("app_packages") or []
            self.redact = inv.get("redact") or []
            self.log_timezone = str(inv.get("timezone") or "UTC").strip()
        except KeyError as exc:
            raise ConfigError("invalid %s: the required key `%s` is missing" % (SETTINGS_PATH, exc.args[0]))
        except (TypeError, ValueError) as exc:
            raise ConfigError("invalid %s: %r" % (SETTINGS_PATH, exc))
        _strings("slice.production_paths", self.production_paths)
        _strings("slice.test_paths", self.test_paths)
        _strings("pr.labels", self.pr_labels)
        _strings("production_hosts", self.production_hosts)
        for name, pair in (("trailer", self.ai_trailer), ("source_trailer", self.ai_source)):
            if pair and (not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]*", pair[0]) or not pair[1]):
                raise ConfigError("ai_share.%s must be a commit trailer such as \"AI-Codegen: true\"" % name)
        if self.ai_source and re.search(r"[{}]", self.ai_source[1].replace("{agent}", "")):
            raise ConfigError("ai_share.source_trailer: the only placeholder is {agent}")
        if self.ai_source and self.ai_source[0].lower() == self.ai_trailer[0].lower():
            raise ConfigError("ai_share.source_trailer needs a key of its own, e.g. AI-Codegen-Source")
        for role, model in self.models.items():
            if not re.fullmatch(r"[\w .:()/-]+", model) or ": " in model or model.endswith(":"):
                raise ConfigError("models.%s must be a model name on one line" % role)
        for label in self.pr_labels:  # they are printed inside a shell command
            if not re.fullmatch(r"[\w .:/-]+", label):
                raise ConfigError("pr.labels: %r may hold only letters, digits, spaces and . : / - _" % label)
        if self.ticket_source not in TICKET_SOURCES:
            raise ConfigError("tracker.source must be one of %s" % ", ".join(TICKET_SOURCES))
        for rule in self.tier_rules:
            if not isinstance(rule, dict) or rule.get("min_tier") not in TIERS or not rule.get("name"):
                raise ConfigError("invalid tier rule: %r" % (rule,))
            _strings("patterns of tier rule %s" % rule["name"], rule.get("patterns"))
            if rule.get("when") not in (None, "breaking-api-change"):
                raise ConfigError("unknown 'when' in tier rule %s" % rule["name"])
            if rule.get("new_files_only") not in (None, True, False):
                raise ConfigError("new_files_only in tier rule %s must be true or false" % rule["name"])
            if rule.get("plan_first") not in (None, True, False):
                raise ConfigError("plan_first in tier rule %s must be true or false" % rule["name"])

        self._check_investigation()
        # One hidden top-level folder: it can then never contain a ticket, source or kit folder.
        taken = [self.artifact_root, self.investigation_dir]
        if not re.fullmatch(r"\.[A-Za-z0-9][\w-]*", self.scratch_dir) or self.scratch_dir in (".git", ".github") \
                or any(t == self.scratch_dir or t.startswith(self.scratch_dir + "/") for t in taken) \
                or self.is_production(self.scratch_dir + "/x") or matches(self.scratch_dir + "/x", self.test_paths):
            raise ConfigError("scratch.dir must be one hidden folder at the top of the repository, "
                              "used for nothing else, e.g. .scratch")

    def _check_investigation(self):
        self.investigation_dir = self.investigation_dir.rstrip("/")
        parts = self.investigation_dir.split("/")
        if os.path.isabs(self.investigation_dir) or any(p in ("", ".", "..") for p in parts) or parts[0] == ".git":
            raise ConfigError("investigation.dir must be a folder inside the repository, e.g. .investigations")
        m = re.fullmatch(r"(?:UTC)?([+-])(\d{2}):?(\d{2})", self.log_timezone)
        if self.log_timezone in ("UTC", "Z"):
            self.log_offset = None
        elif m:
            sign = 1 if m.group(1) == "+" else -1
            self.log_offset = sign * datetime.timedelta(hours=int(m.group(2)), minutes=int(m.group(3)))
        else:
            raise ConfigError("investigation.timezone must be UTC or an offset such as +05:30")
        if self.ticket_of(self.investigation_dir + "/x/y") or self.investigation_dir == self.artifact_root:
            raise ConfigError("investigation.dir must not be inside %s" % self.artifact_root)
        if self.log_source not in LOG_SOURCES:
            raise ConfigError("investigation.source must be one of %s" % ", ".join(LOG_SOURCES))
        unknown = [k for k in self.correlation if k not in CORRELATION_KEYS]
        if unknown:
            raise ConfigError("unknown key in investigation.correlation: %s" % ", ".join(unknown))
        _strings("investigation.app_packages", self.app_packages)
        _strings("investigation.redact", self.redact)
        for pattern in self.redact + [self.correlation.get("pattern") or ""]:
            try:
                rx = re.compile(pattern)
            except re.error as exc:
                raise ConfigError("invalid regular expression %r in investigation: %s" % (pattern, exc))
            if rx.groups > 1 and pattern == self.correlation.get("pattern"):
                raise ConfigError("investigation.correlation.pattern may have at most one group (the id)")

    def investigation_of(self, path):
        """Investigation id if `path` is inside an investigation folder, else None."""
        prefix = self.investigation_dir + "/"
        if not path.startswith(prefix):
            return None
        parts = path[len(prefix):].split("/")
        return parts[0] if len(parts) >= 2 and parts[0] else None

    def is_raw_log(self, path):
        """True for files under an investigation's raw/ folder: logs as downloaded, not redacted."""
        if not self.investigation_of(path):
            return False
        parts = path[len(self.investigation_dir) + 1:].split("/")
        return len(parts) >= 2 and parts[1] == "raw"

    def holds_raw_logs(self, path):
        """True for the investigations folder itself or one investigation's folder: a search
        there reaches raw/."""
        path = path.rstrip("/")
        if path == self.investigation_dir or "*" in path and matches(self.investigation_dir, [path]):
            return True
        inside = self.investigation_of(path + "/x")
        return inside is not None and path.count("/") == self.investigation_dir.count("/") + 1

    def ai_trailers(self, agent="<your agent name>"):
        """The trailer lines an agent ends its commits with. `{agent}` in the source
        trailer stands for the name of the agent that writes the commit."""
        return [("%s: %s" % pair).replace("{agent}", agent) for pair in (self.ai_trailer, self.ai_source) if pair]

    def is_scratch(self, path):
        """True inside the scratch folder: notes and reports that are never committed."""
        return path == self.scratch_dir or path.startswith(self.scratch_dir + "/")

    def is_production(self, path):
        return matches(path, self.production_paths)

    def is_test(self, path):
        """Test code. A path that is also production code is production: a folder named
        src/test inside src/main must not escape the tier floor or the slice cap."""
        return matches(path, self.test_paths) and not self.is_production(path)

    def ticket_of(self, path):
        """Ticket id if `path` is inside a ticket's artifact folder, else None."""
        prefix = self.artifact_root + "/"
        if not path.startswith(prefix):
            return None
        parts = path[len(prefix):].split("/")
        if len(parts) < 2 or parts[0].startswith("_") or not parts[0]:
            return None
        return parts[0]

    def tighten(self, base):
        """Hold who approves a plan, and which rules need the plan approved first, to what
        `base` (the default branch's settings) says wherever that is stricter. A change that
        loosens either is a reviewed pull request, so it counts once it is merged: an edit on a
        ticket's branch, by an agent or anyone, does not approve its own plan."""
        if base.plan_approver == "second-person" and self.plan_approver != "second-person":
            self.plan_approver = "second-person"
            self.tightened.append("approval.plan")
        mine = {rule["name"] for rule in self.tier_rules if plan_first_rule(rule)}
        self.base_plan_first = [rule for rule in base.tier_rules if plan_first_rule(rule)]
        if any(rule["name"] not in mine for rule in self.base_plan_first):
            self.tightened.append("plan_first")

    def plan_first(self, path, is_new=False):
        """The name of the tier rule that keeps `path` out of idea mode, or None."""
        if self.ticket_of(path) or self.is_test(path):
            return None
        for rule in self.tier_rules + self.base_plan_first:
            if plan_first_rule(rule) and not (rule.get("new_files_only") and not is_new) \
                    and rule.get("when") is None and matches(path, rule["patterns"]):
                return rule["name"]
        return None

    def tier_floor(self, changes, breaking_api_change=False):
        """Minimum tier for `changes`, an iterable of (path, is_new_file) or
        (path, is_new_file, is_deleted).

        Returns (tier, reasons); reasons name the rule and path that set it.
        """
        floor, reasons = "T0", []
        for path, is_new, *more in changes:
            # Adding or changing test code cannot change production behaviour, and the reviewer
            # still reads it. Deleting a test file removes a safeguard, so it keeps the floor.
            if self.ticket_of(path) or self.is_test(path) and not (more and more[0]):
                continue
            for rule in self.tier_rules:
                if rule.get("new_files_only") and not is_new:
                    continue
                if rule.get("when") == "breaking-api-change" and not breaking_api_change:
                    continue
                if not matches(path, rule["patterns"]):
                    continue
                tier = rule["min_tier"]
                if TIERS.index(tier) > TIERS.index(floor):
                    floor, reasons = tier, []
                if tier == floor and floor != "T0":
                    reasons.append("%s: %s (%s)" % (tier, path, rule["name"]))
        return floor, reasons


def plan_first_rule(rule):
    """True if idea mode does not cover the rule's files: they need an approved plan before any
    edit. A rule says so with `plan_first`; a settings file from before the key existed gets it
    for the two rules whose files act before anyone reviews them."""
    if rule.get("plan_first") is None:
        return rule["name"] in PLAN_FIRST_RULES
    return rule["plan_first"]


def _strings(what, value):
    if not isinstance(value, list) or not value and what.startswith("patterns") \
            or not all(isinstance(v, str) and v for v in value):
        raise ConfigError("%s must be a list of strings" % what)


def load_settings(root, text=None):
    """Settings from the working tree, or from `text` (e.g. a base revision's copy)."""
    if text is None:
        path = os.path.join(root, SETTINGS_PATH)
        try:
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
        except OSError as exc:
            raise ConfigError("cannot read %s: %s" % (SETTINGS_PATH, exc))
    data = parse_yaml(text)
    if not isinstance(data, dict):
        raise ConfigError("%s must be a map of settings" % SETTINGS_PATH)
    return Settings(data)


def tier_at_least(tier, floor):
    return TIERS.index(tier) >= TIERS.index(floor)
