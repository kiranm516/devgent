"""`devgent context`: how much text the agents are handed before any work starts.

It measures files, not requests: the instructions sent with every request, each
agent's own file, and what is loaded only when used. The estimate is characters / 4,
good for comparing before and after, not for billing. `--base <ref>` computes the
same numbers at another commit, so the "before" is whatever git already holds.
"""
import os
import re
import subprocess

from . import onboard, ticket as tk

FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)^---\r?$", re.S | re.M)
EVERYWHERE = ("**", "**/*", "*")  # an instructions file with this applyTo goes with every request
SKILLS = "skill descriptions"


def tokens(chars):
    return (chars + 3) // 4


def _reader(root, ref=None):
    """(read(path) -> text or None, listing(folder) -> [paths]) for the working tree, or for `ref`."""
    if ref is None:
        def read(path):
            try:
                with open(os.path.join(root, path), encoding="utf-8", errors="replace") as fh:
                    return fh.read()
            except OSError:
                return None

        def listing(folder):
            out = []
            for base, _, files in os.walk(os.path.join(root, folder)):
                out += [os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/") for name in files]
            return sorted(out)
    else:
        def read(path):
            # the file exactly as committed: no stripping, and decoded as the working tree's is
            proc = subprocess.run(["git", "-C", root, "show", "%s:%s" % (ref, path)],
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            if proc.returncode != 0:
                return None
            return proc.stdout.decode("utf-8", "replace").replace("\r\n", "\n")

        def listing(folder):
            return (tk.git(root, "ls-tree", "-r", "--name-only", ref, "--", folder, check=False) or "").splitlines()
    return read, listing


def _front(text):
    """The simple `key: value` lines of a file's front matter, and the length of the block."""
    found = FRONT_MATTER.match(text)
    if not found:
        return {}, 0
    out, key = {}, None
    for line in found.group(1).splitlines():
        top = re.match(r"([A-Za-z][\w-]*):[ \t]*(.*?)[ \t]*$", line)
        if top:
            key, value = top.group(1), top.group(2)
            out[key] = "" if value in (">", "|", ">-", "|-") else value.strip("\"'")
        elif key and line.strip():  # a folded value or a list item, continued on the next lines
            item = line.strip()
            item = item[1:].strip() if item.startswith("-") else item
            out[key] = (out[key] + ("," if line.strip().startswith("-") else " ") + item.strip("\"'")).strip(", ")
    return out, found.end()


def measure(read, listing):
    """Characters of static context, as
    {"always": [(label, chars, note)], "roles": {name: chars}, "on_demand": [...], "prompts": [(path, chars)]}."""
    always, on_demand, roles = [], [], {}
    for path in ("AGENTS.md", onboard.CONVENTIONS):
        text = read(path)
        if text:
            always.append((path, len(text), ""))
    for path in listing(".github/instructions"):
        if path.endswith(".instructions.md"):
            text = read(path) or ""
            globs = [g.strip() for g in _front(text)[0].get("applyTo", "").split(",") if g.strip()]
            every = any(g in EVERYWHERE for g in globs)
            (always if every else on_demand).append((path, len(text), "applyTo: %s" % (", ".join(globs) or "(none)")))
    described = count = 0
    for path in listing(".github/skills"):
        if path.endswith("/SKILL.md"):
            text = read(path) or ""
            front, end = _front(text)
            described += len(front.get("name", "")) + len(front.get("description", ""))
            count += 1
            on_demand.append((path, len(text[end:].lstrip("\r\n")), "skill body"))
    if count:
        always.append(("%s (%d)" % (SKILLS, count), described, ""))
    for path in listing(".github/agents"):
        if path.endswith(".agent.md"):
            roles[os.path.basename(path)[:-len(".agent.md")]] = len(read(path) or "")
    prompts = [(path, len(read(path) or "")) for path in listing(".github/prompts") if path.endswith(".prompt.md")]
    return {"always": always, "roles": roles, "on_demand": on_demand, "prompts": prompts}


def _key(label):
    return SKILLS if label.startswith(SKILLS) else label


def report(root, base=None):
    if base and not tk.git(root, "rev-parse", "--verify", "--quiet", base + "^{commit}", check=False):
        raise SystemExit("unknown ref: %s" % base)
    now = measure(*_reader(root))
    before = measure(*_reader(root, base)) if base else None
    old = {_key(label): chars for label, chars, _ in before["always"]} if before else {}
    total = sum(chars for _, chars, _ in now["always"])
    old_total = sum(old.values())

    def row(label, chars, was, note=""):
        line = "  %-46s %7d %8d" % (label, chars, tokens(chars))
        if before is not None:
            line += " %12d %+8d" % (tokens(was), tokens(chars) - tokens(was))
        return (line + ("   " + note if note else "")).rstrip()

    print("Static context per session (estimate: characters / 4; not billed tokens)\n")
    print("%-48s %7s %8s%s" % ("Every request", "chars", "~tokens",
                               " %12s %8s" % ("at base", "change") if base else ""))
    for label, chars, note in now["always"]:
        print(row(label, chars, old.pop(_key(label), 0), note))
    for label, was in sorted(old.items()):  # gone since the base
        print(row(label + " (removed)", 0, was))
    line = row("total", total, old_total)
    if base and old_total:
        line += "  (%+d%%)" % round(100.0 * (total - old_total) / old_total)
    print(line)

    if now["roles"]:
        print("\nPer role, ~tokens (every request + the agent's own file)")
        was = before["roles"] if before else {}
        for name, chars in sorted(now["roles"].items(), key=lambda item: item[1]):
            extra = "   (at base: %d)" % tokens(old_total + was[name]) if name in was else ""
            print("  %-14s %6d%s" % (name, tokens(total + chars), extra))

    print("\nLoaded when used (not in the totals), ~tokens")
    for label, chars, note in sorted(now["on_demand"], key=lambda item: -item[1])[:12]:
        print("  %-46s %8d   %s" % (label, tokens(chars), note))
    if now["prompts"]:
        largest = max(now["prompts"], key=lambda item: item[1])
        print("  prompt files: %d, ~%d tokens in all; largest ~%d (%s)"
              % (len(now["prompts"]), tokens(sum(c for _, c in now["prompts"])), tokens(largest[1]), largest[0]))

    if base:
        print("\nbase: %s" % base)
    if total:
        label, chars, _ = max(now["always"], key=lambda item: item[1])
        print("\nLargest every-request item: %s, %d%% of the total.%s"
              % (label, round(100.0 * chars / total),
                 " `./devgent onboard --report` lists its sections." if label == onboard.CONVENTIONS else ""))
    print("This counts files, not requests: source files read, build output and the conversation are "
          "not in it. By GitHub's documentation a Copilot CLI subagent receives AGENTS.md and the "
          "conventions only when its agent file sets `include-custom-instructions: true`.")
    return 0
