import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bot import main
from bridge import Config, BridgeError
from test_bridge import CONFIG


class ConfigurationTests(unittest.TestCase):
    def config_folder(self):
        path = tempfile.TemporaryDirectory()
        self.addCleanup(path.cleanup)
        return Path(path.name)

    def test_dotenv_check_is_read_only_and_does_not_render_secrets(self):
        cwd = self.config_folder()
        (cwd / ".env").write_text("".join(f"{key}={value}\n" for key, value in CONFIG.items()))
        result = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "bot.py"), "--check"],
                                cwd=cwd, env={}, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Local configuration is valid", result.stdout)
        self.assertNotIn(CONFIG["GITHUB_TOKEN"], result.stdout + result.stderr)
        self.assertNotIn(CONFIG["DISCORD_TOKEN"], result.stdout + result.stderr)

    def test_host_environment_precedes_file_and_values_are_not_expanded(self):
        path = self.config_folder() / ".env"
        path.write_text("".join(f"{key}={value}\n" for key, value in CONFIG.items())
                        + 'GITHUB_TOKEN=literal${DISCORD_TOKEN}\n')
        with patch.dict(os.environ, {"DISCORD_TOKEN": "host-token"}, clear=True):
            from bot import load_config
            config = load_config(path)
        self.assertEqual(config.discord_token, "host-token")
        self.assertEqual(config.github_token, "literal${DISCORD_TOKEN}")
        self.assertNotIn("host-token", repr(config))

    def test_online_check_only_checks_repo_and_does_not_launch_bot(self):
        with patch("bot.load_config", return_value=Config.from_env(CONFIG)), patch("bot.Queue") as queue, patch("bot.BridgeBot") as bot:
            main(["--check-github"])
        queue.return_value.verify_private.assert_called_once_with()
        bot.assert_not_called()

    def test_online_check_fails_without_exposing_credentials_or_starting_bot(self):
        with patch("bot.load_config", return_value=Config.from_env(CONFIG)), patch("bot.Queue") as queue, patch("bot.BridgeBot") as bot:
            queue.return_value.verify_private.side_effect = BridgeError("Expected private repository.")
            with self.assertRaisesRegex(SystemExit, "Expected private repository"):
                main(["--check-github"])
        bot.assert_not_called()
