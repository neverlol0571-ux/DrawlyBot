import json
import tempfile
import unittest
from pathlib import Path

from drawlybot.db import Database
from drawlybot import android_runtime


class AndroidRuntimeTests(unittest.TestCase):
    def test_stats_remain_available_after_runtime_stops(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "drawlybot.sqlite3")
            db = Database(path)
            db.remember_user(12345, "participant", "Participant")
            db.create_giveaway("Persistent giveaway")

            previous_instance = android_runtime._instance
            previous_path = android_runtime._database_path
            try:
                android_runtime._instance = None
                android_runtime._database_path = path
                stats = json.loads(android_runtime.runtime_stats_json())
            finally:
                android_runtime._instance = previous_instance
                android_runtime._database_path = previous_path

            self.assertEqual(stats["users"], 1)
            self.assertEqual(stats["giveaways"], 1)
            self.assertEqual(stats["open"], 1)


if __name__ == "__main__":
    unittest.main()
