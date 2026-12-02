"""`devgent onboard`, the onboarder's hook rule and doctor's conventions checks."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest

from devgent import __main__ as cli, config, doctor, hook, install, onboard

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
TEAM = """# Our conventions

- Use constructor injection.
- Money is BigDecimal, never double.
"""


class OnboardTest(unittest.TestCase):
    def setUp(self):
        self.target = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.target, True)
        subprocess.run(["git", "-C", self.target, "init", "-q", "-b", "main"], check=True)
        os.environ.pop("DEVGENT_ROLE", None)

    def path(self, rel):
        return os.path.join(self.target, rel)

    def read(self, rel):
        with open(self.path(rel), encoding="utf-8") as fh:
            return fh.read()

    def write(self, rel, text):
        os.makedirs(os.path.dirname(self.path(rel)), exist_ok=True)
        with open(self.path(rel), "w", encoding="utf-8") as fh:
            fh.write(text)

    def onboard(self, *flags):
        out = io.StringIO()
        cwd = os.getcwd()
        os.chdir(self.target)
        try:
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["onboard"] + list(flags)), 0)
        finally:
            os.chdir(cwd)
        return out.getvalue()

    def doctor(self):
        report = doctor.Doctor(self.target, offline=True).run()
        return {message: level for _, level, message, _ in report.results}

    def test_template_is_installed_as_the_conventions_and_kept_as_reference(self):
        install.install(self.target, REPO)
        self.assertEqual(self.read(onboard.CONVENTIONS), self.read(onboard.TEMPLATE))
        out = self.onboard()
        self.assertIn("the kit's template, not filled in yet", out)
        self.assertFalse(os.listdir(self.path(onboard.BACKUP_DIR)) if os.path.isdir(
            self.path(onboard.BACKUP_DIR)) else [])
        self.assertIn("TODO placeholders", out)
        # the guidance comment's "TODO" is not a placeholder
        self.assertEqual(onboard.todo_count("<!-- Fill the TODO values -->\n- Java 21\n"), 0)

    def test_report_changes_nothing_and_messy_input_is_handled(self):
        self.write(onboard.CONVENTIONS, TEAM)
        install.install(self.target, REPO)
        out = self.onboard("--report")
        self.assertIn("written by your team", out)
        self.assertIn("Onboarding is not open", out)
        self.assertFalse(os.path.exists(self.path(onboard.BACKUP_DIR)))
        self.assertFalse(onboard.is_open(self.target))
        with open(self.path(onboard.CONVENTIONS), "wb") as fh:
            fh.write(b"# R\xe8gles\r\n")  # cp1252, as pasted from Word
        with self.assertRaises(SystemExit) as caught:
            self.onboard()
        self.assertIn("not UTF-8", str(caught.exception))
        self.doctor()  # does not crash either
        os.remove(self.path(onboard.TEMPLATE))
        with self.assertRaises(SystemExit):
            self.onboard("--report")

    def test_team_file_is_kept_backed_up_once_and_compared(self):
        self.write(onboard.CONVENTIONS, TEAM)
        summary = install.install(self.target, REPO)
        self.assertIn(onboard.CONVENTIONS, summary["kept"])
        self.assertEqual(self.read(onboard.CONVENTIONS), TEAM)

        out = self.onboard()
        self.assertIn("written by your team; backed up to .devgent-backup/copilot-instructions-", out)
        self.assertIn("missing sections the kit's agents rely on: Commands, Commits", out)
        self.assertIn("Stack", out)
        backups = os.listdir(self.path(onboard.BACKUP_DIR))
        self.assertEqual(len(backups), 1)
        self.assertEqual(self.read(os.path.join(onboard.BACKUP_DIR, backups[0])), TEAM)
        self.assertIn("/.devgent-backup/", self.read(".git/info/exclude"))
        status = subprocess.run(["git", "-C", self.target, "status", "--porcelain"],
                                stdout=subprocess.PIPE, universal_newlines=True).stdout
        self.assertNotIn(".devgent-backup", status)

        self.onboard()  # same content: no second copy
        self.assertEqual(len(os.listdir(self.path(onboard.BACKUP_DIR))), 1)

    def test_large_file_is_measured_by_section(self):
        big = TEAM + "\n## Testing\n" + "- a rule about tests\n" * 300 + "\n## Commands\n- ./gradlew check\n"
        self.write(onboard.CONVENTIONS, big)
        install.install(self.target, REPO)
        out = self.onboard()
        self.assertIn("worth splitting", out)
        sizes = [line.split() for line in out.splitlines() if line.startswith("    ")]
        self.assertEqual(sizes[0][1], "Testing")
        self.assertEqual(onboard.outline("x\n## A\nyy\n```\n## not a heading\n```\n"),
                         [("(before the first heading)", 2), ("A", 33)])

    def test_doctor_checks_the_sections_the_kit_relies_on(self):
        self.write(onboard.CONVENTIONS, TEAM)
        install.install(self.target, REPO)
        found = self.doctor()
        self.assertTrue(any(lvl == doctor.WARN and m.startswith(
            ".github/copilot-instructions.md has no `## Commands`, `## Commits` section") for m, lvl in found.items()))
        self.assertNotIn(".github/copilot-instructions.md is filled in", found)
        self.write(onboard.CONVENTIONS, TEAM + "\n## Commands\n- ./gradlew check\n\n## Commits\n- Slice: S-nn\n"
                   + "- padding\n" * 500)
        found = self.doctor()
        self.assertEqual(found[".github/copilot-instructions.md is filled in"], doctor.OK)
        self.assertTrue(any(lvl == doctor.INFO and "sent with every Copilot request" in m for m, lvl in found.items()))

    def test_crlf_files_fences_and_worktrees(self):
        crlf = "# Rules\r\n\r\n## Commands\r\n- ./gradlew check\r\n~~~\r\n## Commits\r\n~~~\r\n"
        template = "## Commands\n## Commits\n"
        self.assertEqual(onboard.missing_sections(crlf, template), ["Commits"])  # fenced heading ignored
        self.assertEqual([h for h, _ in onboard.outline(crlf)], ["(before the first heading)", "Commands"])

        install.install(self.target, REPO)
        git = ["git", "-C", self.target, "-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(git + ["add", "-A"], check=True)
        subprocess.run(git + ["commit", "-qm", "install"], check=True)
        tree = self.target + ".wt"
        self.addCleanup(shutil.rmtree, tree, True)
        subprocess.run(git + ["worktree", "add", "-q", tree, "-b", "onboarding"], check=True)
        self.assertTrue(os.path.isfile(os.path.join(tree, ".git")))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            onboard.prepare(tree)
        self.assertIn("/.devgent-backup/", self.read(".git/info/exclude"))  # shared by every worktree
        self.assertTrue(onboard.is_open(self.target))

    def pre(self, path, agent=None):
        payload = {"toolName": "edit", "toolArgs": json.dumps({"path": path}), "cwd": self.target}
        if agent:
            payload["agentName"] = agent
        decision = hook.pre_tool_use(payload)
        return decision and decision["permissionDecisionReason"]

    def test_setup_files_need_onboarding_to_be_open(self):
        install.install(self.target, REPO)
        self.assertIn("onboarding is not open", self.pre(".github/copilot-instructions.md", "onboarder"))
        self.assertIn("ticket", self.pre(".github/copilot-instructions.md", "implementer"))
        self.assertIsNone(self.pre(".github/copilot-instructions.md"))  # the main session is not held to it
        self.onboard()
        self.assertTrue(onboard.is_open(self.target))
        # the onboarder as a subagent, and the main session it hands back to (no agent name)
        for agent in ("onboarder", "acme:onboarder", None):
            self.assertIsNone(self.pre(".github/copilot-instructions.md", agent), agent)
        self.onboard("--done")
        self.assertFalse(onboard.is_open(self.target))
        self.assertIn("ticket", self.pre(".github/copilot-instructions.md", "implementer"))

    def test_hook_lets_the_onboarder_write_only_setup_files(self):
        install.install(self.target, REPO)
        self.onboard()
        for path in (".github/copilot-instructions.md", ".github/devgent.yml", ".github/CODEOWNERS",
                     ".github/instructions/tests.instructions.md", ".github/skills/release-steps/SKILL.md",
                     "docs/architecture.md", ".devgent-backup/proposal.md"):
            self.assertIsNone(self.pre(path, "onboarder"), path)
        for path in ("src/main/java/App.java", "build.gradle", ".github/skills/minimal-change/SKILL.md",
                     ".github/skills/Minimal-Change/SKILL.md", ".github/agents/onboarder.agent.md",
                     ".github/hooks/devgent/hook.py", ".github/instructions/notes.md", "AGENTS.md",
                     "docs/agent-work/_templates/plan.md", "docs/agent-work/ABC-1/plan.md",
                     ".github/instructions/../../src/A.java", ".devgent-backup/copilot-instructions-1.md"):
            self.assertIn("role", self.pre(path, "onboarder") or "", path)
        # while open, other agents may write setup files, but their own rules still apply
        self.assertIsNone(self.pre(".github/devgent.yml", "implementer"))
        self.assertIn("role", self.pre(".github/devgent.yml", "reviewer") or "")
        self.assertIn("ticket", self.pre("src/main/java/App.java", "implementer") or "")

    def test_agents_cannot_open_onboarding_or_drop_a_committed_production_host(self):
        install.install(self.target, REPO)
        settings = config.load_settings(self.target)
        for command in ("./devgent onboard", "./devgent onboard --done", "devgent.cmd onboard",
                        "./devgent onboard --report && ./devgent onboard"):
            with self.assertRaises(hook.Deny, msg=command):
                hook.check_shell(command, settings, self.target, self.target)
        hook.check_shell("./devgent onboard --report", settings, self.target, self.target)

        text = self.read(config.SETTINGS_PATH).replace("production_hosts: []",
                                                       'production_hosts: ["api.prod.example.com"]')
        self.write(config.SETTINGS_PATH, text)
        subprocess.run(["git", "-C", self.target, "add", "-A"], check=True)
        subprocess.run(["git", "-C", self.target, "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "commit", "-qm", "install"], check=True)
        self.write(config.SETTINGS_PATH, text.replace('["api.prod.example.com"]', "[]"))
        with self.assertRaises(hook.Deny):
            hook.check_shell("curl https://api.prod.example.com/x", config.load_settings(self.target),
                             self.target, self.target)

if __name__ == "__main__":
    unittest.main()
