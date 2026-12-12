import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class ProductionBootstrapTests(unittest.TestCase):
    def setUp(self):
        self._temp_dir = tempfile.TemporaryDirectory()
        ecommerce_app.configure_test_database()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

    def tearDown(self):
        self._temp_dir.cleanup()

    def _run_cli_subprocess(self, args, env):
        return subprocess.run(
            [sys.executable, "-m", "flask", "--app", "app", *args],
            cwd=ROOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_production_bootstrap_keeps_catalogue_empty_is_idempotent_and_preserves_credentials(self):
        prod_env = {
            "FLASK_ENV": "production",
            "RENDER": "true",
            "ADMIN_USERNAME": "prod_owner",
            "ADMIN_EMAIL": "owner@zachify-prod.example",
            "ADMIN_PASSWORD": "InitialSecurePass!2026",
        }
        with patch.dict(os.environ, prod_env, clear=False):
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            runner = ecommerce_app.app.test_cli_runner()

            boot1 = runner.invoke(args=["bootstrap"])
            self.assertEqual(boot1.exit_code, 0, msg=boot1.output)
            self.assertIn("starting with empty catalogue", boot1.output)

            with ecommerce_app.app.app_context():
                self.assertEqual(ecommerce_app.Product.query.count(), 0)
                users = ecommerce_app.User.query.all()
                self.assertEqual(len(users), 1)
                self.assertEqual(users[0].username, "prod_owner")
                self.assertEqual(users[0].email, "owner@zachify-prod.example")
                self.assertTrue(users[0].is_admin)
                self.assertEqual(ecommerce_app.PaymentSetting.query.count(), 1)
                original_hash = users[0].password

            # Re-running bootstrap with different ADMIN_PASSWORD or omitted ADMIN_* vars
            # must preserve original credentials and never duplicate rows
            with patch.dict(
                os.environ,
                {"ADMIN_PASSWORD": "ChangedEnvPasswordShouldNotOverwrite!"},
                clear=False,
            ):
                boot2 = runner.invoke(args=["bootstrap"])
                self.assertEqual(boot2.exit_code, 0, msg=boot2.output)

            for key in ("ADMIN_EMAIL", "ADMIN_PASSWORD", "ADMIN_USERNAME"):
                os.environ.pop(key, None)
            boot3 = runner.invoke(args=["bootstrap"])
            self.assertEqual(boot3.exit_code, 0, msg=boot3.output)

            with ecommerce_app.app.app_context():
                self.assertEqual(ecommerce_app.Product.query.count(), 0)
                users_after = ecommerce_app.User.query.all()
                self.assertEqual(len(users_after), 1)
                self.assertEqual(users_after[0].password, original_hash)
                self.assertEqual(ecommerce_app.PaymentSetting.query.count(), 1)

    def test_admin_bootstrap_fails_on_db_error_and_missing_or_partial_credentials_in_production(self):
        # 1. Missing admin credentials on a fresh empty production DB fails explicitly
        with patch.dict(os.environ, {"FLASK_ENV": "production"}, clear=False):
            for key in ("ADMIN_EMAIL", "ADMIN_PASSWORD", "ADMIN_USERNAME", "RENDER"):
                os.environ.pop(key, None)
            runner = ecommerce_app.app.test_cli_runner()
            missing_res = runner.invoke(args=["bootstrap"])
            self.assertNotEqual(missing_res.exit_code, 0)
            self.assertIn("No administrator account exists", missing_res.output)

            # 2. Partial credentials (email without password, or password without email) fail cleanly
            with patch.dict(os.environ, {"ADMIN_EMAIL": "only@example.com"}, clear=False):
                os.environ.pop("ADMIN_PASSWORD", None)
                partial_res = runner.invoke(args=["bootstrap"])
                self.assertNotEqual(partial_res.exit_code, 0)
                self.assertIn("Both ADMIN_EMAIL and ADMIN_PASSWORD must be configured together", partial_res.output)

            with patch.dict(os.environ, {"ADMIN_PASSWORD": "OnlyPassword123"}, clear=False):
                os.environ.pop("ADMIN_EMAIL", None)
                partial_res2 = runner.invoke(args=["bootstrap"])
                self.assertNotEqual(partial_res2.exit_code, 0)
                self.assertIn("Both ADMIN_EMAIL and ADMIN_PASSWORD must be configured together", partial_res2.output)

            # 3. Database errors during admin creation rollback and propagate when raise_on_error=True,
            #    while raise_on_error=False keeps startup tolerant
            with patch.dict(
                os.environ,
                {"ADMIN_EMAIL": "db_fail@example.com", "ADMIN_PASSWORD": "StrongPassword!1"},
                clear=False,
            ):
                with ecommerce_app.app.app_context():
                    with (
                        patch.object(ecommerce_app.db.session, "commit", side_effect=RuntimeError("DB write failed")),
                        patch.object(
                            ecommerce_app.db.session,
                            "rollback",
                            wraps=ecommerce_app.db.session.rollback,
                        ) as mock_rollback,
                    ):
                        with self.assertRaises(RuntimeError):
                            ecommerce_app.ensure_default_admins(raise_on_error=True)
                        mock_rollback.assert_called()

                    with (
                        patch.object(ecommerce_app.db.session, "commit", side_effect=RuntimeError("DB write failed")),
                        patch.object(
                            ecommerce_app.db.session,
                            "rollback",
                            wraps=ecommerce_app.db.session.rollback,
                        ) as mock_rollback_soft,
                    ):
                        self.assertFalse(ecommerce_app.ensure_default_admins(raise_on_error=False))
                        mock_rollback_soft.assert_called()

                with patch.object(ecommerce_app.db.session, "commit", side_effect=RuntimeError("CLI DB fail")):
                    cli_fail = runner.invoke(args=["bootstrap"])
                    self.assertNotEqual(cli_fail.exit_code, 0)
                    self.assertIn("CLI DB fail", cli_fail.output)

    def test_bootstrapped_admin_can_login_and_add_real_product_on_empty_production_db(self):
        prod_env = {
            "FLASK_ENV": "production",
            "ADMIN_USERNAME": "prod_owner",
            "ADMIN_EMAIL": "owner@zachify-prod.example",
            "ADMIN_PASSWORD": "InitialSecurePass!2026",
        }
        with patch.dict(os.environ, prod_env, clear=False):
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            runner = ecommerce_app.app.test_cli_runner()
            boot = runner.invoke(args=["bootstrap"])
            self.assertEqual(boot.exit_code, 0, msg=boot.output)

        client = ecommerce_app.app.test_client()
        home_before = client.get("/")
        self.assertEqual(home_before.status_code, 200)
        self.assertIn("Our Catalogue is Coming Soon", home_before.get_data(as_text=True))
        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.Product.query.count(), 0)

        login_post = client.post(
            "/login",
            data={
                "email": "owner@zachify-prod.example",
                "password": "InitialSecurePass!2026",
            },
            follow_redirects=False,
        )
        self.assertEqual(login_post.status_code, 302)

        add_post = client.post(
            "/admin/product/add",
            data={
                "name": "Artisan Linen Tote",
                "category": "accessories",
                "price": "899",
                "stock": "12",
                "image": "https://example.com/tote.jpg",
                "description": "Handwoven daily tote bag for production store.",
                "source_platform": "Meesho",
                "source_price": "450",
                "is_active": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(add_post.status_code, 302)

        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.Product.query.count(), 1)
            created = ecommerce_app.Product.query.first()
            self.assertEqual(created.name, "Artisan Linen Tote")
            self.assertTrue(created.is_active)

        self.assertIn("Artisan Linen Tote", client.get("/").get_data(as_text=True))
        self.assertIn("Artisan Linen Tote", client.get("/products").get_data(as_text=True))

    def test_local_dev_bootstrap_still_seeds_unless_explicitly_disabled(self):
        with patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=False):
            os.environ.pop("RENDER", None)
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            self.assertTrue(ecommerce_app.should_seed_default_products())

            os.environ["SEED_DEFAULT_PRODUCTS"] = "0"
            self.assertFalse(ecommerce_app.should_seed_default_products())

            os.environ["FLASK_ENV"] = "production"
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            self.assertFalse(ecommerce_app.should_seed_default_products())

        dev_db = os.path.join(self._temp_dir.name, "fresh_local_dev.db")
        env_dev = os.environ.copy()
        env_dev["DATABASE_URL"] = f"sqlite:///{dev_db}"
        env_dev["SECRET_KEY"] = "test-dev-secret"
        env_dev["FLASK_ENV"] = "development"
        env_dev.pop("RENDER", None)
        env_dev.pop("SEED_DEFAULT_PRODUCTS", None)

        self.assertEqual(self._run_cli_subprocess(["db", "upgrade"], env_dev).returncode, 0)
        boot_dev = self._run_cli_subprocess(["bootstrap"], env_dev)
        self.assertEqual(boot_dev.returncode, 0, msg=boot_dev.stderr)

        conn = sqlite3.connect(dev_db)
        try:
            dev_product_count = conn.execute("SELECT COUNT(*) FROM product").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(dev_product_count, 4)


if __name__ == "__main__":
    unittest.main()
