"""Regression tests for the explicit demo-seeding safety gate."""

import os
import tempfile
import unittest
from unittest.mock import patch

# Do not overwrite another test module's isolated database during unittest
# module collection. Standalone execution still gets a fresh SQLite database.
os.environ.setdefault("DATABASE_URL", f"sqlite:///{tempfile.mktemp(suffix='.db')}")
os.environ.setdefault("MABLYTIC_JWT_SECRET", "isolated-test-secret-not-for-production")
os.environ.setdefault("NEWS_AUTO_REFRESH", "0")

import main  # noqa: E402
import models  # noqa: E402
import seed_data  # noqa: E402
from database import SessionLocal  # noqa: E402


class ProductionSeedingTests(unittest.TestCase):
    def setUp(self):
        self._seed_setting = os.environ.get("MABLYTIC_SEED_DEMO")
        with SessionLocal() as db:
            db.query(models.Interaction).delete()
            db.query(models.Ad).delete()
            db.query(models.User).delete()
            db.commit()

    def tearDown(self):
        if self._seed_setting is None:
            os.environ.pop("MABLYTIC_SEED_DEMO", None)
        else:
            os.environ["MABLYTIC_SEED_DEMO"] = self._seed_setting

    def test_startup_does_not_seed_when_disabled(self):
        with patch.dict(os.environ, {"MABLYTIC_SEED_DEMO": "0"}, clear=False):
            main.seed_on_startup()
        with SessionLocal() as db:
            self.assertEqual(db.query(models.User).count(), 0)
            self.assertEqual(db.query(models.Ad).count(), 0)
            self.assertIsNone(db.query(models.User).filter_by(username="admin").first())

    def test_demo_fixtures_require_explicit_opt_in(self):
        with patch.dict(os.environ, {"MABLYTIC_SEED_DEMO": "1"}, clear=False):
            self.assertTrue(seed_data.seed())
        with SessionLocal() as db:
            admin = db.query(models.User).filter_by(username="admin").first()
            self.assertIsNotNone(admin)
            self.assertTrue(admin.is_admin)

    def test_existing_users_are_not_replaced(self):
        with SessionLocal() as db:
            db.add(models.User(username="operator", password_hash="operator-hash", is_admin=True))
            db.commit()

        with patch.dict(os.environ, {"MABLYTIC_SEED_DEMO": "1"}, clear=False):
            self.assertIsNone(seed_data.seed())

        with SessionLocal() as db:
            operator = db.query(models.User).filter_by(username="operator").one()
            self.assertEqual(operator.password_hash, "operator-hash")
            self.assertIsNone(db.query(models.User).filter_by(username="admin").first())


if __name__ == "__main__":
    unittest.main()
