import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from drawlybot.db import Database
from drawlybot import android_runtime


class AndroidRuntimeTests(unittest.TestCase):
    def test_android_creation_saves_three_link_types_and_auto_close(self):
        with tempfile.TemporaryDirectory() as directory:
            path = str(Path(directory) / "drawlybot.sqlite3")
            db = Database(path)

            class FakeBot:
                def __init__(self):
                    self.chat_lookups = []
                    self.member_checks = []
                def get_chat(self, chat):
                    self.chat_lookups.append(chat)
                    return SimpleNamespace(id=-100123, username="sponsor")
                def get_chat_member(self, chat_id, user_id):
                    self.member_checks.append((chat_id, user_id))
                    return SimpleNamespace(status="administrator")
                def get_me(self):
                    return SimpleNamespace(id=999, username="DrawlyTestBot")

            fake_bot = FakeBot()
            fake_instance = SimpleNamespace(
                db=db,
                bot=fake_bot,
                config=SimpleNamespace(
                    developer_id=111, developer_username="developer",
                    client_id=222, client_username="client",
                    admin_ids={111, 222},
                ),
                queue_schedule_announcement=lambda *args: 1,
                queue_open_announcement=lambda *args: 1,
            )
            previous_instance = android_runtime._instance
            try:
                android_runtime._instance = fake_instance
                result = json.loads(android_runtime.app_create_giveaway(
                    "Test giveaway", 2, "Description", 2,
                    json.dumps(["@sponsor"]), 111,
                    json.dumps(["https://t.me/referral_chat"]),
                    json.dumps(["https://t.me/referral_bot?start=abc"]),
                    "2099", "25.12", "19:30",
                ))
            finally:
                android_runtime._instance = previous_instance

            giveaway = db.get_giveaway_by_id(result["id"])
            self.assertEqual(json.loads(giveaway["required_channels_json"]), ["@sponsor"])
            requirements = json.loads(giveaway["requirements_json"])
            self.assertEqual(requirements["referral_chats"], ["https://t.me/referral_chat"])
            self.assertEqual(requirements["referral_bots"], ["https://t.me/referral_bot?start=abc"])
            self.assertEqual(fake_bot.chat_lookups, ["@sponsor", 111])
            self.assertEqual(len(fake_bot.member_checks), 1)
            self.assertTrue(giveaway["scheduled_close_at"])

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
