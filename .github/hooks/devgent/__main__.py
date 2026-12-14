"""devgent: the agent workflow's command line. Run it as ./devgent from the repository root.

Run `./devgent` alone for where you are and the commands by task, `./devgent help <command>`
for one command with examples. Every ticket command takes `-t <ticket-id>` to act on a ticket
in another worktree without leaving this folder.

Every day
  status                         where the ticket stands and what to do next
  tickets                        every ticket checked out in a worktree: state, progress, folder
  stats [--all] [--since DATE] [--csv]
                                 how long the ticket took, phase by phase; --all: every ticket
  go [<ticket-id>] [--print]     carry the ticket forward until a person is needed: run each step
                                 that is due and start the agent whose turn it is, in its own session
  next                           run the step that is due (submit, start the next slice, ready),
                                 or say whose turn it is
  start <ticket-id> --paths FILE...  create the ticket's worktree, branch and folder at the tier the
                                 path rules set for those files (--tier T1 names it or raises it;
                                 --here: this checkout). Joining a ticket that exists needs neither
      start <ticket-id> --idea   an idea ticket: agree to an approach and slices, build, and write
                                 the full plan before review
  add <file> --as KIND           hand the ticket's agents a reference: a spec (a contract to build
                                 against), a ticket (a related one; a bare id lists it to fetch),
                                 a design (your thoughts on the approach) or a note. `-` reads
                                 pasted text; -t names a ticket that is not started yet; with
                                 nothing to add it lists them
  guide [brief|full|off]         how much the agents explain and how they ask, for you alone:
                                 brief batches the questions with a recommended answer each,
                                 full spells out the reasons and the next command. No gate reads it
  agree                          the driver agrees to the plan, so building can start: to the idea
                                 plan in idea mode, and to the full plan where the driver approves
                                 plans (`approval.plan: driver`), after answering what is open
  submit                         commit the ticket folder, run the gates, push and open the pull
                                 request (a draft for T1 and T2); asks before anything is sent
  approve                        the approver: answer the decisions, dispose the objections, commit,
                                 push and approve the pull request; asks before anything is sent
  ready                          run the gates, push, and mark the pull request ready for review
  tier [--paths FILE...]         tier floor the path rules set for this branch, or for the files named
  slice start|review|accept S-01 move a slice forward (one at a time)
      review S-01 -m "<report>"  hand a committed slice over, with the implementer's one-line report
      accept S-01                at a terminal it first offers to run the slice's exit check
                                 (Enter skips it)
      start S-01 --reopen "F-01" reopen an accepted slice for a fix round (human only)
  state <STATE> [reason]         set the ticket's state
  check                          run the pull request gates locally, on what is committed
  view [--open|--md|--business]  the ticket page: needs you, assumptions, behaviour, coverage, slices, drift
                                 (--md: a summary for the pull request, `gh pr edit --body-file -`)
  samples [--print]              start the architect on the samples the plan lacks: one request and
                                 expected response per endpoint scenario, written into plan.md
  sanity [SC-01 ...]             send each scenario's sample request from the plan to the service on
                                 this machine and compare the answer with the sample response;
                                 `sanity.start` in the settings starts and stops the service.
                                 --var token=... fills a {{token}}; --record (the driver) writes
                                 the result into log.md for the pull request, as `ready` offers to
  handoff [<field> "<text>"]     tell QE what the kit cannot know, before `ready`: alone it asks
                                 four questions (what was not tested, where it could break, how
                                 to try it, what you checked by hand); with a field (not-tested,
                                 risk, exercise, verified) it records that one
  answer D-01 A [note]           write the approver's answer to a decision into plan.md
  dispose O-01 accepted|rejected|deferred [reason or owner]
                                 write the approver's disposition of a plan objection into review.md
  override <gate> <reason>       record a human override of one gate (slice-size:S-03 for one slice)
  share [--since 2026-12-01]     how much of the changed code agents wrote: this branch, or every
                                 pull request merged since a date

Investigate a reported issue from logs (no code change)
  investigate [<id>] [--title "<what was reported>"]
                                 make a folder for the logs and the report, excluded from git;
                                 without an id it makes one, e.g. inv-20261130-payment-timeout
  investigate --list             every investigation: id, status, bug number, title
  logs digest [--around T --window 15m | --from T --to T] [--id ID]
                                 summarize the downloaded logs into digest.md, redacted
  logs show f2:1534 [--context 3]  print records in full (redacted), by the digest's references
  logs grep <regex> [--level ERROR]  find records; prints references
  logs trace <id>                every record of one request, by correlation id or trace id
      (every logs command takes --in <id>; the default is the most recent investigation)

Setup
  onboard                        open onboarding for the onboarder agent: back up your conventions
                                 file, compare it with the kit's template and measure it
      --report                   only print the comparison (what the agent runs)
      --done                     close onboarding: setup files need a ticket again
  doctor                         find problems with this repository's setup
  models                         write the `models` setting into the agent files
  additions                      write this repository's additions to the kit's agents
                                 (.github/agent-additions/<agent>.md) into the agent files
  preset [solo|small-team|reviewed]  show the presets, or write one into .github/devgent.yml: who
                                 approves a plan, and whether CI and guardrail files need a second person
  context [--base <ref>]         how much instruction text every request carries, per agent;
                                 --base compares with another commit (before and after)
  update [--ref v1.2.0]          update the kit in this repository, optionally pinned to a tag
  install <target-repo>          install the kit into another repository
  version                        installed kit version
  completion                     bash completion: eval "$(./devgent completion)"
"""
import argparse
import difflib
import os
import re
import subprocess
import sys

