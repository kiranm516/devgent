"""Log investigations: understand a reported issue from downloaded logs, without changing code.

`./devgent investigate <id>` makes a folder for the investigation. A person drops log exports
(Dynatrace JSON or CSV downloads, JSON lines, plain text, .gz or .zip) into its `raw/` folder, and
`./devgent logs digest` turns them into `digest.md`: a small, redacted summary that an agent can
read in place of the raw logs. Every line in the digest carries a reference (`f2:1534`, file 2,
record 1534) that `./devgent logs show` opens, so a finding can point at the record it rests on.

Standard library only, Python 3.8.
"""
import csv
import datetime
import gzip
import io
import json
import os
import random
import re
import sys
import time
import zipfile

from . import config, ticket as tk


class LogError(Exception):
    pass


RAW = "raw"
BASELINE = "baseline"  # raw/baseline/: the same query over a healthy window, for comparison
# Row counts that usually mean an export was cut off rather than complete.
CUT_OFF_SIZES = (1000, 10000, 100000)
# Largest file (after decompression) read into memory; a bigger export is skipped with a note.
MAX_FILE_BYTES = 300 * 1024 * 1024
SOURCES = "sources.json"  # file name -> number, append-only, so a reference like f2:1534 never moves
csv.field_size_limit(min(sys.maxsize, 2 ** 31 - 1))  # a stack trace in one cell can exceed the default
LEVELS = ("FATAL", "ERROR", "WARN", "INFO", "DEBUG", "TRACE")
PROBLEM_LEVELS = ("FATAL", "ERROR", "WARN")

# Field names, in order of preference. Dynatrace's own names come first.
TIME_KEYS = ("timestamp", "@timestamp", "time", "ts", "date", "datetime", "eventTime")
MESSAGE_KEYS = ("content", "message", "msg", "log", "body", "text", "@message")
LEVEL_KEYS = ("loglevel", "level", "log.level", "severity", "status", "levelname")
SERVICE_KEYS = ("service.name", "dt.entity.service.name", "dt.entity.service", "k8s.deployment.name",
                "k8s.container.name", "dt.process.name", "application", "app", "service", "log.source",
                "host.name")
TRACE_KEYS = ("trace_id", "dt.trace_id", "traceId", "trace.id", "traceid")
STACK_KEYS = ("stack_trace", "stacktrace", "stackTrace", "exception", "error.stack_trace", "exception.stacktrace")
LEVEL_ALIASES = {"WARNING": "WARN", "ERR": "ERROR", "SEVERE": "ERROR", "CRITICAL": "FATAL",
                 "CRIT": "FATAL", "EMERGENCY": "FATAL", "ALERT": "FATAL", "NOTICE": "INFO",
                 "INFORMATION": "INFO", "FINE": "DEBUG", "FINER": "TRACE", "FINEST": "TRACE"}

_TS = re.compile(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})(?:[.,](\d+))?\s*(Z|[+-]\d{2}:?\d{2})?")
_LEVEL_WORD = re.compile(r"\b(FATAL|ERROR|WARN(?:ING)?|INFO|DEBUG|TRACE|SEVERE)\b")
_STACK_LINE = re.compile(r"\n\s+at\s+[\w$.<>/]+\(|\nCaused by:")
_CONTINUATION = re.compile(r"^(\s|at\s|Caused by:|Suppressed:|\.\.\. \d+ (more|common))")

# --------------------------------------------------------------------------
# Redaction: applied to everything the digest and the show/grep/trace commands print.
# --------------------------------------------------------------------------

_SECRET_KEY = (r"(?i)(\b|_)(password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key"
               r"|client[_-]?secret|authorization|cookie|session[_-]?id)")
REDACTIONS = (
    ("jwt", re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]{5,}"), "<jwt>"),
    ("auth header", re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 <secret>"),
    ("secret", re.compile(_SECRET_KEY + r"(\\?\"?'?\s*[:=]\s*\\?\"?'?)[^\s\"',;&}\\]+"), r"\1\2\3<secret>"),
    # anchored and bounded: unanchored, a long run of letters costs quadratic time (minutes per line)
    ("email", re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,8}\.[A-Za-z]{2,24}\b"), "<email>"),
)
_CARD = re.compile(r"(?<![\d-])[2-6]\d{3}(?:[ -]?\d){9,15}(?![\d-])")


def _luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return total % 10 == 0


class Redactor:
    def __init__(self, extra=()):
        self.extra = [re.compile(p) for p in extra]
        self.counts = {}

    def __call__(self, text):
        if not text:
            return text
        for name, rx, repl in REDACTIONS:
            text, n = rx.subn(repl, text)
            if n:
                self.counts[name] = self.counts.get(name, 0) + n
        text = _CARD.sub(self._card, text)
        for rx in self.extra:
            text, n = rx.subn("<redacted>", text)
            if n:
                self.counts["configured"] = self.counts.get("configured", 0) + n
        return text

    def _card(self, match):
        digits = re.sub(r"\D", "", match.group(0))
        if 13 <= len(digits) <= 19 and _luhn(digits):
            self.counts["card number"] = self.counts.get("card number", 0) + 1
            return "<card>"
        return match.group(0)


# --------------------------------------------------------------------------
# Templates: one line per kind of message, with the values masked
# --------------------------------------------------------------------------

_MASKS = (
    (re.compile(_TS.pattern), "<ts>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b0x[0-9a-fA-F]+\b|\b(?=[a-fA-F]*\d)[0-9a-fA-F]{12,}\b"), "<hex>"),
    (re.compile(r"\b(?=[A-Za-z_-]*\d)(?=[\d_-]*[A-Za-z])[A-Za-z0-9_-]{10,}\b"), "<id>"),
    (re.compile(r"\d+(?:\.\d+)?"), "<n>"),
)


