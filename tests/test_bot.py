import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from drawlybot.bot import DrawlyBot
from drawlybot.config import Config


class ChannelAnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.config = Config(
            bot_token="123456:TEST_TOKEN",
            developer_id=111,
            client_id=222,
            client_username="organizer",
            database_path=str(Path(self.temp.name) / "drawlybot.sqlite3"),
            draw_delay_seconds=300,
            public_results_chat_id="",
            public_channel_ids=("@drawly_results", "-1001234567890"),
        )
        self.bot = DrawlyBot(self.config)
        self.giveaway_id, self.token = self.bot.db.create_giveaway(
            "Большой розыгрыш", "Описание акции", 3
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_open_announcement_contains_giveaway_details_and_link(self):
        queued = self.bot.queue_open_announcement(
            self.giveaway_id, "Большой розыгрыш", "Описание акции", 3,
            "https://t.me/DrawlyBot?start=g_test",
        )
        self.assertEqual(queued, 2)
        messages = self.bot.db.pending_channel_messages()
        self.assertEqual(len(messages), 2)
        self.assertIn("Большой розыгрыш", messages[0]["message"])
        self.assertIn("Победителей: <b>3</b>", messages[0]["message"])
        self.assertIn("Описание акции", messages[0]["message"])
        self.assertIn("https://t.me/DrawlyBot?start=g_test", messages[0]["message"])

    def test_admin_menu_can_schedule_close_in_moscow_time(self):
        replies = []
        self.bot.bot.reply_to = lambda *args, **kwargs: replies.append(args[1] if len(args) > 1 else "") or SimpleNamespace()
        self.bot.bot.register_next_step_handler = lambda *args, **kwargs: None
        admin = SimpleNamespace(
            from_user=SimpleNamespace(id=111),
            chat=SimpleNamespace(id=111),
        )
        self.bot._schedule_read_id(SimpleNamespace(text=str(self.giveaway_id), **admin.__dict__))
        self.bot._schedule_read_year(SimpleNamespace(text="2027", **admin.__dict__), self.giveaway_id)
        self.bot._schedule_read_day_month(SimpleNamespace(text="20.12", **admin.__dict__), self.giveaway_id, 2026)
        self.bot._schedule_finish(SimpleNamespace(text="19:30", **admin.__dict__), self.giveaway_id, 2026, "20.12")
        giveaway = self.bot.db.get_giveaway_by_id(self.giveaway_id)
        self.assertEqual(giveaway["scheduled_close_at"], "2027-12-20 16:30:00")
        self.assertTrue(self.bot.db.pending_channel_messages())

    def test_moscow_schedule_announcement_contains_deadline_and_details(self):
        self.assertTrue(self.bot.db.set_scheduled_close(
            self.giveaway_id, "2026-12-20 16:30:00"
        ))
        queued = self.bot.queue_schedule_announcement(
            self.giveaway_id, "2026-12-20 16:30:00"
        )
        self.assertEqual(queued, 2)
        messages = self.bot.db.pending_channel_messages()
        self.assertEqual(len(messages), 2)
        self.assertIn("20.12.2026 в 19:30", messages[0]["message"])
        self.assertIn("До закрытия осталось", messages[0]["message"])
        self.assertIn("Описание акции", messages[0]["message"])

if __name__ == "__main__":
    unittest.main()