from . import ci, config, context, doctor, flow, hook, install, logs, onboard, refs, share, stats, ticket as tk, view

# The commands by task: (name, what it does, examples). `./devgent` alone prints the first two
# columns; `./devgent help <command>` and `<command> --help` print all three.
COMMANDS = (
    ("Work a ticket", (
        ("start", "create the ticket's worktree, branch and folder, or join a ticket that exists",
         ["start ABC-123 --paths src/main/java/app/OrderService.java", "start ABC-123 --tier T1",
          "start ABC-123    # join a ticket a colleague started",
          "start IDEA-export --idea    # ideate, agree, build; the full plan comes before review"]),
        ("add", "hand the ticket's agents a reference: an API spec, a related ticket, design thoughts, notes",
         ["add ../specs/payments-api.yml --as spec --note \"v3, from the payments team\"",
          "add ORD-100 --as ticket    # a related ticket, for an agent to fetch",
          "add - --as design --name approach -t ORD-142    # paste text; the ticket is not started yet",
          "add    # list them", "add --remove payments-api.yml"]),
        ("guide", "how much the agents explain and how they ask, for you alone (no gate reads it)",
         ["guide", "guide brief    # fewer questions, batched, each with a recommended answer",
          "guide full     # the reasons and the next command spelled out", "guide off"]),
        ("agree", "agree to the plan so the first slice can start: the idea plan in idea mode, the full plan "
                  "where the driver approves plans (`approval.plan: driver`)", ["agree"]),
        ("go", "carry the ticket forward: run each step that is due and start the agent whose turn it is",
         ["go", "go ABC-123    # no ticket yet: starts the scout on triage", "go --print    # show the agent command, run nothing"]),
        ("next", "run the step that is due (submit, start the next slice, ready), or say whose turn it is",
         ["next", "next -t ABC-123"]),
        ("submit", "commit the ticket folder, run the gates, push and open the pull request", ["submit"]),
        ("slice", "move a slice forward: start, review (the implementer), accept (after you read it)",
         ["slice accept S-01", 'slice review S-01 -m "<report>"', 'slice start S-01 --reopen "F-01"']),
        ("samples", "start the architect on the sample requests and responses the plan lacks",
         ["samples", "samples --print    # show the architect's task, run nothing"]),
        ("sanity", "send the plan's sample requests to the service on this machine and compare the answers",
         ["sanity", "sanity SC-01 SC-03", "sanity --var token=$TOKEN", "sanity --record"]),
        ("handoff", "tell QE what was not tested, where it could break and how to try the change (asks, at a terminal)",
         ["handoff", 'handoff not-tested "concurrent updates: no test, needs two instances"',
          'handoff exercise "flag orders.validate on; POST /orders without customerId gives 400"']),
        ("ready", "run the gates, push and mark the pull request ready for the diff review", ["ready"]),
        ("state", "set the ticket's state by hand", ['state BLOCKED "waiting on Q-01, owner Ana"', "state DONE"]),
        ("override", "record a human override of one gate", ['override tier-floor "comment-only migration"',
                                                             'override slice-size:S-03 "generated code"']),
    )),
    ("See where things stand", (
        ("status", "this ticket: state, tier, approval, slices, and the next step", ["status", "status -t ABC-123"]),
        ("tickets", "every ticket checked out in a worktree, and how to resume it", ["tickets"]),
        ("stats", "how long the ticket took, phase by phase", ["stats", "stats --all", "stats --since 2026-12-01", "stats --csv > tickets.csv"]),
        ("view", "the ticket as one page: decisions, behaviour, coverage, slices, review",
         ["view --open", "view --business", "view --md"]),
        ("check", "run the pull request gates locally, on what is committed (on the files on disk with `record.commit: false`)", ["check", "check --ready"]),
        ("tier", "the tier the path rules set for this branch, or for the files named",
         ["tier", "tier --paths src/main/resources/db/migration/V7__add.sql"]),
        ("share", "how much of the changed code agents wrote", ["share", "share --since 2026-12-01"]),
    )),
    ("Approve a plan", (
        ("approve", "answer the decisions, dispose the objections, commit, push and approve", ["approve"]),
        ("answer", "write the answer to one decision into plan.md", ['answer D-01 A "product owner, ORD-142"']),
        ("dispose", "write the disposition of one plan objection into review.md",
         ["dispose O-01 accepted", 'dispose O-02 rejected "out of scope"', "dispose O-03 deferred Ana"]),
    )),
    ("Investigate a reported issue", (
        ("investigate", "make a folder for the logs and the report of one issue",
         ['investigate --title "payment timeout at checkout"', "investigate BUG-42", "investigate --list"]),
        ("logs", "digest, show, grep or trace the downloaded logs, redacted",
         ["logs digest --around 2026-11-30T14:05+05:30", "logs show f2:1534 --context 3", "logs trace <id>"]),
    )),
    ("Set up and maintain", (
        ("doctor", "find problems with this repository's setup", ["doctor", "doctor --offline"]),
        ("onboard", "open onboarding for the onboarder agent", ["onboard", "onboard --report", "onboard --done"]),
        ("update", "update the kit in this repository", ["update", "update --ref v1.2.0"]),
        ("install", "install the kit into another repository", ["install ../orders"]),
        ("models", "write the `models` setting into the agent files", ["models"]),
        ("additions", "write this repository's additions to the kit's agents into the agent files", ["additions"]),
        ("preset", "show the presets, or write one into the settings: who approves a plan",
         ["preset", "preset solo", "preset small-team", "preset reviewed"]),
        ("context", "how much instruction text every request carries, per agent", ["context", "context --base main"]),
        ("completion", "print bash completion for the commands", ['eval "$(./devgent completion)"']),
        ("version", "installed kit version", ["version"]),
    )),
)
# commands that act on one ticket and so take `-t <ticket-id>`
TICKET_COMMANDS = ("status", "go", "next", "submit", "approve", "agree", "ready", "slice", "state", "override", "stats", "view",
                   "check", "tier", "share", "answer", "dispose", "handoff", "sanity", "samples")


