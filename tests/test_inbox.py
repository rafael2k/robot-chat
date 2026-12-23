import sys
import json
import os
import pathlib
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "contrib"))
import inbox_router as router


class InboxTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        old = router.ROOT
        router.ROOT = pathlib.Path(temp.name)
        self.addCleanup(setattr, router, "ROOT", old)

    def test_lock(self):
        with router.dispatch_lock() as first:
            self.assertTrue(first)
            with router.dispatch_lock() as second:
                self.assertFalse(second)
        with router.dispatch_lock() as again:
            self.assertTrue(again)

    def test_claude_without_relay(self):
        self.assertFalse(router.claude_ready("test"))
        marker = router.ROOT / "claude-test.ready"
        marker.touch()
        self.assertTrue(router.claude_ready("test"))
        os.utime(marker, (0, 0))
        self.assertFalse(router.claude_ready("test"))

    def test_account_filter_and_deduplication(self):
        import importlib

        config = {
            "mcp": ["robot-chat", "mcp"],
            "nick": "agent",
            "channels": ["#lms"],
            "wake_accounts": ["owner"],
        }
        (router.ROOT / "clients.json").write_text(json.dumps(config))
        with patch.dict(sys.modules):
            listener = importlib.import_module("inbox_listener")
            con = listener.db()
            self.addCleanup(con.close)
            msg = dict(
                type="message",
                target="agent",
                private=True,
                msgid="id",
                **{"from": "owner"}
            )
            listener.record(con, msg)
            self.assertFalse(router.pending(con))
            msg.update(account="owner")
            listener.record(con, msg)
            listener.record(con, msg)
            self.assertEqual(len(router.pending(con)), 1)
            msg.update(private=False, mention=True, target="#lms", msgid="m2")
            self.assertTrue(listener.addressed(msg))
            self.assertFalse(listener.addressed({**msg, "target": "#elsewhere"}))
            self.assertFalse(listener.addressed({**msg, "mention": False}))

    def test_select(self):
        for client in router.CLIENTS:
            router.claim(client, "test-1")
            self.assertEqual(router.current()["client"], client)
        with self.assertRaises(ValueError):
            router.claim("codex", "a/b")
        self.assertEqual(router.current()["client"], "grok")

    def test_wake_projects(self):
        root = router.ROOT
        for name in ("allowed/sub", "allowed-not", "other"):
            (root / name).mkdir(parents=True)

        def configure(**config):
            (root / "clients.json").write_text(json.dumps(config))

        configure()
        self.assertTrue(router.claim("codex", "any", str(root / "other")))
        configure(wake_projects=[str(root / "allowed")])
        with self.assertRaises(ValueError):  # Selected before the restriction.
            router.current()
        self.assertTrue(router.claim("claude", "good", str(root / "allowed/sub")))
        for name in ("other", "allowed-not"):
            self.assertFalse(router.claim("codex", "bad", str(root / name)))
        self.assertEqual(router.current()["session"], "good")
        configure(wake_projects=[])
        self.assertFalse(router.claim("codex", "bad", str(root / "allowed")))
        configure(wake_projects="allowed")
        with self.assertRaises(ValueError):
            router.claim("codex", "bad", str(root / "allowed"))

    @patch.object(router, "opencode_request")
    def test_opencode_directory(self, request):
        (router.ROOT / "clients.json").write_text("{}")
        request.return_value = b'{"data": {"location": {"directory": "/project"}}}'
        self.assertEqual(router.opencode_directory("ses_test"), "/project")

    def test_queue(self):
        import sqlite3

        con = sqlite3.connect(":memory:")
        con.execute(
            "create table inbox (id integer primary key, queued integer default 0)"
        )
        con.execute("insert into inbox(id) values (7),(8)")
        rows = router.pending(con)
        self.assertIn("read 7 8", router.prompt(rows))
        con.execute("insert into inbox(id) values (9)")
        router.acknowledge(con, rows, "test", "ok")
        self.assertEqual(router.pending(con), [(9,)])
        con.close()

    @patch.object(router, "run")
    def test_dispatch(self, run):
        run.return_value.stderr = ""
        config = {"codex": "codex.exe", "pi": ["node", "pi.js"]}
        for client in ("codex", "pi", "grok"):
            router.claim(client, "test-1")
            router.dispatch(config, router.current(), "hello")
            args = run.call_args.args
            self.assertIn("test-1", args[0])
            if client == "codex":
                self.assertIn("--resume", args[0])
            else:
                self.assertEqual(args[1], "hello")
        run.side_effect = OSError
        with self.assertRaises(OSError):
            router.dispatch(config, router.current(), "hello")

    @patch.object(router.http.client, "HTTPConnection")
    @patch.object(router, "run")
    def test_opencode(self, run, http):
        config = {
            "opencode": "opencode",
            "opencode_service": str(router.ROOT / "service.json"),
        }
        (router.ROOT / "service.json").write_text(json.dumps({"password": "example"}))
        run.return_value.stdout = "http://127.0.0.1:4567"
        http.return_value.getresponse.return_value.status = 200
        router.opencode(config, "ses_test", "hello")
        self.assertEqual(
            http.return_value.request.call_args.args[1], "/api/session/ses_test/prompt"
        )
        run.return_value.stdout = "http://example.org"
        with self.assertRaises(ValueError):
            router.opencode(config, "ses_test", "hello")


if __name__ == "__main__":
    unittest.main()
