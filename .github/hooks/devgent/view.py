"""`./devgent view`: one generated, never-committed HTML page for a ticket.

Everything on it is derived from plan.md, log.md and review.md, so it cannot
drift from what was approved: what needs a human answer, the decisions, what
the plan assumes, the behaviour as rules with their examples, the
scenario-to-test coverage, the plan's Mermaid diagrams, each slice with what
its commits changed, what moved from the plan, and the review findings. `--business` writes the part a product owner or business analyst
reads, as one file that needs no network. Agents never write these pages.
"""
import datetime
import html
import os
import re
import subprocess
import webbrowser

from . import ci, config, ticket as tk

MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.esm.min.mjs"


def md(text):
    """Inline markdown only: code and bold."""
    text = html.escape(text or "")
    text = re.sub(r"`([^`]+)`", r"<code>\1</code>", text)
    return re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", text)


def _letter(text, options):
    """The option letter a recommendation or an answer starts with, if any."""
    m = re.match(r"\W*([A-Za-z])\b", text or "")
    letter = m.group(1).upper() if m else None
    return letter if letter in [o[0] for o in options] else None


def _clean(cell):
    return cell.strip().strip("*_`").strip()


CLASSES = tk.SCENARIO_CLASSES
LEVELS = ("Unit", "Web slice", "Integration", "Contract")
# the level of a scenario no automated test can cover: its Test cell says what QE checks and why
MANUAL = "Manual"


def _class(text):
    """The name of a scenario class, or the text itself when it is none of the template's."""
    return tk.scenario_class(text) or " ".join(_clean(text or "").lower().split())


def _level(text):
    for name in LEVELS + (MANUAL,):
        if name.lower().replace(" ", "") == text.lower().replace(" ", "").replace("-", ""):
            return name
    return text or "Other"


def _triage(text):
    """The scout's report as pasted under `## Triage`: what it assumed and what it did not know."""
    out, mode = {"assumed": [], "unknown": []}, None
    for raw in (text or "").splitlines():
        line = raw.strip()
        bullet = re.match(r"[-*]\s+(.*)", line)
        head = re.match(r"[#*_\s]*(observed|assumed|unknown)\b", line, flags=re.I)
        if bullet:
            if mode in out:
                out[mode].append(bullet.group(1))
        elif head:
            mode = head.group(1).lower()
        elif line and raw[:1].isspace() and out.get(mode):
            out[mode][-1] += " " + line  # a wrapped bullet
    return out


def _items(plan):
    """What each planned item says, by id, so two versions of a plan can be compared."""
    sec, out = plan.sections, {}
    for rid, text in re.findall(r"^\s*[-*]\s+\**(R-\d+)\**\s*[:.]?\s*(.*)", sec.get("requirements", ""), flags=re.M):
        out[rid] = text.strip()
    for row in tk.table_rows(sec.get("scenarios and api contract", "")):
        m = re.search(r"SC-\d+", row.get("id", ""))
        if m:
            out[m.group(0)] = " | ".join(v for k, v in sorted(row.items()) if k != "id")
    for sid, info in plan.slice_info.items():
        out[sid] = repr((sorted(info.items()), plan.slices.get(sid)))
    for d in plan.decisions:
        out[d["id"]] = repr((d["title"], d["options"]))
    return out


def _by_id(ids):
    return sorted(ids, key=lambda i: (i.split("-")[0], int(i.split("-")[1])))


def _sentence(text):
    return text[:1].upper() + text[1:]


def _paragraphs(text):
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text or "") if p.strip()]


# --------------------------------------------------------------------------
# Model: everything the page shows, read from the three ticket files
# --------------------------------------------------------------------------