def _parser():
    parser = argparse.ArgumentParser(prog="devgent", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", metavar="command")
    sub.required = True
    sub.add_parser("status")
    sub.add_parser("tickets", aliases=["ls"])
    p = sub.add_parser("stats")
    p.add_argument("--all", action="store_true", help="every ticket in this checkout and in the other worktrees")
    p.add_argument("--since", metavar="DATE", help="every ticket started on or after YYYY-MM-DD")
    p.add_argument("--csv", action="store_true", help="every ticket as CSV, durations in minutes")
    p = sub.add_parser("go")
    p.add_argument("triage", nargs="?", metavar="TICKET", help="a ticket that has no folder yet: start its triage")
    p.add_argument("--print", dest="show_only", action="store_true",
                   help="print the command that would start the agent, and run nothing")
    p = sub.add_parser("help")
    p.add_argument("topic", nargs="?", help="a command")
    sub.add_parser("completion")
    p = sub.add_parser("start", aliases=["new"])
    p.add_argument("ticket")
    p.add_argument("--tier", choices=config.TIERS,
                   help="the ticket's tier; with --paths, taken only when it is above the path floor")
    p.add_argument("--paths", nargs="+", metavar="FILE",
                   help="files the ticket is expected to change: the tier is the path floor for them")
    p.add_argument("--idea", action="store_true",
                   help="idea mode: agree to an approach and slices (`./devgent agree`), build them, and "
                        "write and approve the full plan before review")
    p.add_argument("--here", action="store_true",
                   help="switch this checkout to the new branch instead of creating a worktree")
    p.add_argument("--path", help="folder for the ticket's worktree (default: next to the main checkout, "
                                  "see `worktrees.dir` in .github/devgent.yml)")
    for name in ("check", "ci", "tier"):
        p = sub.add_parser(name)
        p.add_argument("--base", help="ref to compare with (default: the default branch)")
        p.add_argument("--head", default="HEAD")
        p.add_argument("--breaking-api-change", action="store_true")
        p.add_argument("--ready", action="store_true",
                       help="the pull request is not a draft: require the diff review whatever the state")
        if name == "tier":
            p.add_argument("--paths", nargs="+", metavar="FILE",
                           help="files a ticket is expected to change: the floor for them, before any work exists")
    p = sub.add_parser("slice")
    p.add_argument("action", choices=["start", "review", "accept"])
    p.add_argument("slice")
    p.add_argument("-m", "--message", help="with review: the implementer's one-line report, written to log.md")
    p.add_argument("--reopen", metavar="FINDINGS",
                   help="with start: reopen an accepted slice for a fix round, naming the findings")
    p = sub.add_parser("state")
    p.add_argument("state")
    p.add_argument("reason", nargs="*")
    p = sub.add_parser("view")
    p.add_argument("--open", action="store_true", help="open the page in the default browser")
    kind = p.add_mutually_exclusive_group()
    kind.add_argument("--md", action="store_true",
                      help="print a markdown summary instead: what needs a human, decisions, slices, the testing "
                           "handoff for QE, review brief")
    kind.add_argument("--business", action="store_true",
                      help="write the page for a product owner or business analyst instead: behaviour, decisions "
                           "and open questions in one file to attach to the tracker ticket")
    p = sub.add_parser("answer")
    p.add_argument("decision")
    p.add_argument("answer", nargs="+")
    p = sub.add_parser("samples")
    p.add_argument("--print", action="store_true", dest="show", help="show the architect's task and run nothing")
    p = sub.add_parser("sanity")
    p.add_argument("scenarios", nargs="*", metavar="SC-nn", help="only these scenarios (default: every one with a sample)")
    p.add_argument("--var", action="append", metavar="NAME=VALUE",
                   help="the value of a {{name}} in a sample; DEVGENT_SANITY_<NAME> in the environment does the same")
    p.add_argument("--record", action="store_true",
                   help="write the result into log.md, for the pull request (the driver; agents cannot)")
    p = sub.add_parser("handoff")
    p.add_argument("field", nargs="?")
    p.add_argument("text", nargs="*")
    p = sub.add_parser("dispose")
    p.add_argument("objection")
    p.add_argument("disposition")
    p.add_argument("note", nargs="*")
    for name in ("next", "submit", "approve", "agree", "ready"):
        sub.add_parser(name)
    p = sub.add_parser("override")
    p.add_argument("gate")
    p.add_argument("reason", nargs="+")
    p = sub.add_parser("share")
    p.add_argument("--since", metavar="DATE", help="count every pull request merged on or after YYYY-MM-DD "
                                                   "(asks GitHub; default: this branch's commits)")
    p.add_argument("--base", help="ref to compare with (default: the default branch)")
    p.add_argument("--head", default="HEAD")
    sub.add_parser("models")
    sub.add_parser("additions")
    p = sub.add_parser("preset")
    p.add_argument("name", nargs="?", choices=sorted(install.PRESETS))
    p = sub.add_parser("guide")
    p.add_argument("level", nargs="?", choices=sorted(flow.GUIDES) + ["off"])
    p = sub.add_parser("add")
    p.add_argument("source", nargs="?", help="a file, `-` for text you paste, or a related ticket's id")
    p.add_argument("--as", dest="kind", choices=refs.KINDS,
                   help="spec: a contract to build against. ticket: a related ticket. design: your thoughts on "
                        "the approach. note: anything else. Guessed from the name when left out")
    p.add_argument("--name", help="the file name to keep it under (needed for pasted text)")
    p.add_argument("--note", default="", help="a few words for the agents: the version, who it is from")
    p.add_argument("--remove", metavar="NAME", help="take a reference away again")
    p.add_argument("-t", "--ticket", dest="for_ticket", metavar="TICKET",
                   help="the ticket it is for (default: this checkout's); it need not be started yet")
    p = sub.add_parser("context")
    p.add_argument("--base", metavar="REF", help="also measure at this commit and show the change")
    p = sub.add_parser("investigate")
    p.add_argument("id", nargs="?", help="the bug or incident number, if there is one "
                                         "(default: inv-<date>-<words of the title, or 4 random characters>)")
    p.add_argument("--title", help="what was reported, in a few words; also names the folder when there is no id")
    p.add_argument("--list", action="store_true", help="list the investigations in this repository")
    p = sub.add_parser("logs")
    lsub = p.add_subparsers(dest="logs_cmd", metavar="action")
    lsub.required = True
    q = lsub.add_parser("digest")
    q.add_argument("--around", metavar="TIME", help="center of the window, ISO 8601 with zone, e.g. 2026-11-30T14:05+05:30")
    q.add_argument("--window", help="half-width around --around (default 15m)")
    q.add_argument("--from", dest="start", metavar="TIME")
    q.add_argument("--to", dest="end", metavar="TIME")
    q.add_argument("--id", dest="trace_id", metavar="ID", help="add the timeline of this correlation or trace id")
    q.add_argument("--max-chars", type=int, default=40000, help="cap on the digest's size (default 40000)")
    q = lsub.add_parser("show")
    q.add_argument("refs", nargs="+", metavar="REF")
    q.add_argument("--context", type=int, default=0, help="records before and after, from the same file")
    q = lsub.add_parser("grep")
    q.add_argument("pattern")
    q.add_argument("--limit", type=int, default=50)
    q.add_argument("--level")
    q = lsub.add_parser("trace")
    q.add_argument("wanted", metavar="ID")
    for q in lsub.choices.values():
        q.add_argument("--in", dest="inv", metavar="ID", help="investigation id (default: the most recent)")
    p = sub.add_parser("onboard")
    p.add_argument("--report", action="store_true", help="only print the comparison; changes nothing")
    p.add_argument("--done", action="store_true", help="close onboarding")
    p = sub.add_parser("doctor")
    p.add_argument("--offline", action="store_true", help="skip checks that need the network")
    p = sub.add_parser("update")
    p.add_argument("--source", help="kit location: a git URL or a local clone (default: where it was installed from)")
    p.add_argument("--force", action="store_true", help="overwrite shared files that were edited locally")
    p.add_argument("--ref", help="tag or branch of the kit to install and stay on (default: the one installed "
                                 "from; `--ref HEAD` goes back to the kit's default branch)")
    p = sub.add_parser("install")
    p.add_argument("target")
    p.add_argument("--force", action="store_true", help="replace files in the target that are not the kit's")
    p.add_argument("--preset", choices=sorted(install.PRESETS),
                   help="on a first install, write this preset into the new settings file (`./devgent help preset`)")
    sub.add_parser("version")
    p = sub.add_parser("hook")
    p.add_argument("event", choices=["pre", "post", "post-failure"])
    for _, commands in COMMANDS:
        for name, summary, examples in commands:
            p = sub.choices[name]
            p.description = summary[0].upper() + summary[1:] + "."
            p.epilog = "examples:\n" + "\n".join("  ./devgent " + e for e in examples)
            p.formatter_class = argparse.RawDescriptionHelpFormatter
    for p in sub.choices.values():
        p.allow_abbrev = False  # `--reo` must not stand for `--reopen`: the hook reads the full word
    for name in TICKET_COMMANDS:
        sub.choices[name].add_argument("-t", "--ticket", dest="in_ticket", metavar="TICKET",
                                       help="act on this ticket, in whichever worktree has it checked out")
    return parser


def _home(root):
    """`./devgent` alone: where you are, then the commands by task."""
    if root:
        try:
            settings = config.load_settings(root)
            ticket = tk.resolve_ticket(root, settings)
            if ticket is not None:
                plan, log = ticket.plan(), ticket.log()
                print("%s  %s  %s  %s" % (ticket.id, (plan and plan.tier) or "?", log.state or "?",
                                          flow._turn(plan, log)))
                print("`./devgent next` runs the step that is due; `./devgent status` shows the detail.\n")
            else:
                flow.tickets(root)
                print()
        except (config.ConfigError, tk.GitError, OSError):
            pass  # the command list is still worth printing
    for group, commands in COMMANDS:
        print(group)
        for name, summary, _ in commands:
            print("  %-12s %s" % (name, summary))
        print()
    print("`./devgent help <command>` shows a command's options and examples.")
    return 0


def _unknown(parser, word):
    names = [name for _, commands in COMMANDS for name, _, _ in commands] + ["help"]
    close = difflib.get_close_matches(word, names, n=3, cutoff=0.5)
    hint = " Did you mean: %s?" % ", ".join(close) if close else ""
    raise SystemExit("unknown command `%s`.%s Run `./devgent` for the commands by task." % (word, hint))


def _completion():
    names = " ".join(name for _, commands in COMMANDS for name, _, _ in commands) + " help"
    print("_devgent() {\n"
          "  if [ \"$COMP_CWORD\" -eq 1 ]; then\n"
          "    COMPREPLY=($(compgen -W \"%s\" -- \"${COMP_WORDS[COMP_CWORD]}\"))\n"
          "  fi\n"
          "}\n"
          "complete -o default -F _devgent devgent ./devgent" % names)
    return 0


def _ticket_root(root, ticket_id):
    """The worktree that has `ticket_id` checked out, for `-t`."""
    settings = config.load_settings(root)
    for path, branch in tk.worktrees(root):
        if branch and tk._names(ticket_id, branch):
            # the id in full, not a part of it: `-t XYZ` must not pick the first of XYZ-7 and XYZ-8
            found = tk.resolve_ticket(path, settings, branch=branch)
            if found is not None and found.id.lower() == ticket_id.lower():
                return path
    raise SystemExit("no worktree has %s checked out: `./devgent tickets` lists the ones that are, and "
                     "`./devgent start %s` joins a ticket that exists" % (ticket_id, ticket_id))


def _add(root, args):
    """`./devgent add`: the references go where the ticket's agents run, its worktree, or into
    this checkout while the ticket is not started (`start` copies them along)."""
    settings = config.load_settings(root)
    ticket_id = args.for_ticket
    if ticket_id:
        try:
            root = _ticket_root(root, ticket_id)
        except SystemExit:
            pass  # not started yet
    here = tk.resolve_ticket(root, settings)
    if here is not None and (not ticket_id or here.id.lower() == ticket_id.lower()):
        ticket_id = here.id
    if not ticket_id:
        raise SystemExit("which ticket is it for? This checkout is on none: pass `-t <ticket-id>` (the ticket "
                         "need not be started yet)")
    if args.remove:
        refs.remove(root, settings, ticket_id, args.remove)
    elif args.source:
        refs.add(root, settings, ticket_id, args.source, args.kind, args.name, args.note)
    else:
        refs.show(root, settings, ticket_id)
    return 0


def _preset(root, name):
    now = install.preset_of(config.load_settings(root))
    if name:
        changed = install.apply_preset(root, name)
        print("%s: %s" % (name, install.PRESETS[name][2]))
        print("written to %s. It is a settings change like any other: review it and commit it. A looser "
              "approval counts once it is on the default branch"
              % config.SETTINGS_PATH if changed else "%s already says so" % config.SETTINGS_PATH)
        return 0
    for preset, (_, _, about) in install.PRESETS.items():
        print("%s %-11s %s" % ("*" if preset == now else " ", preset, about))
    print("\n%s\n`./devgent preset <name>` writes one into %s and keeps every other setting. The plan challenge, "
          "the slice-by-slice read, the diff review and the CI gates are the same in all three."
          % ("* what this repository's settings say now." if now else
             "This repository's settings match none: `approval.plan` and the rules' `plan_first` were set by hand.",
             config.SETTINGS_PATH))
    return 0


def _finish_install(summary, kit):
    print(install.describe(summary, kit))
    report = doctor.Doctor(summary["target"]).run()
    print("\nSetup check\n")
    print(report.text())
    todo = report.todo()
    if todo:
        print("\nWhat is left to do\n")
        print(todo)
    print("\nThen: review `git status`, commit, and open a pull request. "
          "Run `./devgent doctor` any time to re-check.")


def _update(root, args):
    manifest = install.read_manifest(root)
    source = args.source or (manifest or {}).get("source")
    if not source:
        raise SystemExit("no install manifest here; pass --source <kit URL or path>")
    edited = [e for e in install.modified_shared_files(root) if e[1] == "modified"]
    if edited and not args.force:
        print("These shared files were changed in this repository and would be overwritten:")
        for rel, what in edited:
            print("  %s (%s)" % (rel, what))
        raise SystemExit("Move the change into the kit, or rerun with --force to discard it.")
    ref = args.ref or (manifest or {}).get("ref")
    ref = None if ref == "HEAD" else ref
    kit, cleanup = install.fetch_kit(source, ref)
    try:
        # Run the fetched kit's own installer, so new files and rules apply.
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=os.path.join(kit, ".github", "hooks"),
                   DEVGENT_KIT_REF=ref or "")
        command = [sys.executable, "-m", "devgent", "install", root] + (["--force"] if args.force else [])
        code = subprocess.run(command, env=env).returncode
    finally:
        cleanup()
    return 1 if code else 0


