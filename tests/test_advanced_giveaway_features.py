import os
import tempfile
import unittest

from drawlybot.db import Database


class GiveawayAdvancedFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.temp.name, "drawlybot.sqlite3"))
        for user_id in (101, 102, 103):
            self.db.remember_user(user_id, f"user{user_id}", f"User {user_id}")
        self.giveaway_id, _ = self.db.create_giveaway(
            "Тестовый розыгрыш", winner_count=1, organizer_id=900
        )
        for user_id in (101, 102, 103):
            number, status = self.db.join(
                self.giveaway_id, user_id, f"user{user_id}", f"User {user_id}"
            )
            self.assertEqual(status, "joined")
            self.assertGreater(number, 0)

    def tearDown(self):
        self.temp.cleanup()

    def test_close_freezes_eligible_participants(self):
        self.assertTrue(self.db.close_giveaway(self.giveaway_id))
        info = self.db.snapshot_info(self.giveaway_id)
        self.assertTrue(info["participant_snapshot_hash"])
        self.assertEqual(len(info["participant_snapshot_hash"]), 64)

        self.db.set_user_banned(101, True)
        _, status = self.db.join(
            self.giveaway_id, 104, "user104", "User 104"
        )
        self.assertEqual(status, "closed")
        frozen = self.db.participants(self.giveaway_id)
        self.assertEqual([p["telegram_id"] for p in frozen], [101, 102, 103])

    def test_reserves_confirmation_and_appeals(self):
        self.assertTrue(self.db.close_giveaway(self.giveaway_id))
        self.assertTrue(self.db.claim_draw(self.giveaway_id, 0))
        participants = self.db.participants(self.giveaway_id)
        primary = participants[0]["id"]
        reserves = [p["id"] for p in participants[1:]]
        self.db.finish_with_winners(
            self.giveaway_id,
            [primary],
            reserve_ids=reserves,
            confirmation_hours=48,
        )
        self.assertEqual(len(self.db.backup_winner_rows(self.giveaway_id)), 2)
        self.assertEqual(self.db.claims_for_giveaway(self.giveaway_id)[0]["status"], "pending")

        with self.db.connect() as con:
            con.execute(
                "UPDATE winner_claims SET deadline_at=datetime('now','-1 second') WHERE giveaway_id=?",
                (self.giveaway_id,),
            )
        self.assertEqual(self.db.expire_claims(), 1)
        promoted, status = self.db.promote_backup_winner(self.giveaway_id, 900)
        self.assertEqual(status, "promoted")
        self.assertNotEqual(promoted["id"], primary)
        self.assertTrue(self.db.confirm_winner(self.giveaway_id, promoted["telegram_id"]))

        appeal_id, status = self.db.add_appeal(
            self.giveaway_id, 103, "Не могу открыть ссылку с результатами"
        )
        self.assertEqual(status, "created")
        same_id, status = self.db.add_appeal(
            self.giveaway_id, 103, "Повторное сообщение"
        )
        self.assertEqual((same_id, status), (appeal_id, "already_open"))
        appeal = self.db.resolve_appeal(appeal_id, 900, "Проверили обращение")
        self.assertEqual(appeal["status"], "reviewed")


if __name__ == "__main__":
    unittest.main()