class Model:
    def __init__(self, settings, ticket):
        self.ticket = ticket
        self.plan, self.log = ticket.plan(), ticket.log()
        review_text = ticket.read("review.md")
        review = tk.sections(tk.strip_comments(review_text or ""))
        sec = self.plan.sections

        self.reqs = re.findall(r"^\s*[-*]\s+\**(R-\d+)\**\s*[:.]?\s*(.*)", sec.get("requirements", ""), flags=re.M)
        self.scenarios = []  # (id, text, {R ids})
        self.sc_class, self.sc_expected = {}, {}
        contract = sec.get("scenarios and api contract", "")
        for row in tk.table_rows(contract):
            m = re.search(r"SC-\d+", row.get("id", ""))
            if m:
                covers = set(re.findall(r"R-\d+", " ".join(row.values())))
                self.scenarios.append((m.group(0), row.get("scenario", ""), covers))
                self.sc_class[m.group(0)] = _class(row.get("class", ""))
                self.sc_expected[m.group(0)] = row.get("expected result", "")
        # classes the plan rules out, as (class, the line's text)
        not_applicable = r"^\s*[-*]\s+\**not applicable\**\s*:\**\s*(.+)$"
        self.ruled_out = [(_class(t), t.strip()) for t in re.findall(not_applicable, contract, flags=re.M | re.I)]
        # what the section says besides the table and those lines: the endpoint and its examples
        self.contract = "\n".join(
            line for line in contract.splitlines()
            if not line.strip().startswith("|") and not re.match(not_applicable, line, flags=re.I)).strip()
        # a scenario's sample request and response, under `### SC-01` in the same section
        self.examples = {}
        for title, body in tk.sections(contract, level=3).items():
            m = re.match(r"(sc-\d+)\b", title)
            body = "\n".join(line for line in body.splitlines() if not re.match(not_applicable, line, flags=re.I)).strip()
            if m and body:
                self.examples[m.group(1).upper()] = body
        self.problem = sec.get("problem and outcome", "")
        self.left_for_qe = sec.get("left for qe", "").strip()
        self.unanswered = {d["id"] for d in self.plan.decisions if tk._blank(d.get("answer", ""))}
        self.settings, self._files, self._history = settings, None, None
        self.triage = _triage(sec.get("triage", ""))
        self.tests = []  # ({SC ids}, level, test)
        for row in tk.table_rows(sec.get("test matrix", "")):
            ids = set(re.findall(r"SC-\d+", row.get("scenario", "")))
            if ids and not tk._blank(row.get("test", "")):
                self.tests.append((ids, _clean(row.get("level", "")), _clean(row.get("test", ""))))
        self.slices = []  # (id, goal, {R and SC ids}, paths, status)
        for title, body in tk.sections(sec.get("slices", ""), level=3).items():
            m = re.match(r"(s-\d+)\b[\s:.-]*(.*)", title)
            if m:
                sid = m.group(1).upper()
                self.slices.append((sid, m.group(2), set(re.findall(r"(?:R|SC)-\d+", body)),
                                    self.plan.slices.get(sid, []), self.log.slice_status.get(sid, "not started")))
        design = tk.sections(sec.get("design", ""), level=3)
        self.change_map = tk.table_rows(design.get("change map", ""))
        self.diagrams = re.findall(r"```mermaid\n(.*?)```", self.plan.body, flags=re.S)
        self.questions = tk.table_rows(sec.get("open questions", ""))
        self.objections = [r for r in tk.table_rows(review.get("plan objections", ""))
                           if re.search(r"O-\d+", r.get("id", ""))]
        self.rounds = []  # (title, reviewed head, rows)
        for title, body in tk.sections(review.get("diff findings", ""), level=3).items():
            head = re.search(r"Reviewed head:\s*`?([0-9a-f]{7,40})", body)
            self.rounds.append((title.capitalize(), head.group(1)[:10] if head else "", tk.table_rows(body)))
        self.brief = review.get("review brief", "")
        self.errors = tk.check_plan_structure(self.plan)
        if self.plan.tier != "T0":
            self.errors += tk.check_review_structure(review_text, settings)

    def waits_on(self, sid):
        """The unanswered decisions a scenario's row names."""
        named = re.findall(r"D-\d+", "%s %s" % (dict((s[0], s[1]) for s in self.scenarios).get(sid, ""),
                                                 self.sc_expected.get(sid, "")))
        return [d for d in named if d in self.unanswered]

    def slices_for(self, sid):
        """The slices that deliver a scenario: those naming it, else those naming a requirement it covers."""
        direct = [s[0] for s in self.slices if sid in s[2]]
        covers = dict((s[0], s[2]) for s in self.scenarios).get(sid, set())
        return direct or [s[0] for s in self.slices if covers & s[2]]

    def manual_only(self):
        """The requirements and scenarios that no automated test covers because the plan leaves
        them to a person: [(id, text, [what the Manual rows say])]. A requirement counts when
        every test of its scenarios is Manual."""
        tests = lambda sids: [(_level(level), name) for ids, level, name in self.tests if ids & sids]
        out = []
        for rid, text in self.reqs:
            found = tests({s[0] for s in self.scenarios if rid in s[2]})
            if found and all(level == MANUAL for level, _ in found):
                out.append((rid, text, sorted({name for _, name in found})))
        for sid, text, _ in self.scenarios:
            found = tests({sid})
            if found and all(level == MANUAL for level, _ in found):
                out.append((sid, text, sorted({name for _, name in found})))
        return out

    def test_exists(self, name):
        """Whether a test named in the matrix (`OrderServiceTest.rejectsMissing`) is in the tree:
        a tracked or new file named after the class that mentions the method."""
        parts = [p for p in re.split(r"[.#:\s()]+", name) if p]
        index = next((i for i in range(len(parts) - 1, -1, -1) if parts[i][:1].isupper()), None)
        if index is None:
            return False
        if self._files is None:
            self._files = {}
            listed = tk.git(self.ticket.root, "ls-files", "--cached", "--others", "--exclude-standard", check=False)
            for path in listed.splitlines():
                self._files.setdefault(os.path.basename(path).split(".")[0], []).append(path)
        method = parts[index + 1] if index + 1 < len(parts) else None
        for path in self._files.get(parts[index], []):
            if method is None:
                return True
            try:
                with open(os.path.join(self.ticket.root, path), encoding="utf-8", errors="replace") as fh:
                    if re.search(r"\b%s\b" % re.escape(method), fh.read(2000000)):
                        return True
            except OSError:
                pass
        return False

    def history(self):
        """The branch's commits that change files outside the ticket folders, oldest first:
        (short sha, subject, slice or None, [(path, changed lines)])."""
        if self._history is None:
            self._history = []
            root = self.ticket.root
            base = tk.default_base(root)
            listed = tk.git(root, "log", "--reverse", "--format=%x1e%H%x1f%s%x1f%(trailers:key=Slice,valueonly)",
                            "%s..HEAD" % base, check=False) if base else ""
            for record in listed.split("\x1e")[1:]:
                sha, subject, trailer = (record.split("\x1f") + ["", ""])[:3]
                try:
                    stats = ci._commit_stats(root, sha.strip())
                except tk.GitError:
                    continue
                stats = [(p, n) for p, n in stats if not self.settings.ticket_of(p)]
                if stats:
                    self._history.append((sha.strip()[:10], subject.strip(), trailer.strip().upper() or None, stats))
        return self._history

    def touched(self):
        """path -> the slices (None for a commit that names none) whose commits changed it."""
        out = {}
        for _, _, sid, stats in self.history():
            for path, _ in stats:
                if sid not in out.setdefault(path, []):
                    out[path].append(sid)
        return out

    def planned(self, path):
        """Whether the change map lists `path`."""
        return any(config.matches(path, [_clean(row.get("file", ""))]) for row in self.change_map)

    def previous_plan(self):
        """The plan as it was under its previous version number, if this branch has one."""
        for rev in self.ticket.plan_history(tk.default_base(self.ticket.root)):
            old = self.ticket.plan(rev)
            if old and old.version != self.plan.version:
                return old
        return None

    def queue(self):
        """What is waiting for a human, as (kind, id, text, how to answer)."""
        out = []
        for d in self.plan.decisions:
            if tk._blank(d.get("answer", "")):
                out.append(("decision", d["id"], d["title"], "pick an option below"))
        for row in self.objections:
            if _clean(row.get("disposition", "")).lower() not in tk.DISPOSITIONS:
                out.append(("objection", re.search(r"O-\d+", row["id"]).group(0), row.get("objection", ""),
                            "write accepted, rejected (with a reason) or deferred (to a person) in review.md"))
        for row in self.questions:
            if (row.get("blocking", "").strip().lower().startswith("y")
                    and row.get("status", "").strip().lower() not in ("answered", "closed", "risk-accepted")):
                out.append(("question", row.get("id", "?"), row.get("question", ""),
                            "owner: %s" % (row.get("owner") or "nobody named")))
        for sid, goal, _, _, status in self.slices:
            if status == "awaiting-review":
                out.append(("slice", sid, goal, "look at it, then `./devgent slice accept %s`" % sid))
        for title, _, rows in self.rounds[-1:]:
            for row in rows:
                if _clean(row.get("action", "")).lower() == "decide" and _clean(row.get("status", "")).lower() == "open":
                    out.append(("finding", row.get("id", "?"),
                                "%s: %s" % (row.get("file:line", ""), row.get("failure scenario", "")),
                                "write `fix` or `won't fix: reason` in its Status cell in review.md"))
        return out


# --------------------------------------------------------------------------
# Sections of the page
# --------------------------------------------------------------------------


def _queue_html(model):
    items = model.queue()
    if not items:
        return '<p class="ok">Nothing is waiting for a human answer.</p>'
    rows = "".join(
        '<li><span class="pill warn">%s</span> <a href="#%s"><b>%s</b></a> %s<br><small>%s</small></li>'
        % (kind, html.escape(ident), html.escape(ident), md(text), md(how))
        for kind, ident, text, how in items)
    return "<ol class='queue'>%s</ol>" % rows