def _share(root, settings, base, head, summary=False):
    totals = share.branch(root, settings, base, head)
    print(("\n" if summary else "") + share.text(totals, "Agent share of %s against %s" % (head, base), settings))
    path = os.environ.get("GITHUB_STEP_SUMMARY") if summary else None
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n" + share.markdown(totals, settings))


def _logs(root, args):
    if args.logs_cmd == "digest":
        if args.around and (args.start or args.end):
            raise SystemExit("use --around or --from/--to, not both")
        logs.digest(root, args.inv, around=args.around, width=args.window, start=args.start, end=args.end,
                    trace_id=args.trace_id, max_chars=args.max_chars)
    elif args.logs_cmd == "show":
        logs.show(root, args.refs, args.inv, context=args.context)
    elif args.logs_cmd == "grep":
        logs.grep(root, args.pattern, args.inv, limit=args.limit, level=args.level)
    else:
        logs.trace(root, args.wanted, args.inv)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    parser = _parser()
    choices = parser._subparsers._group_actions[0].choices
    if not argv:
        return _home(tk.repo_root(os.getcwd()))
    if not argv[0].startswith("-") and argv[0] not in choices:
        _unknown(parser, argv[0])
    args = parser.parse_args(argv)
    if args.cmd == "hook":
        return hook.main(args.event)
    if args.cmd == "help":
        if args.topic and args.topic not in choices:
            _unknown(parser, args.topic)
        if args.topic:
            choices[args.topic].print_help()
            return 0
        return _home(tk.repo_root(os.getcwd()))
    if args.cmd == "completion":
        return _completion()
    if args.cmd == "install":
        kit = install.kit_root()
        summary = install.install(args.target, kit, force=args.force)
        if args.preset and config.SETTINGS_PATH in summary["created"]:
            install.apply_preset(summary["target"], args.preset)
            print("preset %s: %s\n" % (args.preset, install.PRESETS[args.preset][2]))
        elif args.preset:
            print("preset %s not written: %s was there already and is yours. `./devgent preset %s` in that "
                  "repository changes it\n" % (args.preset, config.SETTINGS_PATH, args.preset))
        _finish_install(summary, kit)
        return 0

    root = tk.repo_root(os.getcwd())
    if not root:
        raise SystemExit("not inside a git repository")
    if getattr(args, "in_ticket", None):
        root = _ticket_root(root, args.in_ticket)
    if args.cmd in ("tickets", "ls"):
        return flow.tickets(root)
    if args.cmd == "add":
        return _add(root, args)
    if args.cmd == "guide":
        return flow.set_guide(root, args.level)
    if args.cmd == "go":
        if args.triage:
            try:
                root = _ticket_root(root, args.triage)  # `go ABC-123` resumes a ticket that exists
            except SystemExit:
                pass  # no worktree has it: a new ticket, and triage comes first
        return flow.go(root, args.triage, show_only=args.show_only)
    if args.cmd == "stats":
        if args.since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
            raise SystemExit("--since takes a date as YYYY-MM-DD")
        return stats.run(root, everything=args.all, since=args.since, as_csv=args.csv)
    if args.cmd == "version":
        manifest = install.read_manifest(root)
        print("devgent %s (from %s)" % (manifest["version"], manifest["source"]) if manifest
              else "kit source repository (not an installed copy)")
        return 0
    if args.cmd == "doctor":
        report = doctor.Doctor(root, offline=args.offline).run()
        print(report.text())
        return 1 if report.count(doctor.FAIL) else 0
    if args.cmd == "update":
        return _update(root, args)
    if args.cmd == "onboard":
        return onboard.done(root) if args.done else onboard.prepare(root, report_only=args.report)
    if args.cmd in ("check", "ci", "tier"):
        base = args.base or tk.default_base(root)
        if not base:
            raise SystemExit("no base ref found; pass --base")
        if args.cmd == "tier":
            settings = config.load_settings(root)
            if args.paths:  # triage: the files a ticket is expected to touch, before any of them changed
                changes = [(p.replace(os.sep, "/"), not os.path.exists(os.path.join(root, p))) for p in args.paths]
            else:
                changes = ci._changes(root, base, args.head)
            floor, reasons = settings.tier_floor(changes, args.breaking_api_change)
            print("path floor: %s" % floor)
            print("\n".join("  " + r for r in reasons) or "  no path rule matches %s"
                  % ("these files" if args.paths else "the files changed so far"))
            return 0
        report = ci.run(root, base, args.head, args.breaking_api_change, args.ready, local=args.cmd == "check")
        ci.publish(report)
        if args.cmd == "ci":  # the pull request's own commits: a squash merge keeps no trailers
            try:
                _share(root, ci.base_settings(root, base, args.head), base, args.head, summary=True)
            except (tk.GitError, config.ConfigError, OSError) as exc:  # a report, never a gate
                print("\nagent share not computed: %s" % exc)
        if args.cmd == "check" and args.head == "HEAD":
            settings = config.load_settings(root)
            if settings.commit_record and tk.git(root, "status", "--porcelain", "--", settings.artifact_root, check=False):
                print("\nnote: `check` reads commits, as CI does. Changes under %s/ that are not committed "
                      "were not checked: commit the ticket folder and run it again. `./devgent status` reads "
                      "the working tree." % settings.artifact_root)
        return 1 if report.failed else 0
    if args.cmd == "share":
        settings = config.load_settings(root)
        if args.since:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", args.since):
                raise SystemExit("--since takes a date as YYYY-MM-DD")
            totals, pulls, notes = share.merged(root, settings, args.since)
            print(share.text(totals, "Agent share of %d pull requests merged since %s" % (pulls, args.since), settings))
            print("".join("note: %s\n" % n for n in notes), end="")
            return 0
        base = args.base or tk.default_base(root)
        if not base:
            raise SystemExit("no base ref found; pass --base")
        _share(root, settings, base, args.head)
        return 0
    if args.cmd == "context":
        return context.report(root, args.base)
    if args.cmd == "models":
        install.set_models(root)
        return 0
    if args.cmd == "additions":
        install.set_additions(root)
        return 0
    if args.cmd == "preset":
        return _preset(root, args.name)
    if args.cmd == "investigate":
        if args.list:
            logs.list_all(root)
        else:
            logs.start(root, args.id, args.title)
    elif args.cmd == "logs":
        _logs(root, args)
    elif args.cmd in ("start", "new"):
        flow.start(root, args.ticket, args.tier, here=args.here, path=args.path, paths=args.paths, idea=args.idea)
    elif args.cmd in ("next", "submit", "approve", "agree", "ready"):
        return {"next": flow.advance, "submit": flow.submit, "approve": flow.approve, "agree": flow.agree,
                "ready": flow.ready}[args.cmd](root)
    elif args.cmd == "dispose":
        flow.dispose(root, args.objection, args.disposition, " ".join(args.note))
    elif args.cmd == "slice":
        if args.message and args.action != "review":
            raise SystemExit("-m goes with `slice review`: it is the implementer's report")
        if args.reopen and args.action != "start":
            raise SystemExit("--reopen goes with `slice start`")
        flow.slice_step(root, args.action, args.slice, message=args.message, reopen=args.reopen)
    elif args.cmd == "state":
        flow.set_state(root, args.state, " ".join(args.reason))
    elif args.cmd == "samples":
        return flow.samples(root, args.show)
    elif args.cmd == "sanity":
        return flow.sanity(root, args.scenarios, args.record, args.var)
    elif args.cmd == "handoff":
        flow.handoff(root, args.field, " ".join(args.text))
    elif args.cmd == "answer":
        flow.answer(root, args.decision, " ".join(args.answer))
    elif args.cmd == "view":
        return view.run(root, args.open, args.md, args.business)
    elif args.cmd == "override":
        flow.override(root, args.gate, " ".join(args.reason))
    else:
        return flow.status(root)
    return 0


def run():
    try:
        return main()
    except (flow.FlowError, install.InstallError, config.ConfigError, tk.GitError, logs.LogError,
            share.ShareError, refs.RefError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(run())
