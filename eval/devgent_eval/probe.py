"""Reads a ticket's standing with the kit installed in the case repository.

The harness runs this file with PYTHONPATH set to the case repository's own `.github/hooks`,
so the plan, log and review are parsed by the kit version under test, not by the harness.
It prints one JSON object.

  probe.py info <root>               folders the kit uses in this repository
  probe.py state <root> <ticket>     where the ticket stands
  probe.py approve <root> <ticket>   record plan approval for the committed plan.md
"""
import json
import os
import re
import sys
import time

from devgent import config, ticket as tk


def _settings(root):
    """The settings as the kit under test applies them (a kit from before `load_settings` existed
    reads the working tree's)."""
    return getattr(tk, "load_settings", config.load_settings)(root)


def _clean(value):
    return (value or "").strip().strip("*_`").strip()


def _slice_of(plan, path):
    for slice_id in sorted(plan.slices):
        if config.matches(path, plan.slices[slice_id]):
            return slice_id
    return sorted(plan.slices)[-1] if plan.slices else None


def state(root, ticket_id):
    settings = _settings(root)
    ticket = tk.Ticket(root, settings, ticket_id)
    plan, log, review = ticket.plan(), ticket.log(), ticket.read("review.md")
    out = {"dir": ticket.dir, "state": log.state, "plan": plan is not None, "tier": plan and plan.tier,
           "plan_errors": [], "review_errors": [], "decisions": [], "objections": [], "slices": [],
           "approved": False, "rounds": 0, "findings": [], "blocking": [], "challenged": False}
    if plan is None:
        return out
    errors = tk.check_front_matter(plan, ticket_id) + tk.check_plan_structure(plan)
    # what only a person can clear is kept apart from what the architect can fix
    out["blocking"] = [e for e in errors if e.startswith("Open question")]
    out["plan_errors"] = [e for e in errors if e not in out["blocking"] and "approver's answer" not in e]
    if plan.tier == "T0":
        out["approved"] = True
        return out
    out["review_errors"] = [e for e in tk.check_review_structure(review, settings)
                            if not re.match(r"Objection O-\d+ needs a disposition", e)]
    objections = tk.sections(tk.strip_comments(review or "")).get("plan objections")
    out["challenged"] = bool(objections is not None and (
        re.search(r"\bO-\d+", objections) or re.search(r"\bno objections\b", objections, flags=re.I)))
    for d in plan.decisions:
        out["decisions"].append({"id": d["id"], "title": d.get("title", ""),
                                 "options": [letter for letter, _ in d["options"]],
                                 "recommendation": d.get("recommendation", ""),
                                 "answer": "" if tk._blank(d.get("answer", "")) else d["answer"]})
    sec = tk.sections(tk.strip_comments(review or ""))
    for row in tk.table_rows(sec.get("plan objections", "")):
        found = re.search(r"O-\d+", row.get("id", ""))
        if found:
            out["objections"].append({"id": found.group(0), "text": row.get("objection", ""),
                                      "disposition": _clean(row.get("disposition")).lower()})
    out["slices"] = [{"id": s, "status": log.slice_status.get(s, "not started")} for s in sorted(plan.slices)]
    # the harness is the approver, and nothing here may ask GitHub: the driver's agreement where
    # the settings say the driver approves, else the approval cache only
    if settings.plan_approver == "driver":
        out["approved"] = tk.driver_agreement(root, ticket)[0]
    else:
        out["approved"] = tk.plan_approval(root, ticket, fetch=lambda _root: ([], None))[0]
    rounds = tk.review_rounds(review)
    out["rounds"] = len(rounds)
    for row in (rounds[-1][2] if rounds else []):
        found = re.search(r"[A-Za-z]+-\d+", row.get("id", ""))
        if not found:
            continue
        status = _clean(row.get("status")).lower()
        path = _clean(row.get("file:line")).split(":")[0]
        out["findings"].append({
            "id": found.group(0), "severity": _clean(row.get("severity")).lower(),
            "action": _clean(row.get("action")).lower(), "status": status,
            "open": not (status.startswith("fixed") or bool(re.match(r"won'?t fix", status))),
            "scenario": row.get("failure scenario", ""), "slice": _slice_of(plan, path)})
    return out


def approve(root, ticket_id):
    """What the approval does for the hook and `status`, by whoever the case's settings say
    approves. A second person: the approval cache names the committed plan.md, as a GitHub
    approving review would. The driver: the `agreed plan` entry `./devgent agree` writes, naming
    the plan.md on disk. Either way any later edit to the plan cancels it, as in production."""
    settings = _settings(root)
    ticket = tk.Ticket(root, settings, ticket_id)
    blob = tk.git(root, "rev-parse", "--verify", "--quiet", "HEAD:" + ticket.rel("plan.md"), check=False)
    if not blob or tk.git(root, "status", "--porcelain", "--", ticket.rel("plan.md"), check=False):
        return {"approved": False, "reason": "plan.md is not committed"}
    if settings.plan_approver == "driver":
        plan = ticket.plan()
        ticket.append_log("agreed plan by eval harness [plan v%s %s]"
                          % (plan.version if plan else "?", tk.plan_digest(root, ticket)))
        return {"approved": tk.driver_agreement(root, ticket)[0]}
    # a time in the future: the cache normally lasts ten minutes, a run lasts longer
    with open(os.path.join(tk.state_dir(root), "approval-%s.json" % ticket_id), "w") as fh:
        json.dump({"blob": blob, "ts": time.time() + 30 * 86400}, fh)
    return {"approved": True}


def info(root):
    settings = _settings(root)
    return {"artifact_root": settings.artifact_root, "scratch": settings.scratch_dir,
            "audit": os.path.join(tk.state_dir(root), "audit.jsonl")}


if __name__ == "__main__":
    action, args = sys.argv[1], sys.argv[2:]
    print(json.dumps({"info": info, "state": state, "approve": approve}[action](*args)))
