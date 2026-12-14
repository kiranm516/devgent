"""`devgent share`: how much of the changed code came from commits an agent wrote.

A commit counts as an agent's when it carries the trailer set in `ai_share.trailer`.
Lines are counted per commit, from the pull request's own commits, so the figure
survives a squash merge, which keeps none of the trailers on the default branch.
"""
import json
import subprocess

from . import ci, ticket as tk

KINDS = ("production", "tests")


class ShareError(Exception):
    pass


def is_ai(root, settings, sha):
    key, value = settings.ai_trailer
    found = tk.git(root, "log", "-1", "--format=%%(trailers:key=%s,valueonly)" % key, sha)
    return any(line.strip().lower() == value.lower() for line in found.splitlines())


def count(root, settings, shas):
    """{"production": [agent_lines, all_lines], "tests": [...], "commits": [agent, all]}.
    Lines are added plus deleted. Files that are neither production nor test code
    (the ticket folder, docs, build files) are left out, and so are commits that
    change none."""
    totals = {"production": [0, 0], "tests": [0, 0], "commits": [0, 0]}
    for sha in shas:
        lines = {kind: 0 for kind in KINDS}
        try:
            stats = ci._commit_stats(root, sha)
        except tk.GitError:  # a merge commit on a git older than 2.36, which cannot show what the merge changed
            continue
        for path, changed in stats:
            if settings.is_test(path):
                lines["tests"] += changed
            elif settings.is_production(path):
                lines["production"] += changed
        if not any(lines.values()):
            continue
        agent = is_ai(root, settings, sha)
        totals["commits"][0] += agent
        totals["commits"][1] += 1
        for kind in KINDS:
            totals[kind][0] += lines[kind] if agent else 0
            totals[kind][1] += lines[kind]
    return totals


def branch(root, settings, base, head="HEAD"):
    return count(root, settings, tk.git(root, "rev-list", "--reverse", "%s..%s" % (base, head)).split())


def _gh(root, argv):
    try:
        proc = subprocess.run(["gh"] + argv, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              encoding="utf-8", errors="replace", timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ShareError("cannot run gh: %s" % exc)
    if proc.returncode != 0:
        raise ShareError("gh %s failed: %s" % (" ".join(argv[:2]), proc.stderr.strip()))
    return proc.stdout


def _default_branch(root):
    ref = tk.default_base(root)
    name = tk.git(root, "rev-parse", "--abbrev-ref", ref, check=False) if ref else ""
    return name.split("/", 1)[-1] if name.startswith("origin/") else name


def merged(root, settings, since, limit=500, gh=_gh):
    """(totals, pull requests counted, notes) over the pull requests merged into the default
    branch on or after `since` (YYYY-MM-DD). A pull request's commits are those its head has
    and the default branch did not have just before the merge, so squash and merge-commit
    merges both work; they are fetched when the merge left them out of the local history."""
    branch = _default_branch(root)
    argv = ["pr", "list", "--state", "merged", "--search", "merged:>=%s" % since, "--limit", str(limit),
            "--json", "number,headRefOid,mergeCommit"] + (["--base", branch] if branch else [])
    pulls = json.loads(gh(root, argv))
    have = lambda sha: bool(tk.git(root, "cat-file", "-t", sha, check=False))
    shas, skipped = [], []
    for pull in pulls:
        head, merge = pull["headRefOid"], (pull.get("mergeCommit") or {}).get("oid")
        try:
            if not merge:
                raise tk.GitError("no merge commit")
            if not have(head):
                tk.git(root, "fetch", "--quiet", "origin", "refs/pull/%d/head" % pull["number"])
            if not have(merge):
                tk.git(root, "fetch", "--quiet", "origin", branch or "HEAD")
            mine = tk.git(root, "rev-list", "--reverse", head, "^%s^" % merge).split()
        except tk.GitError:
            skipped.append("#%d" % pull["number"])
            continue
        shas += [sha for sha in mine if sha not in shas]
    notes = []
    if skipped:
        notes.append("not counted (no merge commit, or their commits could not be fetched from `origin`): %s"
                     % ", ".join(skipped))
    if len(pulls) >= limit:
        notes.append("the list stopped at %d pull requests and there may be more; use a later --since" % limit)
    return count(root, settings, shas), len(pulls) - len(skipped), notes


def rows(totals):
    out = []
    for kind in KINDS:
        agent, total = totals[kind]
        out.append((kind, agent, total, "%d%%" % round(100.0 * agent / total) if total else "-"))
    return out


def text(totals, title, settings):
    out = ["%s (trailer `%s: %s`)" % ((title,) + settings.ai_trailer),
           "%-12s %12s %10s %7s" % ("", "agent lines", "all lines", "share")]
    out += ["%-12s %12d %10d %7s" % row for row in rows(totals)]
    out.append("%-12s %12d %10d" % (("commits",) + tuple(totals["commits"])))
    out.append("Lines are added plus deleted, per commit. Only production and test code is counted.")
    return "\n".join(out)


def markdown(totals, settings):
    out = ["### Agent share", "", "| | Agent lines | All lines | Share |", "| --- | --- | --- | --- |"]
    out += ["| %s | %d | %d | %s |" % row for row in rows(totals)]
    out.append("\n%d of %d commits carry `%s: %s`.\n" % (tuple(totals["commits"]) + settings.ai_trailer))
    return "\n".join(out)
