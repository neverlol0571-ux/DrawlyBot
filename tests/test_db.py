import tempfile
import unittest
from pathlib import Path
from drawlybot.db import Database

class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "test.sqlite3"))
        self.gid, self.token = self.db.create_giveaway("Тест")

    def tearDown(self):
        self.tmp.cleanup()

    def test_link_token_resolves(self):
        giveaway = self.db.get_giveaway_by_token(self.token)
        self.assertEqual(giveaway["id"], self.gid)

    def test_duplicate_user_keeps_original_number(self):
        first, status1 = self.db.join(self.gid, 123, "user", "User")
        second, status2 = self.db.join(self.gid, 123, "user", "User")
        self.assertEqual((first, status1), (1, "joined"))
        self.assertEqual((second, status2), (1, "existing"))
        self.assertEqual(self.db.participant_count(self.gid), 1)

    def test_next_user_gets_next_number(self):
        self.db.join(self.gid, 123, "a", "A")
        number, status = self.db.join(self.gid, 456, "b", "B")
        self.assertEqual(number, 2)
        self.assertEqual(status, "joined")

if __name__ == "__main__":
    unittest.main()
