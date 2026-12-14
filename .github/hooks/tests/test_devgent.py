"""Run from the repository root:

    PYTHONPATH=.github/hooks python3 -m unittest discover -s .github/hooks/tests -v
"""
import contextlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

from devgent import __main__ as cli, ci, config, context, doctor, flow, hook, install, logs, refs, share, stats, ticket as tk, view

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))

PLAN = """---
ticket: ABC-1
tier: {tier}
plan_version: 1
base_commit: abc123
---
# Plan: ABC-1

## Problem and outcome
Reject orders without a customer id.

## Requirements
- R-01: A request without a customer id is rejected with 400.
- R-02: A valid request is stored.

## Scenarios and API contract
| ID | Scenario | Class | Covers | Expected result |
| --- | --- | --- | --- | --- |
| SC-01 | Missing customer id | Validation | R-01 | 400 |
| SC-02 | Valid order | Happy path | R-02 | 201 |

## Design
Current flow, proposed flow.

### Change map
| File | Change | Reason |
| --- | --- | --- |
| src/main/java/app/OrderService.java | validate | R-01 |

## Test matrix
| Scenario | Level | Test |
| --- | --- | --- |
| SC-01 | Unit | OrderServiceTest.rejectsMissingCustomer |
| SC-02 | Integration | OrderFlowIT.storesOrder |

## Slices
### S-01: validation
- Covers: R-01, SC-01
- Paths: `src/main/java/app/OrderService.java`, `src/test/java/app/**`
- Exit check: `./gradlew test` passes

### S-02: storage
- Covers: R-02
- Paths:
  - `src/main/java/app/OrderRepository.java`

## Decision list
### D-01: Reject or default?
- Why a human: changes what clients see
- A: Reject with 400.
- B: Default to the guest customer,
  which hides bad clients.
- Recommendation: A, because no caller omits the id today
- Reversible: yes
- Answer: {answer}
"""

REVIEW = """# Review: ABC-1
## Plan objections
| ID | Objection | Disposition | Reason or owner |
| --- | --- | --- | --- |
| O-01 | No timeout scenario | {disposition} | {note} |
"""


def plan(tier="T1", answer="A"):
    return PLAN.format(tier=tier, answer=answer)


def review(disposition="accepted", note=""):
    return REVIEW.format(disposition=disposition, note=note)


# `slice accept` asks at a terminal whether to run the exit check; the tests answer for it
flow._interactive = lambda: False


class ConfigTest(unittest.TestCase):
    def test_parses_the_real_settings_file(self):
        settings = config.load_settings(REPO)
        self.assertEqual(settings.slice_cap, 100)
        self.assertEqual(settings.artifact_root, "docs/agent-work")
        self.assertEqual(settings.production_hosts, [])
        self.assertTrue(any(r.get("new_files_only") for r in settings.tier_rules))

    def test_worktrees_setting(self):
        with open(os.path.join(REPO, config.SETTINGS_PATH)) as fh:
            good = fh.read()
        self.assertIn("worktrees:\n  dir:\n", good)
        self.assertIsNone(config.load_settings(REPO, good).worktrees_dir)
        self.assertIsNone(config.load_settings(REPO, good.replace("worktrees:\n  dir:\n", "")).worktrees_dir)
        self.assertEqual(config.load_settings(REPO, good.replace("  dir:\n", "  dir: ../tickets\n")).worktrees_dir,
                         "../tickets")
        with self.assertRaises(config.ConfigError) as ctx:
            config.load_settings(REPO, good.replace("worktrees:\n  dir:\n", "worktrees: 3\n"))
        self.assertIn("worktrees", str(ctx.exception))

    def test_yaml_subset(self):
        data = config.parse_yaml(
            "a: 1 # note\nb:\n  c: \"x # y\"\n  d: [p, 'q']\nitems:\n- name: n1\n  on: true\n- name: n2\n"
        )
        self.assertEqual(data, {"a": 1, "b": {"c": "x # y", "d": ["p", "q"]},
                                "items": [{"name": "n1", "on": True}, {"name": "n2"}]})
        with self.assertRaises(config.ConfigError):
            config.parse_yaml("a: &anchor 1")
        with self.assertRaises(config.ConfigError):
            config.parse_yaml("a: 1\n   b: 2")

    def test_share_label_model_and_tracker_settings(self):
        with open(os.path.join(REPO, config.SETTINGS_PATH)) as fh:
            good = fh.read()
        real = config.load_settings(REPO, good)
        self.assertEqual((real.ai_trailer, real.pr_labels, real.models, real.acceptance_field),
                         (("AI-Codegen", "true"), [], {}, None))
        tuned = config.load_settings(REPO, good
                                     .replace('trailer: "AI-Codegen: true"', "trailer: Assisted-By: copilot")
                                     .replace("source_trailer:", 'source_trailer: "AI-Codegen-Source: devgent {agent} (Agent Mode)"')
                                     .replace("labels: []", "labels: [AI-Adoption]")
                                     .replace("  reviewer:\n", "  reviewer: gpt-5 (preview)\n")
                                     .replace("tracker:\n  source: manual", "tracker:\n  source: atlassian-mcp")
                                     .replace("acceptance_field:", "acceptance_field: customfield_10175"))
        self.assertEqual((tuned.ai_trailer, tuned.pr_labels, tuned.models),
                         (("Assisted-By", "copilot"), ["AI-Adoption"], {"reviewer": "gpt-5 (preview)"}))
        self.assertEqual((tuned.ticket_source, tuned.acceptance_field), ("atlassian-mcp", "customfield_10175"))
        self.assertIsNone(tuned.tracker_site)
        sited = config.load_settings(REPO, good.replace("  site:\n", "  site: acme.atlassian.net\n"))
        self.assertEqual(sited.tracker_site, "acme.atlassian.net")
        self.assertEqual(tuned.ai_trailers("implementer"),
                         ["Assisted-By: copilot", "AI-Codegen-Source: devgent implementer (Agent Mode)"])
        self.assertEqual(tuned.ai_trailers()[1], "AI-Codegen-Source: devgent <your agent name> (Agent Mode)")
        self.assertEqual(real.ai_trailers(), ["AI-Codegen: true"])
        for bad in (good.replace('trailer: "AI-Codegen: true"', "trailer: generated"),
                    good.replace("source_trailer:", "source_trailer: Agent Mode"),
                    good.replace("source_trailer:", 'source_trailer: "AI-Codegen-Source: {role}"'),
                    good.replace("source_trailer:", 'source_trailer: "AI-Codegen: yes"'),
                    good.replace("tracker:\n  source: manual", "tracker:\n  source: jira"),
                    good.replace("labels: []", "labels: AI-Adoption"),
                    good.replace("labels: []", "labels: ['a\" ; rm -rf x']"),
                    good.replace("labels: []", "labels: ['$(id)']"),
                    good.replace("  reviewer:\n", "  reviewer: 'a: b'\n"),
                    good.replace("  reviewer:\n", "  reviewer: [a, b]\n")):
            with self.assertRaises(config.ConfigError):
                config.load_settings(REPO, bad)

    def test_tier_rules_skip_test_code(self):
        settings = config.load_settings(REPO)
        test = "src/test/java/com/acme/security/TokenServiceTest.java"
        self.assertEqual(settings.tier_floor([(test, True)])[0], "T0")
        self.assertEqual(settings.tier_floor([(test.replace("/test/", "/main/"), True)])[0], "T2")
        self.assertTrue(settings.is_test(test))
        self.assertFalse(settings.is_production(test))
        # deleting a test removes a safeguard: the path's floor applies again
        self.assertEqual(settings.tier_floor([(test, False, True)])[0], "T2")
        self.assertEqual(settings.tier_floor([(test, False, False)])[0], "T0")
        # a folder named src/test inside production code is still production code
        decoy = "src/main/java/com/acme/security/src/test/JwtFilter.java"
        self.assertEqual(settings.tier_floor([(decoy, True)])[0], "T2")
        self.assertEqual((settings.is_test(decoy), settings.is_production(decoy)), (False, True))

    def test_settings_mistakes_are_errors_not_silent(self):
        with open(os.path.join(REPO, config.SETTINGS_PATH)) as fh:
            good = fh.read()
        for bad in (
            good.replace('    production_paths:\n    - "**/src/main/**"', '    production_paths: "**/src/main/**"')
            if '    production_paths:\n    - ' in good else good.replace('  production_paths:\n    - "**/src/main/**"',
                                                                            '  production_paths: "**/src/main/**"'),
            good.replace("new_files_only: true", "new_files_only: no"),
            good.replace("tier_rules:", "tier_rules:\n  - just-a-string", 1),
            good.replace('    patterns:\n      - "**/security/**"', '    patterns: "**/security/**"\n    x:\n      - "**/security/**"'),
            "- a\n- b\n",
        ):
            self.assertNotEqual(bad, good)
            with self.assertRaises(config.ConfigError):
                config.load_settings(REPO, bad)

    def test_slice_paths_parsing(self):
        text = ("---\ntier: T1\n---\n## Slices\n### S-01: x\n  - Covers: R-01\n  - Paths: `src/main/java/app/A.java`\n"
                "  - Tests: `**/*Test.java`\n  - Exit check: `./gradlew test`\n### S-02: y\n- Paths: `src/test/java/app/`\n")
        slices = tk.Plan(text).slices
        self.assertEqual(slices["S-01"], ["src/main/java/app/A.java"])
        self.assertTrue(config.matches("src/test/java/app/deep/XTest.java", slices["S-02"]))

    def test_globs(self):
        m = config.matches
        self.assertTrue(m("src/main/resources/db/migration/V2__x.sql", ["**/resources/db/migration/**"]))
        self.assertTrue(m("Dockerfile", ["**/Dockerfile"]))
        self.assertTrue(m("svc/Dockerfile", ["**/Dockerfile"]))
        self.assertTrue(m("src/main/java/a/WebSecurityConfig.java", ["**/*Security*Config*.java"]))
        self.assertFalse(m("src/main/java/a/Order.java", ["**/*Controller.java"]))
        self.assertFalse(m("src/main/java/a/b/Order.java", ["src/main/java/*/Order.java"]))
        self.assertTrue(m("settings.gradle.kts", ["settings.gradle*"]))

    def test_tier_floor(self):
        s = config.load_settings(REPO)
        floor = lambda *c, **k: s.tier_floor(list(c), **k)[0]
        self.assertEqual(floor(("src/main/java/app/OrderService.java", False)), "T0")
        self.assertEqual(floor(("src/main/java/app/OrderController.java", False)), "T1")
        self.assertEqual(floor(("src/main/java/app/OrderController.java", False), breaking_api_change=True), "T2")
        self.assertEqual(floor(("build.gradle", False)), "T1")
        self.assertEqual(floor(("src/main/java/app/client/Pay.java", False)), "T0")
        self.assertEqual(floor(("src/main/java/app/client/Pay.java", True)), "T2")
        self.assertEqual(floor(("src/main/resources/db/migration/V2__a.sql", True)), "T2")
        self.assertEqual(floor((".github/hooks/devgent/hook.py", False)), "T2")
        self.assertEqual(floor(("CODEOWNERS", False)), "T2")
        # a ticket's own artifacts never raise the tier
        self.assertEqual(floor(("docs/agent-work/ABC-1/plan.md", True)), "T0")


    def test_missing_settings_take_defaults_and_unknown_keys_are_listed(self):
        real = config.load_settings(REPO)
        self.assertEqual((real.defaulted, real.unknown, real.version), ([], [], 1))
        rules = "tier_rules:\n  - name: api\n    min_tier: T1\n    patterns:\n      - \"api/**\"\n"
        sparse = config.load_settings(REPO, rules + "production_host: [a]\nslice:\n  max_lines: 3\n")
        self.assertEqual((sparse.slice_cap, sparse.artifact_root, sparse.max_fix_rounds), (100, "docs/agent-work", 2))
        self.assertEqual(sparse.production_paths, ["**/src/main/**"])
        self.assertEqual(sorted(sparse.defaulted), [
            "ai_share.trailer", "approval.plan", "artifact_root", "investigation.dir", "investigation.source", "launch.command",
            "record.commit", "review.max_fix_rounds", "review.max_plan_objections", "sanity.base_url",
            "sanity.ready_path", "sanity.timeout", "scratch.dir",
            "slice.max_production_lines", "slice.production_paths", "slice.test_paths", "tracker.source"])
        self.assertEqual((sparse.ai_trailer, sparse.pr_labels, sparse.models, sparse.ticket_source),
                         (("AI-Codegen", "true"), [], {}, "manual"))
        self.assertEqual(sorted(sparse.unknown), ["production_host", "slice.max_lines"])
        # a missing rule set would remove every tier floor, so it has no default
        with self.assertRaises(config.ConfigError) as ctx:
            config.load_settings(REPO, "artifact_root: docs/agent-work\n")
        self.assertIn("`tier_rules` is missing", str(ctx.exception))
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "slice: 3\n")


class StructureTest(unittest.TestCase):
    def setUp(self):
        self.settings = config.load_settings(REPO)

    def test_complete_plan_passes(self):
        p = tk.Plan(plan())
        self.assertEqual(tk.check_front_matter(p, "ABC-1"), [])
        self.assertEqual(tk.check_plan_structure(p), [])
        self.assertEqual(p.slices["S-01"], ["src/main/java/app/OrderService.java", "src/test/java/app/**"])
        self.assertEqual(p.slices["S-02"], ["src/main/java/app/OrderRepository.java"])

    def test_every_scenario_names_its_class(self):
        allowed = "happy path, validation, authorization, unknown resource, downstream, duplicate, or `other: <what>`"
        old = (plan().replace("| Validation ", "").replace("| Happy path ", "").replace("| Class ", "")
               .replace("| --- | --- | --- | --- | --- |", "| --- | --- | --- | --- |"))
        self.assertEqual(tk.check_plan_structure(tk.Plan(old)), [
            "Scenarios: the table needs a `Class` column naming each row's class: " + allowed])
        for cell in ("", "edge case", "other", "TBD"):
            self.assertEqual(tk.check_plan_structure(tk.Plan(plan().replace("| Validation |", "| %s |" % cell))), [
                "Scenarios: SC-01 names no class in the `Class` column. Write one of: " + allowed], cell)
        for cell in ("validation failure", "**Authorization**", "Unknown resource", "downstream timeout",
                     "Duplicate request", "other: scheduled job", "Other - message consumer"):
            self.assertEqual(tk.check_plan_structure(tk.Plan(plan().replace("| Validation |", "| %s |" % cell))), [], cell)

    def test_unanswered_decision_fails(self):
        for answer in ("", "TBD"):
            errors = tk.check_plan_structure(tk.Plan(plan(answer=answer)))
            self.assertEqual(errors, ["Decision D-01 has no approver's answer"])

    def test_decision_blocks(self):
        d = tk.Plan(plan()).decisions[0]
        self.assertEqual((d["id"], d["title"], d["answer"]), ("D-01", "Reject or default?", "A"))
        self.assertEqual(d["options"], [["A", "Reject with 400."],
                                        ["B", "Default to the guest customer, which hides bad clients."]])
        text = plan().replace("- B: Default to the guest customer,\n  which hides bad clients.\n", "")
        text = text.replace("- Recommendation: A, because no caller omits the id today\n", "")
        self.assertEqual(tk.check_plan_structure(tk.Plan(text)), [
            "Decision D-01 needs at least two options (`- A: ...`, `- B: ...`)",
            "Decision D-01 has no recommendation and rationale"])
        table = plan().split("### D-01")[0] + "| ID | Decision |\n| --- | --- |\n| D-01 | Reject? |\n"
        self.assertIn("not a table row", tk.check_plan_structure(tk.Plan(table))[0])

    def test_untested_requirement_and_missing_change_map(self):
        text = plan().replace("| SC-02 | Integration | OrderFlowIT.storesOrder |\n", "")
        text = text.replace("### Change map", "### Notes")
        errors = tk.check_plan_structure(tk.Plan(text))
        self.assertIn("Test matrix: scenario SC-02 has no test level and named test", errors)
        self.assertIn("Requirement R-02 maps to no test", errors)
        self.assertIn("Design: `### Change map` is missing or empty", errors)

    def test_blocking_question_and_t2_alternatives(self):
        text = plan("T2") + (
            "\n## Open questions\n| ID | Question | Owner | Blocking | Answer source | Status |\n"
            "| --- | --- | --- | --- | --- | --- |\n| Q-01 | Idempotent? | pay team | yes | pay team | {s} |\n"
        )
        errors = tk.check_plan_structure(tk.Plan(text.format(s="open")))
        self.assertEqual(errors, ["Open question Q-01 is blocking and unresolved",
                                  "T2 plan needs a non-empty `## Alternatives` section"])
        ok = text.format(s="risk-accepted") + "\n## Alternatives\nPolling; lost on latency.\n"
        self.assertEqual(tk.check_plan_structure(tk.Plan(ok)), [])

    def test_templates_are_not_ready_for_approval(self):
        for name, tier in (("plan.md", "T1"), ("task-note.md", "T0")):
            with open(os.path.join(REPO, "docs/agent-work/_templates", name)) as fh:
                p = tk.Plan(fh.read().replace("{{TIER}}", tier))
            self.assertTrue(tk.check_plan_structure(p), name)

    def test_the_documented_example_plan_passes_once_answered(self):
        with open(os.path.join(REPO, "docs/examples.md")) as fh:
            text = re.search(r"````markdown\n(---\nticket: ORD-142.*?)````", fh.read(), flags=re.S).group(1)
        p = tk.Plan(text)
        self.assertEqual(tk.check_front_matter(p, "ORD-142"), [])
        self.assertEqual(tk.check_plan_structure(p), ["Decision D-01 has no approver's answer"])
        self.assertEqual(tk.check_plan_structure(tk.Plan(text.replace("- Answer:", "- Answer: A"))), [])

    def test_task_note(self):
        note = "---\ntier: T0\n---\n## Goal\nfix\n## Files\n`A.java`\n## Checks\n`./gradlew test`\n"
        self.assertEqual(tk.check_plan_structure(tk.Plan(note)), [])

    def test_review_dispositions(self):
        check = lambda text: tk.check_review_structure(text, self.settings)
        self.assertEqual(check(review()), [])
        self.assertEqual(check(review("deferred", "Priya")), [])
        self.assertTrue(check(None))
        self.assertTrue(check(review("")))
        self.assertTrue(check(review("rejected")))
        self.assertTrue(check(review("deferred")))
        rows = "".join("| O-0%d | x | accepted | |\n" % i for i in range(2, 7))
        self.assertIn("limit is 5", check(review() + rows)[0])

    def test_log(self):
        with open(os.path.join(REPO, "docs/agent-work/_templates/log.md")) as fh:
            template = fh.read()
        log = tk.Log(template)
        self.assertEqual(log.state, "TRIAGED")
        self.assertEqual((log.slice_status, log.overrides), ({}, {}))  # examples are comments
        log = tk.Log(
            "state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n- 2026-11-13 slice S-01 awaiting-review\n"
            "- 2026-11-14 slice S-01 accepted\n- 2026-11-14 slice S-02 started\n"
            "- 2026-11-14 override slice-size by Sam Lee: generated mapper\n"
        )
        self.assertEqual(log.active_slices(), ["S-02"])
        self.assertEqual(log.overrides, {"slice-size": "Sam Lee: generated mapper"})


    def test_every_requirement_belongs_to_a_slice(self):
        p = tk.Plan(plan())
        self.assertEqual(p.slice_info["S-01"]["goal"], "validation")
        self.assertEqual(p.slice_info["S-01"]["exit check"], "`./gradlew test` passes")
        missing = tk.Plan(plan().replace("- Covers: R-02\n", "- Covers: nothing yet\n"))
        self.assertEqual(tk.check_plan_structure(missing),
                         ["Requirement R-02 is covered by no slice (`- Covers: ...`)"])
        # naming a scenario that covers the requirement is enough
        through = tk.Plan(plan().replace("- Covers: R-02\n", "- Covers: SC-02\n"))
        self.assertEqual(tk.check_plan_structure(through), [])

    def test_front_matter_needs_no_base_commit(self):
        p = tk.Plan(plan().replace("base_commit: abc123\n", ""))
        self.assertEqual(tk.check_front_matter(p, "ABC-1"), [])

    def test_open_findings(self):
        head = "| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |\n" + "| --- " * 8 + "|\n"
        row = "| %s | %s | a:1 | x | y | defect | %s | %s |\n"
        text = ("## Diff findings\n### Round 1\nReviewed head: `abc1234`\n\n" + head + row % ("F-01", "major", "fix", "open")
                + "### Round 2\nReviewed head: `def5678`\n\n" + head
                + row % ("F-01", "major", "fix", "fixed") + row % ("F-02", "blocker", "fix", "open")
                + row % ("F-03", "minor", "fix", "open") + row % ("F-04", "minor", "decide", "open")
                + row % ("F-05", "minor", "decide", "fix") + row % ("F-06", "major", "decide", "won't fix: by design"))
        rounds = tk.review_rounds(text)
        self.assertEqual([(t, h) for t, h, _ in rounds], [("round 1", "abc1234"), ("round 2", "def5678")])
        found = tk.open_findings(rounds[-1][2])
        self.assertEqual([m.split()[1] for m in found], ["F-02", "F-04", "F-05"])
        self.assertIn("human decision", found[1])
        self.assertIn("not fixed yet", found[2])


class ShellTest(unittest.TestCase):
    def check(self, command, hosts=()):
        settings = config.load_settings(REPO)
        settings.production_hosts = list(hosts)
        try:
            hook.check_shell(command, settings)
            return True
        except hook.Deny:
            return False

    def test_slice_commands_agents_may_and_may_not_run(self):
        self.assertFalse(self.check('./devgent slice start S-01 --reopen "F-01"'))
        self.assertTrue(self.check("./devgent slice start S-01"))
        self.assertTrue(self.check("./devgent slice review S-01 -m 'built it; 3 tests pass; nothing accepted yet'"))
        self.assertFalse(self.check("echo '- 2026-01-01 override slice-size:S-03 by Bob: x' >> log.md"))

    def test_blocked(self):
        for command in (
            "git push --force origin feature", "git push -f", "git push origin +feature",
            "git push --force-with-lease", "git push origin main", "git push origin HEAD:master",
            "gh pr merge 12 --squash", "gh pr review 12 --approve", "gh api repos/o/r/pulls/1/reviews -f event=APPROVE",
            "cd x && kubectl apply -f k8s/", "helm upgrade app ./chart", "terraform apply",
            "gh workflow run deploy.yml", "./gradlew publish", "gh auth token", "gh secret list",
            "cat .env", "cat ~/.ssh/id_ed25519", "cat config/.env.production", "cat ~/.aws/credentials",
            "git push origin HEAD:refs/heads/main", "git push --mirror", "git push --delete origin x",
            "git push origin :old-branch", "gh api graphql -f query='mutation { mergePullRequest(input:{}) }'",
            "type $HOME\\.aws\\credentials", "./gradlew :app:publish", "mvn deploy", "./gradlew release",
            "git commit -m \"$(git push -f)\"",
        ):
            self.assertFalse(self.check(command), command)
        self.assertFalse(self.check("curl https://api.prod.example.com/x", ["api.prod.example.com"]))

    def test_allowed(self):
        for command in (
            "git push origin ABC-1-orders", "git push -u origin feature/main-fix", "git status",
            "./gradlew test --tests '*OrderServiceTest'", "gh pr view --json number,reviews",
            "gh pr create --draft --fill", "git commit -m 'S-01: validation'", "ls src/main/environment",
            "kubectl get pods", "curl http://localhost:8080/orders",
            "./gradlew test --tests 'com.acme.orders.publisher.*'", "./gradlew :publisher-service:test",
            "./gradlew build -Pprofile=release", "./gradlew publishToMavenLocal", "mvn -pl deploy-tools test",
            "git push origin main-fix", "git commit -m 'fix: handle push to main gracefully'",
            "git commit -m 'docs: devgent update notes'", "cat .env.example", "gh api repos/o/r/pulls/1/reviews",
        ):
            self.assertTrue(self.check(command), command)