def _decisions_html(model, business=False):
    if not model.plan.decisions:
        return "<p class='muted'>The plan lists no decisions.</p>"
    cards, pending = [], False
    for d in model.plan.decisions:
        answered = not tk._blank(d.get("answer", ""))
        pending = pending or not answered
        rec, chosen = _letter(d.get("recommendation"), d["options"]), _letter(d.get("answer"), d["options"])
        options = []
        for letter, text in d["options"]:
            marks = ('<span class="pill rec">recommended</span>' if letter == rec else "") + (
                '<span class="pill ok">chosen</span>' if answered and letter == chosen else "")
            pick = "" if answered or business else '<input type="radio" name="%s" value="%s"> ' % (d["id"], letter)
            options.append('<label class="option%s">%s<b>%s</b> %s %s</label>'
                           % (" chosen" if answered and letter == chosen else "", pick, letter, md(text), marks))
        facts = "".join(
            "<dt>%s</dt><dd>%s</dd>" % (label, md(d[key]))
            for key, label in (("why a human", "Why a human"), ("recommendation", "Recommendation"),
                               ("reversible", "Reversible")) if d.get(key))
        tail = ('<p class="answer"><b>Answer:</b> %s</p>' % md(d["answer"]) if answered else
                '<p class="answer"><b>How to answer:</b> comment on the ticket in your tracker, or tell the driver. '
                'The driver writes your answer into the plan with its source and date.</p>' if business else
                '<input type="text" placeholder="Optional note for the record" aria-label="Note for %s">' % d["id"])
        cards.append('<section class="card%s" id="%s" data-decision="%s"><h3>%s <span>%s</span></h3>%s<dl>%s</dl>%s</section>'
                     % ("" if answered else " open", d["id"], "" if answered or business else d["id"], d["id"],
                        md(d["title"]), "".join(options), facts, tail))
    if pending and not business:
        cards.append(
            '<div class="card"><p>Run these from the repository root, commit <code>plan.md</code>, then approve. '
            'Or type the letter on each <code>- Answer:</code> line yourself.</p>'
            '<pre id="cmds">Pick an option above.</pre><button id="copy" type="button">Copy commands</button></div>')
    return "".join(cards)


def _waits(model, sid):
    return ", ".join('<a href="#%s">%s</a>' % (d, d) for d in model.waits_on(sid))


def _missing_classes(model):
    """Template classes with neither a scenario nor a `Not applicable` line. Empty when the
    plan names no classes at all: then nothing can be told apart."""
    used = set(model.sc_class.values()) | {c for c, _ in model.ruled_out}
    if not any(used):
        return []
    return [name for name, _ in CLASSES if name not in used]


def _behaviour_html(model, business=False):
    """Each requirement as a rule with the scenarios that cover it as its examples."""
    if not (model.reqs or model.scenarios):
        return "<p class='muted'>No requirements or scenarios yet.</p>"
    known = {r for r, _ in model.reqs}
    pending = [sc[0] for sc in model.scenarios if model.waits_on(sc[0])]
    bare = [r for r, _ in model.reqs if not any(r in sc[2] for sc in model.scenarios)]
    missing = _missing_classes(model)
    notes = ["<b>%d rule%s, %d example%s.</b>" % (
        len(model.reqs), "" if len(model.reqs) == 1 else "s",
        len(model.scenarios), "" if len(model.scenarios) == 1 else "s")]
    if pending:
        notes.append("%d example%s on a decision." % (len(pending), " waits" if len(pending) == 1 else "s wait"))
    if bare:
        notes.append('<span class="bad">%d rule%s no example.</span>' % (len(bare), " has" if len(bare) == 1 else "s have"))
    if missing and not business:
        notes.append('<span class="bad">%d class%s of scenario %s neither an example nor a reason.</span>' % (
            len(missing), "" if len(missing) == 1 else "es", "has" if len(missing) == 1 else "have"))
    out = ['<p class="sum">%s</p>' % " ".join(notes)]

    labelled, plain = {}, []
    for para in _paragraphs(model.problem):
        m = re.match(r"\**(today|after|out of scope)\**\s*:\**\s*(.*)", para, flags=re.I | re.S)
        if m:
            labelled[m.group(1).lower()] = m.group(2)
        else:
            plain.append(para)
    out += ["<p>%s</p>" % md(p) for p in plain]
    if "today" in labelled and "after" in labelled:
        out.append('<div class="pair"><div class="card"><h3>Today</h3><p>%s</p></div>'
                   '<div class="card"><h3>After this change</h3><p>%s</p></div></div>'
                   % (md(_sentence(labelled.pop("today"))), md(_sentence(labelled.pop("after")))))
    out += ['<p><b>%s:</b> %s</p>' % (key.capitalize(), md(text)) for key, text in labelled.items()]

    def example(sc):
        sid, text = sc[0], sc[1]
        waits = _waits(model, sid)
        kind = model.sc_class.get(sid)
        result = md(model.sc_expected.get(sid, "")) or '<span class="muted">no expected result</span>'
        return ('<li class="ex%s" id="%s"><div><b class="id">%s</b> %s%s</div><div class="then">%s%s</div></li>' % (
            " pending" if waits else "", sid, sid, md(text),
            ' <span class="pill">%s</span>' % html.escape(kind) if kind else "", result,
            ' <span class="warn">waits on %s</span>' % waits if waits else ""))

    for rid, text in model.reqs:
        examples = "".join(example(sc) for sc in model.scenarios if rid in sc[2])
        out.append('<div class="card rule" id="%s"><h3><b class="id">%s</b> %s</h3>%s</div>' % (
            rid, rid, md(text), '<ul class="examples">%s</ul>' % examples if examples
            else '<p class="bad">No example covers this rule.</p>'))
    loose = "".join(example(sc) for sc in model.scenarios if not (sc[2] & known))
    if loose:
        out.append('<div class="card rule"><h3>Examples tied to no rule</h3><ul class="examples">%s</ul></div>' % loose)
    if business:
        return "".join(out)

    if model.contract:
        out.append("<details><summary>The API contract as the plan writes it</summary><pre>%s</pre></details>"
                   % html.escape(model.contract))
    if not (any(model.sc_class.values()) or model.ruled_out):
        out.append("<p class='muted'>The plan names no class per scenario, so this page cannot tell a class that was "
                   "ruled out from one that was forgotten.</p>")
        return "".join(out)
    tiles = []
    for name in [n for n, _ in CLASSES] + sorted(
            {c for c in list(model.sc_class.values()) + [c for c, _ in model.ruled_out] if c}
            - {n for n, _ in CLASSES}):
        ids = [sid for sid, _, _ in model.scenarios if model.sc_class.get(sid) == name]
        reasons = [text for c, text in model.ruled_out if c == name]
        if ids:
            tiles.append('<div class="cls"><b>%s</b><small>%d example%s: %s</small></div>' % (
                html.escape(name.capitalize()), len(ids), "" if len(ids) == 1 else "s", ", ".join(ids)))
        elif reasons:
            tiles.append('<div class="cls na"><b>%s</b><small>Not applicable: %s</small></div>' % (
                html.escape(name.capitalize()), md(" ".join(reasons))))
        else:
            tiles.append('<div class="cls gap"><b class="bad">%s</b><small>No example and no reason given.</small></div>'
                         % html.escape(name.capitalize()))
    out.append('<h3>Classes of scenario: considered, ruled out, or missing</h3><div class="classes">%s</div>' % "".join(tiles))
    return "".join(out)