def template(text, corr=None):
    line = (text or "").split("\n", 1)[0].strip()
    if corr:
        line = line.replace(corr, "<corr>")
    for rx, repl in _MASKS:
        line = rx.sub(repl, line)
    line = re.sub(r"\s+", " ", line)
    return line[:200]


def _merge_templates(groups):
    """Drain-like second pass: templates of the same level and length that differ in one or
    two words become one template with `<*>` in those places (`user alice not found`)."""
    buckets = {}
    for key in groups:
        level, text = key
        words = text.split(" ")
        if len(words) < 3:
            continue
        buckets.setdefault((level, len(words), words[0]), []).append(key)
    merged = {}
    for keys in buckets.values():
        reps = []  # [(words, [keys])]
        for key in sorted(keys, key=lambda k: -groups[k]["count"]):
            words = key[1].split(" ")
            allowed = max(1, len(words) // 6)
            for rep in reps:
                diff = [i for i, (a, b) in enumerate(zip(rep[0], words)) if a != b]
                if len(diff) <= allowed and 0 not in diff:
                    for i in diff:
                        rep[0][i] = "<*>"
                    rep[1].append(key)
                    break
            else:
                reps.append((list(words), [key]))
        for words, members in reps:
            if len(members) > 1:
                merged[(members[0][0], " ".join(words))] = members
    for new_key, members in merged.items():
        target = None
        for key in members:
            group = groups.pop(key)
            if target is None:
                target = group
                target["variants"] = 1
            else:
                target["count"] += group["count"]
                if _earlier(group["example"], target["example"]):
                    target["example"] = group["example"]
                target["services"] |= group["services"]
                target["first"] = _min(target["first"], group["first"])
                target["last"] = _max(target["last"], group["last"])
                target["baseline"] = target["baseline"] and group["baseline"]
                target["variants"] += 1
        groups[new_key] = target


def _earlier(rec, other):
    return rec.ts is not None and (other.ts is None or rec.ts < other.ts)


def _min(a, b):
    return b if a is None else a if b is None else min(a, b)


def _max(a, b):
    return b if a is None else a if b is None else max(a, b)


# --------------------------------------------------------------------------
# Reading exports
# --------------------------------------------------------------------------


def parse_time(value, naive_offset=None):
    """(datetime in UTC, True if the value had no time zone), or (None, False). A time with no
    zone is read in `naive_offset` (a timedelta east of UTC), or as UTC."""
    if value is None or value == "":
        return None, False
    if isinstance(value, (int, float)) or (isinstance(value, str) and re.fullmatch(r"\d{9,19}(\.\d+)?", value)):
        n = float(value)
        for limit, scale in ((1e17, 1e9), (1e14, 1e6), (1e11, 1e3), (0, 1)):
            if n > limit:
                n /= scale
                break
        try:
            return datetime.datetime.fromtimestamp(n, datetime.timezone.utc), False
        except (OverflowError, OSError, ValueError):
            return None, False
    m = _TS.match(str(value).strip())
    if not m:
        return None, False
    y, mo, d, h, mi, s, frac, zone = m.groups()
    micro = int((frac or "0")[:6].ljust(6, "0"))
    try:
        ts = datetime.datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), micro)
    except ValueError:
        return None, False
    if not zone and naive_offset:
        return (ts - naive_offset).replace(tzinfo=datetime.timezone.utc), True
    if not zone or zone == "Z":
        return ts.replace(tzinfo=datetime.timezone.utc), not zone
    sign = 1 if zone[0] == "+" else -1
    hours, minutes = int(zone[1:3]), int(zone[-2:])
    offset = datetime.timedelta(hours=hours, minutes=minutes) * sign
    return (ts - offset).replace(tzinfo=datetime.timezone.utc), False


def _fmt(ts):
    return ts.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3] + "Z" if ts else "?"


class Record:
    __slots__ = ("ref", "ts", "level", "service", "message", "trace", "corr", "fields", "baseline")

    def __init__(self, ref, baseline=False):
        self.ref, self.baseline = ref, baseline
        self.ts = self.level = self.service = self.trace = self.corr = None
        self.message, self.fields = "", {}

    @property
    def stack(self):
        return _STACK_LINE.search(self.message) is not None


def _flatten(value, prefix="", out=None):
    out = {} if out is None else out
    if isinstance(value, dict):
        for key, item in value.items():
            _flatten(item, "%s.%s" % (prefix, key) if prefix else str(key), out)
    elif isinstance(value, list) and value and not all(isinstance(v, (dict, list)) for v in value):
        out[prefix] = ", ".join(str(v) for v in value)
    elif not isinstance(value, list):
        out[prefix] = value
    return out


def _first(fields, keys):
    lower = {k.lower(): v for k, v in fields.items()}
    for key in keys:
        value = fields.get(key, lower.get(key.lower()))
        if value not in (None, ""):
            return value
    return None


def _level(value, text):
    word = str(value or "").strip().upper()
    if not word or word not in LEVELS and word not in LEVEL_ALIASES:
        m = _LEVEL_WORD.search((text or "")[:300])
        word = m.group(1) if m else ""
    word = LEVEL_ALIASES.get(word, word)
    return word if word in LEVELS else "NONE"


