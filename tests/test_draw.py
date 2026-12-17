import unittest
from drawlybot.draw import choose_winners

class DrawTests(unittest.TestCase):
    def test_unique_winners(self):
        people = [{"id": i} for i in range(100)]
        winners = choose_winners(people, 10)
        self.assertEqual(len(winners), 10)
        self.assertEqual(len({p["id"] for p in winners}), 10)

    def test_too_many_winners(self):
        with self.assertRaises(ValueError):
            choose_winners([{"id": 1}], 2)

if __name__ == "__main__":
    unittest.main()
