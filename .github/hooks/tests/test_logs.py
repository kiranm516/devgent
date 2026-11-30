"""Investigations and the log digest. Run from the repository root:

    PYTHONPATH=.github/hooks python3 -m unittest discover -s .github/hooks/tests -v
"""
import contextlib
import datetime
import gzip
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import zipfile

from devgent import __main__ as cli, config, hook, logs

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
UTC = datetime.timezone.utc

STACK = ("org.springframework.web.client.ResourceAccessException: I/O error: Read timed out\n"
         "\tat org.springframework.web.client.RestTemplate.doExecute(RestTemplate.java:791)\n"
         "\tat com.acme.payments.PspClient.authorize(PspClient.java:88)\n"
         "Caused by: java.net.SocketTimeoutException: Read timed out\n"
         "\tat java.base/sun.nio.ch.NioSocketImpl.timedRead(NioSocketImpl.java:288)\n"
         "\tat com.acme.payments.PspClient.authorize(PspClient.java:88)")


class UnitTest(unittest.TestCase):
    def test_parse_time(self):
        expect = datetime.datetime(2026, 11, 30, 8, 30, 12, 123456, UTC)
        self.assertEqual(logs.parse_time("2026-11-30T08:30:12.123456789Z"), (expect, False))
        self.assertEqual(logs.parse_time("2026-11-30T14:00:12.123456+05:30")[0], expect.replace(hour=8))
        self.assertEqual(logs.parse_time("2026-11-30 08:30:12,123456"), (expect, True))
        ms = int(expect.timestamp() * 1000)
        self.assertEqual(logs.parse_time(ms)[0], expect.replace(microsecond=123000))
        self.assertEqual(logs.parse_time(str(ms * 1000000))[0], expect.replace(microsecond=123000))
        self.assertEqual(logs.parse_time("yesterday"), (None, False))
        ist = datetime.timedelta(hours=5, minutes=30)
        self.assertEqual(logs.parse_time("2026-11-30 14:00:12.123456", ist), (expect.replace(hour=8), True))
        self.assertEqual(logs.parse_time("2026-11-30T08:30:12.123456Z", ist)[0], expect)  # a zone wins

    def test_redaction(self):
        r = logs.Redactor(["ACCT-\\d+"])
        text = ("user jane.doe@example.com token=abc123def Authorization: Bearer abcdefghijklmnop "
                "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJlLXg card 4111 1111 1111 1111 "
                "order 4111111111111112 ACCT-991 password: \"hunter2\" txn=TXN-1 "
                "body {\\\"password\\\":\\\"swordfish\\\"}")
        out = r(text)
        for gone in ("jane.doe", "abc123def", "abcdefghijklmnop", "eyJhbGci", "4111 1111", "991", "hunter2",
                     "swordfish"):
            self.assertNotIn(gone, out)
        self.assertIn("4111111111111112", out)  # fails the Luhn check: not a card number
        self.assertIn("txn=TXN-1", out)
        self.assertEqual(r.counts["card number"], 1)
        # an email stays redacted even when it shares text with the correlation id
        self.assertEqual(r("mail alice@example.com txn=alice"), "mail <email> txn=alice")

    def test_templates_mask_values_and_merge_variants(self):
        self.assertEqual(logs.template("Order 123 failed for 10.0.0.1:8080 at 2026-11-30T08:00:00Z id "
                                       "4f9c2a1e-0000-4000-8000-123456789abc txnId=TXN-9", corr="TXN-9"),
                         "Order <n> failed for <ip> at <ts> id <uuid> txnId=<corr>")
        groups = {}
        for name in ("alice", "bob", "carol"):
            key = ("WARN", logs.template("user %s not found in directory" % name))
            groups[key] = {"count": 1, "example": logs.Record("f1:1"), "services": {"a"}, "first": None,
                           "last": None, "baseline": False, "variants": 1}
        logs._merge_templates(groups)
        self.assertEqual(list(groups), [("WARN", "user <*> not found in directory")])
        self.assertEqual((groups[("WARN", "user <*> not found in directory")]["count"],
                          groups[("WARN", "user <*> not found in directory")]["variants"]), (3, 3))

    def test_stack_signature_uses_the_app_frame_of_the_root_cause(self):
        chain = logs.stack_parts("Payment failed\n" + STACK)
        self.assertEqual([c for c, _, _ in chain], ["org.springframework.web.client.ResourceAccessException",
                                                    "java.net.SocketTimeoutException"])
        sig = logs.stack_signature(chain, ["com.acme"])
        self.assertEqual(sig[-1], "com.acme.payments.PspClient.authorize(PspClient.java)")
        lines = logs.stack_summary(chain, ["com.acme"], logs.Redactor())
        self.assertIn("    at com.acme.payments.PspClient.authorize(PspClient.java:88)  <- app", lines)

    def test_settings(self):
        rules = "tier_rules: []\n"
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "investigation:\n  source: splunk\n")
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "investigation:\n  redact: ['(']\n")
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "investigation:\n  dir: docs/agent-work/logs\n")
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "investigation:\n  correlation:\n    pattern: '(a)(b)'\n")
        for bad in (".", "./x", "a/../b", "/tmp/x", ".git/x"):
            with self.assertRaises(config.ConfigError, msg=bad):
                config.load_settings(REPO, rules + "investigation:\n  dir: '%s'\n" % bad)
        with self.assertRaises(config.ConfigError):
            config.load_settings(REPO, rules + "investigation:\n  timezone: Asia/Kolkata\n")
        ist = config.load_settings(REPO, rules + "investigation:\n  timezone: '+05:30'\n")
        self.assertEqual(ist.log_offset, datetime.timedelta(hours=5, minutes=30))
        s = config.load_settings(REPO, rules)
        self.assertEqual((s.investigation_dir, s.log_source), (".investigations", "manual"))
        self.assertEqual(s.investigation_of(".investigations/BUG-1/report.md"), "BUG-1")
        self.assertIsNone(s.investigation_of(".investigations/notes.md"))
        self.assertTrue(s.is_raw_log(".investigations/BUG-1/raw/q1.json"))
        self.assertTrue(s.is_raw_log(".investigations/BUG-1/raw"))
        self.assertTrue(s.holds_raw_logs(".investigations"))
        self.assertTrue(s.holds_raw_logs(".investigations/BUG-1/"))
        self.assertFalse(s.holds_raw_logs(".investigations/BUG-1/digest.md"))
        self.assertFalse(s.is_raw_log(".investigations/BUG-1/digest.md"))


