"""Restart a bridge process between the confirmed issue write and local bind."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock

from bridge import Config, RESULT
from routing import Route
from wake import Outbox


class WakeProcessRestartTests(unittest.TestCase):
    def test_issue_created_before_process_exit_gets_one_signal_and_separate_result(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "wake.sqlite3"
            issue_path = Path(temp) / "mock-github-issue.json"
            child = subprocess.run(
                [sys.executable, "-c", """
import json
import os
from pathlib import Path
import sys
from unittest.mock import Mock

from bridge import Config, task_body
from routing import Route
from wake import Outbox

config = Config(20, 21, 22, "example/queue", 31, 32, "fake-discord", "fake-github")
outbox = Outbox(Mock(config=config), 40, sys.argv[1],
                lambda guild: Route(20, 21, 21, 22), clock=lambda: 1200)
outbox.initialize()
outbox.reserve(config, 51, 52)
# The fake GitHub write survives the process. Do not bind the issue locally.
issue = {"number": 41, "state": "open", "user": {"id": 32},
         "body": task_body(config, 51, 52, "A harmless test"),
         "title": "Dot request 52"}
Path(sys.argv[2]).write_text(json.dumps(issue), encoding="utf-8")
os._exit(73)
""", str(path), str(issue_path)],
                cwd=root, capture_output=True, timeout=15, check=False,
            )
            self.assertEqual(child.returncode, 73, child.stderr.decode())
            config = Config(20, 21, 22, "example/queue", 31, 32, "fake-discord", "fake-github")
            issue = json.loads(issue_path.read_text(encoding="utf-8"))
            signals, results = [], []
            queue = Mock(config=config)
            queue_url = "https://api.github.com/repos/example/queue/issues/40"

            def github(endpoint, body=None):
                if endpoint.startswith("/issues?"):
                    return [issue]
                if endpoint == "/issues/41":
                    return issue
                if endpoint.startswith("/issues/41/comments?"):
                    return results
                if endpoint == "/pulls/40":
                    return {"number": 40, "state": "open", "draft": True, "user": {"id": 32},
                            "base": {"repo": {"id": 31, "private": True}}}
                if endpoint.startswith("/issues/40/comments"):
                    if body is None:
                        return signals
                    record = {"id": 89, "user": {"id": 32}, "body": body["body"], "issue_url": queue_url}
                    signals.append(record)
                    return record
                self.fail(f"Unexpected fake GitHub call: {endpoint}")

            queue.call.side_effect = github
            now = [1240]
            reopened = Outbox(queue, 40, path, lambda guild: Route(20, 21, 21, 22), clock=lambda: now[0])
            reopened.initialize()

            def state():
                db = reopened.connect()
                try:
                    return db.execute("SELECT state FROM wake_job").fetchone()[0]
                finally:
                    db.close()

            for _ in range(3):
                reopened.run_pending()
            self.assertEqual([signal["body"] for signal in signals], ["DOT-WAKE/1 issue=41"])
            self.assertEqual(state(), "sent")
            results.append({"id": 88, "body": RESULT + "Untrusted response", "user": {"id": 99}})
            now[0] += 800
            reopened.run_pending()
            self.assertEqual(state(), "sent")
            results.append({"id": 90, "body": RESULT + "Reviewed response", "user": {"id": 32}})
            now[0] += 800
            reopened.run_pending()
            self.assertEqual(state(), "result", queue.call.call_args_list)
            self.assertEqual(len(signals), 1)


if __name__ == "__main__":
    unittest.main()