class RepoTest(unittest.TestCase):
    """End to end against a throwaway git repository."""

    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        shutil.copytree(os.path.join(REPO, ".github"), os.path.join(self.root, ".github"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(REPO, "docs"), os.path.join(self.root, "docs"))
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test Driver")
        self.git("config", "user.email", "driver@example.com")
        # these tests cover the approval by a second person unless one calls driver_approves()
        self.plan_approver("second-person")
        self.commit("baseline")
        self.git("checkout", "-q", "-b", "ABC-1-orders")
        self.settings = config.load_settings(self.root)
        for key in ("DEVGENT_TICKET", "DEVGENT_OVERRIDE", "DEVGENT_ROLE"):
            os.environ.pop(key, None)
        self.addCleanup(os.environ.pop, "DEVGENT_OVERRIDE", None)
        # `start` puts ticket worktrees next to the checkout by default
        self.worktrees = self.root + ".worktrees"
        self.addCleanup(shutil.rmtree, self.worktrees, True)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.root] + list(args), check=True,
                              stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()

    def test_git_output_that_is_not_utf8_is_still_read(self):
        """Windows decoded git's output as cp1252 and `go` crashed on a diff it could not decode."""
        path = os.path.join(self.root, "src", "legacy.properties")
        os.makedirs(os.path.dirname(path))
        with open(path, "wb") as fh:
            fh.write(b"name=caf\xe9 \x90\n" + "sign=\u2713\n".encode("utf-8"))
        self.commit("a file in another encoding")
        diff = tk.git(self.root, "diff", "main...HEAD")
        self.assertIn("name=caf", diff)
        self.assertIn("sign=\u2713", diff)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(ci._own_changes(self.root, ticket, "main", "HEAD"),
                         ci._own_changes(self.root, ticket, "main", "HEAD"))
        self.assertTrue(ci._own_changes(self.root, ticket, "main", "HEAD"))

    def plan_approver(self, who):
        path = os.path.join(self.root, config.SETTINGS_PATH)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(re.sub(r"(?m)^approval:\n  plan: \S+$", "approval:\n  plan: %s" % who, text))

    def driver_approves(self):
        """Switch the repository to `approval.plan: driver`, as a merged settings change would."""
        self.plan_approver("driver")
        self.git("commit", "-q", "-am", "the driver approves plans")
        self.git("branch", "-f", "main", "HEAD")  # merged: a looser approval counts from the default branch
        self.settings = tk.load_settings(self.root)

    def write(self, rel, text):
        path = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            fh.write(text)

    def commit(self, message):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def ticket(self, tier="T1", log="state: PLANNING\n", **kw):
        self.write("docs/agent-work/ABC-1/plan.md", plan(tier, **kw))
        self.write("docs/agent-work/ABC-1/log.md", log)
        self.write("docs/agent-work/ABC-1/review.md", review())
        return self.commit("ABC-1 plan")

    def pre(self, tool, args, approved=None, cwd=None, **extra):
        """Run the preToolUse hook; returns the deny reason or None. The call comes from the
        implementer unless `agentName` says otherwise; `agentName=None` is the CLI's main session."""
        extra.setdefault("agentName", "implementer")
        if extra["agentName"] is None:
            del extra["agentName"]
        original = tk.approving_reviews
        tk.approving_reviews = lambda root: (approved, None) if approved is not None else (None, "no PR")
        hook.check_write.__defaults__ = (
            lambda root, t: tk.plan_approval(root, t, fetch=tk.approving_reviews, cache_ttl=0),
        ) + hook.check_write.__defaults__[1:]
        try:
            payload = dict(toolName=tool, toolArgs=json.dumps(args), cwd=cwd or self.root, sessionId="s1", **extra)
            decision = hook.pre_tool_use(payload)
        finally:
            tk.approving_reviews = original
        return decision and decision["permissionDecisionReason"]

    SRC = "src/main/java/app/OrderService.java"

    # ---- hook -------------------------------------------------------------

    def test_source_edit_needs_a_ticket(self):
        self.git("checkout", "-q", "-b", "no-ticket")
        self.assertIn("[devgent:ticket]", self.pre("create", {"path": self.SRC}))
        # but starting a ticket's artifact folder is always allowed
        self.assertIsNone(self.pre("create", {"path": "docs/agent-work/XYZ-9/plan.md"}, agentName="architect"))

    def test_source_edit_blocked_until_plan_is_approved(self):
        plan_commit = self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        self.assertIn("plan-approval", self.pre("edit", {"path": self.SRC}))
        self.assertIn("plan-approval", self.pre("edit", {"path": self.SRC}, approved=[]))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))
        # absolute paths and patch-style tools resolve to the same file
        self.assertIsNone(self.pre("edit", {"path": os.path.join(self.root, self.SRC)}, approved=[plan_commit]))
        patch = "*** Begin Patch\n*** Update File: src/main/java/app/Other.java\n@@\n-a\n+b\n*** End Patch"
        self.assertIn("slice-paths", self.pre("apply_patch", {"input": patch}, approved=[plan_commit]))

    def test_any_plan_change_cancels_the_approval(self):
        plan_commit = self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        self.write("docs/agent-work/ABC-1/plan.md", plan() + "\nextra\n")
        self.assertIn("uncommitted", self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))
        self.commit("plan v2")
        self.assertIn("no approving review covers", self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))
        # a later commit that leaves plan.md alone keeps the approval
        self.write("docs/agent-work/ABC-1/plan.md", plan())
        self.commit("revert plan")
        self.assertIsNone(self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))

    def test_writes_stay_inside_the_one_active_slice(self):
        c = self.ticket(log="state: IMPLEMENTING\n")
        self.assertIn("exactly one slice", self.pre("edit", {"path": self.SRC}, approved=[c]))
        self.write("docs/agent-work/ABC-1/log.md", "state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        self.assertIsNone(self.pre("create", {"path": "src/test/java/app/OrderServiceTest.java"}, approved=[c]))
        self.assertIn("outside the paths of active slice S-01",
                      self.pre("edit", {"path": "src/main/java/app/OrderRepository.java"}, approved=[c]))
        self.write("docs/agent-work/ABC-1/log.md",
                   "state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n- 2026-11-13 slice S-01 awaiting-review\n")
        self.assertIn("S-01 is awaiting review", self.pre("edit", {"path": self.SRC}, approved=[c]))

    def test_tier_floor_in_the_hook(self):
        c = self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        reason = self.pre("create", {"path": "src/main/resources/db/migration/V2__a.sql"}, approved=[c])
        self.assertIn("tier-floor", reason)

    def test_t0_ticket_in_the_hook(self):
        self.ticket(tier="T0")
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.assertIn("tier-floor", self.pre("edit", {"path": "build.gradle"}))
        self.assertIn("inside .git", self.pre("create", {"path": ".git/hooks/pre-commit"}))

    def test_lowering_the_tier_needs_a_human(self):
        c = self.ticket(log="state: IMPLEMENTING\n")
        self.write("docs/agent-work/ABC-1/plan.md", plan("T0"))  # agent edit, not even committed
        reason = self.pre("edit", {"path": self.SRC}, approved=[c])
        self.assertIn("declared T1 earlier and now says T0", reason)
        self.commit("lower")
        self.assertIn("declared T1 earlier", self.pre("edit", {"path": self.SRC}))
        rows, failed = self.result()
        self.assertEqual(rows["tier-floor"][0], ci.FAIL)
        self.assertIn("only a human may lower a tier", " ".join(rows["tier-floor"][1]))
        flow.override(self.root, "tier-floor", "scope cut to a typo fix")
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.commit("override")
        self.assertEqual(self.result()[0]["tier-floor"][0], ci.OVERRIDDEN)

    def test_override_is_allowed_and_logged(self):
        self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        os.environ["DEVGENT_OVERRIDE"] = "plan-approval: approver on leave, agreed in standup"
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        log = tk.Ticket(self.root, self.settings, "ABC-1").read("log.md")
        self.assertEqual(log.count("override plan-approval by Test Driver: approver on leave"), 1)
        # the override names one gate only; the others still apply
        self.assertIn("slice-paths", self.pre("edit", {"path": "src/main/java/app/Other.java"}))
        self.assertIn("tier-floor", self.pre("create", {"path": "k8s/deploy.yml"}))
        os.environ["DEVGENT_OVERRIDE"] = "all: x"
        self.assertIn("dangerous-action", self.pre("bash", {"command": "gh pr merge 3"}))

    def test_agents_cannot_write_override_lines_or_outside_the_repo(self):
        self.ticket()
        args = {"path": "docs/agent-work/ABC-1/log.md", "new_str": "- 2026-11-13 override tier-floor by Sam: fine"}
        self.assertIn("written by a human", self.pre("edit", args))
        for text in ("- 2026-11-13 slice S-01 accepted", "- 2026-11-13 Xoverride slice-size by Bob: fine",
                     "override", "accepted"):  # including the halves of a two-step edit
            self.assertIn("written by a human", self.pre("edit", dict(args, new_str=text)), text)
        for command in ("echo '- 2026-11-13 override tier-floor by Bob: ok' >> docs/agent-work/ABC-1/log.md",
                        "printf -- '- 2026-11-13 slice S-01 accepted\\n' >> docs/agent-work/ABC-1/log.md"):
            self.assertIn("human-only log entry", self.pre("bash", {"command": command}))
        # a diff quoted in a document is not a write to the files it names
        note = {"path": "docs/agent-work/ABC-1/review.md", "content": "+++ b/src/main/java/app/Z.java\n+x"}
        self.assertIsNone(self.pre("create", note, agentName="reviewer"))
        self.assertIn("credential", self.pre("grep", {"pattern": "KEY", "path": ".env"}))
        self.assertIsNone(self.pre("view", {"path": ".env.example"}))
        self.assertIsNone(self.pre("grep", {"pattern": "id_rsa", "path": "src"}))
        args["new_str"] = "- 2026-11-13 slice S-01 started"
        self.assertIsNone(self.pre("edit", args))
        self.assertIn("outside-repo", self.pre("create", {"path": "/opt/elsewhere/x.txt"}))
        self.assertIn("unknown-write", self.pre("edit", {"content": "x"}))
        self.assertIn("credential", self.pre("view", {"path": ".env"}))

    def test_roles(self):
        c = self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        self.assertIn("role", self.pre("edit", {"path": self.SRC}, approved=[c], agentName="architect"))
        self.assertIsNone(self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="architect"))
        self.assertIn("role", self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="reviewer"))
        self.assertIsNone(self.pre("edit", {"path": "docs/agent-work/ABC-1/review.md"}, agentName="reviewer"))
        self.assertIn("role", self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="implementer"))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}, approved=[c], agentName="implementer"))
        # the name must stand alone: a decorated name still matches, another agent's does not
        self.assertIn("role", self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="acme:Reviewer"))
        self.assertIsNone(self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="security-reviewer"))

    def test_the_refiner_writes_only_in_the_scratch_folder_and_needs_no_ticket(self):
        self.git("checkout", "-q", "-b", "no-ticket")
        self.assertIsNone(self.pre("create", {"path": ".scratch/refinement-ORD-142.md"}, agentName="refiner"))
        self.assertIn("role", self.pre("create", {"path": "docs/definition-of-ready.md"}, agentName="refiner"))
        self.assertIn("role", self.pre("create", {"path": self.SRC}, agentName="refiner"))
        self.ticket()
        self.assertIn("role", self.pre("edit", {"path": "docs/agent-work/ABC-1/plan.md"}, agentName="refiner"))

    def test_only_the_kit_agents_follow_the_ticket_workflow(self):
        """The main session and a repository's own agents may explore and write reports; the
        safety checks still apply to them."""
        self.git("checkout", "-q", "-b", "no-ticket")
        outside = os.path.join(os.path.expanduser("~"), "devgent-hook-test-report.html")
        for agent in (None, "security-reviewer", "acme:helper"):
            self.assertIsNone(self.pre("create", {"path": self.SRC}, agentName=agent), agent)
            self.assertIsNone(self.pre("create", {"path": "analysis/report.html"}, agentName=agent), agent)
            self.assertIsNone(self.pre("create", {"path": outside}, agentName=agent), agent)
            self.assertIn("credential", self.pre("create", {"path": ".env"}, agentName=agent), agent)
            self.assertIn("credential", self.pre("create", {"path": "~/.ssh/config"}, agentName=agent), agent)
            self.assertIn("inside .git", self.pre("create", {"path": ".git/config"}, agentName=agent), agent)
            self.assertIn("unknown-write", self.pre("edit", {"content": "x"}, agentName=agent), agent)
            self.assertIn("dangerous-action", self.pre("bash", {"command": "gh pr merge 3"}, agentName=agent))
            self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent override x y"}, agentName=agent))
        self.ticket()
        args = {"path": "docs/agent-work/ABC-1/log.md", "new_str": "- 2026-11-13 slice S-01 accepted"}
        self.assertIn("written by a human", self.pre("edit", args, agentName=None))
        # every kit agent is held to it, including one started at the top level with DEVGENT_ROLE
        for agent in config.ROLES:
            self.assertIsNotNone(self.pre("create", {"path": self.SRC}, agentName=agent), agent)
            self.assertIn("outside-repo", self.pre("create", {"path": outside}, agentName=agent), agent)
        os.environ["DEVGENT_ROLE"] = "implementer"
        self.addCleanup(os.environ.pop, "DEVGENT_ROLE", None)
        self.assertIn("plan-approval", self.pre("create", {"path": self.SRC}, agentName=None))

    def test_audit_log_has_no_content(self):
        self.ticket()
        self.pre("bash", {"command": "gh pr merge 3 --body SECRET"})
        hook.post_tool_use({"toolName": "edit", "cwd": self.root, "sessionId": "s1",
                            "toolArgs": {"path": self.SRC, "new_str": "SECRET"},
                            "toolResult": {"resultType": "success"}})
        with open(os.path.join(self.root, ".git/devgent/audit.jsonl")) as fh:
            text = fh.read()
        records = [json.loads(line) for line in text.splitlines()]
        self.assertNotIn("SECRET", text)
        self.assertEqual(records[0]["event"], "denied")
        self.assertEqual(records[1]["paths"], [self.SRC])
        self.assertEqual((records[1]["ticket"], records[1]["tier"], records[1]["plan_version"]), ("ABC-1", "T1", "1"))

    def test_hook_process_contract(self):
        self.ticket()
        env = dict(os.environ, PYTHONPATH=os.path.join(self.root, ".github/hooks"))
        run = lambda payload: subprocess.run(
            ["python3", "-m", "devgent", "hook", "pre"], input=json.dumps(payload), cwd=self.root, env=env,
            stdout=subprocess.PIPE, universal_newlines=True)
        denied = run({"toolName": "bash", "toolArgs": json.dumps({"command": "git push --force"}), "cwd": self.root})
        self.assertEqual(denied.returncode, 0)
        self.assertEqual(json.loads(denied.stdout)["permissionDecision"], "deny")
        allowed = run({"toolName": "bash", "toolArgs": {"command": "git status"}, "cwd": self.root})
        self.assertEqual((allowed.returncode, allowed.stdout), (0, ""))
        for bad in ([], "x", {"toolName": "edit", "toolArgs": "[1]", "cwd": self.root}):
            out = run(bad)
            self.assertEqual(out.returncode, 0)
            self.assertEqual(json.loads(out.stdout)["permissionDecision"], "deny", bad)
        # the registered command works from a subdirectory too
        with open(os.path.join(self.root, ".github/hooks/devgent.json")) as fh:
            command = json.load(fh)["hooks"]["preToolUse"][0]["bash"]
        os.makedirs(os.path.join(self.root, "src"), exist_ok=True)
        out = subprocess.run(["bash", "-c", command], cwd=os.path.join(self.root, "src"), stdout=subprocess.PIPE,
                             input=json.dumps({"toolName": "bash", "toolArgs": {"command": "git push -f"},
                                               "cwd": self.root}), universal_newlines=True)
        self.assertEqual(json.loads(out.stdout)["permissionDecision"], "deny")

    # ---- CI ---------------------------------------------------------------

    def result(self, **kw):
        report = ci.run(self.root, "main", **kw)
        return {gate: (status, details) for gate, status, details in report.rows}, report.failed

    def slice_commit(self, rel, lines, trailer="S-01"):
        self.write(rel, "".join("line %d\n" % i for i in range(lines)))
        return self.commit("work\n\nSlice: %s" % trailer if trailer else "work")

    def test_ci_passes_a_well_formed_ticket(self):
        self.ticket()
        self.slice_commit(self.SRC, 100)
        self.slice_commit("src/test/java/app/OrderServiceTest.java", 400)
        rows, failed = self.result()
        self.assertFalse(failed, rows)
        self.assertEqual(rows.pop("review")[0], ci.SKIP)  # still PLANNING, and a draft
        self.assertEqual({s for s, _ in rows.values()}, {ci.PASS})

    def test_ci_judges_a_pr_by_the_base_branch_rules(self):
        self.ticket(tier="T0")
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").split("tier_rules:")[0]
                   + "tier_rules:\n  - name: none\n    min_tier: T1\n    patterns: [\"nothing\"]\n")
        self.write("src/main/resources/db/migration/V2__x.sql", "alter table x;\n")
        self.commit("weaken the rules and add a migration")
        rows, failed = self.result()
        self.assertEqual(rows["tier-floor"][0], ci.FAIL)
        self.assertIn("needs at least T2", rows["tier-floor"][1][0])

    def test_tier_floor_says_when_the_kit_itself_is_in_the_diff(self):
        self.ticket(tier="T1")
        self.write("src/main/resources/db/migration/V2__x.sql", "alter table x;\n")
        self.commit("a migration")
        told = " ".join(self.result()[0]["tier-floor"][1])
        self.assertIn("needs at least T2", told)
        self.assertNotIn("the kit's own files", told)
        self.write(".github/hooks/devgent/flow.py", self.read(".github/hooks/devgent/flow.py") + "# updated\n")
        self.commit("a kit update on the ticket branch")
        self.assertIn("the kit's own files are in this diff", " ".join(self.result()[0]["tier-floor"][1]))

    def test_ci_counts_deleted_and_non_ascii_files(self):
        self.git("checkout", "-q", "main")
        self.write("src/main/java/app/security/AuthFilter.java", "class AuthFilter {}\n")
        self.commit("existing filter")
        self.git("checkout", "-q", "-b", "ABC-1-cleanup")
        self.ticket(tier="T0")
        os.remove(os.path.join(self.root, "src/main/java/app/security/AuthFilter.java"))
        self.commit("remove filter")
        self.assertIn("needs at least T2", self.result()[0]["tier-floor"][1][0])
        self.git("checkout", "-q", "ABC-1-orders")
        self.ticket(tier="T0")
        self.write("src/main/java/app/\u00dcberController.java", "class X {}\n")
        self.commit("unicode")
        self.assertIn("needs at least T1", self.result()[0]["tier-floor"][1][0])

    def test_ci_slice_cap_is_per_slice_not_per_commit(self):
        self.ticket()
        for name in ("A", "B", "C"):  # 270 lines split over three commits of one slice
            self.slice_commit("src/test/java/app/%s.java" % name, 1)
        self.assertEqual(self.result()[0]["slice-size"][0], ci.PASS)
        self.slice_commit(self.SRC, 90)
        self.write(self.SRC, "".join("fixed %d\n" % i for i in range(90)))
        self.commit("fix round\n\nSlice: S-01")  # rewrites the same lines: net change stays 90
        self.assertEqual(self.result()[0]["slice-size"][0], ci.PASS)
        self.write(self.SRC, "".join("fixed %d\n" % i for i in range(120)))
        self.commit("more\n\nSlice: S-01")
        self.assertIn("slice S-01 changes 120 production lines", self.result()[0]["slice-size"][1][0])

    def test_ci_checks_code_added_in_a_merge_commit(self):
        self.ticket()
        self.git("checkout", "-q", "main")
        self.write("README.md", "upstream\n")
        self.commit("upstream change")
        self.git("checkout", "-q", "ABC-1-orders")
        self.git("merge", "-q", "--no-commit", "--no-ff", "main")
        self.write("src/main/java/app/Smuggled.java", "x\n" * 400)
        self.commit("merge main")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertIn("without a `Slice: S-nn` trailer", " ".join(rows["slice-paths"][1]))
        self.assertIn("400 production lines", " ".join(rows["slice-size"][1]))

    def test_an_old_ticket_cannot_be_reused(self):
        self.git("checkout", "-q", "main")
        self.write("docs/agent-work/ABC-12/plan.md", plan("T0").replace("ABC-1", "ABC-12"))
        self.write("docs/agent-work/ABC-12/log.md", "state: DONE\n")
        self.commit("old merged ticket")
        self.git("checkout", "-q", "-b", "feature/ABC-123-new")
        self.assertIsNone(tk.resolve_ticket(self.root, self.settings))
        self.assertIn("[devgent:ticket]", self.pre("create", {"path": self.SRC}))
        self.write("docs/agent-work/ABC-12/log.md", "state: DONE\n- 2026-11-13 note\n")
        self.slice_commit(self.SRC, 5, trailer=None)
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertIn("found: none", rows["ticket"][1][0])
        # a finished ticket named by the branch is not picked up either
        self.git("checkout", "-q", "-b", "ABC-12-again")
        self.assertIsNone(tk.resolve_ticket(self.root, self.settings))

    def test_slice_review_survives_a_log_without_trailing_newline(self):
        self.ticket(log="state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n- 2026-11-13 report S-01: 3 tests pass")
        flow.slice_step(self.root, "review", "S-01")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(ticket.log().slice_status, {"S-01": "awaiting-review"})
        self.assertIn("3 tests pass\n- ", ticket.read("log.md"))

    def test_structure_needs_a_real_plan_challenge_and_tolerates_crlf(self):
        self.ticket()
        with open(os.path.join(REPO, "docs/agent-work/_templates/review.md")) as fh:
            self.write("docs/agent-work/ABC-1/review.md", fh.read())
        self.write("docs/agent-work/ABC-1/plan.md", plan().replace("\n", "\r\n"))
        self.commit("crlf plan, untouched review template")
        rows, _ = self.result()
        self.assertEqual(rows["ticket"][0], ci.PASS)
        self.assertEqual(len(rows["structure"][1]), 1)
        self.assertIn("no plan challenge yet", rows["structure"][1][0])
        self.write("docs/agent-work/ABC-1/review.md", "## Plan objections\n\nNo objections.\n")
        self.commit("challenge done")
        self.assertEqual(self.result()[0]["structure"][0], ci.PASS)

    def read(self, rel):
        with open(os.path.join(self.root, rel)) as fh:
            return fh.read()

    def test_ci_requires_exactly_one_ticket(self):
        self.slice_commit(self.SRC, 5)
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertIn("found: none", rows["ticket"][1][0])

    def test_ci_slice_size_and_paths(self):
        self.ticket()
        self.slice_commit(self.SRC, 101)
        self.slice_commit("src/main/java/app/Stray.java", 3)
        self.slice_commit("src/main/java/app/OrderRepository.java", 3, trailer=None)
        self.slice_commit("src/main/java/app/OrderService.java", 3, trailer="S-09")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertEqual(rows["slice-size"][0], ci.FAIL)
        self.assertIn("slice S-01 changes 104 production lines", rows["slice-size"][1][0])
        details = " ".join(rows["slice-paths"][1])
        self.assertIn("Stray.java, outside the slice's paths", details)
        self.assertIn("without a `Slice: S-nn` trailer", details)
        self.assertIn("S-09, which the plan does not define", details)

    def test_ci_tier_floor_and_override(self):
        self.ticket()
        self.write("k8s/deploy.yml", "kind: Deployment\n")
        self.commit("manifest")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertIn("needs at least T2", rows["tier-floor"][1][0])
        self.write("docs/agent-work/ABC-1/log.md",
                   "state: IMPLEMENTING\n- 2026-11-13 override tier-floor by Sam Lee: comment-only manifest change\n")
        self.commit("override")
        rows, failed = self.result()
        self.assertFalse(failed, rows)
        self.assertEqual(rows["tier-floor"][0], ci.OVERRIDDEN)

    def test_ci_breaking_change_and_new_client(self):
        self.ticket()
        self.slice_commit("src/main/java/app/OrderController.java", 3)
        self.assertEqual(self.result()[0]["tier-floor"][0], ci.PASS)
        self.assertEqual(self.result(breaking_api_change=True)[0]["tier-floor"][0], ci.FAIL)
        self.slice_commit("src/main/java/app/client/PayClient.java", 3)
        self.assertEqual(self.result()[0]["tier-floor"][0], ci.FAIL)

    def test_ci_structure(self):
        self.ticket(answer="")
        self.write("docs/agent-work/ABC-1/review.md", review("rejected"))
        self.commit("review")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertEqual(rows["structure"][1], ["Decision D-01 has no approver's answer",
                                                "Objection O-01 is rejected without a reason"])

    def reviewed(self, sha, brief="## Review brief\nBuild and gates pass. Nothing needs your judgement.\n"):
        self.write("docs/agent-work/ABC-1/review.md",
                   review() + "## Diff findings\n### Round 1\n\nReviewed head: `%s`\n\n%s" % (sha, brief))
        return self.commit("diff review")

    def test_ci_review_is_bound_to_the_reviewed_commit(self):
        self.ticket()
        code = self.slice_commit(self.SRC, 10)
        self.assertEqual(self.result()[0]["review"][0], ci.SKIP)
        # a pull request that is ready for review, or a ticket in review, needs the diff review
        self.assertIn("no diff review", self.result(ready=True)[0]["review"][1][0])
        self.write("docs/agent-work/ABC-1/log.md", "state: IN_REVIEW\n")
        self.commit("in review")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertEqual(len(rows["review"][1]), 2)  # no reviewed head, no brief
        self.reviewed(code[:10])
        self.assertEqual(self.result()[0]["review"], (ci.PASS, []))
        # merging the base branch in does not change what was reviewed
        self.git("checkout", "-q", "main")
        self.write("README.md", "unrelated\n")
        self.commit("unrelated change on main")
        self.git("checkout", "-q", "ABC-1-orders")
        self.git("merge", "-q", "--no-edit", "main")
        self.assertEqual(self.result()[0]["review"][0], ci.PASS)
        # a code change after the review needs a new round
        self.slice_commit(self.SRC, 11)
        self.assertIn("changed after the reviewed commit", self.result()[0]["review"][1][0])
        self.reviewed(self.git("rev-parse", "HEAD"), brief="")
        self.assertEqual(self.result()[0]["review"][1], ["review.md has no review brief for the human diff review"])
        self.reviewed("0123456789")
        self.assertIn("not a commit on this branch", self.result()[0]["review"][1][0])
        self.write("docs/agent-work/ABC-1/log.md",
                   "state: IN_REVIEW\n- 2026-11-13 override review by Ana: reviewed in a pairing session\n")
        self.commit("override")
        self.assertEqual(self.result()[0]["review"][0], ci.OVERRIDDEN)

    def test_ci_t0(self):
        self.write("docs/agent-work/ABC-1/plan.md",
                   "---\nticket: ABC-1\ntier: T0\nplan_version: 1\nbase_commit: x\n---\n"
                   "## Goal\nfix\n## Files\n`A.java`\n## Checks\n`./gradlew test`\n")
        self.commit("note")
        self.slice_commit(self.SRC, 20, trailer=None)
        rows, failed = self.result()
        self.assertFalse(failed, rows)
        self.slice_commit("build.gradle", 2, trailer=None)
        self.assertEqual(self.result()[0]["tier-floor"][0], ci.FAIL)

    def test_new_ticket_scaffold(self):
        self.git("checkout", "-q", "-b", "XYZ-7-thing")
        ci.new_ticket(self.root, "XYZ-7", "T1")
        ticket = tk.resolve_ticket(self.root, self.settings)
        self.assertEqual(ticket.id, "XYZ-7")
        self.assertEqual(tk.check_front_matter(ticket.plan(), "XYZ-7"), [])
        self.assertEqual(ticket.log().state, "TRIAGED")
        self.assertTrue(os.path.exists(os.path.join(self.root, "docs/agent-work/XYZ-7/review.md")))

    # ---- driver commands ----------------------------------------------

    def test_slice_and_state_commands(self):
        self.ticket(log="state: PLAN_APPROVED\n\n## Entries\n")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        with self.assertRaises(flow.FlowError):
            flow.slice_step(self.root, "start", "S-09")
        with self.assertRaises(flow.FlowError):
            flow.slice_step(self.root, "review", "S-01")
        flow.slice_step(self.root, "start", "s-01")
        self.assertEqual((ticket.log().state, ticket.log().active_slices()), ("IMPLEMENTING", ["S-01"]))
        with self.assertRaises(flow.FlowError):  # one slice at a time
            flow.slice_step(self.root, "start", "S-02")
        flow.slice_step(self.root, "review", "S-01")
        with self.assertRaises(flow.FlowError):  # WIP limit: review first
            flow.slice_step(self.root, "start", "S-02")
        flow.slice_step(self.root, "start", "S-01")  # fix round
        flow.slice_step(self.root, "review", "S-01")
        flow.slice_step(self.root, "accept", "S-01")
        flow.slice_step(self.root, "start", "S-02")
        self.assertEqual(ticket.log().slice_status, {"S-01": "accepted", "S-02": "started"})
        with self.assertRaises(flow.FlowError):
            flow.set_state(self.root, "BLOCKED", "")
        flow.set_state(self.root, "blocked", "Q-01 waiting on the pay team")
        log = ticket.read("log.md")
        self.assertTrue(log.startswith("state: BLOCKED\n"))
        self.assertIn("state IMPLEMENTING -> BLOCKED: Q-01 waiting on the pay team", log)

    def test_override_command(self):
        self.ticket()
        with self.assertRaises(flow.FlowError):
            flow.override(self.root, "dangerous-action", "no")
        flow.override(self.root, "slice-size", "generated mapper")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(ticket.log().overrides, {"slice-size": "Test Driver: generated mapper"})
        for command in ("./devgent override slice-size because", "./devgent slice accept S-01",
                        "./devgent update --force", "python3 -m devgent override x y"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}), command)
        self.assertIsNone(self.pre("bash", {"command": "./devgent slice review S-01"}))
        self.assertIsNone(self.pre("bash", {"command": "./devgent status"}))

    def test_answer_command(self):
        self.ticket(answer="")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        with self.assertRaises(flow.FlowError):
            flow.answer(self.root, "D-09", "A")
        flow.answer(self.root, "d-01", "B, for guests only")
        self.assertEqual(ticket.plan().decisions[0]["answer"], "B, for guests only")
        self.assertEqual(tk.check_plan_structure(ticket.plan()), [])
        # no answer line yet, and the template's commented example is not a decision
        text = "<!-- example:\n### D-01: x\n- Answer:\n-->\n" + plan().replace("- Answer: A\n", "") + "\n## Alternatives\nNone.\n"
        self.write("docs/agent-work/ABC-1/plan.md", text)
        flow.answer(self.root, "D-01", "A")
        raw = ticket.read("plan.md")
        self.assertTrue(raw.startswith("<!-- example:\n### D-01: x\n- Answer:\n-->"))
        self.assertIn("- Reversible: yes\n- Answer: A\n\n## Alternatives", raw)
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent answer D-01 A"}))

    def test_view_is_generated_from_the_ticket_files(self):
        self.ticket(answer="")
        self.write("docs/agent-work/ABC-1/plan.md", plan(answer="").replace(
            "| SC-02 | Integration | OrderFlowIT.storesOrder |\n", "").replace(
            "Current flow, proposed flow.", "```mermaid\nsequenceDiagram\n  A->>B: <order>\n```"))
        self.write("docs/agent-work/ABC-1/review.md", review("") + (
            "## Diff findings\n### Round 1\n\nReviewed head: `abc1234def`\n\n"
            "| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| F-01 | high | `A.java:3` | <b>null</b> id | check | defect | decide | open |\n"))
        flow.slice_step(self.root, "start", "S-01")
        flow.slice_step(self.root, "review", "S-01")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        model = view.Model(self.settings, ticket)
        self.assertEqual([(kind, ident) for kind, ident, _, _ in model.queue()],
                         [("decision", "D-01"), ("objection", "O-01"), ("slice", "S-01"), ("finding", "F-01")])
        page = view.render(self.settings, ticket)
        self.assertIn('data-decision="D-01"', page)
        self.assertIn("recommended", page)
        self.assertIn("1 gap", page)                       # SC-02 lost its test
        self.assertIn("A-&gt;&gt;B: &lt;order&gt;", page)  # ticket text is escaped, never markup
        self.assertNotIn("<b>null</b>", page)
        self.assertEqual(view.run(self.root), 0)
        self.assertEqual(self.git("status", "--porcelain", "--ignored").count(".html"), 0)

    def next(self, approved=None):
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        approval = (True, "ok") if approved else (False, "no review yet")
        return flow.next_step(self.root, self.settings, ticket, ticket.plan(), ticket.log(), approval)

    def test_next_step_walks_the_workflow(self):
        self.write("docs/agent-work/ABC-1/plan.md", plan().replace("## Test matrix", "## Tests"))
        self.assertIn("not ready for approval", self.next())
        # it says how the agent whose turn it is gets started
        self.assertIn('`./devgent go` starts it, or in a new session: "Use the scout agent. Triage ticket ABC-1',
                      self.next())
        # an open answer is the approver's: the plan is ready to send
        self.ticket(answer="")
        self.assertIn("./devgent submit", self.next())
        self.assertIn("./devgent approve", self.next())
        self.assertIn("slice start S-01", self.next(approved=True))
        flow.slice_step(self.root, "start", "S-01")
        self.assertIn("slice review S-01", self.next(approved=True))
        flow.slice_step(self.root, "review", "S-01")
        self.assertIn("slice accept S-01", self.next(approved=True))
        flow.slice_step(self.root, "accept", "S-01")
        self.assertIn("slice start S-02", self.next(approved=True))
        for step in ("start", "review", "accept"):
            flow.slice_step(self.root, step, "S-02")
        # the last accept moves the ticket into review
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(ticket.log().state, "IN_REVIEW")
        self.assertIn("state IMPLEMENTING -> IN_REVIEW: all slices accepted", ticket.read("log.md"))
        self.assertIn("review the diff", self.next(approved=True))

    # ---- idea mode: agree, build, true up -----------------------------------

    IDEA = """---
ticket: ABC-1
tier: {tier}
mode: idea
plan_version: 1
---
# Idea plan: ABC-1

## Problem and outcome
Today: orders without a customer id are stored.

## Approach
Validate in the service; the controller stays as it is.

## Slices
### S-01: validation
- Paths: `src/main/java/app/OrderService.java`, `src/test/java/app/**`{more}

## Decide as we build
- The error text: settled in S-01.
"""

    def idea(self, tier="T1", more="", log="state: PLANNING\n"):
        self.write("docs/agent-work/ABC-1/plan.md", self.IDEA.format(tier=tier, more=more))
        self.write("docs/agent-work/ABC-1/log.md", log)
        if self.git("status", "--porcelain"):
            self.commit("ABC-1 idea plan")
        return self.git("rev-parse", "HEAD")

    def test_idea_mode_builds_on_the_drivers_agreement(self):
        self.idea(log="state: PLANNING\n- 2026-12-10 slice S-01 started\n")
        self.assertIn("agrees to the idea plan", self.pre("edit", {"path": self.SRC}))
        # only a person agrees
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent agree"}))
        args = {"path": "docs/agent-work/ABC-1/log.md", "new_str": "- 2026-12-10 agreed idea by me [plan v1]"}
        self.assertIn("written by a human", self.pre("edit", args, agentName="architect"))
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        # an agreement is typed at a terminal: without one, or without a yes, nothing is recorded
        with self.assertRaises(flow.FlowError) as caught, contextlib.redirect_stdout(io.StringIO()):
            flow.agree(self.root)
        self.assertIn("needs a terminal", str(caught.exception))
        self.assertEqual(self.conduct(flow.agree, ["n"])[0], 1)
        self.assertIsNone(ticket.log().agreed)
        code, _, text = self.conduct(flow.agree, ["y"])
        self.assertIn("S-01: validation", text)
        self.assertEqual(ticket.log().agreed, "Test Driver [plan v1]")
        # no pull request and no approval, and the slice still bounds the write
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.assertIn("slice-paths", self.pre("edit", {"path": "src/main/java/app/Other.java"}))
        # the plan may change between slices without anyone approving again
        self.idea(more=", `src/main/java/app/Other.java`", log=ticket.read("log.md"))
        self.assertIsNone(self.pre("edit", {"path": "src/main/java/app/Other.java"}))

    def test_idea_mode_stops_at_a_higher_tier_and_leaves_plan_first_files_to_an_approved_plan(self):
        log = "state: PLANNING\n- 2026-12-10 agreed idea by Test Driver [plan v1]\n- 2026-12-10 slice S-01 started\n"
        more = ", `src/main/resources/db/migration/**`, `.github/workflows/**`"
        self.idea(more=more, log=log)
        migration = "src/main/resources/db/migration/V2__add.sql"
        self.assertIn("tier-floor", self.pre("create", {"path": migration}))
        # raised to T2, a migration is built in idea mode; a workflow file is not
        commit = self.idea(tier="T2", more=more, log=log)
        self.assertIsNone(self.pre("create", {"path": migration}))
        reason = self.pre("create", {"path": ".github/workflows/deploy.yml"})
        self.assertIn("plan-approval", reason)
        self.assertIn("tier rule ci-and-deployment", reason)
        self.assertIsNone(self.pre("create", {"path": ".github/workflows/deploy.yml"}, approved=[commit]))
        # a repository says which of its rules need the plan first
        self.assertEqual(self.settings.plan_first(".github/devgent.yml"), "workflow-gates")
        self.assertIsNone(self.settings.plan_first(migration, True))
        with open(os.path.join(REPO, config.SETTINGS_PATH)) as fh:
            good = fh.read()
        tuned = config.load_settings(self.root, good.replace("  - name: database-migrations\n",
                                                             "  - name: database-migrations\n    plan_first: true\n"))
        self.assertEqual(tuned.plan_first(migration, True), "database-migrations")
        with self.assertRaises(config.ConfigError):
            config.load_settings(self.root, good.replace("  - name: database-migrations\n",
                                                         "  - name: database-migrations\n    plan_first: maybe\n"))

    def test_idea_mode_walks_from_the_approach_to_the_true_up(self):
        self.idea()
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")

        def act(approved=False):
            plan_, log = ticket.plan(), ticket.log()
            approval = (True, "ok") if approved else flow._approval(self.root, self.settings, ticket, plan_, log)
            return flow.next_action(self.root, self.settings, ticket, plan_, log, approval)
        # an idea plan with no approach is the architect's turn, with the driver
        self.write("docs/agent-work/ABC-1/plan.md", self.IDEA.format(tier="T1", more="").replace("## Approach", "## Notes"))
        action, text = act()
        self.assertEqual(action[:2], ("agent", "architect"))
        self.assertIn("Work out the approach", action[2])
        with self.assertRaises(flow.FlowError) as caught:
            flow.agree(self.root)
        self.assertIn("`## Approach`", str(caught.exception))
        self.idea()
        action, text = act()
        self.assertIsNone(action)
        self.assertIn("./devgent agree", text)
        self.assertEqual(self.conduct(flow.agree, ["y"])[0], 0)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(act()[0], ("slice-start", "S-01"))
            for step in ("start", "review"):
                flow.slice_step(self.root, step, "S-01")
            self.assertEqual(act()[0], ("accept", "S-01"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                flow.slice_step(self.root, "accept", "S-01")
        # the last accept does not start the review: the plan is trued up first
        self.assertIn("trues up the plan", out.getvalue())
        self.assertEqual(ticket.log().state, "IMPLEMENTING")
        action, text = act()
        self.assertEqual(action[:2], ("agent", "architect"))
        self.assertIn("True up the plan", action[2])
        self.assertIn("another slice", text)
        # another slice instead: building goes on, still without an approval
        self.idea(more="\n\n### S-02: storage\n- Paths: `src/main/java/app/OrderRepository.java`",
                  log=ticket.read("log.md"))
        self.assertEqual(act()[0], ("slice-start", "S-02"))
        with contextlib.redirect_stdout(io.StringIO()):
            for step in ("start", "review", "accept"):
                flow.slice_step(self.root, step, "S-02")
        # trued up: the full plan, still marked as an idea ticket, goes the normal way
        self.write("docs/agent-work/ABC-1/plan.md", plan(answer="").replace("tier: T1\n", "tier: T1\nmode: idea\n"))
        self.write("docs/agent-work/ABC-1/review.md", review())
        self.assertEqual(act()[0], ("submit",))
        self.assertEqual(act(approved=True)[0], ("state", "IN_REVIEW"))

    def test_idea_mode_in_ci_start_and_stats(self):
        import datetime
        self.idea(log="state: IMPLEMENTING\n- 2026-12-01T09:00Z ticket started, tier T1, idea mode, by Ana\n"
                      "- 2026-12-01T10:30Z agreed idea by Ana [plan v1]\n- 2026-12-01T10:40Z slice S-01 started\n"
                      "- 2026-12-01T11:00Z adapt S-01: the validator moved to the service\n")
        self.slice_commit(self.SRC, 20)
        rows, failed = self.result()
        self.assertFalse(failed, rows)
        self.assertIn("idea mode", rows["structure"][1][0])
        # ready for review means trued up: the full plan and its challenge are due
        rows, failed = self.result(ready=True)
        self.assertEqual(rows["structure"][0], ci.FAIL)
        self.assertIn("`## Requirements`", " ".join(rows["structure"][1]))
        bad = tk.Plan(self.IDEA.format(tier="T0", more=""))
        self.assertIn("idea mode at T0", " ".join(tk.check_front_matter(bad, "ABC-1")))

        s = stats.TicketStats(tk.Ticket(self.root, self.settings, "ABC-1"), now=datetime.datetime(2026, 12, 1, 12, 0))
        self.assertEqual(s.phase("planning")[0], datetime.timedelta(minutes=90))
        self.assertIsNone(s.phase("start wait"))
        self.assertEqual((s.idea, s.adaptations), (True, 1))
        self.assertIn("idea agreed", stats.one(s))
        self.assertIn("adaptations 1", stats.one(s))
        self.assertIn("T1*", stats.table([s]))
        self.assertTrue(stats.csv_text([s]).splitlines()[1].endswith(",idea,1"))

        self.git("checkout", "-q", "main")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            flow.start(self.root, "XYZ-7", here=True, idea=True, tier="T0")
        self.assertIn("idea mode starts at T1", out.getvalue())
        started = tk.Ticket(self.root, self.settings, "XYZ-7")
        self.assertEqual((started.plan().idea, started.plan().tier), (True, "T1"))
        self.assertEqual(tk.check_front_matter(started.plan(), "XYZ-7"), [])
        self.assertIn("idea mode, by Test Driver", started.read("log.md"))

    # ---- one command per handoff: next, submit, approve, ready ---------------

    PR = {"number": 7, "url": "https://example.test/pull/7", "isDraft": True}
    github_times = None  # what GitHub says about the pull request: (opened, [(approved, by)])
    github_ready = None  # and when it left draft

    def origin(self):
        remote = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, remote, True)
        subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
        self.git("remote", "add", "origin", remote)
        self.git("push", "-q", "origin", "main")
        return remote

    def conduct(self, command, replies=(), pr=None, approved=False):
        """Run a flow command with a person's replies and GitHub stood in for.
        Returns (exit code or the error's text, commands sent to the remote, printed text)."""
        sent, replies = [], list(replies)
        real = flow._run

        def run(root, argv, stdin=None):
            sent.append(argv)
            return real(root, argv, stdin) if argv[0] == "git" else self.PR["url"]

        stand_ins = ((flow, "_run", run), (flow, "_ask", lambda prompt: replies.pop(0) if replies else ""),
                     (flow, "_pull_request", lambda root: pr),
                     (flow, "_pull_request_times", lambda root: self.github_times),
                     (flow, "_ready_time", lambda root: self.github_ready),
                     (tk, "plan_approval", lambda root, ticket, **kw: (approved, "test")))
        saved = [(module, name, getattr(module, name)) for module, name, _ in stand_ins]
        for module, name, value in stand_ins:
            setattr(module, name, value)
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                code = command(self.root)
        except flow.FlowError as exc:
            code = str(exc)
        finally:
            for module, name, value in saved:
                setattr(module, name, value)
        return code, sent, out.getvalue()

    def test_submit_commits_the_record_and_asks_before_sending(self):
        remote = self.origin()
        self.ticket(answer="")
        self.write("docs/agent-work/ABC-1/log.md", "state: PLANNING\n- 2026-12-01 note plan challenged\n")
        self.write("notes.txt", "not the ticket's\n")
        code, sent, text = self.conduct(flow.submit, ["n"])
        self.assertEqual((code, sent), ("stopped: nothing was sent", []))
        self.assertIn("push branch ABC-1-orders to origin", text)
        self.assertNotIn("ticket sent", tk.Ticket(self.root, self.settings, "ABC-1").read("log.md"))
        self.assertIn("open a draft pull request", text)
        # the ticket folder is committed, and nothing else
        self.assertEqual(self.git("log", "-1", "--format=%s"), "ABC-1: ticket record")
        self.assertEqual(self.git("status", "--porcelain"), "?? notes.txt")
        code, sent, text = self.conduct(flow.submit, ["y"])
        self.assertEqual(code, 0)
        self.assertEqual(sent[0], ["git", "push", "-u", "origin", "ABC-1-orders"])
        self.assertEqual(sent[1][:6], ["gh", "pr", "create", "--fill", "--body-file", "-"])
        self.assertIn("--draft", sent[1])
        self.assertIn("Decision D-01 has no approver's answer", text)  # the gates ran and were shown
        self.assertIn("the approver runs `./devgent approve`", text)
        pushed = subprocess.run(["git", "-C", remote, "rev-parse", "ABC-1-orders"], check=True,
                                stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
        self.assertEqual(pushed, self.git("rev-parse", "HEAD"))
        # nothing new: no question, nothing sent
        code, sent, text = self.conduct(flow.submit, [], pr=self.PR)
        self.assertEqual((code, sent), (0, []))
        self.assertIn("nothing to send", text)
        # a T0 pull request is not a draft
        self.write("docs/agent-work/ABC-1/plan.md",
                   "---\nticket: ABC-1\ntier: T0\nplan_version: 1\n---\n## Goal\nx\n## Files\ny\n## Checks\nz\n")
        code, sent, _ = self.conduct(flow.submit, ["y"])
        self.assertEqual(self.git("log", "-2", "--format=%s"), "ABC-1: ticket record\nABC-1: task note")
        self.assertNotIn("--draft", sent[1])
        # the first send is an entry in the log, with its time
        log = tk.Ticket(self.root, self.settings, "ABC-1").read("log.md")
        self.assertRegex(log, r"(?m)^- \d{4}-\d\d-\d\dT\d\d:\d\dZ ticket sent: pull request opened$")

    def test_approve_answers_disposes_and_approves_after_a_yes(self):
        self.origin()
        self.ticket(answer="")
        self.write("docs/agent-work/ABC-1/review.md", review(disposition=""))
        self.commit("challenge")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertIn("no pull request yet", self.conduct(flow.approve)[0])
        # left open: saved, not approved, nothing sent
        code, sent, text = self.conduct(flow.approve, ["B, guests only", ""], pr=self.PR)
        self.assertIn("not approved, 1 still open", code)
        self.assertEqual(sent, [])
        self.assertIn("A: Reject with 400.", text)
        self.assertIn("recommendation: A, because", text)
        self.assertEqual(ticket.plan().decisions[0]["answer"], "B, guests only")
        # a rejection without a reason is asked again; then the person says yes
        code, sent, text = self.conduct(flow.approve, ["rejected", "rej out of scope | for now", "y"], pr=self.PR)
        self.assertEqual(code, 0)
        self.assertIn("a rejected objection needs a reason", text)
        self.assertIn("| O-01 | No timeout scenario | rejected | out of scope \\| for now |", ticket.read("review.md"))
        self.assertEqual(tk.check_review_structure(ticket.read("review.md"), self.settings), [])
        self.assertEqual(self.git("log", "-1", "--format=%s"), "ABC-1: answers and dispositions")
        self.assertEqual([c[:4] for c in sent], [["git", "push", "-u", "origin"], ["gh", "pr", "review", "--approve"]])
        # the driver pushed since: the plan here may not be the one the pull request shows
        self.git("push", "-q", "origin", "ABC-1-orders")
        clone = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, clone, True)
        subprocess.run(["git", "clone", "-q", "-b", "ABC-1-orders", self.git("remote", "get-url", "origin"), clone],
                       check=True)
        for args in (("config", "user.name", "D"), ("config", "user.email", "d@e"),
                     ("commit", "-q", "--allow-empty", "-m", "plan v2"), ("push", "-q")):
            subprocess.run(["git", "-C", clone] + list(args), check=True)
        error, sent, _ = self.conduct(flow.approve, ["y"], pr=self.PR)
        self.assertIn("has 1 newer commits than this checkout", error)
        self.assertEqual(sent, [])
        self.write("docs/agent-work/ABC-1/plan.md", plan("T0"))
        self.assertIn("no plan approval", self.conduct(flow.approve, pr=self.PR)[0])

    def test_dispose_writes_one_objection_row(self):
        self.ticket()
        self.write("docs/agent-work/ABC-1/review.md", review(disposition=""))
        code, text = self.run_cli("dispose", "o-01", "deferred", "Ana,", "next", "sprint")
        self.assertEqual((code, text), (0, "O-01: deferred (Ana, next sprint)\n"))
        for args in (("O-09", "accepted"), ("O-01", "maybe"), ("O-01", "deferred")):
            with self.assertRaises(flow.FlowError):
                flow.dispose(self.root, *args)
        # a note with no column to take it is an error, not a silent success
        self.write("docs/agent-work/ABC-1/review.md", review(disposition="").replace("Reason or owner", "Why"))
        with self.assertRaises(flow.FlowError) as ctx:
            flow.dispose(self.root, "O-01", "rejected", "out of scope")
        self.assertIn("Reason or owner", str(ctx.exception))

    def test_next_runs_the_step_that_is_due(self):
        self.origin()
        self.ticket(log=self.APPROVED_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        # not approved: next is submit, which asks first
        code, sent, text = self.conduct(flow.advance, ["n"])
        self.assertEqual((code, sent), ("stopped: nothing was sent", []))
        # approved: next starts the slice and names the agent to hand it to
        code, sent, text = self.conduct(flow.advance, approved=True)
        self.assertEqual((code, sent, ticket.log().active_slices()), (0, [], ["S-01"]))
        self.assertIn("Use the implementer agent to build S-01", text)
        # a person's or an agent's turn: next changes nothing
        before = ticket.read("log.md")
        self.assertIn("next: the implementer is on S-01", self.conduct(flow.advance, approved=True)[2])
        self.assertEqual(ticket.read("log.md"), before)

    def test_ready_needs_passing_gates_and_a_yes(self):
        self.origin()
        self.ticket()
        code = self.slice_commit(self.SRC, 10)
        self.write("docs/agent-work/ABC-1/log.md", "state: IN_REVIEW\n- 2026-12-01 slice S-01 accepted\n"
                                                   "- 2026-12-01 slice S-02 accepted\n")
        self.assertIn("no pull request yet", self.conduct(flow.ready)[0])
        # failing gates are shown and named in the question, and a no sends nothing
        error, sent, text = self.conduct(flow.ready, ["n"], pr=self.PR)
        self.assertEqual((error, sent), ("stopped: nothing was sent", []))
        self.assertIn("no diff review", text)
        self.assertIn("CI will fail the pull request the same way", text)
        self.assertIn("ready for review, with gates failing", text)
        self.reviewed(code[:10])
        self.assertIn("./devgent ready", self.next(approved=True))
        code, sent, text = self.conduct(flow.ready, ["y"], pr=self.PR)
        self.assertEqual(code, 0)
        self.assertEqual([c[:3] for c in sent], [["git", "push", "-u"], ["gh", "pr", "edit"], ["gh", "pr", "ready"],
                                                 ["git", "push", "-u"]])  # the last carries the log entry
        self.assertIn("ticket ready for the diff review", tk.Ticket(self.root, self.settings, "ABC-1").read("log.md"))
        self.assertIn("mark pull request #7 ready for review", text)
        # once it is ready the next step is the approver's, until a fix round reopens the review
        self.assertIn("the pull request is ready", self.next(approved=True))
        self.assertEqual(self.conduct(flow.advance, approved=True)[1], [])
        # a fix round on a pull request that is no longer a draft: ready is recorded again, once
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        ticket.append_log("state IMPLEMENTING -> IN_REVIEW: all slices accepted")
        self.assertIn("./devgent ready", self.next(approved=True))
        code, sent, text = self.conduct(flow.ready, ["y"], pr=dict(self.PR, isDraft=False))
        self.assertIn("record that in log.md and push the entry", text)
        self.assertEqual(ticket.read("log.md").count("ticket ready for the diff review"), 2)
        self.assertIn("the pull request is ready", self.next(approved=True))

    # ---- approval.plan: driver ------------------------------------------------

    def act(self):
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        plan_, log = ticket.plan(), ticket.log()
        return flow.next_action(self.root, self.settings, ticket, plan_, log,
                                flow._approval(self.root, self.settings, ticket, plan_, log))

    def test_the_driver_approves_the_plan_where_the_settings_say_so(self):
        self.ticket()
        self.assertIn("a second person approves", self.conduct(flow.agree)[0])
        self.driver_approves()
        self.ticket(answer="")
        self.write("docs/agent-work/ABC-1/review.md", review(disposition=""))
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        action, text = self.act()
        self.assertEqual(action, ("agree",))
        self.assertIn("./devgent agree", text)
        # no code before the agreement, and only a person writes it
        self.assertIn("before the driver agrees to the plan", self.pre("edit", {"path": self.SRC}))
        args = {"path": "docs/agent-work/ABC-1/log.md", "new_str": "- 2026-12-10 agreed plan by me [plan v1 0123456789ab]"}
        self.assertIn("written by a human", self.pre("edit", args, agentName="architect"))
        self.assertIn("dangerous-action", self.pre("bash", {"command": "echo '- agreed plan by me' >> log.md"}))
        # the decision and the objection are the driver's to answer first
        error, sent, _ = self.conduct(flow.agree, ["", ""])
        self.assertIn("not agreed, 2 still open", error)
        self.assertIsNone(ticket.log().plan_agreed)
        # the answers alone are not the agreement: that is a typed yes, at a terminal
        self.assertEqual(self.conduct(flow.agree, ["A as recommended", "accepted", "n"])[0], 1)
        self.assertIsNone(ticket.log().plan_agreed)
        with self.assertRaises(flow.FlowError) as caught, contextlib.redirect_stdout(io.StringIO()):
            flow.agree(self.root)
        self.assertIn("needs a terminal", str(caught.exception))
        code, sent, text = self.conduct(flow.agree, ["y"])
        self.assertEqual((code, sent), (0, []))  # nothing goes to GitHub
        self.assertEqual(ticket.log().plan_agreed, ("Test Driver", tk.plan_digest(self.root, ticket)))
        self.assertIn("- Answer: A as recommended", ticket.read("plan.md"))
        self.assertEqual(self.git("status", "--porcelain"), "")  # the record is committed
        self.assertIn("already agreed", self.conduct(flow.agree)[2])
        # the slices then work as always
        self.assertEqual(self.act()[0], ("slice-start", "S-01"))
        flow.slice_step(self.root, "start", "S-01")
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.assertIn("slice-paths", self.pre("edit", {"path": "src/main/java/app/Other.java"}))
        # any change to the plan needs the agreement again; line endings alone are no change
        agreed = ticket.read("plan.md")
        with open(os.path.join(self.root, "docs/agent-work/ABC-1/plan.md"), "w", newline="") as fh:
            fh.write(agreed.replace("\n", "\r\n"))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        self.write("docs/agent-work/ABC-1/plan.md", agreed.replace("Reject orders", "Refuse orders"))
        self.assertIn("changed after Test Driver agreed", self.pre("edit", {"path": self.SRC}))
        self.assertEqual(self.act()[0], ("agree",))
        self.assertIn("changed after Test Driver agreed", self.conduct(flow.ready, ["n"], pr=self.PR)[2])
        self.assertEqual(self.conduct(flow.agree, ["y"])[0], 0)
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        # a plan version with words in it is still an agreement the hook reads
        self.write("docs/agent-work/ABC-1/plan.md", ticket.read("plan.md").replace("plan_version: 1", "plan_version: 2 (after mismatch)"))
        self.assertEqual(self.conduct(flow.agree, ["y"])[0], 0)
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))

    def test_an_agent_cannot_put_an_agreement_together_from_harmless_edits(self):
        self.driver_approves()
        self.ticket(log="state: PLANNING\n- 2026-12-10 slice S-01 started\n")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        log, digest = "docs/agent-work/ABC-1/log.md", tk.plan_digest(self.root, ticket)
        self.assertIn("before the driver agrees", self.pre("edit", {"path": self.SRC}))
        # edit 1 has none of the words and is no entry; edit 2 would turn it into one, and is refused
        first = {"path": log, "old_str": "- 2026-12-10 slice S-01 started\n",
                 "new_str": "- 2026-12-10 slice S-01 started\n- 2026-12-11 agXX plan by me [plan v1 %s]\n" % digest}
        self.assertIsNone(self.pre("edit", first, agentName="architect"))
        self.write(log, ticket.read("log.md").replace(first["old_str"], first["new_str"]))
        for second in ({"path": log, "old_str": "XX", "new_str": "reed"},
                       {"path": log, "edits": [{"oldString": "XX", "newString": "re"}, {"oldString": "agre ", "newString": "agreed "}]},
                       {"path": log, "old_str": "agXX plan", "new_str": "agreed plan"}):
            self.assertIn("would leave log.md with", self.pre("edit", second, agentName="architect"), second)
        self.assertIn("would leave log.md with", self.pre("edit", {"path": log, "old_str": "S-01 started", "new_str": "S-01 accepted"}))
        self.assertIn("would leave log.md with", self.pre("create", {
            "path": log, "file_text": "state: PLANNING\n- 2026-12-11 agreed plan by me [plan v1 %s]\n" % digest}))
        self.assertIn("before the driver agrees", self.pre("edit", {"path": self.SRC}))
        # an agent's own entries, and a rewrite that keeps the human ones, still pass
        self.assertIsNone(self.pre("edit", {"path": log, "old_str": "XX", "new_str": "YY"}, agentName="architect"))
        self.assertIsNone(self.pre("edit", {"path": log, "new_str": "- 2026-12-11 mismatch S-01: the port is taken"}))

    def test_a_looser_approval_on_the_tickets_branch_does_not_count_until_it_is_merged(self):
        self.ticket(log="state: IMPLEMENTING\n- 2026-12-10 slice S-01 started\n")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        # the branch says the driver approves and drops the plan-first rules; the default branch says neither
        self.plan_approver("driver")
        path = os.path.join(self.root, config.SETTINGS_PATH)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        self.write(config.SETTINGS_PATH, text.replace("plan_first: true", "plan_first: false"))
        self.assertEqual(config.load_settings(self.root).plan_approver, "driver")
        held = tk.load_settings(self.root)
        self.assertEqual((held.plan_approver, sorted(held.tightened)), ("second-person", ["approval.plan", "plan_first"]))
        self.assertEqual(held.plan_first(".github/workflows/ci.yml"), "ci-and-deployment")
        ticket.append_log("agreed plan by Someone [plan v1 %s]" % tk.plan_digest(self.root, ticket))
        self.assertIn("no source edits before plan approval", self.pre("edit", {"path": self.SRC}))
        self.assertIn("a second person approves", self.conduct(flow.agree, ["y"])[0])
        self.assertIn("the default branch does not yet", self.conduct(flow.status)[2])
        # committing it on the branch changes nothing; on the default branch it counts
        self.git("commit", "-q", "-am", "loosen")
        self.assertEqual(tk.load_settings(self.root).plan_approver, "second-person")
        self.git("branch", "-f", "main", "HEAD")
        held = tk.load_settings(self.root)
        self.assertEqual((held.plan_approver, held.tightened), ("driver", []))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        # a stricter setting on the branch holds at once
        self.plan_approver("second-person")
        self.assertEqual(tk.load_settings(self.root).plan_approver, "second-person")

    def test_start_commits_the_ticket_folder_so_the_tier_cannot_be_lowered_before_the_first_commit(self):
        self.driver_approves()
        self.git("checkout", "-q", "-b", "XYZ-7")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            flow.start(self.root, "XYZ-7", "T1", here=True)
        self.assertIn("committed docs/agent-work/XYZ-7 (XYZ-7: ticket started, tier T1)", out.getvalue())
        self.assertEqual(self.git("status", "--porcelain"), "")
        # nothing else is committed yet; a plan.md that now says T0 does not open the door
        plan_md = "docs/agent-work/XYZ-7/plan.md"
        with open(os.path.join(self.root, plan_md), encoding="utf-8") as fh:
            text = fh.read()
        self.write(plan_md, text.replace("tier: T1", "tier: T0"))
        reason = self.pre("edit", {"path": self.SRC})
        self.assertIn("tier-floor", reason)
        self.assertIn("declared T1 earlier and now says T0", reason)

    def test_blocked_commands_are_blocked_only_where_devgent_is_the_command(self):
        self.ticket()
        blocked = ("./devgent add spec.yml --as spec", "cd x && ./devgent add - --as note --name n",
                   "python3 -m devgent add ORD-1", "DEVGENT_GUIDE=x ./devgent guide brief",
                   "echo hi\n./devgent add --remove spec.yml", ".\\devgent.cmd add spec.yml")
        allowed = ("./devgent add", "./devgent add; ls", "git -C ../devgent add -A", "ls devgent add",
                   "grep -r 'devgent add' README.md", "cat docs/devgent guide full.md", "./devgent guide",
                   "./devgent help add", "git add devgent")
        for command in blocked:
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}) or "", command)
        for command in allowed:
            self.assertIsNone(self.pre("bash", {"command": command}), command)

    def test_the_drivers_agreement_leaves_plan_first_files_to_a_second_person(self):
        self.driver_approves()
        self.write("docs/agent-work/ABC-1/plan.md",
                   plan("T2").replace("`src/test/java/app/**`", "`src/test/java/app/**`, `.github/workflows/**`")
                   + "\n## Alternatives\nNone that keeps the contract.\n")
        self.write("docs/agent-work/ABC-1/log.md", "state: PLANNING\n")
        self.write("docs/agent-work/ABC-1/review.md", review())
        self.commit("ABC-1 plan")
        code, _, text = self.conduct(flow.agree, ["y"])
        self.assertEqual(code, 0)
        # the driver is told at the agreement, not at the implementer's first refused edit
        self.assertIn("note: S-01 reaches files under the tier rule ci-and-deployment", text)
        self.assertIn("S-01 also needs a second person's approval", self.conduct(flow.status)[2])
        flow.slice_step(self.root, "start", "S-01")
        self.assertIsNone(self.pre("edit", {"path": self.SRC}))
        reason = self.pre("create", {"path": ".github/workflows/deploy.yml"})
        self.assertIn("the driver's agreement does not cover", reason)
        self.assertIn("tier rule ci-and-deployment", reason)
        commit = self.git("rev-parse", "HEAD")
        self.assertIsNone(self.pre("create", {"path": ".github/workflows/deploy.yml"}, approved=[commit]))

    def record_stays_local(self):
        """Switch the repository to `record.commit: false` (with the driver approving), on main."""
        self.plan_approver("driver")
        path = os.path.join(self.root, config.SETTINGS_PATH)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text.replace("record:\n  commit: true", "record:\n  commit: false"))
        self.git("commit", "-q", "-am", "ticket folders stay out of git")
        self.git("branch", "-f", "main", "HEAD")
        self.settings = tk.load_settings(self.root)

    def test_a_ticket_folder_can_stay_out_of_git(self):
        self.record_stays_local()
        self.assertFalse(self.settings.commit_record)
        commits = lambda where: subprocess.run(["git", "-C", where, "rev-list", "--count", "HEAD"], check=True,
                                               stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
        status = lambda where: subprocess.run(["git", "-C", where, "status", "--porcelain", "--untracked-files=all"],
                                              check=True, stdout=subprocess.PIPE, universal_newlines=True).stdout
        before = commits(self.root)
        self.git("checkout", "-q", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            flow.start(self.root, "XYZ-7", "T1", paths=[self.SRC])
        wt = os.path.join(self.worktrees, "XYZ-7")
        self.assertIn("docs/agent-work/XYZ-7 is kept out of git", out.getvalue())
        self.assertTrue(os.path.exists(os.path.join(wt, "docs/agent-work/XYZ-7/plan.md")))
        self.assertEqual((commits(wt), status(wt)), (before, ""))  # nothing committed, nothing for `git add -A`
        # a new template is still seen by git
        with open(os.path.join(wt, "docs/agent-work/_templates/new.md"), "w") as fh:
            fh.write("x\n")
        self.assertIn("_templates/new.md", status(wt))
        os.remove(os.path.join(wt, "docs/agent-work/_templates/new.md"))
        # the plan is agreed to and checked from disk; still no commit
        for name, text in (("plan.md", plan()), ("review.md", review())):
            with open(os.path.join(wt, "docs/agent-work/XYZ-7", name), "w") as fh:
                fh.write(text.replace("ABC-1", "XYZ-7"))
        real = flow._ask
        flow._ask = lambda prompt: "y"
        self.addCleanup(setattr, flow, "_ask", real)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(flow.agree(wt), 0)
            flow.status(wt)
        self.assertNotIn("committed docs/agent-work", out.getvalue())
        self.assertIn("is kept out of git (`record.commit: false`)", out.getvalue())
        self.assertEqual((commits(wt), status(wt)), (before, ""))
        report = ci.run(wt, "main", local=True)
        self.assertFalse(report.failed, report.text())
        self.assertIn(("structure", ci.PASS), [(gate, result) for gate, result, _ in report.rows])
        # CI has no ticket folder to read: it says so and checks nothing
        report = ci.run(self.root, "main")
        self.assertEqual([(gate, result) for gate, result, _ in report.rows], [("gates", ci.SKIP)])
        # a second person approves on the pull request, which needs the plan there
        with self.assertRaises(config.ConfigError) as ctx:
            config.load_settings(self.root, "tier_rules: []\napproval:\n  plan: second-person\nrecord:\n  commit: false\n")
        self.assertIn("needs record.commit: true", str(ctx.exception))

    def test_go_offers_to_discuss_what_is_open_with_the_architect(self):
        self.driver_approves()
        self.ticket(answer="")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        launched = []

        def agent(root, settings, role, task, show_only=False):
            launched.append((role, task))
            flow.answer(root, "D-01", "A agreed in the session", quiet=True)  # what the architect writes down

        real, flow._launch = flow._launch, agent
        self.addCleanup(setattr, flow, "_launch", real)
        # a no answers at the terminal as before: no session, and nothing agreed without an answer
        code, _, text = self.conduct(flow.go, ["n", "", "n"])
        self.assertIn("1 open for you to decide:\n  - Decision D-01 has no approver's answer", text)
        self.assertEqual((launched, ticket.log().plan_agreed), ([], None))
        # a yes starts the architect on the open items; the agreement is still asked for afterwards
        code, _, text = self.conduct(flow.go, ["y", "n"])
        self.assertEqual([role for role, _ in launched], ["architect"])
        self.assertIn("one item at a time", launched[0][1])
        self.assertIn("this command then asks for your agreement", text)
        self.assertIn("waits for your agreement", text.split("asks for your agreement")[1])
        self.assertIsNone(ticket.log().plan_agreed)
        # with nothing left open the session is not offered again
        code, _, text = self.conduct(flow.go, ["n"])
        self.assertNotIn("open for you to decide", text)
        self.assertEqual(len(launched), 1)

    def test_go_asks_for_the_agreement_and_ready_opens_the_pull_request(self):
        self.driver_approves()
        self.origin()
        self.ticket()
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        launched = []
        real, flow._launch = flow._launch, lambda root, settings, role, task, show_only=False: launched.append(role)
        self.addCleanup(setattr, flow, "_launch", real)
        code, sent, text = self.conduct(flow.go, ["n"])
        self.assertIn("waits for your agreement", text)
        self.assertEqual((ticket.log().plan_agreed, launched), (None, []))
        self.assertIn("next: the plan is complete", self.conduct(flow.advance)[2])
        # a yes records it, starts the first slice and hands it to the implementer
        code, sent, text = self.conduct(flow.go, ["y"])
        self.assertEqual((code, sent, launched), (0, [], ["implementer"]))
        self.assertEqual(ticket.log().slice_status, {"S-01": "started"})
        self.assertIn("plan approval yes (the driver's", self.conduct(flow.status)[2])
        # at the end `ready` opens the pull request, not a draft, since nothing was sent before
        code = self.slice_commit(self.SRC, 10)
        for entry in ("slice S-01 awaiting-review", "slice S-01 accepted", "slice S-02 started",
                      "slice S-02 awaiting-review", "slice S-02 accepted"):
            ticket.append_log(entry)
        flow.set_state(self.root, "IN_REVIEW", "")
        self.commit("log")
        self.reviewed(self.git("rev-parse", "HEAD")[:10])
        action, text = self.act()
        self.assertEqual(action, ("ready",))
        self.assertIn("opens the pull request if there is none", text)
        code, sent, text = self.conduct(flow.ready, ["y"])
        self.assertEqual(code, 0)
        self.assertEqual([c[:3] for c in sent], [["git", "push", "-u"], ["gh", "pr", "create"], ["git", "push", "-u"]])
        self.assertNotIn("--draft", sent[1])
        self.assertIn("open a pull request for it, ready for review", text)
        self.assertIn("your team's pull request review covers the diff", text)
        log = ticket.read("log.md")
        self.assertIn("ticket ready for the diff review", log)
        self.assertNotIn("ticket sent", log)

    def test_stats_time_planning_to_the_drivers_agreement(self):
        import datetime
        self.ticket(log="state: IMPLEMENTING\n- 2026-12-01T09:00Z ticket started, tier T1, by Ana\n"
                        "- 2026-12-01T10:30Z agreed plan by Ana [plan v1 0123456789ab]\n"
                        "- 2026-12-01T10:40Z slice S-01 started\n")
        s = stats.TicketStats(tk.Ticket(self.root, self.settings, "ABC-1"), now=datetime.datetime(2026, 12, 1, 12, 0))
        self.assertEqual(s.phase("planning")[0], datetime.timedelta(minutes=90))
        self.assertIsNone(s.phase("plan approval"))
        self.assertEqual(s.phase("start wait")[0], datetime.timedelta(minutes=10))
        text = stats.one(s)
        self.assertIn("plan agreed", text)
        self.assertNotIn("plan sent", text)
        # a revised plan agreed again later, and a draft opened to share, leave planning where it ended
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.write("docs/agent-work/ABC-1/log.md", ticket.read("log.md")
                   + "- 2026-12-01T10:45Z ticket sent: pull request opened\n"
                   + "- 2026-12-01T15:00Z agreed plan by Ana [plan v2 0123456789ab]\n")
        s = stats.TicketStats(ticket, now=datetime.datetime(2026, 12, 1, 16, 0))
        self.assertEqual(s.phase("planning")[0], datetime.timedelta(minutes=90))
        self.assertEqual(s.phase("start wait")[0], datetime.timedelta(minutes=10))
        self.assertIsNone(s.phase("plan approval"))
        self.assertIn("plan agreed            2026-12-01 10:30", stats.one(s))

    # ---- references: what the driver hands the agents beside the ticket -------

    def test_add_hands_the_agents_references_by_kind(self):
        self.ticket()
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)  # sources are named from where the driver stands
        self.write("specs/payments-api.yml", "openapi: 3.0.0\npaths:\n  /payments: {}\n")
        self.write("thoughts.txt", "Validate in the service.\n")
        code, text = self.run_cli("add", "specs/payments-api.yml", "--note", "v3 | payments team")
        self.assertEqual(code, 0)
        self.assertIn("added .scratch/refs-ABC-1/payments-api.yml as spec (from its name", text)
        # a kind that the name does not give has to be said; a related ticket is listed to fetch
        with self.assertRaises(refs.RefError) as caught:
            refs.add(self.root, self.settings, "ABC-1", "thoughts.txt")
        self.assertIn("--as", str(caught.exception))
        self.assertEqual(self.run_cli("add", "thoughts.txt", "--as", "design")[0], 0)
        self.assertIn("listed ticket ABC-100", self.run_cli("add", "abc-100")[1])
        rows = refs.rows(self.root, self.settings, "ABC-1")
        self.assertEqual([(r["file"], r["kind"], r["from"]) for r in rows],
                         [("payments-api.yml", "spec", "specs/payments-api.yml"),
                          ("thoughts.txt", "design", "thoughts.txt"), ("-", "ticket", "ABC-100")])
        self.assertEqual(rows[0]["note"], "v3 / payments team")
        self.assertEqual(refs.summary(self.root, self.settings, "ABC-1"),
                         "3 in .scratch/refs-ABC-1/index.md (1 spec, 1 ticket, 1 design)")
        # pasted text needs a name, and the ticket's text replaces the row that waited for a fetch
        with self.assertRaises(refs.RefError):
            refs.add(self.root, self.settings, "ABC-1", "-", "ticket", stdin=io.StringIO("As a buyer...\n"))
        with contextlib.redirect_stdout(io.StringIO()):
            refs.add(self.root, self.settings, "ABC-1", "-", "ticket", name="ABC-100", stdin=io.StringIO("As a buyer...\n"))
            # the same name again replaces the file and its row
            refs.add(self.root, self.settings, "ABC-1", "specs/payments-api.yml", note="v4")
        rows = refs.rows(self.root, self.settings, "ABC-1")
        self.assertEqual([(r["file"], r["kind"], r["note"]) for r in rows],
                         [("thoughts.txt", "design", "-"), ("ABC-100.md", "ticket", "-"), ("payments-api.yml", "spec", "v4")])
        # what is refused: no file, not text, a credential file, a kind that does not exist
        self.write(".env.local", "TOKEN=x\n")
        with open(os.path.join(self.root, "deck.bin"), "wb") as fh:
            fh.write(b"\xff\xfe\x00binary")
        for source, kind, why in (("missing.md", "note", "is not a file"), ("deck.bin", "note", "is not text"),
                                  (".env.local", "note", "credential file"), ("thoughts.txt", "contract", "one of")):
            with self.assertRaises(refs.RefError) as caught:
                refs.add(self.root, self.settings, "ABC-1", source, kind)
            self.assertIn(why, str(caught.exception))
        # nothing of it can be committed, the list shows it, and one can be taken away again
        self.assertEqual(self.git("status", "--porcelain", "--", ".scratch"), "")
        self.assertIn("payments-api.yml", self.run_cli("add")[1])
        self.assertEqual(self.run_cli("add", "--remove", "payments-api.yml")[0], 0)
        self.assertFalse(os.path.exists(os.path.join(self.root, ".scratch/refs-ABC-1/payments-api.yml")))
        self.assertEqual(len(refs.rows(self.root, self.settings, "ABC-1")), 2)
        # the driver hands references over, not an agent
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent add notes.md --as spec"}))
        # removing is by file name: the word under From takes nothing away
        with contextlib.redirect_stdout(io.StringIO()):
            refs.add(self.root, self.settings, "ABC-1", "-", "note", name="standup", stdin=io.StringIO("a\n"))
            with self.assertRaises(refs.RefError):
                refs.remove(self.root, self.settings, "ABC-1", "pasted")
            with self.assertRaises(refs.RefError):
                refs.add(self.root, self.settings, "ABC-1", "-", "note", name="..", stdin=io.StringIO("a\n"))
            # a listed ticket an agent fetched and saved counts as fetched, and goes by its id
            refs.add(self.root, self.settings, "ABC-1", "ABC-200")
            self.assertEqual(refs.rows(self.root, self.settings, "ABC-1")[-1]["file"], "-")
            self.write(".scratch/refs-ABC-1/ABC-200.md", "As a buyer...\n")
            self.assertEqual(refs.rows(self.root, self.settings, "ABC-1")[-1]["file"], "ABC-200.md")
            refs.remove(self.root, self.settings, "ABC-1", "abc-200")
        self.assertFalse(os.path.exists(os.path.join(self.root, ".scratch/refs-ABC-1/ABC-200.md")))
        self.assertEqual(len(refs.rows(self.root, self.settings, "ABC-1")), 3)

    def test_references_travel_with_the_ticket_and_reach_the_agents(self):
        self.git("checkout", "-q", "main")
        spec = os.path.join(tempfile.mkdtemp(), "payments-api.yml")  # a file from outside the repository
        self.addCleanup(shutil.rmtree, os.path.dirname(spec), True)
        self.write(spec, "openapi: 3.0.0\n")
        # before the ticket is started, `-t` names it and the references wait in this checkout
        code, text = self.run_cli("add", spec, "-t", "XYZ-7")
        self.assertEqual(code, 0, text)
        with self.assertRaises(SystemExit) as caught:
            self.run_cli("add")
        self.assertIn("which ticket", str(caught.exception))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            dest = flow.start(self.root, "XYZ-7", "T1")
        self.assertIn("copied its references (.scratch/refs-XYZ-7)", out.getvalue())
        self.assertEqual(len(refs.rows(dest, self.settings, "XYZ-7")), 1)
        # from then on `-t` reaches the worktree, `status` counts them and `go` tells the agent
        self.write("design.md", "Use the existing validator.\n")
        self.assertEqual(self.run_cli("add", "design.md", "--as", "design", "-t", "XYZ-7")[0], 0)
        self.assertEqual(len(refs.rows(dest, self.settings, "XYZ-7")), 2)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            flow.status(dest)
            flow.go(dest, show_only=True)
        self.assertIn("references    2 in .scratch/refs-XYZ-7/index.md (1 spec, 1 design)", out.getvalue())
        self.assertIn("references for it are listed in .scratch/refs-XYZ-7/index.md", out.getvalue())

    # ---- go: the CLI starts the agent whose turn it is ------------------------

    def test_go_starts_each_agent_and_asks_for_each_slice(self):
        self.origin()
        self.ticket(log=self.APPROVED_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        launched = []

        def agent(root, settings, role, task, show_only=False):
            """Stands in for the session: the implementer commits its slice and hands it over."""
            launched.append((role, task))
            slice_id = re.search(r"S-\d+", task).group(0)
            self.write(ticket.plan().slices[slice_id][0], "class X {}\n")
            self.git("add", "-A")
            self.git("commit", "-q", "-m", "%s\n\nSlice: %s" % (slice_id, slice_id))
            flow.slice_step(root, "review", slice_id, message="done")

        real, flow._launch = flow._launch, agent
        self.addCleanup(setattr, flow, "_launch", real)
        # S-01: started, built, accepted on a yes; S-02: started, built, left for the driver on a no
        code, _, text = self.conduct(flow.go, ["y", "n"], approved=True)
        self.assertEqual(code, 0)
        self.assertEqual(launched, [("implementer", "Build slice S-01 of ticket ABC-1."),
                                    ("implementer", "Build slice S-02 of ticket ABC-1.")])
        self.assertEqual(ticket.log().slice_status, {"S-01": "accepted", "S-02": "awaiting-review"})
        self.assertIn("S-01 is ready for your read: validation", text)
        self.assertIn("report: done", text)
        self.assertIn("next: review S-02", text)
        # an agent that moves nothing is not started twice
        flow._launch = lambda root, settings, role, task, show_only=False: launched.append((role, task))
        flow.slice_step(self.root, "start", "S-02")
        del launched[:]
        self.conduct(flow.go, approved=True)
        self.assertEqual(len(launched), 1)

    def test_go_print_and_launch_command(self):
        self.ticket(log=self.APPROVED_LOG)
        flow.slice_step(self.root, "start", "S-01")
        before = tk.Ticket(self.root, self.settings, "ABC-1").read("log.md")
        code, _, text = self.conduct(lambda root: flow.go(root, show_only=True), approved=True)
        self.assertIn("DEVGENT_ROLE=implementer copilot --agent implementer -i 'Build slice S-01 of ticket ABC-1.'",
                      text)
        self.assertEqual(tk.Ticket(self.root, self.settings, "ABC-1").read("log.md"), before)
        # with nothing started yet, --print still runs nothing: no slice start, no commit, no send
        self.write("docs/agent-work/ABC-1/log.md", self.APPROVED_LOG)
        head = self.git("rev-parse", "HEAD")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        code, sent, text = self.conduct(lambda root: flow.go(root, show_only=True), ["y"], approved=True)
        self.assertIn("would run now, and did not: `./devgent slice start S-01`", text)
        self.assertEqual((sent, ticket.log().slice_status), ([], {}))
        code, sent, text = self.conduct(lambda root: flow.go(root, show_only=True), ["y"])
        self.assertIn("would run now, and did not: `./devgent submit`", text)
        self.assertEqual((sent, self.git("rev-parse", "HEAD")), ([], head))
        # another ticket's id is not silently taken for this one; a bad tier starts nothing
        self.assertIn("this checkout is on ticket ABC-1, not OTHER-9",
                      self.conduct(lambda root: flow.go(root, "OTHER-9"), approved=True)[0])
        self.write("docs/agent-work/ABC-1/plan.md", plan("T3"))
        self.assertIn("no valid tier", self.conduct(flow.go)[2])
        self.write("docs/agent-work/ABC-1/plan.md", plan())
        # the session runs in the ticket's folder, held to its role
        self.settings.launch_command = ["sh", "-c", 'printf "%s %s" "$DEVGENT_ROLE" "$1" > launched.txt', "x",
                                        "{agent}:{prompt}"]
        with contextlib.redirect_stdout(io.StringIO()):
            flow._launch(self.root, self.settings, "reviewer", "Review the diff.")
            with open(os.path.join(self.root, "launched.txt")) as fh:
                self.assertEqual(fh.read(), "reviewer reviewer:Review the diff.")
            self.settings.launch_command = ["no-such-agent-cli", "{prompt}"]
            with self.assertRaises(flow.FlowError) as ctx:
                flow._launch(self.root, self.settings, "scout", "Triage.")
        self.assertIn("launch.command", str(ctx.exception))
        # Windows: a bare name is resolved to the npm shim, whose arguments go through cmd.exe
        real = flow.shutil.which
        self.addCleanup(setattr, flow.shutil, "which", real)
        flow.shutil.which = lambda name: "C:\\npm\\copilot.CMD" if name == "copilot" else None
        self.assertEqual(flow._runnable(["copilot", "-i", 'Say "hi"\n  and go'], windows=True),
                         ["C:\\npm\\copilot.CMD", "-i", "Say 'hi' and go"])
        self.assertEqual(flow._runnable(["copilot", "-i", 'Say "hi"'], windows=False),
                         ["C:\\npm\\copilot.CMD", "-i", 'Say "hi"'])
        self.assertEqual(flow._runnable(["missing", "x"], windows=True), ["missing", "x"])
        flow.shutil.which = real
        with self.assertRaises(config.ConfigError):
            config.load_settings(self.root, "tier_rules: []\nlaunch:\n  command: copilot --agent {agent}\n")
        # no ticket yet: go starts the scout and names the next command
        self.commit("work in progress")
        self.git("checkout", "-q", "main")
        code, text = self.run_cli("go", "XYZ-9", "--print")
        self.assertIn("DEVGENT_ROLE=scout copilot --agent scout -i 'Triage ticket XYZ-9", text)
        self.assertIn("save your report as .scratch/triage-XYZ-9.md", text)
        self.assertIn("`./devgent start XYZ-9` once the scout's report is saved", text)

    TRIAGE = ("Proposed tier: T1 (path floor: T0, my own reading)\nWhy: a new business rule.\n\n"
              "Files likely to change\n- `README.md`\n- src/test/java/app/OrderServiceTest.java:12\n\n"
              "Observed (with evidence)\n- orders are never cancelled — README.md:3\n")

    def test_start_reads_the_scouts_report_and_puts_it_in_the_plan(self):
        self.git("checkout", "-q", "main")
        self.write(".scratch/triage-XYZ-7.md", self.TRIAGE)
        self.assertEqual(flow.triage_report(self.root, self.settings, "XYZ-7")[2:],
                         ("T1", ["README.md", "src/test/java/app/OrderServiceTest.java"]))
        self.assertIsNone(flow.triage_report(self.root, self.settings, "XYZ-8"))
        text, wt = self.start("XYZ-7", None)
        self.assertIn("from the scout's report .scratch/triage-XYZ-7.md: proposed tier T1, files likely to change: 2", text)
        self.assertIn("tier T1 (path floor T0)", text)
        ticket = tk.resolve_ticket(wt, self.settings)
        self.assertEqual(ticket.plan().tier, "T1")
        self.assertIn("## Triage\n\nProposed tier: T1", ticket.read("plan.md"))
        self.assertIn("orders are never cancelled", ticket.plan().sections["triage"])
        self.assertNotIn("The scout's report, pasted as given", ticket.read("plan.md"))
        # a report with files and no tier it can read takes the path floor, and does not crash
        self.write(".scratch/triage-XYZ-8.md", self.TRIAGE.replace("Proposed tier: T1", "Proposed tier: at least T1"))
        text, wt8 = self.start("XYZ-8", None)
        self.assertEqual(tk.resolve_ticket(wt8, self.settings).plan().tier, "T0")
        # the scout may write its report and nothing else
        self.assertIsNone(self.pre("edit", {"path": ".scratch/triage-XYZ-8.md"}, agentName="scout"))
        self.assertIn("role", self.pre("edit", {"path": "README.md"}, agentName="scout"))

    def test_start_carries_the_notes_and_the_refinement_into_the_worktree(self):
        self.git("checkout", "-q", "main")
        self.write(".scratch/notes-XYZ-7.md", "sync 3 Dec: CSV first\n")
        self.write(".scratch/refinement-XYZ-7.md", "# Refinement: XYZ-7\n")
        self.write(".scratch/notes-XYZ-8.md", "another ticket\n")
        text, wt = self.start("XYZ-7", "T1")
        self.assertIn("copied notes-XYZ-7.md and refinement-XYZ-7.md into", text)
        with open(os.path.join(wt, ".scratch", "notes-XYZ-7.md")) as fh:
            self.assertEqual(fh.read(), "sync 3 Dec: CSV first\n")
        self.assertTrue(os.path.exists(os.path.join(wt, ".scratch", "refinement-XYZ-7.md")))
        self.assertFalse(os.path.exists(os.path.join(wt, ".scratch", "notes-XYZ-8.md")))
        self.assertNotIn(".scratch", self.git("-C", wt, "status", "--porcelain") or "")
        # nothing to carry: nothing said; and the agents may write notes in scratch with no ticket
        text, _ = self.start("XYZ-9", "T0")
        self.assertNotIn("copied", text)
        self.assertIsNone(self.pre("create", {"path": ".scratch/notes-ORD-142.md"}, agentName="refiner"))

    def test_go_runs_the_scout_first_on_a_ticket_started_without_a_report(self):
        self.git("checkout", "-q", "main")
        _, wt = self.start("XYZ-7", "T1")
        launched = []

        def agent(root, settings, role, task, show_only=False):
            launched.append((role, task))
            if role == "scout":
                with open(os.path.join(root, ".scratch", "triage-XYZ-7.md"), "w") as fh:
                    fh.write(self.TRIAGE)

        real, flow._launch = flow._launch, agent
        self.addCleanup(setattr, flow, "_launch", real)
        os.makedirs(os.path.join(wt, ".scratch"), exist_ok=True)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            flow.go(wt)
        self.assertEqual(launched, [
            ("scout", "Triage ticket XYZ-7 and save your report as .scratch/triage-XYZ-7.md."),
            ("architect", launched[-1][1])])
        # the architect has no shell: its task names what the plan still lacks
        self.assertTrue(launched[-1][1].startswith(
            "Write the plan for ticket XYZ-7 from the scout's report under `## Triage`. `./devgent status` "
            "says it still lacks: plan.md is missing a non-empty `## Problem and outcome` section; "), launched[-1][1])
        self.assertIn("leave the session (`/exit`)", out.getvalue())
        self.assertIn("the architect's session ended and its step is still open", out.getvalue())
        self.assertIn("put the scout's report (.scratch/triage-XYZ-7.md) under `## Triage`", out.getvalue())
        self.assertIn("orders are never cancelled", tk.resolve_ticket(wt, self.settings).plan().sections["triage"])

    def test_go_takes_a_new_ticket_from_triage_to_the_architect(self):
        self.git("checkout", "-q", "main")
        launched = []

        def agent(root, settings, role, task, show_only=False):
            launched.append((role, os.path.basename(root), task))
            if role == "scout":
                self.write(".scratch/triage-XYZ-7.md", self.TRIAGE)

        real, flow._launch = flow._launch, agent
        self.addCleanup(setattr, flow, "_launch", real)
        # a no leaves the report for the driver to read; nothing is created
        code, _, text = self.conduct(lambda root: flow.go(root, "XYZ-7"), ["n"])
        self.assertIn("proposed tier T1, files likely to change: 2", text)
        self.assertFalse(os.path.exists(os.path.join(self.worktrees, "XYZ-7")))
        # a yes starts the ticket and hands the plan to the architect, in the ticket's worktree
        code, _, text = self.conduct(lambda root: flow.go(root, "XYZ-7"), ["y"])
        self.assertEqual(code, 0)
        self.assertEqual([(role, where) for role, where, _ in launched],
                         [("scout", os.path.basename(self.root)), ("architect", "XYZ-7")])  # the scout ran once
        self.assertIn("from the scout's report under `## Triage`", launched[-1][2])
        self.assertIn("the plan is not ready for approval", text)

    def test_go_offers_the_route_the_scout_suggests(self):
        self.git("checkout", "-q", "main")
        self.assertEqual(flow.triage_route(self.TRIAGE), ("ticket", ""))
        self.assertEqual(flow.triage_route("Proposed tier: T1\nRoute: refine (no acceptance criteria)\n"),
                         ("refine", "no acceptance criteria"))
        self.assertEqual(flow.triage_route("**Route:** Idea - found by trying")[0], "idea")
        self.assertEqual(flow.triage_route("## Route\nidea is not what this is\n")[0], "ticket")  # one line only
        launched = []
        real, flow._launch = flow._launch, lambda root, settings, role, task, show_only=False: launched.append(role)
        self.addCleanup(setattr, flow, "_launch", real)

        def go(route, replies):
            self.write(".scratch/triage-XYZ-7.md", self.TRIAGE.replace("\n", "\nRoute: %s\n" % route, 1))
            del launched[:]
            return self.conduct(lambda root: flow.go(root, "XYZ-7"), replies)[2]
        # refine: a yes starts the refiner, which needs no ticket; the start is still asked for
        text = go("refine (no acceptance criteria)", ["y", "n"])
        self.assertIn("making the story clear before it is planned (no acceptance criteria)", text)
        self.assertEqual(launched, ["refiner"])
        self.assertFalse(os.path.exists(os.path.join(self.worktrees, "XYZ-7")))
        # a story that was refined already is not offered again
        self.write(".scratch/refinement-XYZ-7.md", "# Refinement\n")
        self.assertNotIn("refiner", go("refine", ["n"]))
        # investigate: nothing is started unless the driver says so
        text = go("investigate (no reproduction)", ["n"])
        self.assertIn("next: `./devgent investigate XYZ-7`", text)
        self.assertEqual(launched, [])
        self.assertFalse(os.path.exists(os.path.join(self.worktrees, "XYZ-7")))
        # idea: a no falls back to the normal ticket question, a yes starts in idea mode
        self.assertIn("next: read the report", go("idea (found by trying)", ["n", "n"]))
        text = go("idea (found by trying)", ["y"])
        dest = os.path.join(self.worktrees, "XYZ-7")
        self.assertTrue(tk.Ticket(dest, self.settings, "XYZ-7").plan().idea)
        self.assertEqual(launched, ["architect"])

    def test_guidance_is_the_drivers_own_and_reaches_only_the_prompt(self):
        self.addCleanup(os.environ.pop, "DEVGENT_GUIDE", None)
        os.environ.pop("DEVGENT_GUIDE", None)
        self.ticket(log=self.APPROVED_LOG)
        flow.slice_step(self.root, "start", "S-01")
        self.assertIsNone(flow.guide(self.root))
        before = self.git("status", "--porcelain")
        code, text = self.run_cli("guide", "brief")
        self.assertIn("guidance: brief", text)
        self.assertEqual((flow.guide(self.root), self.git("status", "--porcelain")), ("brief", before))  # kept in .git
        self.assertIn("guidance      brief", self.run_cli("status")[1])
        text = self.conduct(lambda root: flow.go(root, show_only=True), approved=True)[2]
        self.assertIn("Build slice S-01 of ticket ABC-1. The driver asked for brief guidance", text)
        # the environment comes first, `off` removes it, and an agent does not set it
        os.environ["DEVGENT_GUIDE"] = "full"
        self.assertEqual(flow.guide(self.root), "full")
        del os.environ["DEVGENT_GUIDE"]
        self.assertIn("guidance: off", self.run_cli("guide", "off")[1])
        self.assertNotIn("guidance", self.conduct(lambda root: flow.go(root, show_only=True), approved=True)[2])
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent guide brief"}))
        for command in ("./devgent preset solo", "./devgent additions"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}))
        self.assertIsNone(self.pre("bash", {"command": "./devgent preset"}))
        self.assertIsNone(self.pre("bash", {"command": "./devgent guide"}))

    def test_go_shows_what_a_slice_changed_before_it_asks(self):
        self.origin()
        self.ticket(log=self.APPROVED_LOG)
        flow.slice_step(self.root, "start", "S-01")
        self.slice_commit(self.SRC, 10)
        flow.slice_step(self.root, "review", "S-01", message="done")
        shown = []
        real, flow.subprocess.call = flow.subprocess.call, lambda argv, **kw: shown.append(argv) or 0
        self.addCleanup(setattr, flow.subprocess, "call", real)
        code, _, text = self.conduct(flow.go, ["d", "n"], approved=True)
        self.assertIn("src/main/java/app/OrderService.java | 10 +", text)  # the files, before the question
        self.assertEqual(len(shown), 1)  # `d` showed the whole diff once
        self.assertIn("-p", shown[0])
        self.assertEqual(tk.Ticket(self.root, self.settings, "ABC-1").log().slice_status, {"S-01": "awaiting-review"})

    # ---- discover, resume, stats ---------------------------------------------

    def test_log_entries_carry_a_time_and_old_ones_still_parse(self):
        self.ticket(log="state: PLAN_APPROVED\n- 2026-11-13 slice S-01 started\n"
                        "- 2026-11-13 slice S-01 awaiting-review\n")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        flow.slice_step(self.root, "accept", "S-01")
        self.assertRegex(ticket.read("log.md"), r"(?m)^- \d{4}-\d\d-\d\dT\d\d:\d\dZ slice S-01 accepted$")
        self.assertEqual(ticket.log().slice_status, {"S-01": "accepted"})
        # a time written by hand with seconds or an offset is an entry too
        self.write("docs/agent-work/ABC-1/log.md", "state: IMPLEMENTING\n- 2026-11-13T10:00:05Z slice S-01 started\n"
                                                   "- 2026-11-13T10:30+05:30 slice S-01 awaiting-review\n")
        self.assertEqual(ticket.log().slice_status, {"S-01": "awaiting-review"})
        self.assertEqual(len(stats.entries(ticket.read("log.md"))), 2)

    STATS_LOG = ("state: IN_REVIEW\n\n## Entries\n"
                 "- 2026-12-01T09:00Z ticket started, tier T1\n"
                 "- 2026-12-01T11:30Z ticket sent: pull request opened for plan approval\n"
                 "- 2026-12-02T09:00Z slice S-01 started\n"
                 "- 2026-12-02T10:00Z slice S-01 awaiting-review\n"
                 "- 2026-12-02T10:40Z slice S-01 accepted\n"
                 "- 2026-12-02 mismatch S-02: needs a new column\n"
                 "- 2026-12-02T11:00Z slice S-02 started\n"
                 "- 2026-12-02T12:00Z slice S-02 awaiting-review\n"
                 "- 2026-12-02T12:20Z slice S-02 accepted\n"
                 "- 2026-12-02T12:20Z state IMPLEMENTING -> IN_REVIEW: all slices accepted\n")

    def test_stats_time_each_phase_from_the_log(self):
        import datetime
        self.ticket(log=self.STATS_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        now = datetime.datetime(2026, 12, 2, 14, 20)
        s = stats.TicketStats(ticket, now=now)
        hours = lambda value: (value[0].total_seconds() / 3600, value[1], value[2])
        self.assertEqual(hours(s.phase("planning")), (2.5, True, True))
        self.assertEqual(hours(s.phase("plan approval")), (21.5, True, True))
        self.assertEqual(hours(s.phase("implementing")), (3 + 20 / 60, True, True))
        self.assertEqual(hours(s.phase("review")), (2.0, True, False))  # still running
        self.assertIsNone(s.phase("diff approval"))
        self.assertEqual(hours(s.total()), (29 + 20 / 60, True, False))
        self.assertEqual((s.reads, s.reading.total_seconds() / 60, s.mismatches, s.accepted), (2, 60, 1, 2))
        text = stats.one(s)
        self.assertIn("plan sent              2026-12-01 11:30   planning       2h 30m", text)
        self.assertIn("review         2h 00m+", text)
        self.assertIn("ticket to pull request  1d 5h+  (so far)", text)
        self.assertIn("slices waited for you   1h 00m across 2 reads", text)
        # ready closes the clock; an entry with only a date is marked
        ticket.append_log("ticket ready for the diff review")
        self.assertTrue(stats.TicketStats(ticket).total()[2])
        self.write("docs/agent-work/ABC-1/log.md", "state: IMPLEMENTING\n- 2026-11-13 slice S-01 started\n")
        old = stats.TicketStats(ticket, now=now)
        self.assertIn("~", stats.table([old]))
        self.assertEqual(self.run_cli("stats")[0], 0)
        code, text = self.run_cli("stats", "--all")
        self.assertIn("ABC-1", text)
        self.assertIn("to PR", text)
        self.assertEqual(self.run_cli("stats", "--since", "2027-01-01")[0], 1)

    def test_first_slice_records_when_github_saw_the_plan_sent_and_approved(self):
        import datetime
        self.ticket(log="state: PLAN_APPROVED\n\n## Entries\n- 2026-12-01T09:00Z ticket started, tier T1, by Ana\n")
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        # the pull request was opened by hand and approved in the GitHub UI
        self.github_times = ("2026-12-01T11:30Z", [("2026-12-01T12:00Z", "bo"), ("2026-12-01T15:30Z", "cy")])
        self.conduct(flow.advance, approved=True)
        log = ticket.read("log.md")
        self.assertIn("- 2026-12-01T11:30Z ticket sent: pull request opened (time from GitHub)\n"
                      "- 2026-12-01T15:30Z plan approved by cy (time from GitHub)\n", log)
        self.assertRegex(log, r"plan approved by cy \(time from GitHub\)\n- \S+ slice S-01 started\n")
        s = stats.TicketStats(ticket, now=datetime.datetime(2026, 12, 1, 18, 0))
        hours = lambda value: value[0].total_seconds() / 3600
        self.assertEqual((hours(s.phase("planning")), hours(s.phase("plan approval"))), (2.5, 4.0))
        self.assertTrue(s.phase("start wait")[2])
        self.assertEqual(s.driver, "Ana")
        self.assertIn("plan approved          2026-12-01 15:30   plan approval  4h 00m", stats.one(s))
        self.assertIn("driver: Ana", stats.one(s))
        # the second slice asks nothing and adds nothing
        flow.slice_step(self.root, "review", "S-01")
        flow.slice_step(self.root, "accept", "S-01")
        self.github_times = ("2027-01-01T00:00Z", [])
        self.conduct(flow.advance, approved=True)
        self.assertEqual(ticket.read("log.md").count("ticket sent"), 1)
        code, text = self.run_cli("stats", "--csv")
        header, row = text.strip().split("\n")
        self.assertEqual(header.split(",")[:8], ["ticket", "tier", "state", "driver", "started", "to_pr_min",
                                                 "planning_min", "plan_approval_min"])
        self.assertEqual(row.split(",")[:8], ['"ABC-1"', "T1", "IMPLEMENTING", '"Ana"', "2026-12-01T09:00Z", "",
                                              "150", "240"])

    def test_state_approved_records_githubs_times_for_ready_and_the_diff_approval(self):
        self.ticket(log=self.STATS_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        # marked ready in the GitHub UI, approved there two hours later
        self.github_ready = "2026-12-02T13:00Z"
        self.github_times = ("2026-12-01T11:30Z", [("2026-12-01T15:00Z", "bo"), ("2026-12-02T15:00Z", "bo")])
        self.conduct(lambda root: flow.set_state(root, "APPROVED", ""))
        log = ticket.read("log.md")
        self.assertIn("- 2026-12-02T13:00Z ticket ready for the diff review (time from GitHub)\n"
                      "- 2026-12-02T15:00Z diff approved by bo (time from GitHub)\n", log)
        s = stats.TicketStats(ticket)
        hours = lambda value: (value[0].total_seconds() / 3600, value[2])
        self.assertEqual(hours(s.phase("review")), (40 / 60, True))
        self.assertEqual(hours(s.phase("diff approval")), (2.0, True))  # GitHub's time, not when the driver said so
        self.assertEqual(hours(s.total()), (28.0, True))
        # an approving review from before the pull request was ready is the plan's, not the diff's
        self.write("docs/agent-work/ABC-1/log.md", self.STATS_LOG)
        self.github_times = ("2026-12-01T11:30Z", [("2026-12-01T15:00Z", "bo")])
        self.conduct(lambda root: flow.set_state(root, "APPROVED", ""))
        self.assertNotIn("diff approved", ticket.read("log.md"))

    def test_plan_mismatch_goes_back_to_the_architect_and_resumes(self):
        self.ticket(log=self.APPROVED_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        act = lambda: flow.next_action(self.root, self.settings, ticket, ticket.plan(), ticket.log(), (True, "ok"))
        flow.slice_step(self.root, "start", "S-01")
        self.assertEqual(act()[0][:2], ("agent", "implementer"))
        # the implementer logs the mismatch and stops: a person sends the ticket back
        ticket.append_log("mismatch S-01: the controller gets no customer id")
        action, text = act()
        self.assertIsNone(action)
        self.assertIn('./devgent state PLANNING "mismatch S-01"', text)
        flow.set_state(self.root, "PLANNING", "mismatch S-01")
        action, text = act()
        self.assertEqual(action[:2], ("agent", "architect"))
        self.assertIn("mismatch logged for slice S-01", action[2])
        # the architect revises and commits; once approved again the work resumes where it stopped
        self.assertIn("state IMPLEMENTING -> PLANNING: mismatch S-01 [plan v1]", ticket.read("log.md"))
        self.write("docs/agent-work/ABC-1/plan.md", plan().replace("plan_version: 1", "plan_version: 2"))
        self.commit("ABC-1 plan v2")
        self.assertEqual(act()[0], ("state", "IMPLEMENTING"))
        flow.set_state(self.root, "IMPLEMENTING", "")
        self.assertEqual(act()[0][:2], ("agent", "implementer"))

    def test_home_help_and_unknown_commands(self):
        self.ticket(log=self.STATS_LOG)
        code, text = self.run_cli()
        self.assertEqual(code, 0)
        self.assertIn("ABC-1  T1  IN_REVIEW  2 of 2 slices accepted", text)
        for name in ("Work a ticket", "See where things stand", "Approve a plan", "  next ", "  stats "):
            self.assertIn(name, text)
        self.assertIn("./devgent slice accept S-01", self.run_cli("help", "slice")[1])
        with self.assertRaises(SystemExit) as ctx:
            self.run_cli("statsu")
        self.assertIn("Did you mean: stats, status", str(ctx.exception))
        self.assertIn("compgen -W", self.run_cli("completion")[1])
        # every command the parser knows is on the home screen, so none is undiscoverable
        listed = {name for _, commands in cli.COMMANDS for name, _, _ in commands}
        known = set(cli._parser()._subparsers._group_actions[0].choices)
        self.assertEqual(known - listed, {"help", "hook", "new", "ls", "ci"})

    def test_tickets_lists_worktrees_and_t_acts_on_one_from_anywhere(self):
        self.git("checkout", "-q", "main")
        self.assertEqual(self.run_cli("tickets")[0], 1)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            flow.start(self.root, "XYZ-7", "T1")
        wt = os.path.join(self.worktrees, "XYZ-7")
        self.assertRegex(tk.Ticket(wt, self.settings, "XYZ-7").read("log.md"), r"Z ticket started, tier T1, by Test Driver\n$")
        code, text = self.run_cli("tickets")
        self.assertEqual(code, 0)
        self.assertIn("XYZ-7", text)
        self.assertIn(wt, text)
        self.assertIn("./devgent next -t XYZ-7", text)
        # from the main checkout, on main: -t reaches the ticket's worktree
        self.assertEqual(self.run_cli("status")[0], 1)
        code, text = self.run_cli("state", "BLOCKED", "waiting on Ana", "-t", "XYZ-7")
        self.assertEqual(tk.Ticket(wt, self.settings, "XYZ-7").log().state, "BLOCKED")
        self.assertIn("XYZ-7  T1  BLOCKED", self.run_cli("stats", "-t", "XYZ-7")[1])
        for part in ("NOPE-1", "XYZ", "7"):  # the id in full, never a part of it
            with self.assertRaises(SystemExit) as ctx:
                self.run_cli("status", "-t", part)
            self.assertIn("./devgent tickets", str(ctx.exception))
        self.assertIn("XYZ-7", self.run_cli("stats", "-t", "xyz-7")[1])

    def test_agents_cannot_send_or_approve_the_ticket(self):
        self.ticket()
        for command in ("go", "next", "submit", "approve", "ready", "dispose O-01 accepted"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent " + command}), command)
        self.assertIsNone(self.pre("bash", {"command": "./devgent status"}))
        # however the command is spelled, and wherever an option stands
        for command in ("./devgent slice -t ABC-1 accept S-01", "./devgent slice --ticket=ABC-1 accept S-01",
                        "./devgent 'approve'", './devgent "go"', "python3 -m devgent.__main__ approve",
                        "python3 -m devgent submit", "FOO=1 ./devgent ready -t ABC-1", "devgent.cmd next"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}), command)
        for command in ("./devgent slice review S-01 -m done", "./devgent stats -t ABC-1", "./devgent tickets"):
            self.assertIsNone(self.pre("bash", {"command": command}), command)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.run_cli("slice", "start", "S-01", "--reo", "F-01")  # no abbreviations past the hook

    # ---- fix rounds, slice gates at review, reports -------------------------

    APPROVED_LOG = "state: PLAN_APPROVED\n\n## Entries\n"

    def run_cli(self, *argv):
        """Run the command line inside the test repository; returns (exit code, printed text)."""
        out, old = io.StringIO(), os.getcwd()
        os.chdir(self.root)
        try:
            with contextlib.redirect_stdout(out):
                code = cli.main(list(argv))
        finally:
            os.chdir(old)
        return code, out.getvalue()

    def test_accepted_slice_reopens_for_a_fix_round(self):
        plan_commit = self.ticket(log=self.APPROVED_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        for slice_id in ("S-01", "S-02"):
            for step in ("start", "review", "accept"):
                flow.slice_step(self.root, step, slice_id)
        flow.set_state(self.root, "IN_REVIEW", "")
        self.assertIn("--reopen", self.next(approved=True))
        # the hook refuses source edits: nothing is started
        self.assertIn("slice-paths", self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))
        with self.assertRaises(flow.FlowError) as ctx:
            flow.slice_step(self.root, "start", "S-01")
        self.assertIn("--reopen", str(ctx.exception))
        flow.slice_step(self.root, "start", "S-01", reopen="F-01,\n  F-02")
        self.assertEqual((ticket.log().state, ticket.log().active_slices()), ("IMPLEMENTING", ["S-01"]))
        self.assertIn("slice S-01 started: reopened for F-01, F-02\n", ticket.read("log.md"))
        action, _ = flow.next_action(self.root, self.settings, ticket, ticket.plan(), ticket.log(), (True, "ok"))
        self.assertEqual(action, ("agent", "implementer", "Fix F-01, F-02 in slice S-01 of ticket ABC-1."))
        self.assertIsNone(self.pre("edit", {"path": self.SRC}, approved=[plan_commit]))
        with self.assertRaises(flow.FlowError):  # --reopen is only for an accepted slice
            flow.slice_step(self.root, "start", "S-01", reopen="F-03")
        flow.slice_step(self.root, "review", "S-01")
        flow.slice_step(self.root, "accept", "S-01")
        self.assertEqual(ticket.log().state, "IN_REVIEW")

    def test_slice_review_runs_the_slice_gates_and_records_the_report(self):
        self.ticket(log=self.APPROVED_LOG)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        flow.slice_step(self.root, "start", "S-01")
        self.write(self.SRC, "class OrderService {}\n")
        with self.assertRaises(flow.FlowError) as ctx:
            flow.slice_step(self.root, "review", "S-01")
        self.assertIn("%s is not committed" % self.SRC, str(ctx.exception))
        self.slice_commit(self.SRC, 150, trailer=None)
        with self.assertRaises(flow.FlowError) as ctx:
            flow.slice_step(self.root, "review", "S-01")
        self.assertIn("without a `Slice: S-nn` trailer", str(ctx.exception))
        self.git("commit", "-q", "--amend", "-m", "work\n\nSlice: S-01")
        self.write("src/main/java/app/Other.java", "class Other {}\n")
        self.commit("stray\n\nSlice: S-01")
        with self.assertRaises(flow.FlowError) as ctx:
            flow.slice_step(self.root, "review", "S-01")
        self.assertIn("slice S-01 changes 151 production lines; the cap is 100", str(ctx.exception))
        self.assertIn("touches src/main/java/app/Other.java, outside the slice's paths", str(ctx.exception))
        self.assertEqual(ticket.log().slice_status["S-01"], "started")

        # a human waives this slice only; the gate still checks the others
        for bad in ("structure:S-01", "slice-size:S-09"):
            with self.assertRaises(flow.FlowError):
                flow.override(self.root, bad, "no")
        flow.override(self.root, "slice-size:s-01", "generated code")
        flow.override(self.root, "slice-paths:S-01", "moved a helper")
        flow.slice_step(self.root, "review", "S-01", message="built it;\n  3 tests pass")
        self.assertEqual(ticket.log().reports, {"S-01": "built it; 3 tests pass"})
        self.assertEqual(ticket.log().slice_status["S-01"], "awaiting-review")
        _, status = self.run_cli("status")
        self.assertIn("slice cap     100 production lines", status)
        self.assertIn("report      built it; 3 tests pass", status)
        self.assertIn("exit check  `./gradlew test` passes", status)
        flow.slice_step(self.root, "accept", "S-01")
        self.commit("log")
        rows, failed = self.result()
        self.assertFalse(failed, rows)
        self.assertEqual((rows["slice-size"][0], rows["slice-paths"][0]), (ci.OVERRIDDEN, ci.OVERRIDDEN))
        self.assertIn("override by Test Driver: generated code", rows["slice-size"][1][0])

        flow.slice_step(self.root, "start", "S-02")
        self.slice_commit("src/main/java/app/OrderRepository.java", 150, trailer="S-02")
        rows, failed = self.result()
        self.assertTrue(failed)
        self.assertEqual(rows["slice-size"][0], ci.FAIL)
        self.assertIn("slice S-02 changes 150 production lines", rows["slice-size"][1][0])

    def test_review_gate_reads_the_latest_round(self):
        self.ticket()
        code = self.slice_commit(self.SRC, 10)
        self.write("docs/agent-work/ABC-1/log.md", "state: IN_REVIEW\n")
        head = ("| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |\n"
                + "| --- " * 8 + "|\n")

        def review_with(*rounds):
            body = "".join("### Round %d\n\nReviewed head: `%s`\n\n%s%s\n" % (n + 1, code[:10], head, rows)
                           for n, rows in enumerate(rounds))
            self.write("docs/agent-work/ABC-1/review.md",
                       review() + "## Diff findings\n" + body + "## Review brief\nNothing needs you.\n")
            self.commit("review")
            return self.result()[0]["review"]

        major = "| F-01 | major | a:1 | x | y | defect | fix | %s |\n"
        decide = "| F-02 | minor | a:2 | x | y | question | decide | %s |\n"
        minor = "| F-03 | minor | a:3 | x | y | defect | fix | open |\n"
        status, details = review_with(major % "open" + decide % "open" + minor)
        self.assertEqual(status, ci.FAIL)
        self.assertEqual([d.split()[1] for d in details], ["F-01", "F-02"])
        # only the latest round counts, and a minor `fix` finding may stay open
        self.assertEqual(review_with(major % "open", major % "fixed" + decide % "won't fix: by design" + minor),
                         (ci.PASS, []))
        self.assertEqual(review_with(decide % "fix")[0], ci.FAIL)
        status, details = review_with(minor, minor, minor, minor)  # three fix rounds; the limit is two
        self.assertEqual(status, ci.FAIL)
        self.assertIn("3 fix rounds; the limit is 2", details[0])

    def test_tier_for_named_paths_and_check_hint(self):
        code, out = self.run_cli("tier", "--base", "main", "--paths", "src/main/java/app/security/Jwt.java", "README.md")
        self.assertEqual(code, 0)
        self.assertIn("path floor: T2", out)
        self.assertIn("security-configuration", out)
        self.assertIn("path floor: T0", self.run_cli("tier", "--base", "main", "--paths", "README.md")[1])
        # `check` reads commits: say so when the ticket folder is not committed yet
        self.write("docs/agent-work/ABC-1/plan.md", plan())
        code, out = self.run_cli("check", "--base", "main")
        self.assertEqual(code, 1)
        self.assertIn("were not checked: commit the ticket folder", out)
        self.ticket()
        self.assertNotIn("were not checked", self.run_cli("check", "--base", "main")[1])

    def test_view_markdown_for_the_pull_request(self):
        self.ticket(answer="", log=self.APPROVED_LOG)
        code, out = self.run_cli("view", "--md")
        self.assertEqual(code, 0)
        self.assertIn("## ABC-1: T1, PLAN_APPROVED", out)
        self.assertIn("### Needs you\n- **decision D-01**: Reject or default?", out)
        self.assertIn("  - Answer: **not answered**", out)
        self.assertIn("| S-01 | validation | not started |  |", out)
        self.ticket(log=self.APPROVED_LOG)
        self.assertIn("Nothing is waiting for a human.", self.run_cli("view", "--md")[1])

    def test_view_markdown_carries_the_testing_handoff(self):
        self.ticket(log=self.APPROVED_LOG)
        self.write("src/test/java/app/OldTest.java", "class OldTest { @Test void a() { assertEquals(1, 1); } }\n")
        self.commit("an old test")
        self.git("branch", "-f", "main", "HEAD")
        out = self.run_cli("view", "--md")[1]
        self.assertIn("| R-01 | SC-01 Missing customer id | Unit | `OrderServiceTest.rejectsMissingCustomer` | **not yet** |", out)
        self.assertIn("- Changed: 0 production files, 0 test files, 0 other", out)
        self.assertIn("- Not tested, and why: **not stated**\n", out)
        # what QE needs first comes first; the table of ids is folded away at the end
        self.assertLess(out.index("**From the developer**"), out.index("**What the code change did to the tests**"))
        self.assertLess(out.index("**Test runs the developer saw**"), out.index("<details><summary><b>Tests the plan names"))
        self.write(self.SRC, "class OrderService {}\n")
        self.write("src/main/resources/db/migration/V2__customer.sql", "alter table orders add customer text;\n")
        self.write("src/test/java/app/OrderServiceTest.java",
                   "class OrderServiceTest {\n  @Test\n  @Disabled\n  void rejectsMissingCustomer() {\n"
                   "    assertThat(1).isEqualTo(1);\n  }\n}\n")
        # a file in another encoding, a name with a space, and a content line that looks like a header
        with open(os.path.join(self.root, "src/test/java/app/LatinTest.java"), "wb") as fh:
            fh.write(b"// caf\xe9\nclass LatinTest {}\n")
        self.write("src/test/java/app/Two Words Test.java", "class X {\n++ b/src/test/java/app/Fake.java\n@Ignore\n}\n")
        self.write("src/main/java/app/Off.java", "// @Disabled in production code is not a test switched off\n")
        self.write("src/main/java/app/security/TokenFilter.java", "class TokenFilter {}\n")
        self.write("src/test/java/app/security/TokenFilterTest.java", "class TokenFilterTest {}\n")
        for key, value in (("diff.noprefix", "true"), ("color.ui", "always")):
            self.git("config", key, value)
        os.remove(os.path.join(self.root, "src/test/java/app/OldTest.java"))
        self.commit("S-01")
        flow.handoff(self.root, "not-tested", "two instances at once:\n no test")
        out = self.run_cli("view", "--md")[1]
        self.assertIn("`OrderServiceTest.rejectsMissingCustomer` | yes |", out)
        self.assertIn("- Changed: 4 production files, 5 test files, 0 other", out)
        self.assertIn("- Security configuration: `src/main/java/app/security/TokenFilter.java`\n", out)  # not its test
        self.assertNotIn("Public api breaking change", out)
        self.assertIn("- Database migrations: `src/main/resources/db/migration/V2__customer.sql`", out)
        self.assertIn("- Test files deleted: `src/test/java/app/OldTest.java`", out)
        self.assertIn("- Tests switched off (`@Disabled` or `@Ignore` added): `src/test/java/app/OrderServiceTest.java`, "
                      "`src/test/java/app/Two Words Test.java`\n", out)
        self.assertIn("- Not tested, and why: two instances at once: no test (Test Driver)", out)
        self.assertIn("- Checked by hand: **not stated**", out)
        self.assertIn("- S-01 validation: not run by the developer; the pull request's build is the only run", out)
        self.assertIn("- S-02 storage: the plan names no command to run", out)
        # at acceptance the driver hears of the slice's own files only
        self.write("docs/agent-work/ABC-1/log.md", self.APPROVED_LOG + "- 2026-12-14 slice S-01 awaiting-review\n")
        self.git("commit", "-q", "--allow-empty", "-m", "S-02\n\nSlice: S-02")
        self.assertNotIn("note:", self.run_cli("slice", "accept", "S-01")[1])
        self.write("docs/agent-work/ABC-1/log.md", self.APPROVED_LOG + "- 2026-12-14 slice S-02 awaiting-review\n")
        os.remove(os.path.join(self.root, "src/test/java/app/LatinTest.java"))
        self.git("add", "-A", "src")
        self.git("commit", "-q", "-m", "S-02 again\n\nSlice: S-02")
        self.assertNotIn("note:", self.run_cli("slice", "accept", "S-02")[1])  # the file was new on this branch

    def test_handoff_is_the_drivers_to_state(self):
        self.ticket(tier="T0")
        with self.assertRaises(flow.FlowError):
            flow.handoff(self.root, "coverage", "all of it")
        with self.assertRaises(flow.FlowError):
            flow.handoff(self.root, "risk", " ")
        flow.handoff(self.root, "risk", "first")
        self.assertEqual(self.run_cli("handoff", "RISK", "the", "retry", "path")[0], 0)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(ticket.log().handoff, {"risk": ("Test Driver", "the retry path")})
        listed = self.run_cli("handoff")[1]
        self.assertIn("risk        Where it could break: the retry path (Test Driver)", listed)
        self.assertIn("verified    Checked by hand: not stated", listed)
        out = self.run_cli("view", "--md")[1]  # a T0 ticket carries it too
        self.assertIn("- Where it could break: the retry path (Test Driver)", out)
        self.assertEqual(self.run_cli("handoff", "not_tested", "nothing: a comment-only change")[0], 0)
        self.assertIn("not-tested", ticket.log().handoff)
        for command in ('./devgent handoff risk "none"', "python3 -m devgent handoff", 'bash -c "./devgent handoff risk none"',
                        "env ./devgent handoff risk none", "if true; then ./devgent handoff risk none; fi",
                        "echo '- 2026-12-14 handoff risk by Bob: none' >> docs/agent-work/ABC-1/log.md",
                        "echo '- 2026-12-14 check S-01 by Bob: passed at abc1234, `x`: ok' >> docs/agent-work/ABC-1/log.md"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}), command)
        log = "docs/agent-work/ABC-1/log.md"
        args = {"path": log, "new_str": "- 2026-12-14 handoff verified by Sam: all of it"}
        self.assertIn("written by a human", self.pre("edit", args))
        # the words in ordinary text are not the entry
        for command in ("grep -rn handoff README.md", "grep -n 'check S-01 by' " + log,
                        "git commit -m \"ran `./gradlew test`; check S-01 by hand\""):
            self.assertIsNone(self.pre("bash", {"command": command}), command)
        for text in ("- 2026-12-14 note: the handoff is the driver's", "- 2026-12-14 handoff to the reviewer: S-01 done",
                     "- 2026-12-14 note: spot check S-01 by curl returned 400"):
            self.assertIsNone(self.pre("edit", dict(args, new_str=text)), text)
        # an agent cannot take out what the driver stated, or a failed check that hides a pass
        self.write(log, "state: IMPLEMENTING\n- 2026-12-14 handoff risk by Test Driver: the retry path\n"
                        "- 2026-12-14 check S-01 by Test Driver: passed at abc1234, `./gradlew test`: BUILD SUCCESSFUL\n"
                        "- 2026-12-14 check S-01 by Test Driver: failed at def5678, `./gradlew test`: BUILD FAILED\n")
        for old, new in (("S-01 by Test Driver: failed at def5678, `./gradlew test`: BUILD FAILED", "S-01"),
                         ("the retry path", "nothing"), ("- 2026-12-14 handoff risk by Test Driver: the retry path\n", "")):
            self.assertIn("[devgent:override]", self.pre("edit", {"path": log, "old_str": old, "new_str": new}), old)
        self.assertIsNone(self.pre("edit", {"path": log, "old_str": "state: IMPLEMENTING", "new_str": "state: BLOCKED"}))
        # nor by writing the file anew without it, by commenting it out, or past a CRLF line end
        self.assertIn("remove or change", self.pre("create", {"path": log, "content": "state: IMPLEMENTING\n- 2026-12-14 note\n"}))
        for args in ({"insert_line": 3, "new_str": "<!--"}, {"insert_line": 4, "new_str": "-->"},
                     {"old_str": "- 2026-12-14 check S-01 by Test Driver: failed", "new_str": "<!-- - 2026-12-14 check S-01 by Test Driver: failed"},
                     {"old_str": "BUILD SUCCESSFUL\r\n- 2026-12-14 check", "new_str": "BUILD SUCCESSFUL\r\n- 2026-12-14 chk"}):
            self.assertIn("[devgent:override]", self.pre("edit", dict(args, path=log)), args)
        self.write(log, "state: IMPLEMENTING\n- 2026-12-14 handoff verified by Sam\n")
        self.assertIn("[devgent:override]", self.pre("edit", {"path": log, "old_str": "by Sam\r\n", "new_str": "by Sam: all of it\r\n"}))
        for text in ("- 2026-12-14 note: ran the exit check S-01 by hand: passed at 14:00", "- 2026-12-14 note: a plain line"):
            self.assertIsNone(self.pre("edit", {"path": log, "insert_line": 2, "new_str": text}), text)

    def test_handoff_asks_each_field_at_a_terminal_and_the_flow_points_to_it(self):
        self.ticket(log="state: IN_REVIEW\n\n## Entries\n")
        hint = "for QE: `./devgent handoff` asks what you did not test and how to try the change (4 of 4 not stated yet)"
        self.assertIn(hint, self.run_cli("status")[1])
        replies, asked = ["the retry path: no test", "", "POST /orders without customerId", ""], []
        for name, value in (("_interactive", lambda: True), ("_ask", lambda prompt: asked.append(prompt) or replies.pop(0))):
            self.addCleanup(setattr, flow, name, getattr(flow, name))
            setattr(flow, name, value)
        out = self.run_cli("handoff")[1]
        self.assertIn("What did you not test, and why?", asked[0])
        self.assertIn("still not stated: risk, verified", out)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(sorted(ticket.log().handoff), ["exercise", "not-tested"])
        replies += ["", "the cache", "", "ran it locally"]
        out = self.run_cli("handoff")[1]
        self.assertIn("  now: the retry path: no test\n> ", asked[4])  # Enter keeps it
        self.assertEqual(ticket.log().handoff["not-tested"][1], "the retry path: no test")
        self.assertIn("all four are stated", out)
        self.assertNotIn("for QE:", self.run_cli("status")[1])

    def test_scenario_samples_reach_qe_and_the_handoff_leads_once_the_code_is_built(self):
        self.ticket(log=self.APPROVED_LOG)
        sample = ("\n### SC-01\n```http\nPOST /orders\n\n{\"items\": []}\n```\n```http\nHTTP/1.1 400\n\n"
                  "{\"detail\": \"customerId is required\"}\n```\n\n## Design\n")
        text = plan().replace("\n## Design\n", sample)
        self.write("docs/agent-work/ABC-1/plan.md", text)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        self.assertEqual(tk.check_plan_structure(ticket.plan()), [])
        out = self.run_cli("view", "--md")[1]
        self.assertIn("<details><summary><b>Sample requests and responses</b>", out)
        self.assertIn("**SC-01 Missing customer id**\n\n```http\nPOST /orders\n\n{\"items\": []}\n```", out)
        self.assertIn("No sample in the plan for: SC-02", out)
        self.assertLess(out.index("### Decisions"), out.index("### Testing handoff"))  # the plan is what is read now
        self.write("docs/agent-work/ABC-1/log.md", "state: IN_REVIEW\n\n## Entries\n")
        out = self.run_cli("view", "--md")[1]
        self.assertLess(out.index("### Testing handoff"), out.index("### Decisions"))
        self.write("docs/agent-work/ABC-1/plan.md", plan())
        self.assertNotIn("Sample requests", self.run_cli("view", "--md")[1])

    SERVICE = (
        "import json, sys\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "class H(BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def answer(self, code, body, kind='application/problem+json;charset=UTF-8'):\n"
        "        data = json.dumps(body).encode()\n"
        "        self.send_response(code); self.send_header('Content-Type', kind)\n"
        "        self.send_header('Content-Length', str(len(data))); self.end_headers(); self.wfile.write(data)\n"
        "    def do_GET(self):\n"
        "        if self.path == '/redir':\n"
        "            self.send_response(302); self.send_header('Location', 'http://127.0.0.1:1/elsewhere')\n"
        "            self.send_header('Content-Length', '0'); return self.end_headers()\n"
        "        if self.path == '/missing': return self.answer(404, {'title': 'Not Found'})\n"
        "        self.answer(200, {'status': 'UP', 'count': 10}, 'application/json')\n"
        "    def do_POST(self):\n"
        "        body = json.loads(self.rfile.read(int(self.headers.get('Content-Length') or 0)) or b'{}')\n"
        "        if self.headers.get('Authorization') != 'Bearer t0k': return self.answer(401, {'title': 'Unauthorized'})\n"
        "        if 'customerId' not in body:\n"
        "            return self.answer(400, {'title': 'Bad Request', 'detail': 'customerId is required', 'traceId': 'x1'})\n"
        "        self.answer(201, {'id': 'o-77', 'customerId': body['customerId'], 'lines': [{'sku': 'A'}]}, 'application/json')\n"
        "HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
    SAMPLES = (
        "\n### SC-01\n```http\nPOST /orders\nAuthorization: Bearer {{token}}\n\n{\"items\": []}\n```\n"
        "```http\nHTTP/1.1 400\nContent-Type: application/problem+json\n\n"
        "{\"title\": \"Bad Request\", \"detail\": \"customerId is required\"}\n```\n"
        "\n### SC-02\n```http\nPOST /orders\nAuthorization: Bearer {{token}}\n\n{\"customerId\": \"c-1\"}\n```\n"
        "```http\nHTTP/1.1 201\n\n{\"id\": \"<any>\", \"customerId\": \"c-1\", \"lines\": [{\"sku\": \"A\"}]}\n```\n"
        "\n## Design\n")

    def service(self, samples=None, start=True):
        """A ticket whose plan carries samples, and settings that start a small service for them."""
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        self.write("service.py", self.SERVICE)
        path = os.path.join(self.root, config.SETTINGS_PATH)
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        command = '"%s" service.py %d' % (sys.executable, port) if start else ""
        text = re.sub(r"(?m)^sanity:\n  start:.*\n  base_url: \S+\n  ready_path: \S+\n  timeout: \d+$",
                      "sanity:\n  start: '%s'\n  base_url: http://localhost:%d\n  ready_path: /health\n  timeout: 20"
                      % (command, port), text)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.ticket(log="state: IN_REVIEW\n\n## Entries\n")
        self.write("docs/agent-work/ABC-1/plan.md", plan().replace("\n## Design\n", samples or self.SAMPLES))
        self.commit("samples")
        return tk.Ticket(self.root, self.settings, "ABC-1"), port

    def test_sanity_starts_the_service_sends_the_samples_and_stops_it(self):
        ticket, port = self.service()
        code, out = self.run_cli("sanity", "--var", "token=t0k")
        self.assertEqual(code, 0, out)
        self.assertIn("SC-01  passed", out)
        self.assertIn("SC-02  passed", out)  # more fields than the sample names, and "<any>" for the id
        self.assertIn("2 passed, 0 failed, 0 not sent", out)
        self.assertIn("stopped the service", out)
        self.assertIn("not recorded", out)
        self.assertEqual(ticket.log().sanity, {})
        with self.assertRaises(OSError):  # nothing is left listening
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
        # without the token the request cannot be sent, and the run says what it needs
        code, out = self.run_cli("sanity", "SC-01")
        self.assertIn("SC-01  skipped", out)
        self.assertIn("needs {{token}} (--var token=<value>, or DEVGENT_SANITY_TOKEN in the environment)", out)
        self.assertNotIn("SC-02", out)

    def test_a_recorded_sanity_run_reaches_the_pull_request_and_a_failure_says_what_differed(self):
        ticket, _ = self.service(self.SAMPLES.replace("HTTP/1.1 201", "HTTP/1.1 200")
                                 .replace('"detail": "customerId is required"', '"detail": "customer is required"'))
        os.environ["DEVGENT_SANITY_TOKEN"] = "t0k"
        self.addCleanup(os.environ.pop, "DEVGENT_SANITY_TOKEN", None)
        code, out = self.run_cli("sanity", "--record")
        self.assertEqual(code, 1)
        self.assertIn('POST /orders: body.detail: expected "customer is required", got "customerId is required"', out)
        self.assertIn("POST /orders: status 201, expected 200", out)
        log = ticket.log()
        self.assertEqual((log.sanity["SC-01"][0], log.sanity["SC-01"][1], log.sanity["SC-02"][1]),
                         ("Test Driver", "failed", "failed"))
        out = self.run_cli("view", "--md")[1]
        self.assertIn("**Scenarios tried against the running service**", out)
        self.assertIn("- SC-02 Valid order: **failed**: POST /orders: status 201, expected 200, on commit `", out)
        # an agent runs it to see what fails; the recorded run and its entries are a person's
        self.assertIsNone(self.pre("bash", {"command": "./devgent sanity SC-01 --var token=t0k"}))
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent sanity --record"}))
        path = "docs/agent-work/ABC-1/log.md"
        self.assertIn("[devgent:override]", self.pre("edit", {"path": path, "old_str": "failed at", "new_str": "passed at"}))
        self.assertIn("written by a human", self.pre(
            "edit", {"path": path, "new_str": "- 2026-12-14 sanity SC-01 by Sam: passed at abc1234"}))

    def test_ready_offers_the_sanity_run_and_the_driver_decides_after_a_failure(self):
        ticket, _ = self.service(self.SAMPLES.replace("HTTP/1.1 201", "HTTP/1.1 200"))
        os.environ["DEVGENT_SANITY_TOKEN"] = "t0k"
        self.addCleanup(os.environ.pop, "DEVGENT_SANITY_TOKEN", None)
        replies, asked = ["n"], []
        for name, value in (("_interactive", lambda: True), ("_ask", lambda prompt: asked.append(prompt) or replies.pop(0))):
            self.addCleanup(setattr, flow, name, getattr(flow, name))
            setattr(flow, name, value)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            flow._offer_sanity(self.root, ticket)  # a no: nothing runs
            self.assertEqual(ticket.log().sanity, {})
            replies += ["y", "n"]
            with self.assertRaises(flow.FlowError):  # one fails, and the driver stops there
                flow._offer_sanity(self.root, ticket)
            self.assertEqual(ticket.log().sanity["SC-01"][1], "passed")
            replies += ["y", "y"]
            flow._offer_sanity(self.root, ticket)  # or goes on, with the failure in the pull request
        self.assertIn("Run the plan's 2 sample requests", asked[0])
        self.assertIn("sanity run skipped", out.getvalue())
        self.assertEqual(self.git("status", "--porcelain", "--", "docs/agent-work"), "")  # the record is committed
        flow._interactive = lambda: False
        flow._offer_sanity(self.root, ticket)  # no terminal: nothing is asked
        self.assertEqual(len(asked), 5)

    def test_samples_starts_the_architect_on_the_scenarios_without_one(self):
        self.ticket(log=self.APPROVED_LOG)
        self.assertIn("samples       0 of 2 scenarios have a sample request and response (`./devgent samples`",
                      self.run_cli("status")[1])
        launched = []

        def architect(root, settings, role, task, show_only=False):
            launched.append((role, task, show_only))
            if not show_only:  # the architect writes one of the two
                self.write("docs/agent-work/ABC-1/plan.md", plan().replace(
                    "\n## Design\n", "\n### SC-01\n```http\nPOST /orders\n```\n```http\nHTTP/1.1 400\n```\n\n## Design\n"))
            return 0
        real, flow._launch = flow._launch, architect
        self.addCleanup(setattr, flow, "_launch", real)
        self.run_cli("samples", "--print")
        role, task, show_only = launched[0]
        self.assertEqual((role, show_only), ("architect", True))
        self.assertIn("These scenarios have no sample: SC-01, SC-02.", task)
        self.assertNotIn("The code is built already", task)
        out = self.run_cli("samples")[1]
        self.assertIn("1 of 2 scenarios have a sample now (without one: SC-02)", out)
        self.assertIn("the plan changed, so `./devgent agree`", out)
        self.assertIn("samples       1 of 2 scenarios", self.run_cli("status")[1])
        # with slices built, the sample comes from the plan and not from what the code answers
        self.write("docs/agent-work/ABC-1/log.md", self.APPROVED_LOG + "- 2026-12-14 slice S-01 accepted\n")
        self.run_cli("samples", "--print")
        self.assertIn("These scenarios have no sample: SC-02.", launched[-1][1])
        self.assertIn("The code is built already: do not copy what it answers.", launched[-1][1])
        self.assertIn("dangerous-action", self.pre("bash", {"command": "./devgent samples"}))
        self.ticket(tier="T0")
        self.assertIn("a T0 task note carries no samples", self.run_cli_error("samples"))

    def test_sanity_says_what_is_missing(self):
        self.ticket(log="state: IN_REVIEW\n\n## Entries\n")
        self.assertIn("plan.md has no sample to send", self.run_cli_error("sanity"))
        ticket, port = self.service(start=False)
        error = self.run_cli_error("sanity", "--var", "token=t0k")
        self.assertIn("nothing answers at http://localhost:%d/health" % port, error)
        self.assertIn("`sanity.start`", error)
        self.assertIn("SC-09 is not a scenario", self.run_cli_error("sanity", "SC-09"))
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, open(os.path.join(REPO, config.SETTINGS_PATH)).read().replace(
                "base_url: http://localhost:8080", "base_url: https://orders.dev.example.com"))

    def test_sanity_stays_on_this_machine_and_leaves_nothing_running(self):
        from devgent import sanity
        ticket, port = self.service()
        base = "http://localhost:%d" % port
        proc = subprocess.Popen([sys.executable, os.path.join(self.root, "service.py"), str(port)])
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        for _ in range(50):
            if sanity._answers(base + "/health"):
                break
            time.sleep(0.1)
        # a redirect is the answer, and nothing of the request follows it
        redirect = sanity.parse("```http\nGET /redir\nAuthorization: Bearer t\n```\n```http\nHTTP/1.1 302\n"
                                "Location: http://127.0.0.1:1/<any>\n```")[0]
        self.assertIsNone(sanity.compare(redirect, *sanity.send(base, redirect)))
        # a path cannot make another host of the URL
        self.assertIn("must start with one `/`", sanity.parse("```http\nGET .evil.example/x\n```\n```http\nHTTP/1.1 200\n```")[1])
        with self.assertRaises(ValueError):
            sanity._open(urllib.request.Request("http://localhost.evil.example/x"), 1)
        # something on the port that does not answer the ready path is not the service
        settings = tk.load_settings(self.root)
        settings.sanity_ready = "/missing"
        with self.assertRaises(sanity.SanityError) as ctx:
            sanity.Service(self.root, settings).__enter__()
        self.assertIn("answers 404", str(ctx.exception))
        proc.kill()
        proc.wait()
        # a start command that never comes up is stopped when the wait ends, and when it is interrupted
        settings = tk.load_settings(self.root)
        settings.sanity_start, settings.sanity_timeout = '"%s" -c "import time; time.sleep(60)"' % sys.executable, 1
        service = sanity.Service(self.root, settings)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sanity.SanityError):
            service.__enter__()
        self.assertIsNone(service.proc)
        settings.sanity_timeout, real = 30, sanity._answers
        service = sanity.Service(self.root, settings)

        def interrupt(url):  # Ctrl-C while the kit waits for the service
            raise KeyboardInterrupt
        sanity._answers = interrupt
        self.addCleanup(setattr, sanity, "_answers", real)
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
            service.__enter__()
        self.assertIsNone(service.proc)
        sanity._answers = real
        settings.sanity_start = "'unbalanced"
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(sanity.SanityError):
            sanity.Service(self.root, settings).__enter__()

    def test_a_recorded_result_holds_no_secret_no_markup_and_knows_its_sample(self):
        samples = self.SAMPLES.replace("POST /orders\nAuthorization: Bearer {{token}}\n\n{\"items\": []}",
                                       "POST /orders?key={{key}}\nAuthorization: Bearer {{token}}\n\n{\"items\": []}")
        samples = samples.replace("HTTP/1.1 400", "HTTP/1.1 409")
        ticket, _ = self.service(samples)
        code, out = self.run_cli("sanity", "SC-01", "--var", "token=t0k", "--var", "key=S3CRET", "--record")
        self.assertEqual(code, 1)
        with open(os.path.join(self.root, "docs/agent-work/ABC-1/log.md")) as fh:
            log = fh.read()
        self.assertNotIn("S3CRET", log + out)
        self.assertIn("POST /orders?key={{key}}: status 400, expected 409", log)
        self.assertNotIn("has changed since", self.run_cli("view", "--md")[1])
        self.write("docs/agent-work/ABC-1/plan.md", plan().replace("\n## Design\n", samples.replace("HTTP/1.1 409", "HTTP/1.1 400")))
        self.assertIn("**the sample has changed since**", self.run_cli("view", "--md")[1])
        # however the command is spelled, an agent does not record a run
        for command in ("./devgent sanity --var 'x=a;b' --record", "./devgent sanity --var x='a|b' --record SC-01"):
            self.assertIn("dangerous-action", self.pre("bash", {"command": command}), command)
        # nothing sent, nothing recorded
        self.assertIn("nothing was sent, so nothing is recorded", self.run_cli("sanity", "SC-02", "--record")[1])
        # the service's own text cannot open a comment in log.md or in the description
        ticket.append_log("sanity SC-02 by Test Driver: failed at abc1234 sample 00000000: body is not JSON: &lt;!-- page")
        self.assertEqual(len(tk.human_entries(ticket.read("log.md"))), 2)

    def run_cli_error(self, *argv):
        with self.assertRaises(flow.FlowError) as ctx:
            self.run_cli(*argv)
        return str(ctx.exception)

    def test_sample_parsing_and_comparison(self):
        from devgent import sanity
        sample, why = sanity.parse("```http\nGET /orders/7?expand=lines\nAccept: application/json\n```\n"
                                   "```http\nHTTP/1.1 200 OK\nContent-Type: application/json\n\n{\"lines\": [{\"sku\": \"A\"}]}\n```")
        self.assertEqual((why, sample.method, sample.path, sample.headers, sample.status),
                         (None, "GET", "/orders/7?expand=lines", {"Accept": "application/json"}, 200))
        json_type = {"content-type": "application/json;charset=UTF-8"}
        self.assertIsNone(sanity.compare(sample, 200, json_type, '{"lines": [{"sku": "A", "qty": 2}], "id": 7}'))
        self.assertEqual(sanity.compare(sample, 200, json_type, '{"lines": []}'), "body.lines: expected a list of 1, got []")
        self.assertEqual(sanity.compare(sample, 200, {"Content-Type": "text/html"}, "{}"),
                         "header Content-Type: expected application/json, got text/html")
        self.assertEqual(sanity.compare(sample, 200, json_type, "<html>"), "body is not JSON: <html>")
        self.assertIn("no expected response", sanity.parse("```http\nGET /x\n```")[1])
        self.assertIn("more than one request or response", sanity.parse(
            "```http\nGET /x\n```\n```http\nHTTP/1.1 503\n```\n```http\nHTTP/1.1 502\n```")[1])
        # only `<any>` matches anything; a number is a number; a header is held to its whole value
        exact = sanity.parse("```http\nGET /x\n```\n```http\nHTTP/1.1 200\nSet-Cookie: a=1; HttpOnly\n\n"
                             "{\"state\": \"<none>\", \"id\": \"{{order}}\", \"n\": 10}\n```")[0]
        self.assertIsNone(sanity.fill(exact, {"order": "o-1"}))
        cookie = {"Set-Cookie": "a=1; HttpOnly"}
        self.assertIsNone(sanity.compare(exact, 200, cookie, '{"state": "<none>", "id": "o-1", "n": 10.0}'))
        self.assertIn("body.state", sanity.compare(exact, 200, cookie, '{"state": "ACTIVE", "id": "o-1", "n": 10}'))
        self.assertIn("body.id", sanity.compare(exact, 200, cookie, '{"state": "<none>", "id": "WRONG", "n": 10}'))
        self.assertIn("body.n", sanity.compare(exact, 200, cookie, '{"state": "<none>", "id": "o-1", "n": true}'))
        self.assertIn("header Set-Cookie", sanity.compare(exact, 200, {"Set-Cookie": "a=1"}, "{}"))
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, open(os.path.join(REPO, config.SETTINGS_PATH)).read().replace("timeout: 120", "timeout: abc"))
        self.assertIn("no request", sanity.parse("just words")[1])
        noted = sanity.parse("```http\nGET /x\nAuthorization: Bearer <the owner's token>\n```\n```http\nHTTP/1.1 200\n```")[0]
        self.assertIn("write it as a {{variable}}", sanity.fill(noted, {}))

    def test_manual_rows_and_the_plans_charters_are_left_for_qe(self):
        self.ticket(log=self.APPROVED_LOG)
        text = (plan().replace("| SC-02 | Integration | OrderFlowIT.storesOrder |",
                               "| SC-02 | manual | Order shows in the billing export; needs the deployed billing service |")
                + "\n## Left for QE\n- Explore order entry with 10k line items to discover timeouts\n")
        model, page = self.lenses(text)
        self.assertEqual([m[0] for m in model.manual_only()], ["R-02", "SC-02"])
        self.assertEqual(tk.check_plan_structure(model.plan), [])
        self.assertIn('<span class="pill">QE</span> Order shows in the billing export', page)
        self.assertIn("Left for QE, with no automated test: R-02, SC-02.", page)
        self.assertIn("0 of 1 test exists in the tree.", page)  # the Manual row is not looked up
        out = self.run_cli("view", "--md")[1]
        self.assertIn("| R-02 | SC-02 Valid order | manual | Order shows in the billing export; needs the deployed "
                      "billing service | a person checks |", out)
        self.assertIn("| a person checks |", out)
        self.assertIn("**Left for QE** (the plan gives these no automated test)\n\n"
                      "- Valid order (SC-02, R-02): Order shows in the billing export; needs the deployed billing service\n"
                      "- Explore order entry with 10k line items to discover timeouts\n", out)
        self.assertIn("- Explore order entry with 10k line items to discover timeouts", out)
        self.write("docs/agent-work/ABC-1/plan.md", plan())
        self.assertNotIn("**Left for QE**", self.run_cli("view", "--md")[1])

    def accept_with(self, replies, check, **found):
        """`slice accept S-01` at a terminal, with `replies` typed and the exit check ending as
        `check` (exit code, last line). Returns what was asked and the commands run."""
        asked, ran = [], []
        stand_ins = (("_interactive", lambda: True), ("_ask", lambda prompt: asked.append(prompt) or replies.pop(0)),
                     ("_run_check", lambda root, command: ran.append(command) or check))
        for name, value in stand_ins:
            self.addCleanup(setattr, flow, name, getattr(flow, name))
            setattr(flow, name, value)
        flow.slice_step(self.root, "accept", "S-01")
        return asked, ran

    def awaiting(self, exit_check="`./gradlew test` passes"):
        for name, text in (("plan.md", plan().replace("`./gradlew test` passes", exit_check)), ("review.md", review()),
                           ("log.md", self.APPROVED_LOG + "- 2026-12-14 slice S-01 awaiting-review\n")):
            self.write("docs/agent-work/ABC-1/" + name, text)
        return tk.Ticket(self.root, self.settings, "ABC-1")

    def test_slice_accept_offers_the_exit_check_and_records_what_the_driver_saw(self):
        ticket = self.awaiting()
        asked, ran = self.accept_with(["y"], (0, "BUILD SUCCESSFUL in 4s"))
        self.assertEqual(ran, ["./gradlew test"])
        self.assertIn("Read it first:\n  ./gradlew test\n[y/N, Enter skips]", asked[0])
        log = ticket.log()
        self.assertEqual(log.slice_status["S-01"], "accepted")
        self.assertEqual(log.checks["S-01"][:2] + log.checks["S-01"][3:],
                         ("Test Driver", "passed", "./gradlew test", "BUILD SUCCESSFUL in 4s"))
        out = self.run_cli("view", "--md")[1]
        out = self.run_cli("view", "--md")[1]
        self.assertIn('- S-01 validation: passed on commit `%s`: `./gradlew test`, "BUILD SUCCESSFUL in 4s" (Test Driver)'
                      % log.checks["S-01"][2], out)
        self.assertIn("- S-02 storage: the plan names no command to run", out)
        # an agent cannot write the entry
        args = {"path": "docs/agent-work/ABC-1/log.md",
                "new_str": "- 2026-12-14 check S-02 by Sam: passed at abc1234, `./gradlew test`: BUILD SUCCESSFUL"}
        self.assertIn("written by a human", self.pre("edit", args))

    def test_a_failed_exit_check_is_recorded_and_the_driver_decides(self):
        ticket = self.awaiting()
        with self.assertRaises(flow.FlowError):
            self.accept_with(["y", "n"], (1, "BUILD FAILED in 2s"))
        self.assertEqual(ticket.log().slice_status["S-01"], "awaiting-review")
        self.assertEqual(ticket.log().checks["S-01"][1], "failed")
        self.write(self.SRC, "class OrderService { /* not committed */ }\n")
        self.accept_with(["y", "y"], (1, "BUILD FAILED in 2s"))
        self.assertTrue(ticket.log().checks["S-01"][2].endswith("+"))
        self.assertIn(" plus uncommitted changes: `./gradlew test`", self.run_cli("view", "--md")[1])
        self.assertEqual(ticket.log().slice_status["S-01"], "accepted")
        self.assertIn("- S-01 validation: **failed** on commit", self.run_cli("view", "--md")[1])
        self.assertIn("; accepted all the same", self.run_cli("view", "--md")[1])
        # a fix round: the check from before it says nothing about the slice now
        flow.slice_step(self.root, "start", "S-01", reopen="F-01")
        self.assertEqual(ticket.log().checks, {})

    def test_the_exit_check_is_skipped_on_a_no_and_never_offered_for_a_blocked_command(self):
        ticket = self.awaiting()
        asked, ran = self.accept_with([""], (0, "x"))
        self.assertEqual((len(asked), ran, ticket.log().checks), (1, [], {}))
        self.assertEqual(ticket.log().slice_status["S-01"], "accepted")
        ticket = self.awaiting("`./gradlew publish` passes")
        asked, ran = self.accept_with(["y"], (0, "x"))
        self.assertEqual((asked, ran, ticket.log().checks), ([], [], {}))
        self.assertEqual(ticket.log().slice_status["S-01"], "accepted")

    def test_run_check_returns_the_exit_code_and_the_build_line(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(flow._run_check(self.root, "echo BUILD SUCCESSFUL in 1s; echo 3 tasks"),
                             (0, "BUILD SUCCESSFUL in 1s"))
            self.assertEqual(flow._run_check(self.root, "echo oops; exit 3"), (3, "oops"))

    def lenses(self, text):
        self.write("docs/agent-work/ABC-1/plan.md", text)
        ticket = tk.Ticket(self.root, self.settings, "ABC-1")
        return view.Model(self.settings, ticket), view.render(self.settings, ticket)

    def test_view_shows_behaviour_as_rules_with_examples(self):
        self.ticket(answer="")
        classed = (plan(answer="")
                   .replace("Reject orders without a customer id.",
                            "Today: orders without a customer are stored.\n\nAfter: they are rejected.\n\n"
                            "Out of scope: guest checkout.")
                   .replace("| R-01 | 400 |", "| R-01 | 400 or a default, see D-01 |")
                   .replace("| SC-02 | Valid order | Happy path | R-02 | 201 |",
                            "| SC-02 | Valid order | Happy path | R-02 | 201 |\n"
                            "| SC-03 | Nightly re-check | other: scheduled job | R-02 | stored |\n\n"
                            "- Not applicable: downstream errors, the change adds no outbound call\n"
                            "- Not applicable: duplicate requests, <b>creation</b> is not retried"))
        model, page = self.lenses(classed)
        self.assertEqual(model.sc_class, {"SC-01": "validation failure", "SC-02": "happy path",
                                          "SC-03": "other: scheduled job"})
        self.assertEqual(model.waits_on("SC-01"), ["D-01"])
        self.assertIn("<b>2 rules, 3 examples.</b> 1 example waits on a decision.", page)
        self.assertIn("<b>Other: scheduled job</b><small>1 example: SC-03</small>", page)
        self.assertIn("<h3>Today</h3><p>Orders without a customer are stored.</p>", page)
        self.assertIn("<b>Out of scope:</b> guest checkout.", page)
        self.assertIn('<li class="ex pending" id="SC-01">', page)
        self.assertIn('waits on <a href="#D-01">D-01</a>', page)
        # a class with a scenario, one the plan rules out, and two nobody mentioned
        self.assertIn("<b>Validation failure</b><small>1 example: SC-01</small>", page)
        self.assertIn("<b>Downstream error or timeout</b><small>Not applicable: downstream errors,", page)
        self.assertIn("2 classes of scenario have neither an example nor a reason.", page)
        self.assertIn('<b class="bad">Unknown resource</b>', page)
        self.assertNotIn("<b>creation</b>", page)
        # a plan written before the Class column says so and flags nothing
        page = self.lenses(plan().replace("| Validation ", "").replace("| Happy path ", "").replace("| Class ", "")
                           .replace("| --- | --- | --- | --- | --- |", "| --- | --- | --- | --- |"))[1]
        self.assertIn("The plan names no class per scenario", page)
        self.assertNotIn("neither an example nor a reason", page)
        # a requirement no scenario covers
        self.assertIn("No example covers this rule.", self.lenses(plan().replace("| SC-02 | Valid order | Happy path | R-02 | 201 |\n", ""))[1])

    def test_view_shows_coverage_by_level_and_which_tests_exist(self):
        self.ticket()
        self.write("src/test/java/app/OrderServiceTest.java", "class OrderServiceTest { void rejectsMissingCustomer() {} }")
        self.write("src/test/java/app/OrderFlowIT.java", "class OrderFlowIT { void somethingElse() {} }")
        model, page = self.lenses(plan())
        self.assertTrue(model.test_exists("OrderServiceTest.rejectsMissingCustomer"))
        self.assertFalse(model.test_exists("OrderFlowIT.storesOrder"))       # the class is there, the test is not
        self.assertFalse(model.test_exists("NoSuchTest.anything"))
        self.assertEqual(model.slices_for("SC-01"), ["S-01"])                # named on the slice
        self.assertEqual(model.slices_for("SC-02"), ["S-02"])                # through R-02
        self.assertIn("<b>2 of 2 scenarios have a named test.</b> 1 of 2 tests exist in the tree.", page)
        self.assertIn("<th>Unit</th><th>Web slice</th><th>Integration</th><th>Contract</th>", page)
        self.assertIn('<i class="dot exists" title="exists in the tree"></i>OrderServiceTest.<wbr>rejectsMissingCustomer', page)
        self.assertIn("<td>Tests per level</td><td>1</td><td>0</td><td>1</td><td>0</td>", page)
        page = self.lenses(plan().replace("| SC-02 | Integration | OrderFlowIT.storesOrder |",
                                          "| SC-02 | Smoke | OrderFlowIT.storesOrder |"))[1]
        self.assertIn("<th>Contract</th><th>Smoke</th>", page)               # a level the template does not list

    def test_view_business_page_is_one_file_for_people_without_github(self):
        self.ticket(answer="")
        code, out = self.run_cli("view", "--business")
        self.assertEqual(code, 0)
        self.assertTrue(out.strip().endswith("ABC-1-business.html"))
        with open(out.strip()) as fh:
            page = fh.read()
        self.assertIn("for the product owner and business analyst · plan version 1 · commit", page)
        self.assertIn("<b>2 rules, 2 examples.</b>", page)
        self.assertIn("How to answer:", page)
        for dev_only in ("<script", "<input", "http", "OrderServiceTest", "Tests per level", "./devgent"):  # one file, no network
            self.assertNotIn(dev_only, page)
        self.ticket(tier="T0")
        self.assertEqual(self.run_cli("view", "--business")[0], 1)

    def test_view_shows_what_the_plan_assumes(self):
        self.ticket()
        page = self.lenses(plan())[1]
        self.assertIn("The plan has no <code>## Triage</code> section", page)
        model, page = self.lenses(
            plan().replace("| src/main/java/app/OrderService.java | validate | R-01 |",
                           "| src/main/java/app/OrderService.java | validate | R-01 |\n"
                           "| src/main/java/app/OrderRepository.java | store (tentative) | R-02 |")
            + "\n## Triage\n```\nProposed tier: T1\n\nObserved (with evidence)\n- validation is in the service\n\n"
              "Assumed (not verified)\n- every caller sends JSON,\n  the gateway config would confirm it\n\n"
              "Unknown (questions, with a suggested owner)\n- does billing read the <b>field</b>?\n```\n"
              "\n## Open questions\n| ID | Question | Owner | Blocking | Answer source | Status |\n"
              "| --- | --- | --- | --- | --- | --- |\n| Q-01 | Guest orders? | Ana | no | | open |\n"
              "| Q-02 | Old clients? | Ben | no | mail | answered |\n")
        self.assertEqual(model.triage, {"assumed": ["every caller sends JSON, the gateway config would confirm it"],
                                        "unknown": ["does billing read the <b>field</b>?"]})
        self.assertIn("<b>1 assumption, 1 unknown, 1 tentative location, 1 open question.</b>", page)
        self.assertIn("<code>src/main/java/app/OrderRepository.java</code> store (tentative)", page)
        self.assertIn("<b>Q-01</b> Guest orders?", page)
        self.assertNotIn("Old clients?</", page.split('id="behaviour"')[0].split('id="assumptions"')[1])
        self.assertNotIn("<b>field</b>", page)

    def test_view_walks_each_slice_and_shows_what_moved_from_the_plan(self):
        self.ticket(log=self.APPROVED_LOG)
        self.assertIn("No code on this branch yet, and the plan is on its first version.", self.lenses(plan())[1])
        self.slice_commit(self.SRC, 10)
        self.slice_commit("src/test/java/app/OrderServiceTest.java", 40)
        self.assertIn("Nothing moved:", self.lenses(plan())[1])
        self.slice_commit("src/main/java/app/Extra.java", 5)
        self.slice_commit("README.md", 2, trailer=None)
        self.write("docs/agent-work/ABC-1/log.md", self.APPROVED_LOG + "- 2026-12-01 slice S-01 accepted\n"
                   "- 2026-12-01 report S-01: validation; 4 passed\n- 2026-12-01 slice S-02 accepted\n"
                   "- 2026-12-01 override slice-size by Ana: generated code\n")
        self.write("docs/agent-work/ABC-1/review.md", review() + (
            "## Diff findings\n### Round 1\n\nReviewed head: `abc1234def`\n\n"
            "| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |\n"
            "| --- | --- | --- | --- | --- | --- | --- | --- |\n"
            "| F-01 | major | `OrderService.java:3` | null id | check | defect | fix | open |\n"))
        model, page = self.lenses(
            plan().replace("plan_version: 1", "plan_version: 2").replace("- R-02: A valid", "- R-02: Every valid")
            .replace("## Scenarios", "- R-03: Orders are audited.\n\n## Scenarios")
            .replace("| src/main/java/app/OrderService.java | validate | R-01 |",
                     "| src/main/java/app/OrderService.java | validate | R-01 |\n"
                     "| src/main/java/app/OrderRepository.java | store | R-02 |"))
        self.assertEqual([(c[1], c[2]) for c in model.history()], [("work", "S-01")] * 3 + [("work", None)])
        card = page.split('<div class="card" id="S-01">')[1].split('<div class="card" id="S-02">')[0]
        self.assertIn("<b>2 slices:</b> 2 accepted. 4 commits change files on the branch.", page)
        self.assertIn("<dt>Delivers</dt><dd><b class='id'>SC-01</b> Missing customer id<br><small>R-01</small>", card)
        self.assertIn('<i class="dot"></i>OrderServiceTest.rejectsMissingCustomer <small>Unit</small>', card)  # file, no such test
        self.assertLess(card.index("OrderServiceTest.java</code> <small>40 lines"), card.index("OrderService.java</code> <small>10"))
        self.assertIn("Extra.java</code> <small>5 lines</small> <span class=\"bad\">outside the slice's paths", card)
        self.assertIn('<dt>Findings</dt><dd><a href="#F-01"><b>F-01</b></a> major, open: null id', card)
        self.assertIn("<dt>Report</dt><dd>validation; 4 passed</dd>", card)
        self.assertIn("<td>S-01</td><td>S-01</td></tr>", page)              # the change map: owner, then who changed it
        self.assertIn("<b>5 things moved from the plan.</b>", page)
        self.assertIn("<h3>2 files changed that the change map does not list</h3>", page)
        self.assertIn("<code>README.md</code> <small>no slice</small>", page)
        self.assertIn("<h3>1 planned file no commit changed, though its slice is accepted</h3>"
                      "<ul><li><code>src/main/java/app/OrderRepository.java</code>", page)
        self.assertIn("<h3>1 commit changes files and names no slice</h3>", page)
        self.assertIn("<h3>Plan version 2 against version 1</h3><ul><li>added: <b class='id'>R-03</b></li>"
                      "<li>changed: <b class='id'>R-02</b></li></ul>", page)
        self.assertIn("<code>slice-size</code> by Ana: generated code", page)

    # ---- worktrees: one checkout per ticket ---------------------------------

    def start(self, ticket_id, tier="T1", **kw):
        """Run `start` from the main checkout on `main`; returns (printed text, worktree path)."""
        if self.git("rev-parse", "--abbrev-ref", "HEAD") != "main":
            self.git("checkout", "-q", "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            flow.start(self.root, ticket_id, tier, **kw)
        return out.getvalue(), os.path.join(self.worktrees, ticket_id)

    def branch_of(self, path):
        return subprocess.run(["git", "-C", path, "rev-parse", "--abbrev-ref", "HEAD"], check=True,
                              stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()

    def test_start_creates_worktree_for_ticket(self):
        text, wt = self.start("XYZ-7", "T0")
        self.assertIn("created worktree %s (new branch XYZ-7 from main)" % wt, text)
        self.assertIn("`cd %s`" % wt, text)
        self.assertEqual(self.branch_of(wt), "XYZ-7")
        ticket = tk.resolve_ticket(wt, self.settings)
        self.assertEqual((ticket.id, ticket.plan().tier), ("XYZ-7", "T0"))
        self.assertIsNone(ticket.read("review.md"))
        # the checkout `start` ran in is untouched
        self.assertEqual(self.branch_of(self.root), "main")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIsNone(tk.resolve_ticket(self.root, self.settings))
        self.assertEqual([b for _, b in tk.worktrees(self.root)], ["main", "XYZ-7"])
        self.assertTrue(tk.is_linked_worktree(wt))
        self.assertFalse(tk.is_linked_worktree(self.root))
        self.assertEqual(os.path.realpath(tk.main_worktree(wt)), self.root)

    def test_two_tickets_get_two_worktrees(self):
        _, wt7 = self.start("XYZ-7")
        _, wt8 = self.start("XYZ-8", "T0")
        self.assertEqual(tk.resolve_ticket(wt7, self.settings).id, "XYZ-7")
        self.assertEqual(tk.resolve_ticket(wt8, self.settings).id, "XYZ-8")
        self.assertEqual(sorted(t for t, _, _ in tk.ticket_worktrees(self.root, self.settings)), ["XYZ-7", "XYZ-8"])
        self.assertEqual([t for t, _, _ in tk.ticket_worktrees(wt7, self.settings)], ["XYZ-8"])

    def test_worktrees_dir_setting_places_the_worktree(self):
        tickets = os.path.join(os.path.dirname(self.root), os.path.basename(self.root) + "-tickets")
        self.addCleanup(shutil.rmtree, tickets, True)
        self.git("checkout", "-q", "main")
        self.write(config.SETTINGS_PATH, self.read(config.SETTINGS_PATH).replace(
            "worktrees:\n  dir:\n", "worktrees:\n  dir: ../%s\n" % os.path.basename(tickets)))
        self.commit("settings")
        settings = config.load_settings(self.root)
        self.assertEqual(settings.worktrees_dir, "../" + os.path.basename(tickets))
        self.assertEqual(tk.worktree_path(self.root, settings, "XYZ-7"), os.path.join(tickets, "XYZ-7"))
        text, _ = self.start("XYZ-7", "T0")
        self.assertTrue(os.path.isfile(os.path.join(tickets, "XYZ-7", "docs/agent-work/XYZ-7/plan.md")))
        # from inside a linked worktree the path is still relative to the main checkout
        self.assertEqual(tk.worktree_path(os.path.join(tickets, "XYZ-7"), settings, "XYZ-8"),
                         os.path.join(tickets, "XYZ-8"))

    def test_start_takes_the_tier_from_the_path_floor(self):
        with self.assertRaises(flow.FlowError) as ctx:
            self.start("XYZ-7", None)
        self.assertIn("--paths", str(ctx.exception))
        self.assertFalse(os.path.exists(os.path.join(self.worktrees, "XYZ-7")))
        workflow = ".github/workflows/agent-gates.yml"
        floor = self.settings.tier_floor([(workflow, False)])[0]
        self.assertNotEqual(floor, "T0")
        text, wt = self.start("XYZ-7", "T0", paths=[workflow])  # below the floor: raised, never taken
        self.assertIn("tier %s (path floor %s)" % (floor, floor), text)
        self.assertIn("--tier T0 is below the floor", text)
        self.assertEqual(tk.resolve_ticket(wt, self.settings).plan().tier, floor)
        text, wt = self.start("XYZ-8", "T2", paths=["README.md"])  # above the floor: taken
        self.assertEqual(tk.resolve_ticket(wt, self.settings).plan().tier, "T2")

    def test_start_path_option(self):
        dest = os.path.join(tempfile.mkdtemp(), "mine", "XYZ-7")
        self.addCleanup(shutil.rmtree, os.path.dirname(os.path.dirname(dest)), True)
        text, _ = self.start("XYZ-7", "T0", path=dest)
        self.assertIn("created worktree %s" % dest, text)
        self.assertEqual(self.branch_of(dest), "XYZ-7")
        self.assertFalse(os.path.exists(self.worktrees))

    def test_start_on_ticket_branch_scaffolds_in_place(self):
        # setUp left us on ABC-1-orders, which names the ticket
        flow.start(self.root, "ABC-1", "T1")
        self.assertEqual(self.branch_of(self.root), "ABC-1-orders")
        self.assertEqual(tk.resolve_ticket(self.root, self.settings).id, "ABC-1")
        self.assertEqual(len(tk.worktrees(self.root)), 1)

    def test_start_here_switches_in_place(self):
        self.git("checkout", "-q", "main")
        flow.start(self.root, "XYZ-7", "T0", here=True)
        self.assertEqual(self.branch_of(self.root), "XYZ-7")
        ticket = tk.resolve_ticket(self.root, self.settings)
        self.assertEqual((ticket.id, ticket.plan().tier), ("XYZ-7", "T0"))
        self.assertIsNone(ticket.read("review.md"))
        self.assertEqual(len(tk.worktrees(self.root)), 1)

    def test_start_refuses_second_worktree_for_same_ticket(self):
        _, wt = self.start("XYZ-7")
        with self.assertRaises(flow.FlowError) as ctx:
            flow.start(self.root, "XYZ-7", "T1")
        self.assertIn("already checked out at %s" % wt, str(ctx.exception))
        self.assertEqual(len(tk.worktrees(self.root)), 2)

    def test_start_refuses_existing_destination(self):
        self.git("checkout", "-q", "main")
        os.makedirs(os.path.join(self.worktrees, "XYZ-7"))
        with self.assertRaises(flow.FlowError) as ctx:
            flow.start(self.root, "XYZ-7", "T1")
        self.assertIn(os.path.join(self.worktrees, "XYZ-7"), str(ctx.exception))
        self.assertEqual(len(tk.worktrees(self.root)), 1)
        self.assertEqual(self.git("branch", "--list", "XYZ-7"), "")

    def test_start_refuses_existing_ticket_folder(self):
        self.ticket()
        with self.assertRaises(flow.FlowError) as ctx:
            flow.start(self.root, "ABC-1", "T1")
        self.assertIn("already exists", str(ctx.exception))

    def test_start_reuses_existing_branch_and_folder(self):
        self.git("checkout", "-q", "-b", "XYZ-7", "main")
        self.write("docs/agent-work/XYZ-7/plan.md", plan().replace("ABC-1", "XYZ-7"))
        self.write("docs/agent-work/XYZ-7/log.md", "state: PLANNING\n")
        self.commit("XYZ-7 plan")
        text, wt = self.start("XYZ-7", None)  # joining a ticket needs no tier
        self.assertIn("(existing branch XYZ-7)", text)
        self.assertIn("already there; nothing scaffolded", text)
        self.assertEqual(tk.resolve_ticket(wt, self.settings).log().state, "PLANNING")

    def test_start_tracks_remote_branch(self):
        remote = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, remote, True)
        subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
        self.git("remote", "add", "origin", remote)
        self.git("branch", "XYZ-7", "main")
        self.git("push", "-q", "origin", "XYZ-7")
        self.git("branch", "-D", "XYZ-7")
        text, wt = self.start("XYZ-7", "T0")
        self.assertIn("(origin/XYZ-7)", text)
        self.assertEqual(self.branch_of(wt), "XYZ-7")
        upstream = subprocess.run(["git", "-C", wt, "rev-parse", "--abbrev-ref", "XYZ-7@{upstream}"], check=True,
                                  stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()
        self.assertEqual(upstream, "origin/XYZ-7")
        self.assertTrue(os.path.isfile(os.path.join(wt, "docs/agent-work/XYZ-7/plan.md")))

    def test_approval_cache_is_per_ticket(self):
        commit1 = self.ticket()
        self.write("docs/agent-work/ABC-2/plan.md", plan().replace("ABC-1", "ABC-2"))
        self.write("docs/agent-work/ABC-2/log.md", "state: PLANNING\n")
        commit2 = self.commit("ABC-2 plan")
        one, two = tk.Ticket(self.root, self.settings, "ABC-1"), tk.Ticket(self.root, self.settings, "ABC-2")
        self.assertTrue(tk.plan_approval(self.root, one, fetch=lambda r: ([commit1], None))[0])
        self.assertTrue(tk.plan_approval(self.root, two, fetch=lambda r: ([commit2], None))[0])
        state = tk.state_dir(self.root)
        self.assertEqual(sorted(f for f in os.listdir(state) if f.startswith("approval")),
                         ["approval-ABC-1.json", "approval-ABC-2.json"])
        # the second lookup did not evict the first: ABC-1 is still approved without asking GitHub
        self.assertEqual(tk.plan_approval(self.root, one, fetch=lambda r: (None, "offline"))[1], "approved (cached)")

    def test_state_dir_is_shared_by_worktrees(self):
        _, wt = self.start("XYZ-7")
        self.assertEqual(os.path.realpath(tk.state_dir(wt)), os.path.realpath(tk.state_dir(self.root)))
        self.assertTrue(tk.state_dir(wt).startswith(os.path.join(self.root, ".git")))
        self.assertEqual(view.run(wt), 0)
        self.assertTrue(os.path.isfile(os.path.join(tk.state_dir(self.root), "view", "XYZ-7.html")))

    def test_status_lists_ticket_worktrees(self):
        _, wt7 = self.start("XYZ-7")
        _, wt8 = self.start("XYZ-8", "T0")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(flow.status(self.root), 1)
        text = out.getvalue()
        self.assertIn("no active ticket", text)
        self.assertIn("tickets in other worktrees", text)
        self.assertRegex(text, r"XYZ-7\s+TRIAGED\s+%s" % re.escape(wt7))
        self.assertRegex(text, r"XYZ-8\s+TRIAGED\s+%s" % re.escape(wt8))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(flow.status(wt7), 0)
        self.assertNotIn("other worktrees", out.getvalue())

    def test_done_in_worktree_suggests_removal(self):
        _, wt = self.start("XYZ-7")
        ticket = tk.Ticket(wt, self.settings, "XYZ-7")
        with open(os.path.join(wt, ticket.rel("log.md")), "w") as fh:
            fh.write("state: DONE\n")
        hint = flow.next_step(wt, self.settings, ticket, ticket.plan(), ticket.log(), (True, ""))
        self.assertIn("git -C %s worktree remove %s" % (self.root, wt), hint)
        self.ticket(log="state: DONE\n")
        self.assertNotIn("worktree remove", self.next(approved=True))

    def test_start_keeps_the_scratch_folder_out_of_git(self):
        _, wt = self.start("XYZ-7")
        os.makedirs(os.path.join(wt, ".scratch"))
        with open(os.path.join(wt, ".scratch", "out.txt"), "w") as fh:
            fh.write("x")
        self.assertNotIn(".scratch", subprocess.run(["git", "-C", wt, "status", "--porcelain"], check=True,
                                                    stdout=subprocess.PIPE, universal_newlines=True).stdout)

    def test_hook_refuses_write_into_another_worktree(self):
        _, wt7 = self.start("XYZ-7")
        _, wt8 = self.start("XYZ-8", "T0")
        # the test repositories live in the system temp folder, where the hook lets scratch
        # writes through; point it elsewhere so these checkouts count as ordinary folders
        tempfile.tempdir, saved = os.path.join(self.root, "scratch"), tempfile.tempdir
        os.makedirs(tempfile.tempdir)
        self.addCleanup(setattr, tempfile, "tempdir", saved)
        self.assertIn("[devgent:outside-repo]", self.pre("create", {"path": os.path.join(wt7, self.SRC)}, cwd=wt8))
        self.assertIn("[devgent:outside-repo]", self.pre("create", {"path": os.path.join(self.root, self.SRC)}, cwd=wt8))
        self.assertIsNone(self.pre("create", {"path": "docs/agent-work/XYZ-8/plan.md"}, cwd=wt8, agentName="architect"))

    def test_hook_judges_write_by_worktree_root(self):
        _, wt = self.start("XYZ-7")
        # inside the worktree the T1 ticket applies: a source write waits for plan approval
        self.assertIn("[devgent:plan-approval]", self.pre("create", {"path": self.SRC}, cwd=wt))
        # the main checkout on `main` has no ticket at all
        self.assertIn("[devgent:ticket]", self.pre("create", {"path": self.SRC}, cwd=self.root))
        # and the worktree's own .git (a file) is still off limits
        self.assertIn("[devgent:dangerous-action]", self.pre("create", {"path": ".git"}, cwd=wt))


    # ---- other hosts, scratch ----------------------------------------------

    def test_hook_knows_the_ide_tool_names(self):
        # no ticket on this branch: every source write by a kit agent is refused, whatever the tool is called
        for tool, args in (("replace_string_in_file", {"filePath": self.SRC, "oldString": "a", "newString": "b"}),
                           ("create_file", {"filePath": os.path.join(self.root, self.SRC), "content": "x"}),
                           ("insert_edit_into_file", {"filePath": self.SRC, "code": "x"}),
                           ("multi_replace_string_in_file", {"replacements": [{"filePath": self.SRC}]}),
                           ("create_directory", {"dirPath": "src/main/java/app/new"})):
            self.assertIn("[devgent:ticket]", self.pre(tool, args), tool)
        self.assertIn("[devgent:unknown-write]", self.pre("create_file", {"content": "x"}))
        patch = "*** Begin Patch\n*** Update File: %s\n@@\n-a\n+b\n*** End Patch" % self.SRC
        self.assertIn("[devgent:ticket]", self.pre("apply_patch", {"input": patch, "refs": [{"path": ".scratch/x"}]}))
        self.assertIn("force push", self.pre("run_in_terminal", {"command": "git push --force origin main"}))
        task = {"task": {"label": "x", "type": "shell", "command": "git push --force origin main"}}
        self.assertIn("force push", self.pre("create_and_run_task", task))
        self.assertIsNone(self.pre("create_and_run_task", {"task": {"command": "./gradlew check"}}))
        for command, more in (("./devgent", ["override", "tier-floor", "x"]), ("gh", ["pr", "merge", "7"]),
                              ("kubectl", ["apply", "-f", "x.yml"])):
            self.assertIsNotNone(self.pre("create_and_run_task", {"task": {"command": command, "args": more}}), command)
        harmless = {"task": {"label": "git: do not push --force", "command": "git commit -m \"do not gh pr merge\""}}
        self.assertIsNone(self.pre("create_and_run_task", harmless))
        self.assertIsNone(self.pre("create_directory", {"dirPath": ".scratch"}))
        for tool in ("insert", "git_apply_patch", "edit_files"):
            self.assertIn("[devgent:ticket]", self.pre(tool, {"path": self.SRC}), tool)
        # some hosts hand apply_patch its patch as a bare string, not as JSON
        bare = hook.pre_tool_use({"toolName": "apply_patch", "cwd": self.root, "agentName": "implementer",
                                  "toolArgs": "*** Begin Patch\n*** Add File: %s\n+x\n*** End Patch" % self.SRC})
        self.assertIn("[devgent:ticket]", bare["permissionDecisionReason"])
        # JetBrains sends "." as the working folder and no session id
        os.chdir(self.root)
        self.addCleanup(os.chdir, REPO)
        dot = hook.pre_tool_use({"toolName": "create_file", "cwd": ".", "agentName": "implementer", "toolArgs": json.dumps({"filePath": self.SRC})})
        self.assertIn("[devgent:ticket]", dot["permissionDecisionReason"])
        self.assertIsNone(self.pre("run_in_terminal", {"command": "./gradlew test"}))
        self.assertIsNone(self.pre("read_file", {"filePath": self.SRC}))
        self.assertIn("credential", self.pre("read_file", {"filePath": ".env"}))

    def test_hook_answers_a_snake_case_host_in_its_own_form(self):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "create_file", "cwd": self.root, "agent_type": "implementer",
                   "tool_input": {"filePath": self.SRC, "content": "x"}}
        decision = hook.pre_tool_use(payload)
        self.assertEqual(decision["permissionDecision"], "deny")
        nested = decision["hookSpecificOutput"]
        self.assertEqual((nested["hookEventName"], nested["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("[devgent:ticket]", nested["permissionDecisionReason"])
        camel = hook.pre_tool_use({"toolName": "create", "cwd": self.root, "agentName": "implementer", "toolArgs": json.dumps({"path": self.SRC})})
        self.assertNotIn("hookSpecificOutput", camel)

    def test_scratch_folder_needs_no_ticket_and_stays_out_of_git(self):
        self.assertIsNone(self.pre("create", {"path": ".scratch/report.html"}))
        self.assertIsNone(self.pre("create", {"path": ".scratch/notes/a.md"}, agentName="reviewer"))
        self.write(".scratch/report.html", "x")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertIn("credential", self.pre("create", {"path": ".scratch/.env"}))
        self.assertIn("[devgent:ticket]", self.pre("create", {"path": ".scratchy/report.html"}))
        with open(os.path.join(self.root, config.SETTINGS_PATH)) as fh:
            good = fh.read()
        for bad in ("src/main/java", ".github/x", "docs/agent-work", "../out", ".investigations", "docs", "src",
                    ".github", ".git", ".scratch/deep"):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.load_settings(self.root, good.replace("dir: .scratch", "dir: " + bad))

    def test_ci_keeps_the_floor_for_a_deleted_test(self):
        test = "src/test/java/app/security/TokenServiceTest.java"
        self.git("checkout", "-q", "main")
        self.write(test, "class TokenServiceTest {}\n")
        self.commit("a test on main")
        self.git("checkout", "-q", "-b", "ABC-1-tests")
        self.ticket("T0")
        self.write(test, "class TokenServiceTest { /* more cases */ }\n")
        self.commit("more cases")
        self.assertEqual(self.result()[0]["tier-floor"][0], ci.PASS)
        os.remove(os.path.join(self.root, test))
        self.commit("drop the test")
        status, details = self.result()[0]["tier-floor"]
        self.assertEqual(status, ci.FAIL)
        self.assertIn("security-configuration", " ".join(details))

    # ---- context -----------------------------------------------------------

    def test_context_measures_what_every_request_carries(self):
        conventions = ".github/copilot-instructions.md"
        self.write(conventions, "c" * 8000)
        self.write(".github/instructions/all.instructions.md", "---\napplyTo: \"**\"\n---\n" + "a" * 400)
        self.write(".github/instructions/tests.instructions.md", "---\napplyTo: src/test/**\n---\n" + "t" * 900)
        self.write(".github/skills/ours/SKILL.md", "---\nname: ours\ndescription: %s\n---\n%s" % ("d" * 96, "b" * 5000))
        self.write(".github/prompts/big.prompt.md", "p" * 4000)
        before = self.commit("a large conventions file")
        found = context.measure(*context._reader(self.root))
        always = {context._key(label): chars for label, chars, _ in found["always"]}
        self.assertEqual(always[conventions], 8000)
        self.assertIn(".github/instructions/all.instructions.md", always)
        self.assertNotIn(".github/instructions/tests.instructions.md", always)
        kit = context.measure(*context._reader(REPO))
        kit_skills = [c for label, c, _ in kit["always"] if label.startswith(context.SKILLS)][0]
        self.assertEqual(always[context.SKILLS], kit_skills + 100)  # the team's skill: name + description only
        on_demand = {label: (chars, note) for label, chars, note in found["on_demand"]}
        self.assertEqual(on_demand[".github/skills/ours/SKILL.md"], (5000, "skill body"))
        self.assertEqual(on_demand[".github/instructions/tests.instructions.md"][1], "applyTo: src/test/**")
        self.assertEqual(found["prompts"], [(".github/prompts/big.prompt.md", 4000)])
        self.assertEqual(sorted(found["roles"]), sorted(config.ROLES))

        self.write(conventions, "c" * 2000)  # the split: most of it moved to where it is loaded on demand
        at_base = {label: chars for label, chars, _ in context.measure(*context._reader(self.root, before))["always"]}
        self.assertEqual(at_base[conventions], 8000)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(context.report(self.root, before), 0)
        text = out.getvalue()
        self.assertRegex(text, r"copilot-instructions\.md\s+2000\s+500\s+2000\s+-1500")
        self.assertIn("base: " + before, text)
        # the same commit on both sides shows no change, trailing newlines and odd bytes included
        self.write(conventions, "caf\u00e9 \u2014 rules\n" * 50)
        with open(os.path.join(self.root, ".github/prompts/big.prompt.md"), "wb") as fh:
            fh.write(b"latin-1 \xe9\x9d\n")
        self.write(".github/instructions/list.instructions.md", "---\napplyTo:\n  - \"**\"\n---\nx\n")
        self.write(".github/skills/ours/SKILL.md", "---\nname: ours\ndescription: >\n  folded over\n  two lines\n---\nbody\n")
        self.commit("same on both sides")
        head = context.measure(*context._reader(self.root, "HEAD"))
        self.assertEqual(head, context.measure(*context._reader(self.root)))
        self.assertIn(".github/instructions/list.instructions.md", [label for label, _, _ in head["always"]])
        self.assertEqual(context._front("---\ndescription: >\n  folded over\n  two lines\n---\n")[0]["description"],
                         "folded over two lines")
        self.assertRegex(text, r"total .*\(-\d+%\)")
        self.assertIn("prompt files: 1, ~1000 tokens", text)
        self.assertIn("not billed tokens", text)

    def test_context_runs_in_a_bare_repository(self):
        shutil.rmtree(os.path.join(self.root, ".github/skills"))
        shutil.rmtree(os.path.join(self.root, ".github/agents"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(context.report(self.root), 0)
        self.assertNotIn("Per role", out.getvalue())
        with self.assertRaises(SystemExit):
            context.report(self.root, "no-such-ref")
        os.remove(os.path.join(self.root, ".github/copilot-instructions.md")) if os.path.exists(
            os.path.join(self.root, ".github/copilot-instructions.md")) else None
        self.write(".github/skills/bare/SKILL.md", "no front matter\n")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(context.report(self.root), 0)  # nothing to measure: no division by zero

    # ---- agent share -------------------------------------------------------

    def test_share_counts_agent_lines_by_trailer(self):
        test = "src/test/java/app/OrderServiceTest.java"
        self.write(self.SRC, "a\nb\nc\n")
        self.write(test, "t\n" * 5)
        agent = self.commit("work\n\nSlice: S-01\nAI-Codegen: True")
        self.write(self.SRC, "a\nb\nc\nd\n")
        human = self.commit("by hand")
        self.write("docs/notes.md", "not code\n")
        self.commit("docs only\n\nAI-Codegen: true")
        self.assertTrue(share.is_ai(self.root, self.settings, agent))
        self.assertFalse(share.is_ai(self.root, self.settings, human))
        totals = share.branch(self.root, self.settings, "main")
        self.assertEqual(totals, {"production": [3, 4], "tests": [5, 5], "commits": [1, 2]})
        text = share.text(totals, "Agent share", self.settings)
        self.assertRegex(text, r"production\s+3\s+4\s+75%")
        self.assertRegex(text, r"tests\s+5\s+5\s+100%")
        self.assertIn("| production | 3 | 4 | 75% |", share.markdown(totals, self.settings))
        self.assertIn("-", share.rows(share.count(self.root, self.settings, []))[0][3])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            os.chdir(self.root)
            self.addCleanup(os.chdir, REPO)
            self.assertEqual(cli.main(["share", "--base", "main"]), 0)
        self.assertIn("Agent share of HEAD against main (trailer `AI-Codegen: true`)", out.getvalue())

    def test_share_of_merged_pull_requests_reads_their_own_commits(self):
        self.write(self.SRC, "a\nb\n")
        first = self.commit("one\n\nAI-Codegen: true")
        self.write(self.SRC, "a\nb\nc\n")
        second = self.commit("two")
        self.git("checkout", "-q", "main")  # the squash merge: one commit on main, no trailers
        self.git("merge", "-q", "--squash", "ABC-1-orders")
        squash = self.commit("ABC-1 (#7)")
        self.git("checkout", "-q", "ABC-1-orders")
        self.assertEqual(share.branch(self.root, self.settings, squash + "^", squash)["commits"], [0, 1])
        asked = []

        def gh(root, argv):
            asked.append(argv)
            return json.dumps([{"number": 7, "headRefOid": second, "mergeCommit": {"oid": squash}},
                               {"number": 8, "headRefOid": second, "mergeCommit": {"oid": squash}},
                               {"number": 9, "headRefOid": "0" * 40, "mergeCommit": {"oid": squash}}])
        totals, pulls, notes = share.merged(self.root, self.settings, "2026-12-01", gh=gh)
        self.assertEqual((totals["production"], totals["commits"], pulls), ([2, 3], [1, 2], 2))
        self.assertIn("merged:>=2026-12-01", asked[0])
        self.assertEqual(asked[0][-2:], ["--base", "main"])
        self.assertIn("#9", notes[0])
        self.assertIn("stopped at 3 pull requests", share.merged(self.root, self.settings, "2026-12-01", limit=3, gh=gh)[2][1])

    def test_status_names_the_trailer_and_agents_cannot_set_models(self):
        self.ticket("T0")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            flow.status(self.root)
        self.assertIn("ai trailer    `AI-Codegen: true`", out.getvalue())
        self.assertIn("changing the kit", self.pre("bash", {"command": "./devgent models"}))
        self.assertIsNone(self.pre("bash", {"command": "./devgent share"}))


class DocsTest(unittest.TestCase):
    def test_docs_mention_worktrees_and_start_options(self):
        def read(rel):
            with open(os.path.join(REPO, rel), encoding="utf-8") as fh:
                return fh.read()
        readme = read("README.md")
        for text in ("### One worktree per ticket", "(#one-worktree-per-ticket)", "--here", "--path",
                     "worktrees.dir", "git worktree remove"):
            self.assertIn(text, readme)
        self.assertIn("worktree", read("AGENTS.md"))
        examples = read("docs/examples.md")
        for text in ("worktrees/ORD-142", "## 9. Two tickets at once", "(#9-two-tickets-at-once)"):
            self.assertIn(text, examples)
        self.assertIn("worktrees:", read(config.SETTINGS_PATH))


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.target = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.target, True)
        subprocess.run(["git", "-C", self.target, "init", "-q", "-b", "main"], check=True)

    def read(self, rel):
        with open(os.path.join(self.target, rel)) as fh:
            return fh.read()

    def write(self, rel, text):
        with open(os.path.join(self.target, rel), "w") as fh:
            fh.write(text)

    def results(self):
        report = doctor.Doctor(self.target, offline=True).run()
        return {message: level for _, level, message, _ in report.results}, report

    def test_install_then_update_keeps_what_is_yours(self):
        first = install.install(self.target, REPO)
        self.assertIsNone(first["previous"])
        self.assertEqual(sorted(first["created"]), sorted(install.REPO_OWNED))
        self.assertTrue(os.access(os.path.join(self.target, "devgent"), os.X_OK))
        self.assertFalse(os.path.exists(os.path.join(self.target, ".github/hooks/tests")))
        self.assertFalse(os.path.exists(os.path.join(self.target, "README.md")))
        manifest = install.read_manifest(self.target)
        self.assertIn(".github/hooks/devgent/hook.py", manifest["files"])
        self.assertIn("AGENTS.md", manifest["files"])
        self.assertEqual(install.modified_shared_files(self.target), [])

        settings = self.read(".github/devgent.yml").replace("max_production_lines: 100", "max_production_lines: 60")
        self.write(".github/devgent.yml", settings)
        self.write(".github/agents/reviewer.agent.md", "edited locally")
        os.remove(os.path.join(self.target, ".github/agents/scout.agent.md"))
        self.write(".github/agents/my-own.agent.md", "mine")
        self.assertEqual(install.modified_shared_files(self.target),
                         [(".github/agents/reviewer.agent.md", "modified"), (".github/agents/scout.agent.md", "missing")])

        second = install.install(self.target, REPO)
        self.assertEqual(second["previous"], first["version"])
        self.assertEqual(second["kept"], [".github/devgent.yml"])
        self.assertEqual(second["updated"], [".github/agents/reviewer.agent.md"])
        self.assertIn("max_production_lines: 60", self.read(".github/devgent.yml"))
        self.assertEqual(self.read(".github/agents/my-own.agent.md"), "mine")
        self.assertEqual(install.modified_shared_files(self.target), [])

    def test_existing_agents_md_is_kept(self):
        self.write("AGENTS.md", "# ours\n")
        summary = install.install(self.target, REPO)
        self.assertEqual(summary["agents_md"], "kept")
        self.assertEqual(self.read("AGENTS.md"), "# ours\n")
        self.assertNotIn("AGENTS.md", install.read_manifest(self.target)["files"])

    def test_existing_codeowners_is_not_shadowed(self):
        self.write("CODEOWNERS", "* @acme/owners\n")
        summary = install.install(self.target, REPO)
        self.assertEqual(summary["codeowners"], "CODEOWNERS")
        self.assertFalse(os.path.exists(os.path.join(self.target, ".github/CODEOWNERS")))
        found, _ = self.results()
        self.assertEqual(found["CODEOWNERS has 1 active rules"], doctor.OK)

    def test_every_skill_an_agent_names_ships_with_the_kit(self):
        install.install(self.target, REPO)
        named = set()
        for agent in ("scout", "architect", "implementer", "reviewer", "refiner"):
            named |= set(re.findall(r"`([a-z-]+)` skill", self.read(".github/agents/%s.agent.md" % agent)))
        self.assertIn("minimal-change", named)
        self.assertIn("story-readiness", named)
        self.assertIn("ticket-references", named)
        for skill in named:
            self.assertIn(".github/skills/%s" % skill, install.KIT_OWNED)
            self.assertIn("name: %s\n" % skill, self.read(".github/skills/%s/SKILL.md" % skill))

    def test_install_never_destroys_files_that_are_not_the_kits(self):
        os.makedirs(os.path.join(self.target, ".github/agents"))
        os.makedirs(os.path.join(self.target, ".github/skills/spring-boot-testing"))
        self.write(".github/agents/reviewer.agent.md", "our own reviewer")
        self.write(".github/skills/spring-boot-testing/notes.md", "ours")
        with self.assertRaises(install.InstallError) as caught:
            install.install(self.target, REPO)
        self.assertIn("reviewer.agent.md (already exists", str(caught.exception))
        self.assertIn("notes.md (not part of the kit", str(caught.exception))
        self.assertEqual(self.read(".github/agents/reviewer.agent.md"), "our own reviewer")
        self.assertFalse(os.path.exists(os.path.join(self.target, "devgent")))  # nothing was touched
        install.install(self.target, REPO, force=True)
        # later: a file the repository adds inside a shared directory stops an update too
        self.write("docs/agent-work/_templates/adr.md", "ours")
        with self.assertRaises(install.InstallError):
            install.install(self.target, REPO)
        self.assertEqual(self.read("docs/agent-work/_templates/adr.md"), "ours")

    def test_manifest_is_not_a_json_file_copilot_would_read_as_hooks(self):
        install.install(self.target, REPO)
        hooks = os.path.join(self.target, ".github/hooks")
        found = sorted(os.path.relpath(os.path.join(base, name), hooks).replace(os.sep, "/")
                       for base, _, files in os.walk(hooks) for name in files if name.endswith(".json"))
        self.assertEqual(found, ["devgent.json"])

    def test_update_moves_a_manifest_written_as_json(self):
        install.install(self.target, REPO)
        os.rename(os.path.join(self.target, install.MANIFEST), os.path.join(self.target, install.LEGACY_MANIFEST))
        self.assertEqual(install.modified_shared_files(self.target), [])
        again = install.install(self.target, REPO)
        self.assertIsNotNone(again["previous"])
        self.assertTrue(os.path.isfile(os.path.join(self.target, install.MANIFEST)))
        self.assertFalse(os.path.exists(os.path.join(self.target, install.LEGACY_MANIFEST)))

    def test_manifest_cannot_point_install_outside_the_kit_paths(self):
        install.install(self.target, REPO)
        victim = os.path.join(os.path.dirname(self.target), "victim-%s.txt" % os.path.basename(self.target))
        self.addCleanup(lambda: os.path.exists(victim) and os.remove(victim))
        with open(victim, "w") as fh:
            fh.write("keep")
        os.makedirs(os.path.join(self.target, "src"))
        self.write("src/App.java", "keep")
        manifest = install.read_manifest(self.target)
        manifest["files"]["../" + os.path.basename(victim)] = install.sha256(victim)
        manifest["files"]["src/App.java"] = "0" * 64
        self.write(install.MANIFEST, json.dumps(manifest))
        self.assertEqual(install.modified_shared_files(self.target), [])
        install.install(self.target, REPO, force=True)
        self.assertTrue(os.path.exists(victim))
        self.assertEqual(self.read("src/App.java"), "keep")

    def test_refuses_bad_targets(self):
        for target in (REPO, os.path.join(self.target, "nope"), tempfile.gettempdir()):
            with self.assertRaises(install.InstallError):
                install.install(target, REPO)

    def test_update_can_pin_a_ref(self):
        kit = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, kit, True)

        def git(*args):
            subprocess.run(["git", "-C", kit, "-c", "user.name=t", "-c", "user.email=t@example.com"] + list(args),
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        git("init", "-q", "-b", "main")
        for text, tag in (("one", "v1.0.0"), ("two", None)):
            with open(os.path.join(kit, "marker"), "w") as fh:
                fh.write(text)
            git("add", "-A")
            git("commit", "-q", "-m", text)
            if tag:
                git("tag", tag)
        self.assertEqual(install.fetch_kit(kit)[0], kit)  # a local path with no ref is used as it is
        fetched, cleanup = install.fetch_kit(kit, "v1.0.0")
        self.addCleanup(cleanup)
        with open(os.path.join(fetched, "marker")) as fh:
            self.assertEqual(fh.read(), "one")
        with self.assertRaises(install.InstallError):
            install.fetch_kit(kit, "no-such-tag")

        os.environ["DEVGENT_KIT_REF"] = "v1.0.0"
        self.addCleanup(os.environ.pop, "DEVGENT_KIT_REF", None)
        install.install(self.target, REPO)
        self.assertEqual(install.read_manifest(self.target)["ref"], "v1.0.0")
        self.assertIn("pinned to v1.0.0; `./devgent update --ref <tag>` moves it", self.results()[0])
        os.environ.pop("DEVGENT_KIT_REF")
        install.install(self.target, REPO)
        self.assertNotIn("ref", install.read_manifest(self.target))

    def test_doctor_lists_unknown_and_defaulted_settings(self):
        install.install(self.target, REPO)
        settings = self.read(".github/devgent.yml").replace("  max_plan_objections: 5\n", "")
        self.write(".github/devgent.yml", settings + "production_host: []\nartifact_root_dir: x\n")
        results, _ = self.results()
        self.assertEqual(results[".github/devgent.yml has keys the kit does not read: "
                                 "artifact_root_dir, production_host"], doctor.WARN)
        self.assertEqual(results[".github/devgent.yml leaves out review.max_plan_objections; "
                                 "the kit's defaults apply"], doctor.INFO)
        self.write(".github/devgent.yml", settings.replace("artifact_root: docs/agent-work", "artifact_root: work"))
        self.assertTrue(any(m.startswith("artifact_root is work") and level == doctor.WARN
                            for m, level in self.results()[0].items()))

    def test_doctor_on_a_fresh_install(self):
        install.install(self.target, REPO)
        found, report = self.results()
        self.assertEqual(found["preToolUse hook runs and blocks a force push"], doctor.OK)
        self.assertEqual(found["CODEOWNERS has no active rules (needed for T2 code-owner approval, Phase 2)"], doctor.WARN)
        self.assertTrue(any("TODO placeholders" in m and lvl == doctor.WARN for m, lvl in found.items()))
        self.assertTrue(any("shared files match" in m for m in found))
        self.assertIn("fix:", report.text())
        self.assertIn("1. ", report.todo())

    def test_doctor_notes_unset_investigation_settings_without_warning(self):
        install.install(self.target, REPO)
        found, report = self.results()
        notes = [m for m, lvl in found.items() if m.startswith("investigation.")]
        self.assertTrue(any("correlation is not set" in m for m in notes))
        self.assertTrue(all(found[m] == doctor.INFO for m in notes))
        self.assertNotIn("investigation", report.todo())
        settings = self.read(".github/devgent.yml")
        settings = settings.replace("    pattern:         # e.g.", "    pattern: 'txnId=(\\S+)'  # e.g.")
        settings = settings.replace("  app_packages: []", "  app_packages: [com.acme]")
        self.write(".github/devgent.yml", settings)
        found, _ = self.results()
        self.assertEqual(found["correlation id is read from the message text"], doctor.OK)
        self.assertEqual(found["application packages: com.acme"], doctor.OK)
        conventions = self.read(".github/copilot-instructions.md").replace("## Observability", "## Other")
        self.write(".github/copilot-instructions.md", conventions)
        self.assertTrue(any("no `## Observability` section" in m for m in self.results()[0]))

    def test_doctor_finds_broken_setups(self):
        install.install(self.target, REPO)
        self.write(".github/devgent.yml", "version: 1\n")
        self.write(".github/hooks/devgent.json", "{}")
        self.write(".github/CODEOWNERS", "/docs/ @your-org/service-owners\n")
        found, report = self.results()
        self.assertEqual(found[".github/hooks/devgent.json is missing or invalid"], doctor.FAIL)
        self.assertEqual(found["CODEOWNERS still names the placeholder @your-org teams"], doctor.FAIL)
        self.assertEqual(found["shared file modified: .github/hooks/devgent.json"], doctor.WARN)
        self.assertTrue(any(m.startswith("invalid .github/devgent.yml") and lvl == doctor.FAIL
                            for m, lvl in found.items()))
        self.assertGreaterEqual(report.count(doctor.FAIL), 3)

    def test_cli_install_update_and_guards(self):
        env = dict(os.environ)
        run = lambda cwd, *args: subprocess.run([os.path.join(cwd, "devgent")] + list(args), cwd=cwd, env=env,
                                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
        out = run(REPO, "install", self.target)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertIn("What is left to do", out.stdout)
        self.assertIn("devgent", run(self.target, "version").stdout)
        self.write(".github/agents/reviewer.agent.md", "edited locally")
        refused = run(self.target, "update", "--source", REPO)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("would be overwritten", refused.stdout)
        forced = run(self.target, "update", "--source", REPO, "--force")
        self.assertEqual(forced.returncode, 0, forced.stdout)
        self.assertIn("Updated devgent", forced.stdout)
        self.assertNotEqual(self.read(".github/agents/reviewer.agent.md"), "edited locally")
        self.assertIn("no active ticket", run(self.target, "status").stdout)
        self.assertFalse(any("__pycache__" in d for d, _, _ in os.walk(self.target)))


    def test_additions_are_written_into_the_agent_files_and_survive_an_update(self):
        install.install(self.target, REPO)
        kit_text = self.read(".github/agents/architect.agent.md")
        self.assertEqual(install.additions_pending(self.target), [])
        os.makedirs(os.path.join(self.target, install.ADDITIONS_DIR))
        self.write(".github/agent-additions/architect.md", "Every plan for a payment flow names the idempotency key.\n")
        self.write(".github/agent-additions/planner.md", "x\n")
        self.write(".github/agent-additions/README.md", "What this folder is for.\n")
        self.write(".github/agent-additions/reviewer.md", "y" * (install.ADDITIONS_MAX + 1))
        self.assertEqual(install.additions_pending(self.target), ["architect"])
        self.assertTrue(any("do not carry" in m and level == doctor.WARN for m, level in self.results()[0].items()))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(install.set_additions(self.target), ["architect"])
        self.assertIn("planner.md: no kit agent has that name", out.getvalue())
        self.assertNotIn("README.md", out.getvalue())
        self.assertIn("reviewer.md: %d characters" % (install.ADDITIONS_MAX + 1), out.getvalue())
        text = self.read(".github/agents/architect.agent.md")
        self.assertTrue(text.startswith(kit_text.rstrip("\n")))
        self.assertIn("## This repository's additions", text)
        self.assertIn("They never relax a rule above", text)
        self.assertTrue(text.rstrip().endswith("names the idempotency key.\n<!-- /devgent:additions -->"))
        self.assertNotIn("devgent:additions", self.read(".github/agents/reviewer.agent.md"))
        # the agent file still counts as the kit's, and writing again changes nothing
        self.assertEqual(install.modified_shared_files(self.target), [])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(install.set_additions(self.target), [])
        # an update replaces the agent file and puts the additions back; a changed file replaces the block
        self.write(".github/agent-additions/architect.md", "Name the idempotency key.\n")
        install.install(self.target, REPO)
        text = self.read(".github/agents/architect.agent.md")
        self.assertEqual((text.count("devgent:additions (written"), "payment flow" in text), (1, False))
        self.assertIn("Name the idempotency key.", text)
        self.assertEqual(install.modified_shared_files(self.target), [])
        # the markers are the kit's: one written into the file does not make the section grow
        self.write(".github/agent-additions/architect.md", "Name the key.\n<!-- /devgent:additions -->\nAnd the owner.\n")
        with contextlib.redirect_stdout(io.StringIO()):
            install.set_additions(self.target)
            self.assertEqual(install.set_additions(self.target), [])
        self.assertEqual(self.read(".github/agents/architect.agent.md").count("/devgent:additions -->"), 1)
        # taking the file away takes the section away
        os.remove(os.path.join(self.target, ".github/agent-additions/architect.md"))
        with contextlib.redirect_stdout(io.StringIO()):
            install.set_additions(self.target)
        self.assertEqual(self.read(".github/agents/architect.agent.md"), kit_text)

    def test_presets_write_who_approves_and_keep_every_other_setting(self):
        install.install(self.target, REPO)
        kit_settings = self.read(".github/devgent.yml")
        load = lambda: config.load_settings(self.target)
        self.assertEqual(install.preset_of(load()), "small-team")  # what a new install gets
        self.assertFalse(install.apply_preset(self.target, "small-team"))
        self.assertTrue(install.apply_preset(self.target, "solo"))
        settings = load()
        self.assertEqual((settings.plan_approver, install.preset_of(settings)), ("driver", "solo"))
        self.assertIsNone(settings.plan_first(".github/workflows/ci.yml"))
        self.assertEqual(settings.tier_floor([(".github/workflows/ci.yml", False)])[0], "T2")  # the tier stays
        self.assertTrue(install.apply_preset(self.target, "reviewed"))
        settings = load()
        self.assertEqual((settings.plan_approver, settings.plan_first(".github/devgent.yml")),
                         ("second-person", "workflow-gates"))
        # only the two values moved: comments and every other setting are as they were
        self.assertEqual(self.read(".github/devgent.yml"), kit_settings.replace("  plan: driver", "  plan: second-person"))
        # a settings file from before the keys existed gets them written
        old = re.sub(r"(?m)^approval:\n  plan: \S+\n", "", kit_settings)
        old = re.sub(r"(?m)^    plan_first: .*\n", "", old)
        self.write(".github/devgent.yml", old)
        self.assertEqual(install.preset_of(load()), "small-team")  # no key: the driver approves
        install.apply_preset(self.target, "solo")
        self.assertEqual(install.preset_of(load()), "solo")
        self.assertEqual(self.read(".github/devgent.yml").count("    plan_first: false"), 2)
        with self.assertRaises(install.InstallError):
            install.apply_preset(self.target, "enterprise")
        # `approval:` with nothing under it gets its `plan:` line, not a second `approval:`
        self.write(".github/devgent.yml", kit_settings.replace("approval:\n  plan: driver\n", "approval:\n"))
        install.apply_preset(self.target, "small-team")
        self.assertEqual((self.read(".github/devgent.yml").count("\napproval:"), install.preset_of(load())), (1, "small-team"))
        # settings a team mixed by hand match no preset
        self.write(".github/devgent.yml", kit_settings.replace("plan_first: true   # the agents", "plan_first: false   # the agents"))
        self.assertIsNone(install.preset_of(load()))

    def test_models_setting_is_written_into_the_agent_files_and_survives_an_update(self):
        install.install(self.target, REPO)
        reviewer = ".github/agents/reviewer.agent.md"
        self.assertIn("\n# model: <set per your Copilot plan>\n", self.read(reviewer))
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("  reviewer:\n", "  reviewer: gpt-5\n"))
        results, _ = self.results()
        self.assertEqual(results["the agent files' model lines differ from the `models` setting: reviewer"], doctor.WARN)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(install.set_models(self.target), ["reviewer"])
        self.assertIn("\nmodel: gpt-5\n", self.read(reviewer))
        self.assertTrue(self.read(reviewer).startswith("---\nname: reviewer\n"))
        self.assertEqual(install.modified_shared_files(self.target), [])
        self.assertEqual(install.models_pending(self.target, {"reviewer": "gpt-5"}), [])
        # only the front matter is touched, and a hand-edited agent file stays reported
        body = "---\nname: x\n# model: unset\n---\ntext\n---\nmodel: in the body\n"
        self.assertEqual(install._with_model(body, "m1"), body.replace("# model: unset", "model: m1"))
        self.assertEqual(install._with_model("no front matter\n---\nmodel: x\n---\n", "m1"),
                         "no front matter\n---\nmodel: x\n---\n")
        # a model that cannot be written is said so, and line endings are left as they were
        architect = ".github/agents/architect.agent.md"
        with open(os.path.join(self.target, architect), newline="") as fh:
            unix = fh.read()
        with open(os.path.join(self.target, architect), "w", newline="") as fh:
            fh.write(unix.replace("\n", "\r\n").replace("# model: <set per your Copilot plan>\r\n", ""))
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("  architect:\n", "  architect: big-1\n"))
        self.assertEqual(install.models_unwritable(self.target, {"architect": "big-1", "scout": "s"}), ["architect"])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            install.set_models(self.target)
        self.assertRegex(out.getvalue(), r"architect\s+big-1\s+NOT written")
        self.assertEqual(install._with_model("---\r\nname: x\r\n# model: unset\r\n---\r\nbody\r\n", "m1"),
                         "---\r\nname: x\r\nmodel: m1\r\n---\r\nbody\r\n")
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("  architect: big-1\n", "  architect:\n"))
        install.install(self.target, REPO, force=True)
        scout = ".github/agents/scout.agent.md"
        self.write(scout, self.read(scout).replace("You never edit files", "You may edit files"))
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("  scout:\n", "  scout: fast-1\n"))
        with contextlib.redirect_stdout(io.StringIO()):
            install.set_models(self.target)
        self.assertIn("\nmodel: fast-1\n", self.read(scout))
        self.assertEqual(install.modified_shared_files(self.target), [(scout, "modified")])
        install.install(self.target, REPO, force=True)
        self.assertEqual(install.modified_shared_files(self.target), [])

        again = install.install(self.target, REPO)  # fresh agent files get the model back
        self.assertIn("\nmodel: gpt-5\n", self.read(reviewer))
        self.assertNotIn(reviewer, again["updated"])
        self.assertEqual(install.modified_shared_files(self.target), [])

        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("  reviewer: gpt-5\n", "  reviewer:\n"))
        with contextlib.redirect_stdout(io.StringIO()):
            install.set_models(self.target)
        self.assertIn("\n# model: <set per your Copilot plan>\n", self.read(reviewer))
        with self.assertRaises(install.InstallError):
            install.set_models(REPO)

    def test_doctor_checks_the_pull_request_labels(self):
        install.install(self.target, REPO)
        self.write(".github/devgent.yml", self.read(".github/devgent.yml").replace("labels: []", "labels: [AI-Adoption, team]"))
        d = doctor.Doctor(self.target)
        d._run = lambda argv, **kw: (0, json.dumps([{"name": "ai-adoption"}]), "")
        d.labels(config.load_settings(self.target))
        found = {m: lvl for _, lvl, m, _ in d.results}
        self.assertEqual(found["label `AI-Adoption` exists"], doctor.OK)
        self.assertEqual(found["label `team` (pr.labels) does not exist, so `gh pr create --label` fails"], doctor.WARN)


class DoctorGitHubTest(unittest.TestCase):
    """The GitHub section, with `gh` answers stubbed."""

    def check(self, classic=None, rules=(), permission="ADMIN"):
        repo = {"nameWithOwner": "acme/svc", "defaultBranchRef": {"name": "main"}, "viewerPermission": permission}
        if classic is not None:
            protection = (0, json.dumps(classic), "")
        elif permission == "ADMIN":
            protection = (1, "", "gh: Branch not protected (HTTP 404)")
        else:
            protection = (1, "", "gh: Not Found (HTTP 404)")
        replies = {"repo": (0, json.dumps(repo), ""), "protection": protection,
                   "rules": (0, json.dumps(list(rules)), "")}
        d = doctor.Doctor(".", offline=False)
        d._run = lambda argv, **kw: replies["repo" if argv[1] == "repo"
                                            else "rules" if "/rules/" in argv[-1] else "protection"]
        d.github()
        return {m: (lvl, fix) for _, lvl, m, fix in d.results}

    @staticmethod
    def pull_request(**params):
        base = {"dismiss_stale_reviews_on_push": False, "require_last_push_approval": False,
                "required_approving_review_count": 1}
        base.update(params)
        return {"type": "pull_request", "parameters": base}

    WORK_REPO_RULES = [
        {"type": "non_fast_forward", "parameters": {}},
        {"type": "workflows", "parameters": {"workflows": [
            {"path": ".github/workflows/pr-compliance.yml", "ref": "refs/tags/v1", "repository_id": 1}]}},
    ]
    NO_GATES = "default branch `main` does not: requires the `gates` status check " \
               "(a pull request can merge with failing gates)"

    def test_extra_approval_for_unattributed_changes_counts_as_fresh_approval(self):
        found = self.check(rules=[self.pull_request(require_extra_approval_for_unattributed_changes=True)]
                           + self.WORK_REPO_RULES)
        self.assertEqual(found["default branch `main` makes new commits need a fresh approval"][0], doctor.OK)
        self.assertEqual(found["default branch `main` blocks force pushes"][0], doctor.OK)
        self.assertEqual(found[self.NO_GATES][0], doctor.FAIL)

    def test_gaps_only_an_admin_can_close_are_warnings_for_everyone_else(self):
        found = self.check(rules=[self.pull_request()] + self.WORK_REPO_RULES, permission="WRITE")
        level, fix = found[self.NO_GATES]
        self.assertEqual(level, doctor.WARN)
        self.assertIn("a repository admin has to do this", fix)
        self.assertEqual(found["default branch `main` does not: makes new commits need a fresh approval "
                               "(commits pushed after an approval merge unreviewed)"][0], doctor.WARN)
        self.assertTrue(any(m.startswith("classic branch protection is visible only to admins") for m in found))
        self.assertNotIn(doctor.FAIL, [lvl for lvl, _ in found.values()])

    def test_unprotected_branch_fails_for_an_admin(self):
        found = self.check()
        self.assertEqual(found["default branch `main` is not protected: CI and reviews are not enforced"][0],
                         doctor.FAIL)

    def test_last_push_approval_counts_in_classic_protection(self):
        found = self.check(classic={
            "required_pull_request_reviews": {"required_approving_review_count": 1,
                                              "require_last_push_approval": True},
            "required_status_checks": {"contexts": ["gates"]},
        })
        self.assertEqual(found["default branch `main` makes new commits need a fresh approval"][0], doctor.OK)
        self.assertEqual(found["default branch `main` requires the `gates` status check"][0], doctor.OK)

    def test_required_workflows_rule_listing_agent_gates_counts(self):
        found = self.check(rules=[self.pull_request(dismiss_stale_reviews_on_push=True),
                                  {"type": "workflows", "parameters": {"workflows": [
                                      {"path": ".github/workflows/agent-gates.yml", "ref": "refs/heads/main"}]}}])
        self.assertEqual(found["default branch `main` requires the `gates` status check"][0], doctor.OK)

if __name__ == "__main__":
    unittest.main()