def _coverage_html(model):
    """Scenarios against test levels: the named test in the cell, and whether it exists yet.
    A scenario with no test is a gap and is drawn as one."""
    if not model.scenarios:
        return "<p class='muted'>No scenarios yet.</p>"
    levels = list(LEVELS)
    cells = {}  # (scenario, level) -> [(test, exists)]
    for ids, level, name in model.tests:
        level = _level(level)
        if level not in levels:
            levels.append(level)
        found = None if level == MANUAL else model.test_exists(name)  # None: a person checks it
        for sid in ids:
            cells.setdefault((sid, level), []).append((name, found))
    rows, gaps, counts, tests, manual = [], 0, dict.fromkeys(levels, 0), {}, set()
    for sid, text, covers in model.scenarios:
        owners, kind = model.slices_for(sid), model.sc_class.get(sid)
        tags = "".join(
            ['<span class="pill">%s</span> ' % html.escape(kind)] if kind else []) + (
            " ".join('<span class="pill rec">%s</span>' % o for o in owners)
            or ('<span class="pill bad">no slice covers this</span>' if model.slices else ""))
        head = '<td><b class="id">%s</b> %s <small class="ids">%s</small><br>%s</td>' % (
            sid, md(text), " ".join(sorted(covers)), tags)
        if not any((sid, level) in cells for level in levels):
            gaps += 1
            waits = _waits(model, sid)
            rows.append('<tr class="gap">%s<td colspan="%d"><b class="bad">No test named.</b>%s</td></tr>' % (
                head, len(levels), " The expected result waits on %s." % waits if waits else ""))
            continue
        tds = []
        for level in levels:
            found = cells.get((sid, level), [])
            for name, exists in found:
                if exists is None:
                    manual.add(name)
                    continue
                if name not in tests:
                    counts[level] += 1
                tests[name] = exists
            if level == MANUAL:
                counts[level] = len(manual)
                tds.append('<td class="lvl">%s</td>' % "".join(
                    '<span class="test"><span class="pill">QE</span> %s</span>' % md(name) for name, _ in found))
                continue
            tds.append('<td class="lvl">%s</td>' % "".join(
                '<span class="test"><i class="dot%s" title="%s"></i>%s</span>' % (
                    " exists" if exists else "", "exists in the tree" if exists else "named in the plan, not in the tree yet",
                    html.escape(name).replace(".", ".<wbr>")) for name, exists in found))
        rows.append("<tr>%s%s</tr>" % (head, "".join(tds)))
    total = len(model.scenarios)
    notes = ["<b>%d of %d scenario%s a named test.</b>" % (
        total - gaps, total, " has" if total == 1 else "s have")]
    if gaps:
        notes.append('<span class="bad">%d gap%s.</span>' % (gaps, "" if gaps == 1 else "s"))
    if tests:
        notes.append("%d of %d test%s in the tree." % (
            sum(tests.values()), len(tests), " exists" if len(tests) == 1 else "s exist"))
    left = [ident for ident, _, _ in model.manual_only()]
    if left:
        notes.append("Left for QE, with no automated test: %s." % ", ".join(left))
    return (
        '<p class="sum">%s</p><div class="wide"><table class="cover"><tr><th>Scenario</th>%s</tr>%s'
        '<tr class="foot"><td>Tests per level</td>%s</tr></table></div>'
        '<p class="legend"><span><i class="dot"></i> named in the plan, not in the tree yet</span>'
        '<span><i class="dot exists"></i> the test exists in the tree</span>'
        '<span><span class="pill">QE</span> Manual: a person checks it</span>'
        '<span class="bad">dashed red: a scenario with no test</span>'
        '<span>S-nn: the slice that delivers it</span></p>' % (
            " ".join(notes), "".join("<th>%s</th>" % html.escape(level) for level in levels), "".join(rows),
            "".join("<td>%d</td>" % counts[level] for level in levels)))


def _assumptions_html(model):
    """What the plan rests on without proof: the scout's assumptions and unknowns, change-map
    locations marked tentative, and questions nobody has answered."""
    tentative = [row for row in model.change_map if "tentative" in " ".join(row.values()).lower()]
    questions = [row for row in model.questions
                 if row.get("status", "").strip().lower() not in ("answered", "closed")]
    groups = [
        ("assumption", "Assumed at triage, not verified", [md(t) for t in model.triage["assumed"]]),
        ("unknown", "Unknown at triage", [md(t) for t in model.triage["unknown"]]),
        ("tentative location", "Tentative locations in the change map",
         ["<code>%s</code> %s" % (html.escape(_clean(r.get("file", ""))), md(r.get("change", ""))) for r in tentative]),
        ("open question", "Open questions", [
            "<b>%s</b> %s <small>owner: %s%s%s</small>" % (
                md(r.get("id", "")), md(r.get("question", "")), md(r.get("owner", "")) or "nobody named",
                " · blocking" if r.get("blocking", "").strip().lower().startswith("y") else "",
                " · %s" % md(r["status"]) if r.get("status", "").strip() else "") for r in questions]),
    ]
    counts = ["%d %s%s" % (len(items), name, "" if len(items) == 1 else "s") for name, _, items in groups if items]
    if not counts:
        return ('<p class="sum">The plan records no assumption, unknown, tentative location or open question.</p>'
                if model.plan.sections.get("triage") else
                '<p class="sum bad">The plan has no <code>## Triage</code> section, so what it assumes is not on record.</p>')
    return '<p class="sum"><b>%s.</b> Each is something the plan takes as true without proof.</p>%s' % (
        ", ".join(counts).capitalize(), "".join(
            "<h3>%s</h3><ul>%s</ul>" % (title, "".join("<li>%s</li>" % item for item in items))
            for _, title, items in groups if items))


