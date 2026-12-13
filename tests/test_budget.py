import sqlite3
import unittest

from budget import reserve_budget


class BudgetTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")

    def tearDown(self):
        self.db.close()

    def reserve(self, job_id, amount):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            result = reserve_budget(self.db, job_id, amount)
            self.db.commit()
            return result
        except Exception:
            self.db.rollback()
            raise

    def test_rounds_up_to_microdollar(self):
        self.assertTrue(self.reserve("fraction", 0.0000001))
        self.assertEqual(
            self.db.execute(
                "SELECT micro FROM fal_budget WHERE job_id = ?", ("fraction",)
            ).fetchone(),
            (1,),
        )

    def test_totals_allow_one_dollar_but_not_more(self):
        self.assertTrue(self.reserve("first", 0.4))
        self.assertTrue(self.reserve("second", 0.6))
        self.assertFalse(self.reserve("extra", 0.000001))
        self.assertEqual(
            self.db.execute("SELECT SUM(micro) FROM fal_budget").fetchone(),
            (1_000_000,),
        )

    def test_duplicate_job_is_not_inserted_again(self):
        self.assertTrue(self.reserve("job", 0.25))
        self.assertFalse(self.reserve("job", 0.5))
        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM fal_budget WHERE job_id = ?", ("job",)
            ).fetchone(),
            (1,),
        )
        self.assertEqual(
            self.db.execute(
                "SELECT micro FROM fal_budget WHERE job_id = ?", ("job",)
            ).fetchone(),
            (250_000,),
        )

    def test_rollback_removes_reservation(self):
        self.assertTrue(self.reserve("committed", 0.1))

        self.db.execute("BEGIN IMMEDIATE")
        self.assertTrue(reserve_budget(self.db, "rolled-back", 0.2))
        self.db.rollback()

        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM fal_budget WHERE job_id = ?",
                ("rolled-back",),
            ).fetchone(),
            (0,),
        )
        self.assertTrue(self.reserve("rolled-back", 0.2))

    def test_invalid_amounts_raise_value_error(self):
        invalid_amounts = (0, -0.1, float("nan"), float("inf"), True, 1.000001)
        for amount in invalid_amounts:
            with self.subTest(amount=amount):
                self.db.execute("BEGIN IMMEDIATE")
                with self.assertRaises(ValueError):
                    reserve_budget(self.db, "invalid", amount)
                self.db.rollback()

        self.assertEqual(
            self.db.execute(
                "SELECT COUNT(*) FROM sqlite_master "
                "WHERE type = 'table' AND name = 'fal_budget'"
            ).fetchone(),
            (0,),
        )