class InvestigationTest(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        shutil.copytree(os.path.join(REPO, ".github"), os.path.join(self.root, ".github"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(os.path.join(REPO, "docs"), os.path.join(self.root, "docs"))
        settings = os.path.join(self.root, ".github", "devgent.yml")
        with open(settings, encoding="utf-8") as fh:
            text = fh.read()
        text = text.replace("    pattern:         # e.g.", "    pattern: 'txnId=([A-Z0-9-]+)'  # e.g.")
        text = text.replace("  app_packages: []", "  app_packages: [com.acme]")
        with open(settings, "w", encoding="utf-8") as fh:
            fh.write(text)
        subprocess.run(["git", "init", "-q", "-b", "main", self.root], check=True)
        self.raw = os.path.join(self.root, ".investigations", "BUG-1", "raw")
        os.environ.pop("DEVGENT_ROLE", None)

    def run_cli(self, *argv):
        out = io.StringIO()
        cwd = os.getcwd()
        os.chdir(self.root)
        try:
            with contextlib.redirect_stdout(out):
                cli.main(list(argv))
        finally:
            os.chdir(cwd)
        return out.getvalue()

    def put(self, name, data):
        path = os.path.join(self.raw, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode("utf-8"))

    def records(self, n, start=0, level="INFO", text="Processed txnId=TXN-%d for bob@example.com"):
        t0 = datetime.datetime(2026, 11, 30, 8, 0, tzinfo=UTC)
        return [{"timestamp": (t0 + datetime.timedelta(seconds=start + i)).isoformat().replace("+00:00", "Z"),
                 "loglevel": level, "dt.entity.service": "orders", "content": text % i} for i in range(n)]

    def test_investigate_scaffolds_a_folder_kept_out_of_git(self):
        self.run_cli("investigate", "BUG-1")
        folder = os.path.join(self.root, ".investigations", "BUG-1")
        self.assertTrue(os.path.isdir(os.path.join(folder, "raw", "baseline")))
        with open(os.path.join(folder, "report.md"), encoding="utf-8") as fh:
            self.assertIn("# Investigation: BUG-1", fh.read())
        self.assertTrue(os.path.exists(os.path.join(folder, "queries.md")))
        with open(os.path.join(self.root, ".git", "info", "exclude"), encoding="utf-8") as fh:
            self.assertIn("/.investigations/", fh.read())
        status = subprocess.run(["git", "-C", self.root, "status", "--porcelain", "--untracked-files=all"],
                                stdout=subprocess.PIPE, universal_newlines=True).stdout
        self.assertNotIn(".investigations", status)
        with self.assertRaises(logs.LogError):
            logs.start(self.root, "BUG-1")
        with self.assertRaises(logs.LogError):
            logs.start(self.root, "../x")

    def test_investigate_without_a_bug_number_makes_an_id_and_lists_it(self):
        out = self.run_cli("investigate", "--title", "Payment timeout at checkout!")
        day = datetime.date.today().strftime("%Y%m%d")
        self.assertIn("investigation id: inv-%s-payment-timeout-at-checkout" % day, out)
        out = self.run_cli("investigate", "--title", "payment timeout at checkout")
        self.assertIn("inv-%s-payment-timeout-at-checkout-2" % day, out)
        out = self.run_cli("investigate")
        self.assertRegex(out, r"investigation id: inv-%s-[a-z2-9]{4}\n" % day)
        report = os.path.join(self.root, ".investigations", "inv-%s-payment-timeout-at-checkout" % day, "report.md")
        with open(report, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("Title: Payment timeout at checkout!", text)
        with open(report, "w", encoding="utf-8") as fh:
            fh.write(text.replace("Status: OPEN", "Status: CONCLUDED").replace("Bug: none", "Bug: PAY-913"))
        listing = self.run_cli("investigate", "--list")
        self.assertEqual(len(listing.strip().splitlines()), 4)
        self.assertRegex(listing, r"inv-%s-payment-timeout-at-checkout +CONCLUDED +PAY-913 +Payment timeout" % day)
        self.assertRegex(listing, r"OPEN +none +\(none yet\)")

    def test_digest_reads_every_format_and_redacts(self):
        self.run_cli("investigate", "BUG-1")
        error = {"timestamp": "2026-11-30T08:05:00.123456789Z", "loglevel": "ERROR", "dt.entity.service": "payments",
                 "content": json.dumps({"message": "Payment failed txnId=TXN-7 card 4111 1111 1111 1111",
                                        "stack_trace": STACK})}
        self.put("q1.json", json.dumps(self.records(1000)))                       # cut off
        self.put("q2.json", json.dumps({"result": {"records": [error]}}))
        self.put("q3.jsonl", "\n".join(json.dumps(r) for r in self.records(3, 400, "WARN", "Slow call %d ms")))
        self.put("q4.csv", "timestamp,loglevel,content\n2026-11-30T08:06:00Z,ERROR,Pool exhausted (max 20)\n")
        self.put("inventory.log", "2026-11-30 08:07:00.001 ERROR Stock lookup failed txnId=TXN-8\n"
                                  "java.lang.IllegalStateException: sku missing\n"
                                  "\tat com.acme.inventory.StockService.find(StockService.java:52)\n")
        self.put("more.json.gz", gzip.compress(json.dumps(self.records(2, 500)).encode()))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.writestr("export/part1.json", json.dumps(self.records(2, 600)))
        self.put("bundle.zip", buf.getvalue())
        self.put("baseline/before.json", json.dumps(self.records(3, -3600, "WARN", "Slow call %d ms")))
        out = self.run_cli("logs", "digest", "--in", "BUG-1")
        self.assertRegex(out, r"warning: f\d+ q1.json has exactly 1000 records")
        with open(os.path.join(self.root, ".investigations", "BUG-1", "digest.md"), encoding="utf-8") as fh:
            digest = fh.read()
        self.assertIn("**exactly 1000 records: probably cut off**", digest)
        self.assertIn("bundle.zip!export/part1.json", digest)
        self.assertIn("Payment failed txnId=TXN-7 card <card>", digest)
        self.assertNotIn("bob@example.com", digest)
        self.assertNotIn("4111", digest)
        self.assertIn("com.acme.payments.PspClient.authorize(PspClient.java:88)  <- app", digest)
        self.assertIn("IllegalStateException", digest)
        self.assertIn("Pool exhausted", digest)
        self.assertRegex(digest, r"\| WARN \| 3 \| [^|]+\| [^|]+\| orders \| f\d+:1 \| Slow call")  # in the baseline
        self.assertRegex(digest, r"\*\*new\*\* Payment failed")
        self.assertIn("`TXN-7`", digest)  # a request with an error

    def test_references_stay_put_when_files_are_added(self):
        self.run_cli("investigate", "BUG-1")
        self.put("q2.json", json.dumps(self.records(1, text="DB down %d")))
        self.run_cli("logs", "digest", "--in", "BUG-1")
        self.put("q10.json", json.dumps(self.records(1, text="other thing %d")))  # sorts before q2.json
        self.put("baseline/b.json", json.dumps(self.records(1, text="before %d")))
        self.run_cli("logs", "digest", "--in", "BUG-1")
        self.assertIn("DB down 0", self.run_cli("logs", "show", "--in", "BUG-1", "f1:1"))
        self.assertIn("other thing 0", self.run_cli("logs", "show", "--in", "BUG-1", "f2:1"))

    def test_awkward_exports(self):
        self.run_cli("investigate", "BUG-1")
        self.put("app.log", "[2026-11-30 08:00:00,123] ERROR Payment failed\n[2026-11-30 08:00:01,000] INFO ok\n")
        self.put("threads.log", "[main] INFO starting\n[main] ERROR Stock lookup failed\n")
        self.put("empty.json", "")
        self.put("big.csv", "timestamp,loglevel,content\n2026-11-30T08:00:02Z,ERROR,\"Huge %s\"\n" % ("x" * 200000))
        self.put("fields.json", json.dumps([{"timestamp": "2026-11-30T08:00:03Z", "loglevel": "WARN",
                                             "content": "Login slow", "request.body": '{"password":"hunter2"}',
                                             "user": "x" * 1490 + " jane.doe@example.com"}]))
        self.run_cli("logs", "digest", "--in", "BUG-1")
        with open(os.path.join(self.root, ".investigations", "BUG-1", "digest.md"), encoding="utf-8") as fh:
            digest = fh.read()
        for text in ("Payment failed", "Stock lookup failed", "Huge", "Login slow"):
            self.assertIn(text, digest)
        numbers = json.load(open(os.path.join(self.root, ".investigations", "BUG-1", "sources.json")))
        shown = self.run_cli("logs", "show", "--in", "BUG-1", "f%d:1" % numbers["fields.json"])
        self.assertNotIn("hunter2", shown)
        self.assertNotIn("jane.doe", shown)

    def test_window_trace_show_and_grep(self):
        self.run_cli("investigate", "BUG-1")
        rows = self.records(120)
        rows[100]["loglevel"], rows[100]["content"] = "ERROR", "Payment failed txnId=TXN-5 token=s3cr3t"
        self.put("q1.json", json.dumps(rows))
        self.run_cli("logs", "digest", "--in", "BUG-1", "--around", "2026-11-30T13:31:40+05:30",
                     "--window", "30s", "--id", "TXN-5")
        with open(os.path.join(self.root, ".investigations", "BUG-1", "digest.md"), encoding="utf-8") as fh:
            digest = fh.read()
        self.assertIn("50 of 120 records", digest)
        self.assertIn("## Trace TXN-5", digest)
        self.assertIn("2 records, matched by id", digest)  # TXN-5 at 08:00:05 is outside the window
        shown = self.run_cli("logs", "show", "--in", "BUG-1", "f1:101", "--context", "1")
        self.assertIn("> f1:101", shown)
        self.assertIn("  f1:100", shown)
        self.assertIn("token=<secret>", shown)
        self.assertNotIn("s3cr3t", shown)
        # grep searches what it prints, so it cannot confirm a guessed secret
        self.assertIn("0 matches", self.run_cli("logs", "grep", "s3cr3t"))
        found = self.run_cli("logs", "grep", "Payment failed", "--level", "error")
        self.assertIn("f1:101", found)
        self.assertIn("1 match", found)
        with self.assertRaises(logs.LogError):
            self.run_cli("logs", "digest", "--in", "../..")
        with self.assertRaises(logs.LogError):
            self.run_cli("logs", "digest", "--in", "BUG-1", "--window", "5m")
        with self.assertRaises(logs.LogError):
            logs.show(self.root, ["f9:1"], "BUG-1")

    def test_hook_guards_raw_logs_and_the_investigator(self):
        self.run_cli("investigate", "BUG-1")
        settings = config.load_settings(self.root)

        def pre(tool, args, agent=None):
            payload = {"toolName": tool, "toolArgs": json.dumps(args), "cwd": self.root}
            if agent:
                payload["agentName"] = agent
            decision = hook.pre_tool_use(payload)
            return decision and decision["permissionDecisionReason"]

        raw = ".investigations/BUG-1/raw/q1.json"
        folder = os.path.join(self.root, ".investigations", "BUG-1")
        for command, cwd in (("cat " + raw, None), ("head -n 5 '%s'" % raw, None),
                             ("grep x .investigations\\BUG-1\\raw\\q1.json", None),
                             ("cd .investigations/BUG-1 && cat raw/q1.json", None), ("grep -r password .investigations", None),
                             ("cat .investigations/BUG-1/r*/q1.json", None), ("cat raw/q1.json", None),
                             ("cat q1.json", os.path.join(folder, "raw")), ("ls", folder),
                             ("./devgent logs digest --in BUG-1 && cat raw/q1.json", None)):
            with self.assertRaises(hook.Deny, msg=command):
                hook.check_shell(command, settings, self.root, cwd or self.root)
        for command in ("./devgent logs digest --in BUG-1", './devgent logs grep "timeout|refused" --level ERROR',
                        "../../devgent logs show f1:2", "./devgent investigate --list", "git status",
                        "cat docs/raw-notes.md"):
            hook.check_shell(command, settings, self.root, self.root)
        self.assertIn("raw-logs", pre("view", {"path": raw}))
        self.assertIn("raw-logs", pre("grep", {"path": ".investigations/BUG-1/raw"}))
        self.assertIn("raw-logs", pre("grep", {"path": ".investigations/BUG-1"}))
        self.assertIn("raw-logs", pre("grep", {"path": ".investigations"}))
        self.assertIsNone(pre("view", {"path": ".investigations/BUG-1/digest.md"}))
        self.assertIsNone(pre("grep", {"path": ".investigations/BUG-1/digest.md"}))
        # an investigation needs no ticket; the investigator writes only there, and not into raw/
        self.assertIsNone(pre("edit", {"path": ".investigations/BUG-1/report.md"}, "investigator"))
        self.assertIn("role", pre("edit", {"path": raw}, "investigator"))
        self.assertIn("role", pre("edit", {"path": "src/main/java/App.java"}, "investigator"))
        self.assertIn("role", pre("edit", {"path": ".investigations/BUG-1/report.md"}, "scout"))


if __name__ == "__main__":
    unittest.main()
