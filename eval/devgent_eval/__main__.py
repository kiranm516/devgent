"""devgent-eval: replay merged pull requests through the kit's agents and compare the result.

  init <folder>                    create an eval set: eval.json and cases/
  add <KEY> --pr 123               add a case from a merged pull request (asks `gh` for its merge commit)
  add <KEY> --merged <commit>      the same, naming the merge or squash commit yourself
  add <KEY> --base <commit>        a ticket with no merged work: it is run and reported, not compared
  validate [KEY ...]               check each case can be replayed: the test command passes on the merged commit
  run [KEY ...]                    replay the named cases, or all of them, and write the report
  report [run-id] [--summary]      write a run's report again (default: the latest run)

Every command but `init` takes --set <folder> (default: the current folder).
"""
import argparse
import json
import os
import shutil
import sys
import tempfile
import time

from . import cases, replay, report, score

KIT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _parser():
    parser = argparse.ArgumentParser(prog="devgent-eval", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", metavar="command")
    sub.required = True
    p = sub.add_parser("init")
    p.add_argument("folder")
    where = argparse.ArgumentParser(add_help=False)
    where.add_argument("--set", dest="root", default=".", metavar="FOLDER", help="the eval set (default: here)")
    p = sub.add_parser("add", parents=[where])
    p.add_argument("key")
    p.add_argument("--pr", type=int, help="number of the merged pull request")
    p.add_argument("--merged", metavar="COMMIT", help="the merge or squash commit")
    p.add_argument("--base", metavar="COMMIT", help="the commit work started from (default: the one before --merged)")
    p.add_argument("--ticket-file", metavar="FILE", help="the ticket text, as markdown or plain text")
    p = sub.add_parser("validate", parents=[where])
    p.add_argument("keys", nargs="*")
    p = sub.add_parser("run", parents=[where])
    p.add_argument("keys", nargs="*", help="ticket keys (default: every case)")
    p.add_argument("--run-id", help="name of the run folder (default: the date and time)")
    p.add_argument("--kit", default=KIT, help="the kit checkout to install into each case (default: this one)")
    p.add_argument("--no-judge", action="store_true", help="skip the model's grading")
    p.add_argument("--no-tests", action="store_true", help="skip the test command")
    p = sub.add_parser("report", parents=[where])
    p.add_argument("run", nargs="?")
    p.add_argument("--summary", action="store_true", help="leave out ticket text, diffs and plans")
    return parser


def _validate(cfg, keys):
    """The test command on each case's merged commit: a case that fails here would fail for any change."""
    if not cfg.test_cmd:
        raise cases.EvalError("set `test_cmd` in eval.json first")
    bad = 0
    for key in keys:
        case = cfg.case(key)
        if not case.get("merged_sha"):
            print("%-16s skipped: no merged commit" % key)
            continue
        folder = tempfile.mkdtemp(prefix="devgent-eval-validate-")
        try:
            cases.git(folder, "init", "-q")
            cases.git(folder, "fetch", "-q", "--no-tags", cfg.need_repo(), case["merged_sha"])
            cases.git(folder, "checkout", "-q", "FETCH_HEAD")
            result = score.run_tests(cfg, folder)
        finally:
            shutil.rmtree(folder, True)
        print("%-16s %s (%d s)" % (key, "ok" if result["passed"] else "FAILS on the merged commit", result["seconds"]))
        if not result["passed"]:
            bad += 1
            print("\n".join("    " + line for line in result["tail"].splitlines()[-15:]))
    if bad:
        print("\n%d of these cannot be scored by tests as they are: fix `test_cmd`, or drop them." % bad)
    return 1 if bad else 0


def _run(cfg, args):
    keys = args.keys or cfg.keys()
    if not keys:
        raise cases.EvalError("no cases yet: add one with `devgent-eval add <KEY> --pr <number>`")
    loaded = [cfg.case(key) for key in keys]  # every case is checked before the first one starts
    kit = os.path.abspath(args.kit)
    if not os.path.isfile(os.path.join(kit, ".github", "hooks", "devgent", "install.py")):
        raise cases.EvalError("%s is not a devgent kit checkout" % kit)
    run_id = args.run_id or time.strftime("%Y%m%d-%H%M%S")
    run_dir = os.path.join(cfg.root, "runs", run_id)
    os.makedirs(run_dir, exist_ok=True)
    meta = {"id": run_id, "started": time.strftime("%Y-%m-%d %H:%M"), "cases": keys,
            "kit": cases.git(kit, "describe", "--always", "--dirty", check=False) or kit,
            "agent_cmd": cfg.agent_cmd}
    meta_path = os.path.join(run_dir, "run.json")
    if os.path.exists(meta_path):  # more cases into an existing run
        with open(meta_path, encoding="utf-8") as fh:
            meta["cases"] = sorted(set(json.load(fh).get("cases", [])) | set(keys))
    with open(meta_path, "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=1)
    for n, case in enumerate(loaded, 1):
        print("[%d/%d] %s %s" % (n, len(loaded), case["ticket"], case.get("title") or ""))
        result = replay.run_case(cfg, case, os.path.join(run_dir, case["ticket"]), kit,
                                 judge=not args.no_judge, tests=not args.no_tests)
        print("  => %s%s" % (result["end"], ": " + result["detail"].splitlines()[0] if result["detail"] else ""))
        report.build(run_dir)  # after every case: a long run can be read while it goes
    print("\nreport: %s" % report.build(run_dir))
    return 0


def main(argv=None):
    args = _parser().parse_args(argv)
    if args.cmd == "init":
        print("created %s\nnext: set `repo` and `test_cmd` in it, then `devgent-eval add <KEY> --pr <number>`"
              % cases.init(args.folder))
        return 0
    cfg = cases.Config(args.root)
    if args.cmd == "add":
        folder, notes = cases.add(cfg, args.key, pr=args.pr, merged=args.merged, base=args.base,
                                  ticket_file=args.ticket_file)
        print("case %s: %s" % (args.key, folder))
        print("".join("  - %s\n" % note for note in notes), end="")
        return 0
    if args.cmd == "validate":
        return _validate(cfg, args.keys or cfg.keys())
    if args.cmd == "run":
        return _run(cfg, args)
    runs = os.path.join(cfg.root, "runs")
    try:
        latest = sorted(d for d in os.listdir(runs) if os.path.isfile(os.path.join(runs, d, "run.json")))
    except OSError:
        latest = []
    run = args.run or (latest[-1] if latest else None)
    if not run or run not in latest:
        raise cases.EvalError("no such run (known: %s)" % (", ".join(latest) or "none"))
    print(report.build(os.path.join(runs, run), summary=args.summary))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except cases.EvalError as exc:
        print("error: %s" % exc, file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nstopped; finished cases keep their results, and `devgent-eval report` rebuilds the page",
              file=sys.stderr)
        sys.exit(130)
