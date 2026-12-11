"""How long a ticket took, phase by phase, read from the entries in its log.md.

The commands that move a ticket write an entry with the time (UTC), so the record itself says
when the ticket started, when its plan was sent, when the first slice started, when it went into
review and when it was ready. An entry written by hand, or by an older kit, carries only a date
and counts from 00:00 that day; a time worked out from one is marked `~`.
"""
import datetime
import re

from . import config, ticket as tk

ENTRY = re.compile(r"^- (\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2})(?::\d{2})?(?:Z|[+-]\d{2}:?\d{2})?)? (.*)$")
# milestone -> (the entry that marks it, first or last such entry)
MARKS = (
    ("started", r"ticket started\b", "first"),
    ("agreed", r"agreed idea\b", "first"),  # idea mode: the driver agreed to the approach
    ("sent", r"ticket sent\b", "first"),
    ("plan approved", r"plan approved\b", "last"),
    # where the driver approves: the first agreement ends planning; a later one is a revision
    ("plan agreed", r"agreed plan\b", "first"),
    ("first slice", r"slice S-\d+ started\b", "first"),
    ("in review", r"state \w+ -> IN_REVIEW\b", "last"),
    ("ready", r"ticket ready\b", "last"),
    # GitHub's time for the approving review when the CLI could ask it, else when the driver said so
    ("approved", r"diff approved\b", "last"),
    ("approved", r"state \w+ -> APPROVED\b", "last"),
)
LABELS = {"started": "started", "sent": "plan sent", "plan approved": "plan approved",
          "first slice": "first slice started",
          "in review": "in review", "ready": "ready for diff review", "approved": "diff approved"}
# phase -> (from milestone, to milestone)
PHASES = (
    ("planning", "started", "sent"),
    ("plan approval", "sent", "plan approved"),
    ("start wait", "plan approved", "first slice"),
    ("implementing", "first slice", "in review"),
    ("review", "in review", "ready"),
    ("diff approval", "ready", "approved"),
)


def entries(text):
    """[(when, has_time, rest)] for each entry line of a log.md, oldest first."""
    out = []
    for line in tk.strip_comments(text or "").splitlines():
        m = ENTRY.match(line)
        if not m:
            continue
        try:
            when = datetime.datetime(int(m.group(1)), int(m.group(2)), int(m.group(3)),
                                     int(m.group(4) or 0), int(m.group(5) or 0))
        except ValueError:
            continue
        out.append((when, m.group(4) is not None, m.group(6)))
    return out


class TicketStats:
    def __init__(self, ticket, now=None):
        self.id = ticket.id
        plan, log = ticket.plan(), ticket.log()
        self.tier = plan.tier if plan else "?"
        self.idea = bool(plan and plan.idea)
        self.state = log.state or "?"
        self.slices = len(plan.slices) if plan else 0
        self.accepted = sum(1 for s in log.slice_status.values() if s == "accepted")
        self.overrides = len(log.overrides)
        self.driver = ""
        self.now = now or datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None, second=0, microsecond=0)
        rows = entries(ticket.read("log.md"))
        self.marks = {}  # milestone -> (when, has_time)
        for name, pattern, which in MARKS:
            hits = [(when, timed) for when, timed, rest in rows if re.match(pattern, rest)]
            if hits and name not in self.marks:
                self.marks[name] = hits[0] if which == "first" else hits[-1]
        for _, _, rest in rows:
            who = re.match(r"ticket started\b.*\bby (.+)$", rest)
            if who:
                self.driver = who.group(1).strip()
        if "started" not in self.marks and rows:  # a ticket from before the start entry existed
            self.marks["started"] = rows[0][:2]
        self.fix_rounds = sum(1 for _, _, rest in rows if re.match(r"slice S-\d+ started: reopened\b", rest))
        self.mismatches = sum(1 for _, _, rest in rows if rest.startswith("mismatch "))
        self.adaptations = sum(1 for _, _, rest in rows if rest.startswith("adapt "))  # idea mode
        # time slices spent waiting for the driver to read them
        self.reading, self.reads, waiting = datetime.timedelta(), 0, {}
        for when, _, rest in rows:
            m = re.match(r"slice (S-\d+) (awaiting-review|accepted|started)\b", rest)
            if not m:
                continue
            if m.group(2) == "awaiting-review":
                waiting[m.group(1)] = when
            elif m.group(1) in waiting:
                self.reading += when - waiting.pop(m.group(1))
                self.reads += 1
        self.open = self.state not in ("APPROVED", "DONE", "ABANDONED")

    def phase(self, name):
        """(duration, exact, finished) for a phase, or None when it has not begun. A phase whose
        end is not marked yet runs until now, if it is the ticket's current one."""
        start, end = next((a, b) for n, a, b in PHASES if n == name)
        if self.idea:
            # planning ends with the driver's agreement; the plan is sent and approved after the
            # slices (the true-up), so nothing waits between an approval and the first slice
            if name == "start wait":
                return None
            if name == "planning":
                end = "agreed"
        elif self.by_driver():
            if name == "plan approval":
                return None  # the agreement is the approval: nothing waited on a second person
            if name == "planning":
                end = "plan agreed"
            if name == "start wait":
                start = "plan agreed"
        if name == "plan approval" and "plan approved" not in self.marks and "first slice" in self.marks:
            end = "first slice"  # no approval time on record: until the work began
        if start not in self.marks:
            return None
        begun, exact = self.marks[start]
        if end in self.marks:
            ended, end_exact = self.marks[end]
            return max(ended - begun, datetime.timedelta()), exact and end_exact, True
        later = [n for n in list(LABELS) + ["agreed", "plan agreed"] if n in self.marks]
        if not self.open or later[-1] != start:  # the ticket moved on without marking this end
            return None
        return max(self.now - begun, datetime.timedelta()), exact, False

    def by_driver(self):
        """True when the driver approved the plan (`approval.plan: driver`), with `./devgent agree`."""
        return not self.idea and "plan agreed" in self.marks

    def total(self):
        """(duration, exact, finished): from the start to the pull request being ready for the
        diff review (for T0, to the pull request being opened), or until now."""
        if "started" not in self.marks:
            return None
        begun, exact = self.marks["started"]
        end = "sent" if self.tier == "T0" else "ready"
        if end in self.marks:
            return self.marks[end][0] - begun, exact and self.marks[end][1], True
        if not self.open:
            return None
        return self.now - begun, exact, False