def _slices_html(model):
    """One card per slice, in the order a reviewer should read it: what it delivers, its tests,
    then the files its commits changed (tests first), the report and the findings on it."""
    if not model.slices:
        return "<p class='muted'>No slices yet.</p>"
    cls = {"accepted": "ok", "started": "rec", "awaiting-review": "warn"}
    settings, touched = model.settings, model.touched()
    scenario = dict((sc[0], sc[1]) for sc in model.scenarios)
    findings = [row for _, _, rows in model.rounds[-1:] for row in rows if row.get("id")]
    states = {}
    for s in model.slices:
        states[s[4]] = states.get(s[4], 0) + 1
    commits = len(model.history())
    out = ['<p class="sum"><b>%d slice%s:</b> %s. %d commit%s files on the branch.</p>' % (
        len(model.slices), "" if len(model.slices) == 1 else "s",
        ", ".join("%d %s" % (n, state.replace("-", " ")) for state, n in sorted(states.items())),
        commits, " changes" if commits == 1 else "s change")]
    for sid, goal, covers, paths, status in model.slices:
        facts = []
        delivers = ["<b class='id'>%s</b> %s" % (i, md(scenario.get(i, ""))) for i in _by_id(covers) if i in scenario]
        rules = [i for i in _by_id(covers) if i not in scenario]
        facts.append(("Delivers", "<br>".join(delivers + (["<small>%s</small>" % " ".join(rules)] if rules else []))))
        tests = [(name, level) for ids, level, name in model.tests if ids & covers]
        if tests:
            facts.append(("Tests", "".join(
                '<span class="test"><i class="dot%s"></i>%s <small>%s</small></span>' % (
                    " exists" if model.test_exists(name) else "", html.escape(name), html.escape(level))
                for name, level in tests)))
        facts.append(("May write", " ".join("<code>%s</code>" % html.escape(p) for p in paths)))
        commits = [c for c in model.history() if c[2] == sid]
        if commits:
            facts.append(("Commits", "<br>".join("<code>%s</code> %s" % (sha, md(subject)) for sha, subject, _, _ in commits)))
            lines = {}
            for _, _, _, stats in commits:
                for path, n in stats:
                    lines[path] = lines.get(path, 0) + n
            kind = lambda path: 0 if settings.is_test(path) else 1 if settings.is_production(path) else 2
            facts.append(("Changed", "<br>".join(
                '<span class="pill">%s</span> <code>%s</code> <small>%d line%s</small>%s' % (
                    ("test", "production", "other")[kind(path)], html.escape(path), n, "" if n == 1 else "s",
                    "" if config.matches(path, paths) else ' <span class="bad">outside the slice\'s paths</span>')
                for path, n in sorted(lines.items(), key=lambda item: (kind(item[0]), -item[1], item[0])))))
            mine = [row for row in findings if any(
                path == _clean(row.get("file:line", "")).split(":")[0]
                or path.endswith("/" + _clean(row.get("file:line", "")).split(":")[0]) for path in lines)]
            if mine:
                facts.append(("Findings", "<br>".join('<a href="#%s"><b>%s</b></a> %s, %s: %s' % (
                    html.escape(row["id"]), md(row["id"]), md(row.get("severity", "")), md(row.get("status", "")),
                    md(row.get("failure scenario", ""))) for row in mine)))
        if sid in model.log.reports:
            facts.append(("Report", md(model.log.reports[sid])))
        out.append('<div class="card" id="%s"><h3><span class="pill %s">%s</span> <b class="id">%s</b> %s</h3><dl>%s</dl></div>' % (
            sid, cls.get(status, ""), status, sid, md(goal), "".join("<dt>%s</dt><dd>%s</dd>" % fact for fact in facts)))
    rows = []
    for row in model.change_map:
        path = _clean(row.get("file", ""))
        owners = [s[0] for s in model.slices if config.matches(path, s[3])]
        by = sorted({sid or "no slice" for p, sids in touched.items() if config.matches(p, [path]) for sid in sids})
        rows.append("<tr><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td></tr>" % (
            html.escape(path), md(row.get("change", "")),
            " ".join(owners) or '<span class="bad">no slice may write this</span>',
            " ".join(by) or '<span class="muted">not yet</span>'))
    if rows:
        out.append("<table><tr><th>File in the change map</th><th>Change</th><th>Slice</th><th>Changed by</th></tr>%s</table>"
                   % "".join(rows))
    return "".join(out)


def _drift_html(model):
    """What moved away from the plan: files changed that it does not list, planned files a
    finished slice never changed, commits naming no slice, what the plan's latest version
    changed, and overrides."""
    settings, touched, status = model.settings, model.touched(), dict((s[0], s[4]) for s in model.slices)
    unplanned = sorted(p for p in touched if not settings.is_test(p) and not model.planned(p))
    never = []
    for row in model.change_map:
        path = _clean(row.get("file", ""))
        owners = [s[0] for s in model.slices if config.matches(path, s[3])]
        if owners and all(status.get(o) == "accepted" for o in owners) and not any(
                config.matches(p, [path]) for p in touched):
            never.append((path, owners))
    loose = [(sha, subject) for sha, subject, sid, _ in model.history() if sid is None]
    parts = []
    if unplanned:
        parts.append(("%d file%s changed that the change map does not list" % (len(unplanned), "" if len(unplanned) == 1 else "s"),
                      ["<code>%s</code> <small>%s</small>" % (html.escape(p), " ".join(s or "no slice" for s in touched[p]))
                       for p in unplanned]))
    if never:
        parts.append(("%d planned file%s no commit changed, though %s accepted" % (
            len(never), "" if len(never) == 1 else "s", "its slice is" if len(never) == 1 else "their slices are"),
            ["<code>%s</code> <small>%s</small>" % (html.escape(p), " ".join(o)) for p, o in never]))
    if loose:
        parts.append(("%d commit%s files and name%s no slice" % (
            len(loose), " changes" if len(loose) == 1 else "s change", "s" if len(loose) == 1 else ""),
            ["<code>%s</code> %s" % (sha, md(subject)) for sha, subject in loose]))
    old = model.previous_plan()
    if old:
        was, now = _items(old), _items(model.plan)
        delta = [(label, _by_id(ids)) for label, ids in (
            ("added", set(now) - set(was)), ("changed", {i for i in now if i in was and now[i] != was[i]}),
            ("removed", set(was) - set(now))) if ids]
        parts.append(("Plan version %s against version %s" % (
            html.escape(str(model.plan.version)), html.escape(str(old.version))),
            ["%s: %s" % (label, " ".join("<b class='id'>%s</b>" % i for i in ids)) for label, ids in delta]
            or ["no requirement, scenario, slice or decision differs"]))
    if model.log.overrides:
        parts.append(("%d override%s" % (len(model.log.overrides), "" if len(model.log.overrides) == 1 else "s"),
                      ["<code>%s</code> by %s" % (html.escape(gate), md(text)) for gate, text in sorted(model.log.overrides.items())]))
    if not parts:
        return '<p class="sum">%s</p>' % (
            "Nothing moved: every changed file is in the change map, every commit names a slice, "
            "and the plan is on its first version." if model.history() else
            "No code on this branch yet, and the plan is on its first version.")
    return '<p class="sum"><b>%d thing%s moved from the plan.</b></p>%s' % (
        len(parts), "" if len(parts) == 1 else "s",
        "".join("<h3>%s</h3><ul>%s</ul>" % (title, "".join("<li>%s</li>" % i for i in items)) for title, items in parts))