class Reader:
    """Every record in an investigation's raw/ folder, in file order, with notes on what was odd."""

    def __init__(self, folder, settings):
        self.folder, self.settings = folder, settings
        corr = settings.correlation
        self.corr_field = corr.get("field")
        self.corr_rx = re.compile(corr["pattern"]) if corr.get("pattern") else None
        self.offset = settings.log_offset
        self.files = []     # [(index, relative name, record count, baseline)]
        self.naive = 0      # timestamps that had no zone, read in investigation.timezone
        self.undated = 0
        self.notes = []

    def records(self):
        base = os.path.join(self.folder, RAW)
        paths = []
        for top, dirs, names in os.walk(base):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            paths += [os.path.join(top, n) for n in sorted(names) if not n.startswith(".")]
        if not paths:
            raise LogError("no log files in %s: download the export there first" % base)
        numbers = self._numbers()
        known = dict(numbers)
        out = []
        for path in paths:
            rel = os.path.relpath(path, base).replace(os.sep, "/")
            baseline = rel.split("/", 1)[0] == BASELINE
            for name, text in self._open(path, rel):
                if name not in numbers:
                    numbers[name] = max(list(numbers.values()) or [0]) + 1
                index = numbers[name]
                found = [r for r in self._parse(name, text, index, baseline)]
                self.files.append((index, name, len(found), baseline))
                out += found
        if numbers != known:
            with open(os.path.join(self.folder, SOURCES), "w", encoding="utf-8") as fh:
                json.dump(numbers, fh, indent=1, sort_keys=True)
        self.files.sort()
        return out

    def _numbers(self):
        """The file numbers given out so far. A new file gets the next number and keeps it, so
        references already cited in report.md go on pointing at the same record."""
        try:
            with open(os.path.join(self.folder, SOURCES), encoding="utf-8") as fh:
                data = json.load(fh)
            return {str(k): int(v) for k, v in data.items()}
        except (OSError, ValueError, TypeError, AttributeError):
            return {}

    def _open(self, path, rel):
        cap = "larger than %d MB%s; skipped. Narrow the query or split the export."
        if os.path.getsize(path) > MAX_FILE_BYTES:
            self.notes.append("%s is %s" % (rel, cap % (MAX_FILE_BYTES // 2 ** 20, "")))
            return
        with open(path, "rb") as fh:
            data = fh.read()
        if path.endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    for info in sorted(archive.infolist(), key=lambda i: i.filename):
                        if info.is_dir():
                            continue
                        name = "%s!%s" % (rel, info.filename)
                        with archive.open(info) as member:  # the declared size can lie: read with a cap
                            content = member.read(MAX_FILE_BYTES + 1)
                        if len(content) > MAX_FILE_BYTES:
                            self.notes.append("%s is %s" % (name, cap % (MAX_FILE_BYTES // 2 ** 20, " unpacked")))
                            continue
                        yield name, _decode(content)
            except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError) as exc:
                self.notes.append("%s is not a readable zip file (%s); skipped" % (rel, exc))
            return
        if path.endswith(".gz"):
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
                    data = archive.read(MAX_FILE_BYTES + 1)
            except (OSError, EOFError):
                self.notes.append("%s is not a readable gzip file; skipped" % rel)
                return
            if len(data) > MAX_FILE_BYTES:
                self.notes.append("%s is %s" % (rel, cap % (MAX_FILE_BYTES // 2 ** 20, " unpacked")))
                return
        yield rel, _decode(data)

    def _parse(self, name, text, index, baseline):
        stripped = text.lstrip()
        rows = None
        if not stripped:
            return
        if name.lower().endswith(".csv") or name.lower().endswith(".csv.gz"):
            try:
                rows = list(csv.DictReader(io.StringIO(text)))
            except csv.Error as exc:
                self.notes.append("%s is not readable as CSV (%s); skipped" % (name, exc))
                return
        elif stripped[0] in "[{":
            try:
                rows = _rows(json.loads(stripped))
            except ValueError:
                rows = self._json_lines(name, stripped)  # None: not JSON at all, e.g. `[main] INFO ...`
        if rows is None:
            for n, entry in enumerate(_text_entries(text), 1):
                yield self._from_text("f%d:%d" % (index, n), entry, name, baseline)
            return
        for n, row in enumerate(rows, 1):
            yield self._from_fields("f%d:%d" % (index, n), row if isinstance(row, dict) else {"content": row},
                                    baseline)

    def _json_lines(self, name, text):
        lines = [line for line in text.splitlines() if line.strip()]
        rows, bad = [], 0
        for line in lines:
            try:
                rows.append(json.loads(line))
            except ValueError:
                bad += 1
        if len(rows) < len(lines) / 2:
            return None
        if bad:
            self.notes.append("%s: %d lines are not JSON; skipped" % (name, bad))
        return rows

    def _from_fields(self, ref, row, baseline):
        rec = Record(ref, baseline)
        fields = _flatten(row)
        message = _first(fields, MESSAGE_KEYS)
        message = "" if message is None else str(message)
        inner = None
        if message.lstrip().startswith("{"):  # an application that logs JSON (logstash encoder and the like)
            try:
                inner = json.loads(message)
            except ValueError:
                inner = None
        if isinstance(inner, dict):
            inner = _flatten(inner)
            for key, value in inner.items():
                fields.setdefault(key, value)
            text = _first(inner, MESSAGE_KEYS)
            message = str(text) if text is not None else message
        stack = _first(fields, STACK_KEYS)
        if stack and str(stack) not in message:
            message = "%s\n%s" % (message, stack)
        rec.message, rec.fields = message, fields
        self._stamp(rec, _first(fields, TIME_KEYS))
        rec.level = _level(_first(fields, LEVEL_KEYS), message)
        service = _first(fields, SERVICE_KEYS)
        rec.service = str(service) if service is not None else None
        trace = _first(fields, TRACE_KEYS)
        rec.trace = str(trace) if trace not in (None, "", "00000000000000000000000000000000") else None
        rec.corr = self._correlation(fields, message)
        return rec

    def _from_text(self, ref, entry, name, baseline):
        rec = Record(ref, baseline)
        m = _TS.search(entry[:80])
        self._stamp(rec, m.group(0) if m else None)
        # the time is in rec.ts; keep the rest of the line, so messages group and read alike
        rec.message = entry[m.end():].lstrip(" \t|-[]") if m and m.start() < 5 else entry
        rec.level = _level(None, entry)
        rec.service = os.path.basename(name).split(".", 1)[0]  # one file per service is the usual download
        rec.corr = self._correlation({}, entry)
        return rec

    def _stamp(self, rec, value):
        rec.ts, naive = parse_time(value, self.offset)
        if naive:
            self.naive += 1
        if rec.ts is None:
            self.undated += 1

    def _correlation(self, fields, message):
        if self.corr_field:
            value = _first(fields, (self.corr_field,))
            if value not in (None, ""):
                return str(value)
        if self.corr_rx:
            m = self.corr_rx.search(message or "")
            if m:
                return m.group(1) if self.corr_rx.groups else m.group(0)
        return None


def _decode(data):
    text = data.decode("utf-8", errors="replace")
    return text[1:] if text.startswith("﻿") else text


def _rows(data):
    """Records from a parsed JSON export: a list, or the records list inside a query result."""
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for path in (("records",), ("result", "records"), ("results",), ("data",), ("hits", "hits")):
            value = data
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if isinstance(value, list):
                return [r.get("_source", r) if isinstance(r, dict) else r for r in value]
        return [data]
    return []


def _text_entries(text):
    """Plain-text lines, with stack traces and other continuation lines joined to their entry."""
    lines = text.splitlines()
    dated = sum(1 for line in lines[:200] if _TS.search(line[:40]))
    has_dates = dated >= max(1, min(len(lines), 200) // 4)
    entry = None
    for line in lines:
        if not line.strip():
            continue
        follows = _CONTINUATION.match(line) or (has_dates and not _TS.search(line[:40]))
        if entry is not None and follows:
            entry += "\n" + line
            continue
        if entry is not None:
            yield entry
        entry = line
    if entry is not None:
        yield entry


# --------------------------------------------------------------------------
# Stack traces
# --------------------------------------------------------------------------

_EXC = re.compile(r"^\s*(?:Caused by: |Suppressed: )?([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+"
                  r"(?:Exception|Error|Throwable|Fault|Failure))\b(?::\s?(.*))?")
_FRAME = re.compile(r"^\s*at\s+([\w$.<>/\[\]-]+)\(([^)]*)\)")


def stack_parts(message, app_packages=()):
    """[(exception class, message, [frames])] for each exception in the chain, outermost first."""
    chain = []
    for line in message.split("\n"):
        m = _EXC.match(line)
        if m and (not chain or line.lstrip().startswith(("Caused by", "Suppressed")) or not chain[-1][2]):
            chain.append((m.group(1), (m.group(2) or "").strip(), []))
            continue
        f = _FRAME.match(line)
        if f and chain:
            chain[-1][2].append("%s(%s)" % (f.group(1), f.group(2)))
    return chain


def _is_app(frame, app_packages):
    return any(frame.startswith(p.rstrip(".") + ".") for p in app_packages)


def stack_signature(chain, app_packages):
    """What makes two stack traces the same problem: the exception classes, and where the
    innermost one was thrown (the first frame in the application's packages if known)."""
    classes = tuple(c for c, _, _ in chain)
    root = chain[-1][2] if chain else []
    app = [f for f in root if _is_app(f, app_packages)] if app_packages else []
    where = tuple(re.sub(r":\d+\)$", ")", f) for f in (app or root)[:2])
    return classes + where


def stack_summary(chain, app_packages, redact, frames=3, app_frames=5):
    out = []
    for i, (cls, msg, stack) in enumerate(chain):
        head = ("Caused by: " if i else "") + cls + (": " + redact(msg)[:200] if msg else "")
        out.append(head)
        shown = stack[:frames]
        if app_packages:
            shown += [f for f in stack[frames:] if _is_app(f, app_packages)][:app_frames]
        for frame in shown:
            out.append("    at %s%s" % (frame, "  <- app" if app_packages and _is_app(frame, app_packages) else ""))
        hidden = len(stack) - len(shown)
        if hidden > 0:
            out.append("    ... %d more frames" % hidden)
    return out


# --------------------------------------------------------------------------
# Investigation folders
# --------------------------------------------------------------------------


def _exclude(root, settings):
    """Keep investigation folders out of git: raw logs are never committed. Uses the
    repository's local exclude file, so no tracked file changes."""
    rel = tk.git(root, "rev-parse", "--git-path", "info/exclude")
    path = rel if os.path.isabs(rel) else os.path.join(root, rel)
    entry = "/%s/" % settings.investigation_dir
    try:
        with open(path, encoding="utf-8") as fh:
            if entry in fh.read().split("\n"):
                return
    except OSError:
        pass
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write("\n# devgent: investigation folders hold downloaded logs; never commit them\n%s\n" % entry)


def new_id(base, title=None):
    """`inv-<date>-<words from the title>`, or `inv-<date>-<4 random letters and digits>` without
    one: short enough to say out loud and type, and unique in `base`."""
    stem = time.strftime("inv-%Y%m%d-")
    words = re.findall(r"[a-z0-9]+", (title or "").lower())
    slug = "-".join(words[:5])[:32].strip("-")
    while True:
        name = stem + (slug or "".join(random.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(4)))
        candidate, n = name, 2
        while slug and os.path.exists(os.path.join(base, candidate)):
            candidate, n = "%s-%d" % (name, n), n + 1
        if not os.path.exists(os.path.join(base, candidate)):
            return candidate


def start(root, inv_id=None, title=None):
    settings = config.load_settings(root)
    base = os.path.join(root, settings.investigation_dir)
    inv_id = inv_id or new_id(base, title)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", inv_id):
        raise LogError("invalid investigation id %r: use letters, digits, '.', '_' and '-'" % inv_id)
    folder = os.path.join(base, inv_id)
    rel = "%s/%s" % (settings.investigation_dir, inv_id)
    if os.path.exists(folder):
        raise LogError("%s already exists" % rel)
    _exclude(root, settings)
    os.makedirs(os.path.join(folder, RAW, BASELINE))
    templates = os.path.join(root, settings.artifact_root, "_templates")
    for name, template_name in (("report.md", "investigation.md"), ("queries.md", "queries.md")):
        with open(os.path.join(templates, template_name), encoding="utf-8") as fh:
            text = fh.read().replace("{{ID}}", inv_id).replace("{{DATE}}", time.strftime("%Y-%m-%d"))
            text = text.replace("{{TITLE}}", " ".join((title or "").split()) or "(none yet)")
        with open(os.path.join(folder, name), "w", encoding="utf-8") as fh:
            fh.write(text)
    print("investigation id: %s" % inv_id)
    print("created %s (report.md, queries.md, raw/, raw/baseline/); it is excluded from git" % rel)
    print("next:\n"
          "  1. paste the issue as reported under `## Issue as reported` in %s/report.md\n"
          "  2. ask the investigator agent for the first queries (it writes them to queries.md)\n"
          "  3. run them in Dynatrace, download each result as JSON into %s/raw/\n"
          "  4. ./devgent logs digest --in %s\n"
          "  The investigator reads digest.md and asks for the next query or writes the report."
          % (rel, rel, inv_id))
    return rel


def _header(path):
    """Title, Status and Bug lines from a report.md, comments removed."""
    out = {}
    try:
        with open(path, encoding="utf-8") as fh:
            text = tk.strip_comments(fh.read())
    except OSError:
        return out
    for key in ("Title", "Status", "Bug"):
        m = re.search(r"^%s:[ \t]*(.*?)\s*$" % key, text, flags=re.M)
        if m:
            out[key.lower()] = m.group(1)
    return out


def list_all(root):
    """Print every investigation, the most recently changed first."""
    settings = config.load_settings(root)
    base = os.path.join(root, settings.investigation_dir)
    try:
        names = [n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    except OSError:
        names = []
    if not names:
        print("no investigations yet: `./devgent investigate --title \"<what was reported>\"`")
        return
    rows = []
    for name in names:
        folder = os.path.join(base, name)
        info = _header(os.path.join(folder, "report.md"))
        changed = time.strftime("%Y-%m-%d %H:%M", time.localtime(_changed(folder)))
        rows.append((changed, name, info.get("status", "?"), info.get("bug", "") or "none",
                     info.get("title", "")))
    rows.sort(reverse=True)
    width = max(len(r[1]) for r in rows)
    print("%-16s  %-*s  %-16s  %-12s  %s" % ("changed", width, "id", "status", "bug", "title"))
    for changed, name, status, bug, title in rows:
        print("%-16s  %-*s  %-16s  %-12s  %s" % (changed, width, name, status[:16], bug[:12], title))


def find(root, settings, inv_id=None):
    """(id, absolute folder) of the named investigation, or of the most recently changed one."""
    base = os.path.join(root, settings.investigation_dir)
    if inv_id:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", inv_id):
            raise LogError("invalid investigation id %r" % inv_id)
        folder = os.path.join(base, inv_id)
        if not os.path.isdir(folder):
            raise LogError("no investigation %s in %s" % (inv_id, settings.investigation_dir))
        return inv_id, folder
    try:
        names = [n for n in os.listdir(base) if os.path.isdir(os.path.join(base, n))]
    except OSError:
        names = []
    if not names:
        raise LogError("no investigations yet: run `./devgent investigate <id>`")
    newest = max(names, key=lambda n: _changed(os.path.join(base, n)))
    return newest, os.path.join(base, newest)


def _changed(folder):
    latest = os.path.getmtime(folder)
    for top, _, names in os.walk(folder):
        for name in names:
            latest = max(latest, os.path.getmtime(os.path.join(top, name)))
    return latest


# --------------------------------------------------------------------------
# Digest
# --------------------------------------------------------------------------


def parse_duration(text):
    m = re.fullmatch(r"\s*(\d+)\s*([smhd]?)\s*", text or "")
    if not m:
        raise LogError("invalid duration %r: use 30s, 15m, 2h or 1d" % text)
    return datetime.timedelta(seconds=int(m.group(1)) * {"s": 1, "": 60, "m": 60, "h": 3600, "d": 86400}[m.group(2)])


def window(around=None, width=None, start=None, end=None, naive_offset=None, zone="UTC"):
    """(start, end, description) in UTC, or (None, None, None) for everything."""
    def when(text, what):
        ts, naive = parse_time(text, naive_offset)
        if ts is None:
            raise LogError("cannot read %s %r: use ISO 8601, e.g. 2026-11-30T14:05:00+05:30" % (what, text))
        return ts, naive
    if width and not around:
        raise LogError("--window goes with --around")
    if around:
        center, naive = when(around, "--around")
        width = width or "15m"
        half = parse_duration(width)
        note = " (no time zone given: read as %s)" % zone if naive else ""
        return center - half, center + half, "%s +/- %s%s" % (_fmt(center), width, note)
    if start or end:
        lo = when(start, "--from")[0] if start else None
        hi = when(end, "--to")[0] if end else None
        return lo, hi, "%s to %s" % (_fmt(lo) if lo else "start", _fmt(hi) if hi else "end")
    return None, None, None


def _in(rec, lo, hi):
    if rec.ts is None:
        return lo is None and hi is None
    return (lo is None or rec.ts >= lo) and (hi is None or rec.ts <= hi)


def _counter(values):
    out = {}
    for value in values:
        out[value] = out.get(value, 0) + 1
    return sorted(out.items(), key=lambda kv: (-kv[1], str(kv[0])))


def _bucket(span):
    for minutes in (1, 5, 15, 60, 360):
        if span <= datetime.timedelta(minutes=minutes * 40):
            return minutes
    return 1440  # buckets are aligned within a day, so a day is the largest


def _cell(text, limit=160):
    text = (text or "").replace("\n", " ").replace("|", "\\|").strip()
    return text if len(text) <= limit else text[:limit - 3] + "..."


class Digest:
    def __init__(self, root, inv_id=None, around=None, width=None, start=None, end=None, trace_id=None,
                 max_chars=40000):
        self.settings = config.load_settings(root)
        self.id, self.folder = find(root, self.settings, inv_id)
        self.reader = Reader(self.folder, self.settings)
        self.redact = Redactor(self.settings.redact)
        self.lo, self.hi, self.window_text = window(around, width, start, end, self.settings.log_offset,
                                                    self.settings.log_timezone)
        self.trace_id, self.max_chars = trace_id, max_chars
        self.apps = self.settings.app_packages

    def build(self):
        records = self.reader.records()
        base = [r for r in records if r.baseline]
        main = [r for r in records if not r.baseline]
        if not main:
            raise LogError("only baseline files found: put the issue's export directly in raw/")
        chosen = [r for r in main if _in(r, self.lo, self.hi)]
        out = self._header(main, chosen)
        templates = self._templates(chosen, base)
        stacks = self._stacks(chosen)
        out += self._problems(templates, bool(base))
        out += self._stack_section(stacks)
        out += self._timeline(chosen)
        out += self._requests(chosen)
        if self.trace_id:
            # a request can start before the window and end after it
            out += ["## Trace %s" % self.trace_id, ""] + trace_lines(self, main, self.trace_id) + [""]
        out += self._others(templates)
        out += self._notes()
        text = "\n".join(out).rstrip() + "\n"
        if len(text) > self.max_chars:
            cut = text.rfind("\n", 0, self.max_chars)
            text = text[:cut] + ("\n\n> Digest cut at %d characters (`--max-chars`). Narrow it with "
                                 "`--around` or `--from/--to`, or read on with `./devgent logs grep`.\n"
                                 % self.max_chars)
        return text

    def _header(self, main, chosen):
        dated = [r.ts for r in main if r.ts]
        out = ["# Log digest: %s" % self.id, "",
               "Generated %s by `./devgent logs digest`. Values are redacted. A reference such as `f2:1534` "
               "is file 2, record 1534: `./devgent logs show --in %s f2:1534` prints it in full."
               % (time.strftime("%Y-%m-%d %H:%M"), self.id), "",
               "## Sources", "",
               "| File | Name | Records | Note |", "| --- | --- | --- | --- |"]
        for index, name, count, baseline in self.reader.files:
            note = "baseline" if baseline else ""
            if count in CUT_OFF_SIZES:
                note = (note + "; " if note else "") + ("**exactly %d records: probably cut off**" % count)
            out.append("| f%d | %s | %d | %s |" % (index, _cell(name, 80), count, note))
        out.append("")
        if any(count in CUT_OFF_SIZES and not baseline for _, _, count, baseline in self.reader.files):
            out += ["> **Warning:** an export with exactly 1,000 (or 10,000, 100,000) records was almost "
                    "certainly cut off; the Dynatrace UI downloads at most 1,000 rows. What is missing may "
                    "be what matters: narrow the query (shorter window, one service, one level) or summarize "
                    "in DQL first, before drawing a conclusion.", ""]
        if dated:
            out.append("Logs cover %s to %s." % (_fmt(min(dated)), _fmt(max(dated))))
        if self.window_text:
            out.append("Window: %s, %d of %d records." % (self.window_text, len(chosen), len(main)))
        levels = _counter(r.level for r in chosen)
        out.append("Levels: " + ", ".join("%s %d" % kv for kv in levels) + ".")
        services = _counter(r.service or "unknown" for r in chosen)
        out.append("Services: " + ", ".join("%s %d" % (_cell(s, 60), n) for s, n in services[:12])
                   + (", and %d more" % (len(services) - 12) if len(services) > 12 else "") + ".")
        corr = self.settings.correlation
        found = sum(1 for r in chosen if r.corr)
        name = corr.get("name") or corr.get("field") or "correlation id"
        if corr.get("field") or corr.get("pattern"):
            out.append("%s: found on %d of %d records, %d distinct." %
                       (name, found, len(chosen), len({r.corr for r in chosen if r.corr})))
        else:
            out.append("No correlation id configured (`investigation.correlation` in .github/devgent.yml); "
                       "Dynatrace trace_id found on %d records." % sum(1 for r in chosen if r.trace))
        return out + [""]

    def _templates(self, chosen, base):
        groups = {}
        for rec in chosen:
            key = (rec.level, template(rec.message, rec.corr))
            group = groups.get(key)
            if group is None:
                group = groups[key] = {"count": 0, "example": rec, "services": set(), "first": None, "last": None,
                                       "baseline": False, "variants": 1}
            group["count"] += 1
            if _earlier(rec, group["example"]):
                group["example"] = rec
            group["services"].add(rec.service or "unknown")
            group["first"] = _min(group["first"], rec.ts)
            group["last"] = _max(group["last"], rec.ts)
        seen = {(r.level, template(r.message, r.corr)) for r in base}
        for key, group in groups.items():
            group["baseline"] = key in seen
        _merge_templates(groups)
        return groups

    def _example(self, group):
        rec = group["example"]
        return rec, self.redact(rec.message.split("\n", 1)[0])

    def _problems(self, groups, has_baseline):
        rows = [(k, g) for k, g in groups.items() if k[0] in PROBLEM_LEVELS]
        out = ["## Errors and warnings", ""]
        if not rows:
            return out + ["None in the window. Check the level field was read (see Levels above), or widen "
                          "the window.", ""]
        if len(rows) > 40:
            rows = sorted(rows, key=lambda kv: -kv[1]["count"])[:40]
            out.append("The 40 most frequent of %d kinds; `./devgent logs grep` finds the rest." % len(
                [k for k in groups if k[0] in PROBLEM_LEVELS]))
            out.append("")
        rows.sort(key=lambda kv: (kv[1]["first"] is None, kv[1]["first"] or 0))
        out += ["In order of first appearance. `new` = not in the baseline export.", ""] if has_baseline else \
               ["In order of first appearance. A first occurrence often matters more than a frequent one.", ""]
        out += ["| # | Level | Count | First | Last | Services | Example | Message |",
                "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for n, (key, group) in enumerate(rows, 1):
            rec, example = self._example(group)
            tags = []
            if has_baseline and not group["baseline"]:
                tags.append("**new**")
            if group.get("variants", 1) > 1:
                tags.append("%d variants" % group["variants"])
            services = sorted(group["services"])
            out.append("| E%02d | %s | %d | %s | %s | %s | %s | %s%s |" % (
                n, key[0], group["count"], _fmt(group["first"])[11:], _fmt(group["last"])[11:],
                _cell(", ".join(services[:3]) + (" +%d" % (len(services) - 3) if len(services) > 3 else ""), 60),
                rec.ref, " ".join(tags) + " " if tags else "", _cell(example, 220)))
        return out + [""]

    def _stacks(self, chosen):
        groups = {}
        for rec in chosen:
            if not rec.stack:
                continue
            chain = stack_parts(rec.message, self.apps)
            if not chain:
                continue
            sig = stack_signature(chain, self.apps)
            group = groups.setdefault(sig, {"count": 0, "rec": rec, "chain": chain, "first": None, "last": None,
                                            "services": set()})
            group["count"] += 1
            group["services"].add(rec.service or "unknown")
            if _earlier(rec, group["rec"]):
                group["rec"], group["chain"] = rec, chain
            group["first"] = _min(group["first"], rec.ts)
            group["last"] = _max(group["last"], rec.ts)
        return sorted(groups.values(), key=lambda g: (g["first"] is None, g["first"] or 0))

    def _stack_section(self, stacks):
        if not stacks:
            return []
        out = ["## Stack traces", "",
               "%d distinct, in order of first appearance%s." % (len(stacks), "" if self.apps else
               "; set `investigation.app_packages` to mark the application's own frames"), ""]
        for n, group in enumerate(stacks[:15], 1):
            rec = group["rec"]
            out.append("### S%02d: %s x%d (%s to %s; %s; example %s)" % (
                n, group["chain"][-1][0].rsplit(".", 1)[-1], group["count"], _fmt(group["first"])[11:],
                _fmt(group["last"])[11:], _cell(", ".join(sorted(group["services"])), 80), rec.ref))
            out += ["```"] + stack_summary(group["chain"], self.apps, self.redact) + ["```", ""]
        if len(stacks) > 15:
            out += ["%d more distinct stack traces not shown." % (len(stacks) - 15), ""]
        return out

    def _timeline(self, chosen):
        dated = [r for r in chosen if r.ts]
        if len(dated) < 2:
            return []
        first, last = min(r.ts for r in dated), max(r.ts for r in dated)
        minutes = _bucket(last - first)
        buckets = {}
        for rec in dated:
            stamp = rec.ts.replace(second=0, microsecond=0)
            stamp -= datetime.timedelta(minutes=(stamp.hour * 60 + stamp.minute) % minutes)
            row = buckets.setdefault(stamp, {"all": 0, "ERROR": 0, "WARN": 0})
            row["all"] += 1
            if rec.level in ("ERROR", "FATAL"):
                row["ERROR"] += 1
            elif rec.level == "WARN":
                row["WARN"] += 1
        rows = sorted(buckets.items())
        problems = [i for i, (_, r) in enumerate(rows) if r["ERROR"] or r["WARN"]]
        if not problems:
            return []
        skipped = max(0, problems[0] - 2)  # quiet buckets before the trouble: keep two for contrast
        rows = rows[skipped:]
        note = "; %d quiet buckets before the first problem left out" % skipped if skipped else ""
        if len(rows) > 40:
            rows = sorted(sorted(rows, key=lambda kv: -(kv[1]["ERROR"] * 10 + kv[1]["WARN"]))[:40])
            note = "; the 40 with the most problems"
        out = ["## Timeline", "", "Records per %d minute%s (UTC)%s." % (
            minutes, "" if minutes == 1 else "s", note), "",
            "| From | All | Errors | Warnings |", "| --- | --- | --- | --- |"]
        for stamp, row in rows:
            out.append("| %s | %d | %d | %d |" % (stamp.strftime("%Y-%m-%d %H:%M"), row["all"], row["ERROR"],
                                                 row["WARN"]))
        return out + [""]

    def _requests(self, chosen):
        by_id = {}
        for rec in chosen:
            key = rec.corr or rec.trace
            if not key:
                continue
            item = by_id.setdefault(key, {"count": 0, "errors": 0, "services": set(), "first": None, "ref": None})
            item["count"] += 1
            item["services"].add(rec.service or "unknown")
            item["first"] = _min(item["first"], rec.ts)
            if rec.level in PROBLEM_LEVELS:
                item["errors"] += 1
                item["ref"] = item["ref"] or rec.ref
        failing = sorted(((k, v) for k, v in by_id.items() if v["errors"]),
                         key=lambda kv: (-kv[1]["errors"], kv[1]["first"] is None, kv[1]["first"] or 0))
        if not failing:
            return []
        name = self.settings.correlation.get("name") or "trace"
        out = ["## Requests with errors", "",
               "%d of %d %s ids have an error or warning; the first 10. Follow one with "
               "`./devgent logs trace --in %s <id>`." % (len(failing), len(by_id), name, self.id), "",
               "| Id | Records | Errors+warnings | Services | First | First problem |",
               "| --- | --- | --- | --- | --- | --- |"]
        for key, item in failing[:10]:
            out.append("| `%s` | %d | %d | %s | %s | %s |" % (
                _cell(key, 70), item["count"], item["errors"], _cell(", ".join(sorted(item["services"])), 80),
                _fmt(item["first"])[11:], item["ref"]))
        return out + [""]

    def _others(self, groups):
        rows = sorted(((k, g) for k, g in groups.items() if k[0] not in PROBLEM_LEVELS),
                      key=lambda kv: -kv[1]["count"])
        if not rows:
            return []
        out = ["## Other messages", "", "The 15 most frequent of %d kinds below WARN." % len(rows), "",
               "| Level | Count | First | Example | Message |", "| --- | --- | --- | --- | --- |"]
        for key, group in rows[:15]:
            rec, example = self._example(group)
            out.append("| %s | %d | %s | %s | %s |" % (key[0], group["count"], _fmt(group["first"])[11:], rec.ref,
                                                       _cell(example, 180)))
        return out + [""]

    def _notes(self):
        notes = list(self.reader.notes)
        if self.reader.naive:
            notes.append("%d timestamps had no time zone and were read as %s (`investigation.timezone`). If the "
                         "logs were written in another zone, those times are off by the difference."
                         % (self.reader.naive, self.settings.log_timezone))
        if self.reader.undated:
            notes.append("%d records had no readable timestamp; they are left out of time windows."
                         % self.reader.undated)
        if self.redact.counts:
            notes.append("Redacted: " + ", ".join("%s %d" % kv for kv in sorted(self.redact.counts.items())) + ".")
        return ["## Notes", ""] + ["- " + n for n in notes] + [""] if notes else []


def trace_lines(digest, records, wanted, limit=200):
    """Every record of one request, in time order: by correlation id, Dynatrace trace id, or text."""
    hits = [r for r in records if wanted in (r.corr, r.trace)]
    how = "by id"
    if not hits:
        hits = [r for r in records if wanted in digest.redact(r.message)]
        how = "by text (no record carries it as an id)"
    if not hits:
        return ["No record mentions `%s`." % wanted]
    hits.sort(key=lambda r: (r.ts is None, r.ts or 0, r.ref))
    out = ["%d record%s, matched %s; services in order: %s." % (
        len(hits), "" if len(hits) == 1 else "s", how, " -> ".join(_dedupe(r.service or "unknown" for r in hits))), "", "```"]
    for rec in hits[:limit]:
        first = digest.redact(rec.message.split("\n", 1)[0])
        out.append("%s %-5s %-24s %-9s %s%s" % (_fmt(rec.ts)[11:], rec.level, _cell(rec.service or "?", 24),
                                                 rec.ref, _cell(first, 200), "  [+stack]" if rec.stack else ""))
    if len(hits) > limit:
        out.append("... %d more" % (len(hits) - limit))
    return out + ["```"]


def _dedupe(values):
    out = []
    for value in values:
        if not out or out[-1] != value:
            out.append(value)
    return out[:20]


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------


def digest(root, inv_id=None, **options):
    d = Digest(root, inv_id, **options)
    text = d.build()
    path = os.path.join(d.folder, "digest.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    rel = os.path.relpath(path, root).replace(os.sep, "/")
    total = sum(count for _, _, count, baseline in d.reader.files if not baseline)
    print("wrote %s: %d records from %d files, about %d tokens" % (rel, total, len(d.reader.files), len(text) // 4))
    for index, name, count, baseline in d.reader.files:
        if count in CUT_OFF_SIZES and not baseline:
            print("warning: f%d %s has exactly %d records; it was probably cut off" % (index, name, count))
    for note in d.reader.notes:
        print("note: " + note)
    return rel


def show(root, refs, inv_id=None, context=0, max_lines=120):
    d = Digest(root, inv_id)
    records = d.reader.records()
    by_ref = {r.ref: i for i, r in enumerate(records)}
    out = []
    for ref in refs:
        if ref not in by_ref:
            raise LogError("no record %s (references look like f2:1534; see the Sources table in digest.md)" % ref)
        i = by_ref[ref]
        file_prefix = ref.split(":", 1)[0] + ":"
        for j in range(max(0, i - context), min(len(records), i + context + 1)):
            rec = records[j]
            if not rec.ref.startswith(file_prefix):
                continue
            lines = d.redact(rec.message).split("\n")
            if len(lines) > max_lines:
                lines = lines[:max_lines] + ["... %d more lines" % (len(lines) - max_lines)]
            out.append("%s%s %s %s %s%s" % ("> " if j == i else "  ", rec.ref, _fmt(rec.ts), rec.level,
                                             rec.service or "?", "  id=" + rec.corr if rec.corr else ""))
            out += ["    " + line for line in lines]
            skip = {m.lower() for m in MESSAGE_KEYS + STACK_KEYS}
            # redact each value whole, then shorten: cutting first could leave half a secret unmatched
            fields = {k: _cell(d.redact(str(v)), 300) for k, v in rec.fields.items() if k.lower() not in skip}
            if fields and j == i:
                out.append("    fields: " + json.dumps(fields, sort_keys=True)[:4000])
        out.append("")
    print("\n".join(out).rstrip())


def grep(root, pattern, inv_id=None, limit=50, level=None):
    try:
        rx = re.compile(pattern)
    except re.error as exc:
        raise LogError("invalid pattern: %s" % exc)
    d = Digest(root, inv_id)
    # match what is printed: searching the unredacted text would confirm a guessed secret
    hits = [r for r in d.reader.records() if rx.search(d.redact(r.message)) or r.corr and rx.search(r.corr)]
    if level:
        wanted = LEVEL_ALIASES.get(level.upper(), level.upper())
        hits = [r for r in hits if r.level == wanted]
    hits.sort(key=lambda r: (r.ts is None, r.ts or 0, r.ref))
    for rec in hits[:limit]:
        print("%-9s %s %-5s %-20s %s" % (rec.ref, _fmt(rec.ts), rec.level, _cell(rec.service or "?", 20),
                                         _cell(d.redact(rec.message.split("\n", 1)[0]), 220)))
    print("%d match%s%s" % (len(hits), "" if len(hits) == 1 else "es",
                            "; first %d shown (--limit)" % limit if len(hits) > limit else ""))


def trace(root, wanted, inv_id=None):
    d = Digest(root, inv_id)
    print("\n".join(trace_lines(d, d.reader.records(), wanted)))
