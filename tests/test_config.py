import os
import unittest
from unittest.mock import patch

from drawlybot.config import Config


class ConfigTests(unittest.TestCase):
    def test_public_results_channel_is_optional(self):
        env = {
            "BOT_TOKEN": "123:token",
            "DEVELOPER_TELEGRAM_ID": "1001",
            "DEVELOPER_USERNAME": "developer_account",
            "CLIENT_TELEGRAM_ID": "2002",
        }
        with patch.dict(os.environ, env, clear=True):
            config = Config.from_env()
        self.assertEqual(config.public_results_chat_id, "")
        self.assertEqual(config.admin_ids, {1001, 2002})
        self.assertEqual(config.developer_username, "developer_account")

    def test_same_admin_id_is_rejected(self):
        env = {
            "BOT_TOKEN": "123:token",
            "DEVELOPER_TELEGRAM_ID": "1001",
            "CLIENT_TELEGRAM_ID": "1001",
        }
        with patch.dict(os.environ, env, clear=True):
            with self.assertRaises(ValueError):
                Config.from_env()


if __name__ == "__main__":
    unittest.main()