def span(delta):
    minutes = int(delta.total_seconds() // 60)
    days, hours, minutes = minutes // 1440, minutes % 1440 // 60, minutes % 60
    if days:
        return "%dd %dh" % (days, hours)
    return "%dh %02dm" % (hours, minutes) if hours else "%dm" % minutes


def _cell(value):
    if value is None:
        return "-"
    delta, exact, finished = value
    return ("" if exact else "~") + span(delta) + ("" if finished else "+")


def one(stats):
    head = "%s  %s%s  %s" % (stats.id, stats.tier, " idea mode" if stats.idea else "", stats.state)
    if stats.slices:
        head += "   %d of %d slices accepted" % (stats.accepted, stats.slices)
    out = [head + ("   driver: %s" % stats.driver if stats.driver else ""), ""]
    ends = {end: name for name, _, end in PHASES}
    for name in LABELS:
        if stats.tier == "T0" and name not in ("started", "sent"):
            continue
        if stats.idea and name == "sent" and "agreed" in stats.marks:
            when = stats.marks["agreed"]
            line = "  %-22s %-17s" % ("idea agreed", when[0].strftime("%Y-%m-%d %H:%M" if when[1] else "%Y-%m-%d"))
            phase = stats.phase("planning")
            out.append((line + ("  %-14s %s" % ("planning", _cell(phase)) if phase and phase[2] else "")).rstrip())
        agreed = name == "plan approved" and stats.by_driver()
        if name == "plan approved" and name not in stats.marks and not agreed:
            continue  # only GitHub knows it, and it was not asked: see `plan approval` below
        if name == "sent" and stats.by_driver():
            continue  # the driver approved the plan: shown on the `plan agreed` line
        label = "pull request opened" if (stats.tier == "T0" and name == "sent") else LABELS[name]
        label = "plan agreed" if agreed else label
        mark = stats.marks.get("plan agreed" if agreed else name)
        when = mark[0].strftime("%Y-%m-%d %H:%M" if mark[1] else "%Y-%m-%d") if mark else "-"
        line = "  %-22s %-17s" % (label, when)
        ended = "planning" if agreed else ends.get(name)
        phase = stats.phase(ended) if ended else None
        if stats.idea and name in ("sent", "first slice"):
            phase = None  # shown on the `idea agreed` line; no wait between approval and first slice
        if phase and phase[2]:
            line += "  %-14s %s" % (ended if stats.tier != "T0" else "work", _cell(phase))
        out.append(line.rstrip())
    for name, start, _ in PHASES:  # the phase the ticket is in now
        phase = stats.phase(name)
        if phase and not phase[2] and stats.tier != "T0":
            out.append("  %-22s %-17s  %-14s %s" % ("now", "", name, _cell(phase)))
    out.append("")
    total = stats.total()
    if total:
        out.append("  ticket to pull request  %s%s" % (_cell(total), "" if total[2] else "  (so far)"))
    if stats.reads:
        out.append("  slices waited for you   %s across %d %s" % (span(stats.reading), stats.reads,
                                                                  "read" if stats.reads == 1 else "reads"))
    out.append("  fix rounds %d   overrides %d   plan mismatches %d%s"
               % (stats.fix_rounds, stats.overrides, stats.mismatches,
                  "   adaptations %d" % stats.adaptations if stats.idea else ""))
    out += ["", "Times are UTC, from log.md. `~`: worked out from an entry with a date and no time. "
                "`+`: still running."]
    return "\n".join(out)


def _median(values):
    values = sorted(values)
    if not values:
        return None
    mid = len(values) // 2
    return values[mid] if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


def table(all_stats):
    names = [n for n, _, _ in PHASES]
    head = "%-14s %-4s %-13s %9s " % ("ticket", "tier", "state", "to PR") + " ".join("%13s" % n for n in names)
    out = [head + "  slices fix ovr  driver"]
    for s in all_stats:
        out.append(("%-14s %-4s %-13s %9s " % (s.id, s.tier + ("*" if s.idea else ""), s.state, _cell(s.total()))
                    + " ".join("%13s" % _cell(s.phase(n)) for n in names)
                    + "  %2d/%-2d %4d %3d  %s" % (s.accepted, s.slices, s.fix_rounds, s.overrides, s.driver)).rstrip())
    done = lambda values: [v[0] for v in values if v and v[2]]
    medians = [_median(done([s.total() for s in all_stats]))] + [
        _median(done([s.phase(n) for s in all_stats])) for n in names]
    if len(all_stats) > 1 and any(medians):
        out.append("%-14s %-4s %-13s %9s " % ("median", "", "(finished)", span(medians[0]) if medians[0] else "-")
                   + " ".join("%13s" % (span(m) if m else "-") for m in medians[1:]))
    out += ["", "`to PR`: from the ticket's start to its pull request being ready for the diff review. "
                "`~`: from a date with no time. `+`: still running. Times are UTC, from each log.md."]
    if any(s.idea for s in all_stats):
        out.append("`*`: idea mode. `planning` runs to the driver's agreement, and `plan approval` is the "
                   "true-up after the slices.")
    return "\n".join(out)


def csv_text(all_stats):
    """One row per ticket for a spreadsheet: durations in minutes, empty where a phase is not
    finished or has no time on record."""
    names = [n for n, _, _ in PHASES]
    minutes = lambda value: str(int(value[0].total_seconds() // 60)) if value and value[2] else ""
    cell = lambda text: '"%s"' % str(text).replace('"', '""')
    out = [",".join(["ticket", "tier", "state", "driver", "started", "to_pr_min"]
                    + [n.replace(" ", "_") + "_min" for n in names]
                    + ["slice_read_wait_min", "slices", "slices_accepted", "fix_rounds", "overrides",
                       "plan_mismatches", "mode", "adaptations"])]
    for s in all_stats:
        started = s.marks["started"][0].strftime("%Y-%m-%dT%H:%MZ") if "started" in s.marks else ""
        out.append(",".join([cell(s.id), s.tier, s.state, cell(s.driver), started, minutes(s.total())]
                            + [minutes(s.phase(n)) for n in names]
                            + [str(int(s.reading.total_seconds() // 60)) if s.reads else "", str(s.slices),
                               str(s.accepted), str(s.fix_rounds), str(s.overrides), str(s.mismatches),
                               "idea" if s.idea else "", str(s.adaptations)]))
    return "\n".join(out)


def collect(root, settings, since=None):
    """Stats for every ticket folder in this checkout (merged tickets included) and for the
    tickets checked out in the repository's other worktrees, oldest first."""
    found = {}
    for ticket_id in tk.list_tickets(root, settings):
        found[ticket_id] = tk.Ticket(root, settings, ticket_id)
    for ticket_id, path, _ in tk.ticket_worktrees(root, settings):
        found[ticket_id] = tk.Ticket(path, settings, ticket_id)  # the live copy wins over a stale one
    out = [TicketStats(t) for t in found.values()]
    if since:
        out = [s for s in out if "started" in s.marks and s.marks["started"][0].strftime("%Y-%m-%d") >= since]
    return sorted(out, key=lambda s: (s.marks.get("started", (datetime.datetime.max,))[0], s.id))


def run(root, everything=False, since=None, as_csv=False):
    settings = config.load_settings(root)
    ticket = None if (everything or since or as_csv) else tk.resolve_ticket(root, settings)
    if ticket is not None:
        print(one(TicketStats(ticket)))
        return 0
    rows = collect(root, settings, since)
    if not rows:
        print("no tickets%s: `./devgent start <ticket-id> --paths <files>` starts one"
              % (" started since %s" % since if since else " in this repository yet"))
        return 1
    print(csv_text(rows) if as_csv else table(rows))
    return 0
