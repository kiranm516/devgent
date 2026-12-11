import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from devgent_eval import __main__ as cli, cases, replay, report, score

KIT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FAKE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fake_agent.py")
SERVICE = "src/main/java/app/OrderService.java"


class Quiet:
    def __init__(self):
        self.lines = []

    def __call__(self, line):
        self.lines.append(line)


class EvalSetTest(unittest.TestCase):
    """A throwaway service repository with one merged change, and an eval set that points at it."""

    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.service = os.path.join(self.tmp, "service")
        os.makedirs(self.service)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Dev")
        self.git("config", "user.email", "dev@example.com")
        self.put(SERVICE, "class OrderService {}\n")
        self.base = self.commit("baseline")
        self.put(SERVICE, "class OrderService { void validate() { check(); } }\n")
        self.put("src/test/java/app/OrderServiceTest.java", "class OrderServiceTest {}\n")
        self.merged = self.commit("ABC-7 reject orders without a customer id (#12)")

        self.set = os.path.join(self.tmp, "evalset")
        cases.init(self.set)
        self.settings(repo=self.service, agent_cmd=[sys.executable, FAKE, "{prompt}"],
                      test_cmd="grep -q validate " + SERVICE)
        for key in ("DEVGENT_TICKET", "DEVGENT_OVERRIDE", "DEVGENT_ROLE"):
            os.environ.pop(key, None)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.service] + list(args), check=True,
                              stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()

    def put(self, rel, text):
        path = os.path.join(self.service, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def settings(self, **changes):
        path = os.path.join(self.set, cases.SETTINGS)
        with open(path) as fh:
            data = json.load(fh)
        data.update(changes)
        with open(path, "w") as fh:
            json.dump(data, fh)
        self.cfg = cases.Config(self.set)

    def add(self, key="ABC-7", **how):
        ticket = os.path.join(self.tmp, "ticket.md")
        with open(ticket, "w") as fh:
            fh.write("# ABC-7\nReject orders without a customer id.\n")
        how = how or {"merged": self.merged}
        cases.add(self.cfg, key, ticket_file=ticket, **how)
        return self.cfg.case(key)


class CaseTest(EvalSetTest):
    def test_add_takes_the_commit_before_the_merge_as_base(self):
        case = self.add()
        self.assertEqual((case["base_sha"], case["merged_sha"]), (self.base, self.merged))
        self.assertIn("ABC-7 reject", case["title"])
        self.assertEqual(self.cfg.keys(), ["ABC-7"])

    def test_a_case_without_ticket_text_is_refused(self):
        folder, notes = cases.add(self.cfg, "ABC-8", merged=self.merged)
        self.assertTrue(any("paste the ticket" in n for n in notes))
        with self.assertRaises(cases.EvalError):
            self.cfg.case("ABC-8")

    def test_add_needs_a_commit(self):
        with self.assertRaises(cases.EvalError):
            cases.add(self.cfg, "ABC-9")

    def test_unknown_setting_is_refused(self):
        with self.assertRaises(cases.EvalError):
            self.settings(agnt_cmd=["x"])


class ReplayTest(EvalSetTest):
    def run_case(self, case, **kw):
        work = os.path.join(self.set, "runs", "r1", case["ticket"])
        return replay.run_case(self.cfg, case, work, KIT, say=Quiet(), **kw), work

    def test_a_case_runs_the_whole_flow_and_is_scored(self):
        result, work = self.run_case(self.add())
        self.assertEqual((result["end"], result["detail"]), ("COMPLETED", ""))
        self.assertEqual((result["tier"], result["state"]), ("T1", "IN_REVIEW"))
        # the harness was the approver, and says so
        asked = {(h["kind"], h["id"]): h["answer"] for h in result["asked"]}
        self.assertEqual(asked[("decision", "D-01")], "B")
        self.assertEqual(asked[("objection", "O-01")], "accepted")
        self.assertEqual(asked[("tier", "tier")], "T1")
        # scout, plan, challenge, revision, slice, review, fix, second review
        self.assertEqual([s["who"] for s in result["steps"] if s["who"] not in ("driver", "approver")],
                         ["scout", "architect", "reviewer", "architect", "implementer", "reviewer",
                          "implementer", "reviewer"])
        self.assertTrue(result["gates"]["passed"], result["gates"]["output"])
        self.assertEqual(result["uncommitted"], [])

        self.assertEqual(result["agent"]["paths"], [SERVICE, "src/test/java/app/OrderServiceAgentTest.java"])
        self.assertEqual(result["overlap"]["recall"], 1.0)
        self.assertEqual(result["overlap"]["shared"], [SERVICE])
        self.assertTrue(result["tests"]["passed"])
        self.assertTrue(result["human_tests"]["passed"])
        self.assertEqual(result["human_tests"]["files"], ["src/test/java/app/OrderServiceTest.java"])
        self.assertEqual(result["judge"]["score"], {"agent": 1.0, "human": 1.0})
        with open(os.path.join(work, "agent.diff")) as fh:
            diff = fh.read()
        self.assertIn("validate", diff)
        self.assertNotIn("docs/agent-work", diff)   # the ticket folder and the kit are not the change
        self.assertNotIn("AGENTS.md", diff)

        repo = os.path.join(work, "repo")
        # the merged change was never in the case repository, and the run left its branch as it was
        self.assertNotEqual(subprocess.run(["git", "-C", repo, "cat-file", "-e", self.merged],
                                           stderr=subprocess.DEVNULL).returncode, 0)
        self.assertEqual(cases.git(repo, "rev-parse", "--abbrev-ref", "HEAD"), "ABC-7")
        self.assertEqual(cases.git(repo, "remote"), "")

    def test_a_ticket_without_merged_work_is_run_and_not_compared(self):
        result, _ = self.run_case(self.add("ABC-7", base=self.base))
        self.assertEqual(result["end"], "COMPLETED")
        self.assertNotIn("overlap", result)
        self.assertNotIn("human_tests", result)
        self.assertEqual(result["judge"]["score"], {"agent": 1.0})

    def test_an_agent_that_does_nothing_ends_stuck_with_a_result(self):
        self.settings(agent_cmd=["true", "{prompt}"])
        result, work = self.run_case(self.add(), judge=False)
        self.assertEqual(result["end"], "STUCK")
        self.assertIn("finish the plan", result["detail"])
        self.assertEqual(result["agent"]["files"], 0)
        self.assertTrue(os.path.isfile(os.path.join(work, "result.json")))

    def test_a_case_that_cannot_be_set_up_gets_a_result(self):
        case = self.add()
        case["base_sha"] = "0" * 40
        result, _ = self.run_case(case)
        self.assertEqual(result["end"], "SETUP_FAILED")

    def test_a_missing_agent_command_stops_the_run(self):
        self.settings(agent_cmd=["no-such-agent-cli", "{prompt}"])
        with self.assertRaises(cases.EvalError):
            self.run_case(self.add())

    def test_overlay_replaces_the_kit_defaults(self):
        overlay = os.path.join(self.set, "overlay", ".github")
        os.makedirs(overlay)
        with open(os.path.join(KIT, ".github", "devgent.yml")) as fh:
            text = fh.read().replace("dir: .scratch", "dir: .notes")
        with open(os.path.join(overlay, "devgent.yml"), "w") as fh:
            fh.write(text)
        self.settings(agent_cmd=["true", "{prompt}"])
        _, work = self.run_case(self.add(), judge=False)
        self.assertTrue(os.path.isfile(os.path.join(work, "repo", ".notes", "eval", "ticket.md")))

    def test_cli_runs_one_ticket_and_writes_the_report(self):
        self.add()
        cases.add(self.cfg, "ABC-8", merged=self.merged)  # no ticket text: must not matter for a named run
        with open(os.devnull, "w") as null:
            out, sys.stdout = sys.stdout, null
            try:
                code = cli.main(["run", "ABC-7", "--set", self.set, "--run-id", "r2", "--kit", KIT])
            finally:
                sys.stdout = out
        self.assertEqual(code, 0)
        run_dir = os.path.join(self.set, "runs", "r2")
        with open(os.path.join(run_dir, "report.html")) as fh:
            page = fh.read()
        self.assertIn("ABC-7", page)
        self.assertIn("1 of 1", page)
        self.assertIn("Reject a missing customer id", page)
        with open(report.build(run_dir, summary=True)) as fh:
            summary = fh.read()
        self.assertNotIn("class OrderService", summary)
        self.assertIn("class OrderService", page)


class PartsTest(unittest.TestCase):
    def test_accept_objections_fills_only_empty_dispositions(self):
        text = ("## Plan objections\n| ID | Objection | Disposition | Reason or owner |\n| --- | --- | --- | --- |\n"
                "| O-01 | a |  |  |\n| O-02 | b | rejected | wrong |\n\n## Diff findings\n| ID | Disposition |\n"
                "| O-09 | |\n")
        out, ids = replay.accept_objections(text)
        self.assertEqual(ids, ["O-01"])
        self.assertIn("| O-01 | a | accepted |  |", out)
        self.assertIn("| O-02 | b | rejected | wrong |", out)
        self.assertIn("| O-09 | |", out)

    def test_recommended_reads_the_letter(self):
        pick = lambda text, options=("A", "B", "C"): replay.recommended(
            {"options": list(options), "recommendation": text})
        self.assertEqual(pick("B, because A breaks clients"), "B")
        self.assertEqual(pick("Option C: it is reversible"), "C")
        self.assertEqual(pick("the second one"), "A")
        self.assertEqual(pick("D is best"), "A")

    def test_glob(self):
        match = lambda pattern, path: bool(score.glob_re(pattern).match(path))
        self.assertTrue(match("**/src/test/**", "src/test/java/A.java"))
        self.assertTrue(match("**/src/test/**", "orders/src/test/java/A.java"))
        self.assertFalse(match("**/src/test/**", "src/main/java/A.java"))
        self.assertTrue(match("*.md", "README.md"))
        self.assertFalse(match("*.md", "docs/README.md"))

    def test_judge_reply_is_read_from_the_last_object_with_criteria(self):
        reply = ('thinking {"x": 1} done\n{"criteria": [{"criterion": "c1", "change_1": "Met", "change_2": "missed"},'
                 ' {"criterion": "c2", "change_1": "partial", "change_2": "met", "evidence_2": "A.java"}],'
                 ' "extra_1": "a refactor", "summary": "s"} trailing')
        out = score.parse_judge(reply, {1: "human", 2: "agent"})
        self.assertEqual(out["score"], {"human": 0.75, "agent": 0.5})
        self.assertEqual(out["criteria"][1]["agent"], {"mark": "met", "evidence": "A.java"})
        self.assertEqual(out["extra"]["human"], "a refactor")
        self.assertIsNone(score.parse_judge("no json here", {1: "agent"}))


if __name__ == "__main__":
    unittest.main()


class ProbeApprovalTest(unittest.TestCase):
    """The harness's approval has to be one the installed kit's hook accepts, whoever the case
    repository's settings say approves the plan."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Dev")
        self.git("config", "user.email", "dev@example.com")
        subprocess.run([sys.executable, "-m", "devgent", "install", self.root], check=True, cwd=KIT, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       env=self.env(KIT))
        for key in ("DEVGENT_TICKET", "DEVGENT_OVERRIDE", "DEVGENT_ROLE"):
            os.environ.pop(key, None)

    def env(self, where=None):
        return dict(os.environ, PYTHONPATH=os.path.join(where or self.root, ".github", "hooks"))

    def git(self, *args):
        return subprocess.run(["git", "-C", self.root] + list(args), check=True, stdout=subprocess.PIPE,
                              universal_newlines=True).stdout.strip()

    def kit(self, *argv, stdin=None):
        return subprocess.run([sys.executable, "-m", "devgent"] + list(argv), cwd=self.root, env=self.env(),
                              input=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)

    def probe(self, action):
        out = subprocess.run([sys.executable, replay.PROBE, action, self.root, "ABC-7"], env=self.env(), check=True,
                             stdout=subprocess.PIPE, universal_newlines=True).stdout
        return json.loads(out)

    def refusal(self):
        payload = {"toolName": "edit", "toolArgs": json.dumps({"path": SERVICE}), "cwd": self.root,
                   "sessionId": "s1", "agentName": "implementer"}
        return self.kit("hook", "pre", stdin=json.dumps(payload)).stdout

    def approved_by(self, who):
        path = os.path.join(self.root, ".github", "devgent.yml")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("  plan: driver", text)  # what a new install gets
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace("  plan: driver", "  plan: " + who))
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "install the kit")
        self.git("checkout", "-q", "-b", "ABC-7")
        self.assertEqual(self.kit("start", "ABC-7", "--tier", "T1", "--here").returncode, 0)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "ABC-7 plan")
        self.assertFalse(self.probe("state")["approved"])
        self.assertIn("plan-approval", self.refusal())
        self.assertTrue(self.probe("approve")["approved"])
        self.assertTrue(self.probe("state")["approved"])
        self.assertNotIn("plan-approval", self.refusal())  # the next gate, the slice, may still refuse

    def test_the_harness_approves_as_the_driver_where_the_settings_say_so(self):
        self.approved_by("driver")

    def test_the_harness_approves_as_a_second_person_where_the_settings_say_so(self):
        self.approved_by("second-person")