def _review_html(model):
    out = []
    if model.objections:
        rows = "".join(
            '<tr id="%s"><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                html.escape(re.search(r"O-\d+", r["id"]).group(0)), md(r["id"]), md(r.get("objection", "")),
                md(r.get("disposition", "")) or '<span class="pill warn">needs you</span>',
                md(r.get("reason or owner", "")))
            for r in model.objections)
        out.append("<h3>Plan objections</h3><table><tr><th>ID</th><th>Objection</th><th>Disposition</th>"
                   "<th>Reason or owner</th></tr>%s</table>" % rows)
    for title, head, rows in model.rounds:
        body = "".join(
            '<tr id="%s"><td>%s</td><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>' % (
                html.escape(r.get("id", "")), md(r.get("id", "")), md(r.get("severity", "")),
                html.escape(_clean(r.get("file:line", ""))), md(r.get("failure scenario", "")),
                md(r.get("recommended fix", "")), md(r.get("action", "")), md(r.get("status", "")))
            for r in rows)
        out.append("<h3>%s%s</h3>%s" % (
            html.escape(title), " <small>reviewed at <code>%s</code></small>" % head if head else "",
            "<table><tr><th>ID</th><th>Severity</th><th>Where</th><th>Failure scenario</th><th>Recommended fix</th>"
            "<th>Action</th><th>Status</th></tr>%s</table>" % body if body else "<p class='muted'>No findings.</p>"))
    if model.brief:
        out.append("<h3>Review brief</h3><pre>%s</pre>" % html.escape(model.brief))
    return "".join(out) or "<p class='muted'>No review yet.</p>"


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1c2330;--muted:#667085;--line:#d8dde6;--accent:#2f5fd0;
--ok:#1b7f4b;--warn:#a15c00;--bad:#b42318;--soft:#eef2fb}
@media (prefers-color-scheme:dark){:root{--bg:#12151b;--card:#1b2029;--ink:#e6e9ef;--muted:#98a2b3;
--line:#2e3644;--accent:#8fb0ff;--ok:#5fd39a;--warn:#f0b35a;--bad:#ff8a80;--soft:#232b3a}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:1000px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:36px 0 10px}h3{font-size:15px;margin:18px 0 8px}
h3 span{font-weight:400}
a{color:var(--accent)}small,.muted{color:var(--muted)}
code,pre{font:13px/1.45 ui-monospace,SFMono-Regular,Consolas,monospace}
code{background:var(--soft);padding:1px 4px;border-radius:4px}
pre{background:var(--soft);padding:12px;border-radius:6px;overflow-x:auto;white-space:pre-wrap;margin:8px 0}
.meta{color:var(--muted);margin:0}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px 16px;margin:10px 0}
.card.open{border-left:4px solid var(--warn)}
.card h3{margin:0 0 8px}
.option{display:block;padding:7px 10px;border:1px solid var(--line);border-radius:6px;margin:6px 0}
.option.chosen{border-color:var(--ok)}
.card.open .option{cursor:pointer}.card.open .option:hover{background:var(--soft)}
dl{display:grid;grid-template-columns:max-content 1fr;gap:4px 14px;margin:10px 0 6px}
dt{color:var(--muted)}dd{margin:0}
.pill{display:inline-block;font-size:12px;padding:0 7px;border-radius:10px;border:1px solid currentColor;color:var(--muted)}
.pill.ok,.ok{color:var(--ok)}.pill.warn{color:var(--warn)}.pill.rec{color:var(--accent)}.bad{color:var(--bad)}
input[type=text]{width:100%;padding:7px 9px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--ink);font:inherit}
button{font:inherit;padding:6px 12px;border:1px solid var(--accent);border-radius:6px;background:var(--accent);color:var(--card);cursor:pointer}
.queue{padding-left:22px;margin:8px 0}.queue li{margin:8px 0}
.wide{overflow-x:auto}
table{border-collapse:collapse;width:100%;margin:8px 0;background:var(--card)}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}
th{font-size:13px;color:var(--muted);font-weight:600}
.lenses{display:flex;flex-wrap:wrap;gap:6px 8px;margin:14px 0 0;padding:0;list-style:none}
.lenses a{display:inline-block;padding:2px 10px;border:1px solid var(--line);border-radius:14px;text-decoration:none;background:var(--card)}
.sum{margin:0 0 10px}.warn{color:var(--warn)}.pill.bad{color:var(--bad)}
.id{font:600 13px ui-monospace,SFMono-Regular,Consolas,monospace}
.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:10px}.pair .card{margin:0}
.pair h3{font-size:12px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);margin:0 0 4px}.pair p{margin:0}
.rule h3{font-weight:400}.rule p{margin:0}
.examples{list-style:none;margin:0;padding:0;display:grid;gap:8px}
.ex{border:1px solid var(--line);border-radius:6px;padding:8px 12px;display:grid;
grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:4px 16px}
.ex.pending{border-style:dashed;border-color:var(--warn)}
.then::before{content:"\\2192  ";color:var(--muted)}
.classes{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:8px}
.cls{border:1px solid var(--line);border-radius:6px;padding:8px 10px;background:var(--card);display:grid;gap:2px}
.cls b{font-size:13px}.cls small{line-height:1.35}.cls.na{border-style:dashed}.cls.gap{border:2px dashed var(--bad)}
.card dd .test{margin:2px 0}.sum.bad{color:var(--bad)}
.cover{min-width:760px}.ids{white-space:nowrap}.lvl{width:19%}
.lvl:empty{background:repeating-linear-gradient(135deg,transparent 0 6px,var(--soft) 6px 7px)}
.test{font:12.5px/1.4 ui-monospace,SFMono-Regular,Consolas,monospace;overflow-wrap:anywhere;display:flex;gap:6px;align-items:baseline}
.dot{flex:none;width:9px;height:9px;border-radius:50%;border:1.5px solid var(--muted)}
.dot.exists{background:var(--ok);border-color:var(--ok)}
tr.gap td{border-top:2px dashed var(--bad);border-bottom:2px dashed var(--bad)}
.foot td{color:var(--muted);font-size:13px;font-variant-numeric:tabular-nums}
.legend{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:13px;color:var(--muted);margin:8px 0 0}
.legend span{display:inline-flex;gap:6px;align-items:baseline}
pre.mermaid{background:none;padding:0}
details{margin:8px 0}summary{cursor:pointer}
"""

JS = """
const out = document.getElementById('cmds');
function refresh() {
  const lines = [];
  document.querySelectorAll('[data-decision]').forEach(card => {
    const pick = card.querySelector('input[type=radio]:checked');
    if (!card.dataset.decision || !pick) return;
    const note = card.querySelector('input[type=text]').value.trim();
    lines.push('./devgent answer ' + card.dataset.decision + ' ' + pick.value +
      (note ? " '" + note.replace(/'/g, "'\\\\''") + "'" : ''));
  });
  out.textContent = lines.join('\\n') || 'Pick an option above.';
}
if (out) {
  document.addEventListener('input', refresh);
  document.getElementById('copy').addEventListener('click', e => {
    const done = () => { e.target.textContent = 'Copied'; };
    if (navigator.clipboard) navigator.clipboard.writeText(out.textContent).then(done, () => {});
    else { getSelection().selectAllChildren(out); document.execCommand('copy'); done(); }
  });
}
"""


def _page(title, body, scripts=""):
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            "<title>%s</title><style>%s</style></head><body><main>%s</main>%s</body></html>"
            % (html.escape(title), CSS, "".join(body), scripts))


def render(settings, ticket):
    model = Model(settings, ticket)
    plan, log = model.plan, model.log
    lenses = [("needs-you", "Needs you")]
    if plan.tier != "T0":
        lenses += [("decisions", "Decisions"), ("assumptions", "Assumptions"), ("behaviour", "Behaviour"),
                   ("coverage", "Coverage")] + ([("flow", "Flow")] if model.diagrams else []) + [
                       ("slices", "Slices"), ("drift", "Drift"), ("review", "Review")]
    body = [
        "<h1>%s</h1>" % html.escape(ticket.id),
        '<p class="meta">state <b>%s</b> · tier <b>%s</b> · plan version %s · generated from <code>%s</code></p>'
        % tuple(html.escape(str(v)) for v in (log.state or "unknown", plan.tier, plan.version, ticket.dir)),
        '<ul class="lenses">%s</ul>' % "".join('<li><a href="#%s">%s</a></li>' % lens for lens in lenses),
        '<h2 id="needs-you">Needs you</h2>', _queue_html(model),
    ]
    if model.errors:
        body.append("<details><summary>%d issue%s <code>./devgent check</code> would report</summary><ul>%s</ul></details>" % (
            len(model.errors), "" if len(model.errors) == 1 else "s",
            "".join("<li>%s</li>" % md(e) for e in model.errors)))
    if plan.tier == "T0":
        for name in tk.TASK_NOTE_SECTIONS:
            body.append("<h2>%s</h2><pre>%s</pre>" % (name.capitalize(), html.escape(plan.sections.get(name, ""))))
    else:
        body += [
            '<h2 id="decisions">Decisions</h2>', _decisions_html(model),
            '<h2 id="assumptions">Assumptions: what the plan takes as true without proof</h2>', _assumptions_html(model),
            '<h2 id="behaviour">Behaviour: what the service will do, in examples</h2>', _behaviour_html(model),
            '<h2 id="coverage">Coverage: each scenario and the level that tests it</h2>', _coverage_html(model),
        ]
        if model.diagrams:
            body.append('<h2 id="flow">Flow</h2>')
            body += ['<div class="card wide"><pre class="mermaid">%s</pre></div>' % html.escape(d)
                     for d in model.diagrams]
        body += [
            '<h2 id="slices">Slices: what each delivers and what it changed</h2>',
            '<div class="wide">%s</div>' % _slices_html(model),
            '<h2 id="drift">Drift: what moved from the plan</h2>', _drift_html(model),
            '<h2 id="review">Review</h2>', '<div class="wide">%s</div>' % _review_html(model),
        ]
    mermaid = (
        '<script type="module">import mermaid from "%s";mermaid.initialize({startOnLoad:true,'
        'theme:matchMedia("(prefers-color-scheme: dark)").matches?"dark":"default"});</script>' % MERMAID
    ) if model.diagrams else ""
    return _page(ticket.id, body, "<script>%s</script>%s" % (JS, mermaid))


def render_business(settings, ticket):
    """The part a product owner or business analyst reads: the behaviour, the decisions and the
    open questions. One file with no script and nothing loaded from the network, so it can be
    attached to the tracker ticket; the header says which plan it was made from."""
    model = Model(settings, ticket)
    commit = tk.git(ticket.root, "rev-parse", "--short", "HEAD", check=False) or "no commit"
    body = [
        "<h1>%s</h1>" % html.escape(ticket.id),
        '<p class="meta">for the product owner and business analyst · plan version %s · commit <code>%s</code> · '
        "exported %s</p>" % (html.escape(str(model.plan.version)), html.escape(commit), datetime.date.today().isoformat()),
        '<h2 id="behaviour">What the service will do, in examples</h2>', _behaviour_html(model, business=True),
    ]
    if model.plan.decisions:
        body += ['<h2 id="decisions">Decisions</h2>', _decisions_html(model, business=True)]
    if model.questions:
        keys = ("id", "question", "owner", "blocking", "status")
        body.append('<h2 id="questions">Open questions</h2><div class="wide"><table><tr>%s</tr>%s</table></div>' % (
            "".join("<th>%s</th>" % k.capitalize() for k in keys),
            "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % md(row.get(k, "")) for k in keys) for row in model.questions)))
    return _page("%s for product and business" % ticket.id, body)


_SWITCHED_OFF = re.compile(r"@(Disabled|Ignore)\b")


def diff_facts(root, settings):
    """What the branch's diff says, read from file names and added lines and nothing more: the
    changed files by kind and by tier rule, the test files deleted, and the test files where a
    line switching a test off was added. None where there is no base to compare with or the
    diff cannot be read; whatever calls this goes on without it."""
    base = tk.default_base(root)
    if not base:
        return None
    try:
        changes = [c for c in ci._changes(root, base, "HEAD") if not settings.ticket_of(c[0])]
        tests = [path for path, _, _ in changes if settings.is_test(path)]
        # the test files' own encoding is theirs: read the patch as bytes and never fail on it
        patch = subprocess.run(
            # whatever the user's git is set to show, and only the files where such a line changed
            ["git", "-C", root, "-c", "core.quotePath=false", "diff", "-U0", "--no-renames", "--no-color",
             "--no-ext-diff", "--src-prefix=a/", "--dst-prefix=b/", "-G", "@(Disabled|Ignore)",
             "%s...HEAD" % base, "--", "."],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode("utf-8", "replace") if tests else ""
    except (tk.GitError, OSError, ValueError):
        return None
    facts = {"base": base, "production": 0, "test": len(tests), "other": 0, "rules": {}, "off": [],
             "deleted": sorted(path for path, _, gone in changes if gone and settings.is_test(path))}
    for path, is_new, gone in changes:
        if not settings.is_test(path):
            facts["production" if settings.is_production(path) else "other"] += 1
        elif not gone:
            continue  # as the tier floor has it: changing a test sets no rule off, deleting one does
        for rule in settings.tier_rules:
            # a rule for new files or for a condition CI is told about says nothing about this file
            if (rule.get("new_files_only") and not is_new) or rule.get("when"):
                continue
            if config.matches(path, rule.get("patterns") or []):
                facts["rules"].setdefault(rule.get("name", "?"), []).append(path)
    current, in_hunk = None, False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            current, in_hunk = None, False
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk:  # a file's header; inside a hunk a line starting `+++ ` is content
            if line.startswith(("+++ b/", '+++ "b/')):
                current = line.rstrip("\t")[4:].strip('"')[2:]
        elif (line.startswith("+") and _SWITCHED_OFF.search(line) and current and settings.is_test(current)
              and current not in facts["off"]):
            facts["off"].append(current)
    return facts


def _handoff_markdown(model, cell):
    """The part of the pull request description written for QE, in the order they need it: what
    the developer states, what the plan leaves to a person, the tests the branch removed or
    switched off, the checks a person ran, and last the tests the plan names. Each part names
    its source; a field the developer left out says so."""
    settings, log = model.settings, model.log
    names = lambda paths, limit=6: ", ".join("`%s`" % p for p in paths[:limit]) + (
        " and %d more" % (len(paths) - limit) if len(paths) > limit else "")
    out = ["", "### Testing handoff", "",
           "For QE: what the developer tested, what is left for a person, and how to try the change.",
           "", "**From the developer** (their own words; nobody checks them)", ""]
    for name, label in tk.HANDOFF:
        who, said = log.handoff.get(name, (None, None))
        out.append("- %s: %s" % (label, "%s (%s)" % (cell(said), cell(who)) if said else "**not stated**"))
    left = model.manual_only()
    if left or model.left_for_qe:
        out += ["", "**Left for QE** (the plan gives these no automated test)", ""]
        scenarios = dict((s[0], s[2]) for s in model.scenarios)
        out += ["- %s%s: %s" % (cell(text), " (%s)" % ", ".join([ident] + sorted(scenarios[ident])),
                                "; ".join(cell(w) for w in what))
                for ident, text, what in left if ident in scenarios]
        out += [line for line in model.left_for_qe.splitlines() if line.strip()]
    if model.examples:
        from . import sanity  # here, not at the top: only this part needs it
        out += ["", "**Scenarios tried against the running service** (the kit sent each sample request to the "
                    "service on the developer's machine and compared the answer with the sample)", ""]
        for sid, text, _ in model.scenarios:
            who, result, sha, detail, mark = log.sanity.get(sid) or (None,) * 5
            if who:
                tried = "%s on commit `%s`%s (%s)" % (
                    "passed" if result == "passed" else "**failed**: %s," % cell(detail), sha.rstrip("+"),
                    " plus uncommitted changes" if sha.endswith("+") else "", cell(who))
                if mark and sid in model.examples and mark != sanity.digest(model.examples[sid]):
                    tried += "; **the sample has changed since**, so this says nothing about the one below"
            else:
                tried = "not tried" + ("" if sid in model.examples else ": the plan has no sample for it")
            out.append("- %s %s: %s" % (sid, cell(text), tried))
    if model.examples:
        out += ["", "<details><summary><b>Sample requests and responses</b>, per scenario (from plan.md; the "
                    "tests named below send these)</summary>"]
        for sid, text, _ in model.scenarios:
            if sid in model.examples:
                out += ["", "**%s %s**" % (sid, cell(text)), "",
                        re.sub(r"(?i)<(/?)(details|summary)\b", r"&lt;\1\2", model.examples[sid])]
        missing = [sid for sid, _, _ in model.scenarios if sid not in model.examples]
        out += ["", "No sample in the plan for: %s" % ", ".join(missing)] if missing else []
        out += ["", "</details>"]
    facts = diff_facts(model.ticket.root, settings)
    if facts:
        out += ["", "**What the code change did to the tests** (read from the diff against `%s`)" % facts["base"], "",
                "- Test files deleted: %s" % (names(facts["deleted"]) or "none"),
                "- Tests switched off (`@Disabled` or `@Ignore` added): %s" % (names(facts["off"]) or "none"),
                "- Changed: %d production file%s, %d test file%s, %d other" % (
                    facts["production"], "" if facts["production"] == 1 else "s",
                    facts["test"], "" if facts["test"] == 1 else "s", facts["other"])]
        out += ["- %s: %s" % (rule.replace("-", " ").capitalize(), names(paths))
                for rule, paths in sorted(facts["rules"].items())]
    if model.slices:
        out += ["", "**Test runs the developer saw** (each step's check, run when they accepted the step)", ""]
        for sid, goal, _, _, status in model.slices:
            who, result, sha, command, line = log.checks.get(sid) or (None,) * 5
            if who:
                text = "%s on commit `%s`%s: `%s`, \"%s\" (%s)" % (
                    "passed" if result == "passed" else "**failed**", sha.rstrip("+"),
                    " plus uncommitted changes" if sha.endswith("+") else "", cell(command), cell(line), cell(who))
                if result != "passed" and status == "accepted":
                    text += "; accepted all the same"
            elif not re.search(r"`[^`]+`", model.plan.slice_info.get(sid, {}).get("exit check", "")):
                text = "the plan names no command to run"
            else:
                text = "not run by the developer; the pull request's build is the only run"
            out.append("- %s %s: %s" % (sid, cell(goal), text))
    if model.scenarios:
        out += ["", "<details><summary><b>Tests the plan names</b>, per requirement (from plan.md and the files on "
                    "this branch)</summary>", "",
                "| Requirement | Scenario | Level | Test | Test in code |", "| --- | --- | --- | --- | --- |"]
        for sid, text, covers in model.scenarios:
            tests = [(level, name) for ids, level, name in model.tests if sid in ids] or [("", "")]
            for level, name in tests:
                manual = _level(level) == MANUAL
                out.append("| %s | %s %s | %s | %s | %s |" % (
                    ", ".join(sorted(covers)) or "none", sid, cell(text), cell(level) or "none",
                    cell(name) if manual else "`%s`" % cell(name) if name else "**none named**",
                    "" if not name else "a person checks" if manual else "yes" if model.test_exists(name) else "**not yet**"))
        out += ["", "\"Test in code\" says a file named after the test's class mentions the method. Whether it "
                    "ran and passed is the pull request's build.", "", "</details>"]
    return out


def markdown(settings, ticket):
    """The same facts as the page, as markdown short enough for a pull request description:
    what waits for a human, the decisions, the slices with their reports, the testing handoff
    for QE, and the review."""
    model = Model(settings, ticket)
    plan, log = model.plan, model.log
    # one line of a table or a list: no cell break, and no comment mark that would hide what follows
    cell = lambda text: " ".join((text or "").split()).replace("|", "\\|").replace("<!--", "&lt;!--")
    out = ["## %s: %s, %s" % (ticket.id, plan.tier, log.state or "state unknown"), ""]
    queue = model.queue()
    out.append("### Needs you" if queue else "Nothing is waiting for a human.")
    out += ["- **%s %s**: %s (%s)" % (kind, ident, cell(text), how) for kind, ident, text, how in queue]
    built = plan.tier == "T0" or log.state in ("IN_REVIEW", "APPROVED", "DONE")
    if built:
        out += _handoff_markdown(model, cell)
    if plan.decisions:
        out += ["", "### Decisions"]
        for d in plan.decisions:
            out.append("- **%s** %s" % (d["id"], cell(d["title"])))
            out += ["  - %s: %s" % (letter, cell(text)) for letter, text in d["options"]]
            out.append("  - Recommendation: %s" % (cell(d.get("recommendation")) or "none"))
            out.append("  - Answer: %s" % (cell(d.get("answer")) or "**not answered**"))
    if model.slices:
        out += ["", "### Slices", "", "| Slice | Goal | Status | Implementer's report |", "| --- | --- | --- | --- |"]
        out += ["| %s | %s | %s | %s |" % (sid, cell(goal), status, cell(log.reports.get(sid)))
                for sid, goal, _, _, status in model.slices]
    for gate, text in sorted(log.overrides.items()):
        out.append("\n**Override** `%s` by %s" % (gate, text))
    if not built:
        out += _handoff_markdown(model, cell)
    for title, head, rows in model.rounds[-1:]:
        out += ["", "### Review: %s%s" % (title.lower(), ", reviewed at `%s`" % head if head else "")]
        rows = [r for r in rows if r.get("id")]
        if rows:
            out += ["", "| ID | Severity | Where | Failure scenario | Action | Status |",
                    "| --- | --- | --- | --- | --- | --- |"]
            out += ["| %s |" % " | ".join(cell(r.get(k)) for k in
                                           ("id", "severity", "file:line", "failure scenario", "action", "status"))
                    for r in rows]
        else:
            out.append("No findings.")
    if model.brief:
        out += ["", "### Review brief", "", model.brief]
    if model.errors:
        out += ["", "### Not ready yet"] + ["- %s" % e for e in model.errors]
    return "\n".join(out) + "\n"


def run(root, open_browser=False, as_markdown=False, business=False):
    settings = config.load_settings(root)
    ticket = tk.resolve_ticket(root, settings)
    if ticket is None or ticket.plan() is None:
        print("no active ticket with a plan.md on this branch")
        return 1
    if as_markdown:
        print(markdown(settings, ticket), end="")
        return 0
    if business and ticket.plan().tier == "T0":
        print("a T0 task note has no behaviour to export: `./devgent view` shows the note")
        return 1
    folder = os.path.join(tk.state_dir(root), "view")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, ticket.id + ("-business.html" if business else ".html"))
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render_business(settings, ticket) if business else render(settings, ticket))
    print(path)
    if open_browser:
        webbrowser.open("file://" + path)
    return 0
