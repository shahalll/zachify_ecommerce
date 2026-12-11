import os
import re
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
        self.db_path = os.path.join(self._temp_dir.name, "fresh_prod.db")

    def tearDown(self):
        self._temp_dir.cleanup()

    def _base_env(self, **overrides):
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{self.db_path}"
        env["SECRET_KEY"] = "test-prod-bootstrap-secret-key"
        env["FLASK_ENV"] = "production"
        env["RENDER"] = "true"
        env["FLASK_DEBUG"] = "0"
        env["ADMIN_USERNAME"] = "prod_owner"
        env["ADMIN_EMAIL"] = "owner@zachify-prod.example"
        env["ADMIN_PASSWORD"] = "InitialSecurePass!2026"
        env.pop("SEED_DEFAULT_PRODUCTS", None)
        env.update(overrides)
        return env

    def _run_cli(self, args, env):
        return subprocess.run(
            [sys.executable, "-m", "flask", "--app", "app", *args],
            cwd=ROOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def test_production_bootstrap_keeps_catalogue_empty_is_idempotent_and_preserves_credentials(self):
        env = self._base_env()

        # 1. Run Alembic migrations on a brand-new production database
        up_res = self._run_cli(["db", "upgrade"], env)
        self.assertEqual(up_res.returncode, 0, msg=up_res.stderr)

        # 2. Run bootstrap in production mode
        boot1 = self._run_cli(["bootstrap"], env)
        self.assertEqual(boot1.returncode, 0, msg=boot1.stderr)
        self.assertIn("starting with empty catalogue", boot1.stdout)

        conn = sqlite3.connect(self.db_path)
        try:
            product_count = conn.execute("SELECT COUNT(*) FROM product").fetchone()[0]
            user_rows = conn.execute("SELECT id, username, email, password, is_admin FROM user").fetchall()
            settings_count = conn.execute("SELECT COUNT(*) FROM payment_setting").fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(product_count, 0, "Production bootstrap must not seed sample products")
        self.assertEqual(len(user_rows), 1)
        self.assertEqual(user_rows[0][1], "prod_owner")
        self.assertEqual(user_rows[0][2], "owner@zachify-prod.example")
        self.assertEqual(user_rows[0][4], 1)
        self.assertEqual(settings_count, 1)
        original_hash = user_rows[0][3]

        # 3. Re-run bootstrap multiple times (even with a different ADMIN_PASSWORD in env)
        #    -> must NOT create duplicates and must NOT overwrite existing admin password
        env_second = self._base_env(ADMIN_PASSWORD="ChangedEnvPasswordShouldNotOverwrite!")
        boot2 = self._run_cli(["bootstrap"], env_second)
        boot3 = self._run_cli(["bootstrap"], env_second)
        self.assertEqual(boot2.returncode, 0, msg=boot2.stderr)
        self.assertEqual(boot3.returncode, 0, msg=boot3.stderr)

        conn = sqlite3.connect(self.db_path)
        try:
            product_count_after = conn.execute("SELECT COUNT(*) FROM product").fetchone()[0]
            user_rows_after = conn.execute("SELECT id, username, email, password, is_admin FROM user").fetchall()
            settings_count_after = conn.execute("SELECT COUNT(*) FROM payment_setting").fetchone()[0]
        finally:
            conn.close()

        self.assertEqual(product_count_after, 0)
        self.assertEqual(len(user_rows_after), 1)
        self.assertEqual(settings_count_after, 1)
        self.assertEqual(user_rows_after[0][3], original_hash)

    def test_bootstrapped_admin_can_login_and_add_real_product_on_empty_production_db(self):
        env = self._base_env()
        self.assertEqual(self._run_cli(["db", "upgrade"], env).returncode, 0)
        self.assertEqual(self._run_cli(["bootstrap"], env).returncode, 0)

        script = """
import re
import app as ecommerce_app

client = ecommerce_app.app.test_client()
HTTPS_URL = "https://localhost"

# Empty storefront initially
home_before = client.get('/', base_url=HTTPS_URL)
assert home_before.status_code == 200
assert 'Our Catalogue is Coming Soon' in home_before.get_data(as_text=True)
with ecommerce_app.app.app_context():
    assert ecommerce_app.Product.query.count() == 0

# Login using bootstrapped admin credentials
login_get = client.get('/login', base_url=HTTPS_URL).get_data(as_text=True)
m = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', login_get)
csrf_login = m.group(1) if m else ''
login_post = client.post('/login', base_url=HTTPS_URL, headers={'Referer': f'{HTTPS_URL}/login'}, data={
    'csrf_token': csrf_login,
    'email': 'owner@zachify-prod.example',
    'password': 'InitialSecurePass!2026',
}, follow_redirects=False)
assert login_post.status_code == 302, f"Login failed: {login_post.status_code}"

# Add a real product manually through /admin/product/add
add_get = client.get('/admin/product/add', base_url=HTTPS_URL).get_data(as_text=True)
m2 = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', add_get)
csrf_add = m2.group(1) if m2 else ''
add_post = client.post('/admin/product/add', base_url=HTTPS_URL, headers={'Referer': f'{HTTPS_URL}/admin/product/add'}, data={
    'csrf_token': csrf_add,
    'name': 'Artisan Linen Tote',
    'category': 'accessories',
    'price': '899',
    'stock': '12',
    'image': 'https://example.com/tote.jpg',
    'description': 'Handwoven daily tote bag for production store.',
    'source_platform': 'Meesho',
    'source_price': '450',
    'is_active': '1',
}, follow_redirects=False)
assert add_post.status_code == 302, f"Add product failed: {add_post.status_code}"

with ecommerce_app.app.app_context():
    assert ecommerce_app.Product.query.count() == 1
    created = ecommerce_app.Product.query.first()
    assert created.name == 'Artisan Linen Tote'
    assert created.is_active is True

assert 'Artisan Linen Tote' in client.get('/', base_url=HTTPS_URL).get_data(as_text=True)
assert 'Artisan Linen Tote' in client.get('/products', base_url=HTTPS_URL).get_data(as_text=True)
print('PROD_ADMIN_ADD_OK')
"""
        run_res = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(run_res.returncode, 0, msg=f"stdout:\n{run_res.stdout}\nstderr:\n{run_res.stderr}")
        self.assertIn("PROD_ADMIN_ADD_OK", run_res.stdout)

    def test_local_dev_bootstrap_still_seeds_unless_explicitly_disabled(self):
        # Verify helper default rules without needing extra subprocesses for every combo
        with patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=False):
            os.environ.pop("RENDER", None)
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            self.assertTrue(ecommerce_app.should_seed_default_products())

            os.environ["SEED_DEFAULT_PRODUCTS"] = "0"
            self.assertFalse(ecommerce_app.should_seed_default_products())

            os.environ["FLASK_ENV"] = "production"
            os.environ.pop("SEED_DEFAULT_PRODUCTS", None)
            self.assertFalse(ecommerce_app.should_seed_default_products())

        # Also verify local dev CLI bootstrap seeds sample products on empty dev DB
        dev_db = os.path.join(self._temp_dir.name, "fresh_local_dev.db")
        env_dev = os.environ.copy()
        env_dev["DATABASE_URL"] = f"sqlite:///{dev_db}"
        env_dev["SECRET_KEY"] = "test-dev-secret"
        env_dev["FLASK_ENV"] = "development"
        env_dev.pop("RENDER", None)
        env_dev.pop("SEED_DEFAULT_PRODUCTS", None)

        self.assertEqual(self._run_cli(["db", "upgrade"], env_dev).returncode, 0)
        boot_dev = self._run_cli(["bootstrap"], env_dev)
        self.assertEqual(boot_dev.returncode, 0, msg=boot_dev.stderr)

        conn = sqlite3.connect(dev_db)
        try:
            dev_product_count = conn.execute("SELECT COUNT(*) FROM product").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(dev_product_count, 4)


if __name__ == "__main__":
    unittest.main()
