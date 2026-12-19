import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01"
ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class Phase3DeploymentReadinessTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        self._temp_dir = tempfile.TemporaryDirectory()

        self._orig_payment_dir = ecommerce_app.PAYMENT_UPLOAD_FOLDER
        self._orig_legacy_payment_dir = ecommerce_app.LEGACY_PAYMENT_UPLOAD_FOLDER
        self._orig_qr_dir = ecommerce_app.QR_UPLOAD_FOLDER
        self._orig_product_dir = ecommerce_app.PRODUCT_UPLOAD_FOLDER

        ecommerce_app.PAYMENT_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "private_payments")
        ecommerce_app.LEGACY_PAYMENT_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "legacy_payments")
        ecommerce_app.QR_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "qr")
        ecommerce_app.PRODUCT_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "products")
        for folder in (
            ecommerce_app.PAYMENT_UPLOAD_FOLDER,
            ecommerce_app.LEGACY_PAYMENT_UPLOAD_FOLDER,
            ecommerce_app.QR_UPLOAD_FOLDER,
            ecommerce_app.PRODUCT_UPLOAD_FOLDER,
        ):
            os.makedirs(folder, exist_ok=True)

        self._saved_cloudinary_env = {
            key: os.environ.pop(key, None)
            for key in (
                "CLOUDINARY_URL",
                "CLOUDINARY_CLOUD_NAME",
                "CLOUDINARY_API_KEY",
                "CLOUDINARY_API_SECRET",
            )
        }

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            self.customer = ecommerce_app.User(
                username="phase3_buyer",
                email="phase3buyer@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.admin = ecommerce_app.User(
                username="phase3_admin",
                email="phase3admin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            self.product = ecommerce_app.Product(
                name="Deployment Hoodie",
                price=1499.0,
                image="shoe.jpg",
                category="fashion",
                description="Warm fleece hoodie",
                stock=10,
                is_active=True,
            )
            ecommerce_app.db.session.add_all([self.customer, self.admin, self.product])
            ecommerce_app.db.session.commit()

            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.is_upi_enabled = True
            settings.is_cod_enabled = True
            settings.upi_id = "zachify@upi"
            settings.upi_name = "Zachify Store"
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.admin_id = self.admin.id
            self.product_id = self.product.id

    def tearDown(self):
        ecommerce_app.app.config["WTF_CSRF_ENABLED"] = False
        ecommerce_app.PAYMENT_UPLOAD_FOLDER = self._orig_payment_dir
        ecommerce_app.LEGACY_PAYMENT_UPLOAD_FOLDER = self._orig_legacy_payment_dir
        ecommerce_app.QR_UPLOAD_FOLDER = self._orig_qr_dir
        ecommerce_app.PRODUCT_UPLOAD_FOLDER = self._orig_product_dir
        for key, val in self._saved_cloudinary_env.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val
        self._temp_dir.cleanup()

    def login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "phase3_admin"

    def login_customer(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "phase3_buyer"

    def test_database_url_normalization_for_postgres_and_sqlite(self):
        self.assertEqual(
            ecommerce_app.normalize_database_url("postgres://u:p@ep-cool.neon.tech/neondb?sslmode=require"),
            "postgresql+psycopg://u:p@ep-cool.neon.tech/neondb?sslmode=require",
        )
        self.assertEqual(
            ecommerce_app.normalize_database_url(
                "postgresql://u:p@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require"
            ),
            "postgresql+psycopg://u:p@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require",
        )
        self.assertEqual(
            ecommerce_app.normalize_database_url("postgresql+psycopg://u:p@host/db?sslmode=require"),
            "postgresql+psycopg://u:p@host/db?sslmode=require",
        )
        with patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=False):
            os.environ.pop("RENDER", None)
            self.assertEqual(ecommerce_app.normalize_database_url(None), "sqlite:///zachify.db")
            self.assertEqual(ecommerce_app.normalize_database_url(""), "sqlite:///zachify.db")
            self.assertEqual(ecommerce_app.normalize_database_url("   "), "sqlite:///zachify.db")
            self.assertEqual(ecommerce_app.normalize_database_url("sqlite:///custom.db"), "sqlite:///custom.db")

    def test_alembic_upgrade_creates_all_tables_and_preserves_data_safety(self):
        mig_db = os.path.join(self._temp_dir.name, "alembic_test.db")
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{mig_db}"
        env["SECRET_KEY"] = "test-alembic-secret"
        env["FLASK_ENV"] = "development"

        res = subprocess.run(
            [sys.executable, "-m", "flask", "--app", "app", "db", "upgrade"],
            cwd=ROOT_DIR,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, msg=f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}")

        conn = sqlite3.connect(mig_db)
        try:
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
            expected_tables = {
                "alembic_version",
                "user",
                "product",
                "wishlist",
                "review",
                "payment_setting",
                "order",
                "order_item",
                "order_fulfillment",
                "cart_item",
            }
            self.assertTrue(expected_tables.issubset(tables), f"Missing tables: {expected_tables - tables}")

            indexes = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()
            }
            self.assertIn("ix_order_fulfillment_order_id", indexes)
            self.assertIn("ix_order_fulfillment_order_item_id", indexes)
            self.assertIn("ix_cart_item_user_id", indexes)
            self.assertIn("ix_cart_item_product_id", indexes)

            alembic_ver = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            self.assertIsNotNone(alembic_ver)
            self.assertEqual(alembic_ver[0], "9b3e7c1d4a22")

            product_cols = {
                row[1].upper(): row[2].upper()
                for row in conn.execute("PRAGMA table_info('product')").fetchall()
            }
            self.assertEqual(product_cols["NAME"], "VARCHAR(500)")
            self.assertEqual(product_cols["SOURCE_PRODUCT_URL"], "TEXT")

            order_item_cols = {
                row[1].upper(): row[2].upper()
                for row in conn.execute("PRAGMA table_info('order_item')").fetchall()
            }
            self.assertEqual(order_item_cols["PRODUCT_NAME"], "VARCHAR(500)")

            fulfillment_cols = {
                row[1].upper(): row[2].upper()
                for row in conn.execute("PRAGMA table_info('order_fulfillment')").fetchall()
            }
            self.assertEqual(fulfillment_cols["PRODUCT_NAME"], "VARCHAR(500)")
            self.assertEqual(fulfillment_cols["SUPPLIER_PRODUCT_URL"], "TEXT")
        finally:
            conn.close()

    def test_migrate_sqlite_schema_skips_alembic_and_non_sqlite_engines(self):
        # Verify migrate_sqlite_schema safely becomes a no-op when alembic_version exists
        # or when dialect is postgresql (without touching data).
        with ecommerce_app.app.app_context():
            with patch.object(ecommerce_app.db.engine.dialect, "name", "postgresql"):
                ecommerce_app.migrate_sqlite_schema()

            # Simulate alembic_version existing in table list
            with patch("app.inspect") as mock_inspect:
                mock_inspect.return_value.get_table_names.return_value = ["user", "alembic_version"]
                ecommerce_app.migrate_sqlite_schema()
                # When skipping, get_columns should never be called
                mock_inspect.return_value.get_columns.assert_not_called()

    def test_local_uploads_and_private_payment_screenshot_serving(self):
        self.login_admin()

        # 1. Local product upload
        resp = self.client.post(
            "/admin/product/add",
            data={
                "name": "Local Canvas Bag",
                "price": "799",
                "category": "accessories",
                "description": "Durable local canvas tote bag",
                "stock": "5",
                "image": "",
                "product_image_file": (io.BytesIO(VALID_PNG_BYTES), "bag.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

        with ecommerce_app.app.app_context():
            prod = ecommerce_app.Product.query.filter_by(name="Local Canvas Bag").first()
            self.assertIsNotNone(prod)
            self.assertTrue(prod.image.startswith("products/"))
            local_prod_path = os.path.join(ecommerce_app.PRODUCT_UPLOAD_FOLDER, os.path.basename(prod.image))
            self.assertTrue(os.path.exists(local_prod_path))
            with ecommerce_app.app.test_request_context():
                self.assertTrue(ecommerce_app.product_image_url(prod.image).startswith("/static/images/products/"))

        # 2. Local QR upload
        resp = self.client.post(
            "/admin/payment-settings",
            data={
                "is_upi_enabled": "on",
                "is_cod_enabled": "on",
                "upi_id": "zachify@upi",
                "upi_name": "Zachify Store",
                "upi_qr_image": (io.BytesIO(VALID_PNG_BYTES), "store_qr.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)
        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            self.assertTrue(settings.upi_qr_image.startswith("upi_qr_"))
            self.assertTrue(os.path.exists(os.path.join(ecommerce_app.QR_UPLOAD_FOLDER, settings.upi_qr_image)))
            with ecommerce_app.app.test_request_context():
                self.assertTrue(ecommerce_app.qr_image_url(settings.upi_qr_image).startswith("/static/uploads/qr/"))

        # 3. Local private payment screenshot during UPI checkout
        self.login_customer()
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.product_id): 1}

        resp = self.client.post(
            "/checkout",
            data={
                "full_name": "Local Buyer",
                "email": "phase3buyer@example.com",
                "phone": "9876543210",
                "address": "101 MG Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin": "560001",
                "payment_method": "upi",
                "payment_reference": "UTR1234567890",
                "payment_screenshot": (io.BytesIO(VALID_JPEG_BYTES), "proof.jpg"),
            },
            content_type="multipart/form-data",
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 302)

        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order.query.order_by(ecommerce_app.Order.id.desc()).first()
            self.assertIsNotNone(order)
            self.assertTrue(order.payment_screenshot.startswith("pay_scr_"))
            self.assertTrue(
                os.path.exists(os.path.join(ecommerce_app.PAYMENT_UPLOAD_FOLDER, order.payment_screenshot))
            )
            order_id = order.id
            screenshot_name = order.payment_screenshot

        # Customer who placed the order MUST NOT access admin payment screenshot route
        forbidden = self.client.get(f"/admin/order/{order_id}/payment-screenshot")
        self.assertEqual(forbidden.status_code, 403)

        # Direct static path to /static/uploads/payments/... MUST be blocked (403)
        static_block = self.client.get(f"/static/uploads/payments/{screenshot_name}")
        self.assertEqual(static_block.status_code, 403)

        # Admin CAN view screenshot via protected route with private cache headers
        self.login_admin()
        allowed = self.client.get(f"/admin/order/{order_id}/payment-screenshot")
        self.assertEqual(allowed.status_code, 200)
        self.assertIn("no-store", allowed.headers.get("Cache-Control", ""))
        self.assertEqual(allowed.data, VALID_JPEG_BYTES)
        allowed.close()

    def test_cloudinary_uploads_and_private_signed_screenshot_access(self):
        os.environ["CLOUDINARY_CLOUD_NAME"] = "demo_cloud"
        os.environ["CLOUDINARY_API_KEY"] = "demo_key"
        os.environ["CLOUDINARY_API_SECRET"] = "demo_secret"

        upload_calls = []

        def fake_upload(file_obj, **kwargs):
            upload_calls.append(kwargs)
            folder = kwargs.get("folder", "")
            if kwargs.get("type") == "private":
                return {
                    "public_id": f"{folder}/pay_mock_123",
                    "format": "jpg",
                    "secure_url": "https://res.cloudinary.com/demo_cloud/image/private/pay_mock_123.jpg",
                }
            return {
                "public_id": f"{folder}/asset_mock",
                "format": "png",
                "secure_url": f"https://res.cloudinary.com/demo_cloud/image/upload/{folder}/asset_mock.png",
            }

        with (
            patch("cloudinary.uploader.upload", side_effect=fake_upload),
            patch("cloudinary.uploader.destroy") as mock_destroy,
            patch(
                "cloudinary.utils.private_download_url",
                return_value="https://res.cloudinary.com/demo_cloud/image/private/signed?token=abc",
            ) as mock_signed_url,
        ):
            # 1. Admin uploads product image & QR image -> stored as Cloudinary https URLs
            self.login_admin()
            resp_add = self.client.post(
                "/admin/product/add",
                data={
                    "name": "Cloud Tee",
                    "price": "599",
                    "category": "fashion",
                    "description": "Soft cotton tee",
                    "stock": "8",
                    "image": "",
                    "product_image_file": (io.BytesIO(VALID_PNG_BYTES), "tee.png"),
                },
                content_type="multipart/form-data",
                follow_redirects=False,
            )
            self.assertEqual(resp_add.status_code, 302)
            self.client.post(
                "/admin/payment-settings",
                data={
                    "is_upi_enabled": "on",
                    "is_cod_enabled": "on",
                    "upi_id": "zachify@upi",
                    "upi_name": "Zachify",
                    "upi_qr_image": (io.BytesIO(VALID_PNG_BYTES), "qr.png"),
                },
                content_type="multipart/form-data",
            )

            with ecommerce_app.app.app_context():
                cloud_prod = ecommerce_app.Product.query.filter_by(name="Cloud Tee").first()
                self.assertIsNotNone(cloud_prod)
                self.assertTrue(cloud_prod.image.startswith("https://res.cloudinary.com/"))
                self.assertEqual(ecommerce_app.product_image_url(cloud_prod.image), cloud_prod.image)

                settings = ecommerce_app.PaymentSetting.get_settings()
                self.assertTrue(settings.upi_qr_image.startswith("https://res.cloudinary.com/"))
                self.assertEqual(ecommerce_app.qr_image_url(settings.upi_qr_image), settings.upi_qr_image)

            # 2. Customer uploads UPI screenshot -> stored privately as cld_private:...
            self.login_customer()
            with self.client.session_transaction() as sess:
                sess["cart"] = {str(self.product_id): 1}

            resp = self.client.post(
                "/checkout",
                data={
                    "full_name": "Cloud Buyer",
                    "email": "phase3buyer@example.com",
                    "phone": "9876543210",
                    "address": "22 Cloud Ave",
                    "city": "Pune",
                    "state": "MH",
                    "pin": "411001",
                    "payment_method": "upi",
                    "payment_reference": "UTR9988776655",
                    "payment_screenshot": (io.BytesIO(VALID_JPEG_BYTES), "cloud_pay.jpg"),
                },
                content_type="multipart/form-data",
                follow_redirects=False,
            )
            self.assertEqual(resp.status_code, 302)

            payment_calls = [c for c in upload_calls if c.get("type") == "private"]
            self.assertEqual(len(payment_calls), 1)
            self.assertEqual(payment_calls[0]["folder"], "zachify/payments")

            with ecommerce_app.app.app_context():
                order = ecommerce_app.Order.query.order_by(ecommerce_app.Order.id.desc()).first()
                self.assertTrue(order.payment_screenshot.startswith("cld_private:"))
                order_id = order.id

            # Customer and guest cannot fetch private screenshot URL
            self.assertEqual(self.client.get(f"/admin/order/{order_id}/payment-screenshot").status_code, 403)
            with self.client.session_transaction() as sess:
                sess.clear()
            guest_resp = self.client.get(f"/admin/order/{order_id}/payment-screenshot")
            self.assertEqual(guest_resp.status_code, 302)
            self.assertIn("/login", guest_resp.location)

            # Admin receives redirect to short-lived signed URL + no-store Cache-Control
            self.login_admin()
            admin_resp = self.client.get(f"/admin/order/{order_id}/payment-screenshot")
            self.assertEqual(admin_resp.status_code, 302)
            self.assertEqual(
                admin_resp.location,
                "https://res.cloudinary.com/demo_cloud/image/private/signed?token=abc",
            )
            self.assertIn("no-store", admin_resp.headers.get("Cache-Control", ""))
            mock_signed_url.assert_called_once()

            # 3. Verify delete_uploaded_asset cleans up cld_private assets with type="private"
            ecommerce_app.delete_uploaded_asset("cld_private:zachify/payments/pay_mock_123.jpg", "payment")
            mock_destroy.assert_called_with(
                "zachify/payments/pay_mock_123",
                resource_type="image",
                type="private",
            )

    def test_production_env_requires_secret_key_and_enables_proxy_and_secure_cookies(self):
        env_no_secret = os.environ.copy()
        env_no_secret["FLASK_ENV"] = "production"
        env_no_secret["SECRET_KEY"] = ""
        env_no_secret.pop("RENDER", None)
        fail_res = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=ROOT_DIR,
            env=env_no_secret,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(fail_res.returncode, 0)
        self.assertIn("SECRET_KEY environment variable must be set in production.", fail_res.stderr)

        prod_db = os.path.join(self._temp_dir.name, "prod_check.db")
        env_valid_prod = os.environ.copy()
        env_valid_prod["RENDER"] = "true"
        env_valid_prod["SECRET_KEY"] = "test-prod-secret-value-123"
        env_valid_prod["DATABASE_URL"] = "postgresql://user:pass@localhost:5432/zachify_test?sslmode=require&connect_timeout=1"
        env_valid_prod["CLOUDINARY_URL"] = "cloudinary://testkey:testsecret@testcloud"
        ok_res = subprocess.run(
            [
                sys.executable,
                "-c",
                (
                    "import app; "
                    "from werkzeug.middleware.proxy_fix import ProxyFix; "
                    "assert isinstance(app.app.wsgi_app, ProxyFix); "
                    "assert app.app.config['SQLALCHEMY_DATABASE_URI'].startswith('postgresql+psycopg://'); "
                    "assert app.app.config['SESSION_COOKIE_SECURE'] is True; "
                    "assert app.app.config['SESSION_COOKIE_HTTPONLY'] is True; "
                    "assert app.app.config['PREFERRED_URL_SCHEME'] == 'https'; "
                    "print('PROD_CONFIG_OK')"
                ),
            ],
            cwd=ROOT_DIR,
            env=env_valid_prod,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(ok_res.returncode, 0, msg=f"stderr:\n{ok_res.stderr}")
        self.assertIn("PROD_CONFIG_OK", ok_res.stdout)

    def test_production_env_requires_database_url_while_dev_uses_sqlite(self):
        # 1. Production with missing DATABASE_URL fails fast at import
        env_missing_db = os.environ.copy()
        env_missing_db["FLASK_ENV"] = "production"
        env_missing_db["SECRET_KEY"] = "test-prod-secret-value-123"
        env_missing_db["CLOUDINARY_URL"] = "cloudinary://testkey:testsecret@testcloud"
        env_missing_db.pop("RENDER", None)
        env_missing_db.pop("DATABASE_URL", None)
        missing_res = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=ROOT_DIR,
            env=env_missing_db,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(missing_res.returncode, 0)
        self.assertIn("DATABASE_URL environment variable must be configured in production.", missing_res.stderr)

        # 2. Production (via RENDER=true) with blank/whitespace DATABASE_URL fails fast
        env_blank_db = os.environ.copy()
        env_blank_db["RENDER"] = "true"
        env_blank_db["SECRET_KEY"] = "test-prod-secret-value-123"
        env_blank_db["CLOUDINARY_URL"] = "cloudinary://testkey:testsecret@testcloud"
        env_blank_db["DATABASE_URL"] = "   "
        blank_res = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=ROOT_DIR,
            env=env_blank_db,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(blank_res.returncode, 0)
        self.assertIn("DATABASE_URL environment variable must be configured in production.", blank_res.stderr)

        # 3. Production rejects SQLite and MySQL URLs without leaking credentials
        for bad_url in (
            "sqlite:///instance/zachify.db",
            "mysql://dbuser:TopSecretPass!99@db.internal:3306/zachify",
        ):
            env_bad_db = env_missing_db.copy()
            env_bad_db["DATABASE_URL"] = bad_url
            bad_res = subprocess.run(
                [sys.executable, "-c", "import app"],
                cwd=ROOT_DIR,
                env=env_bad_db,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(bad_res.returncode, 0)
            self.assertIn("Production DATABASE_URL must use a PostgreSQL connection scheme", bad_res.stderr)
            self.assertNotIn("TopSecretPass!99", bad_res.stderr)

        # 4. Direct helper checks in production normalize Postgres schemes and preserve SSL params
        with patch.dict(os.environ, {"FLASK_ENV": "production"}, clear=False):
            with self.assertRaises(RuntimeError) as ctx:
                ecommerce_app.normalize_database_url("")
            self.assertIn("DATABASE_URL", str(ctx.exception))
            with self.assertRaises(RuntimeError):
                ecommerce_app.normalize_database_url("sqlite:///local.db")
            with self.assertRaises(RuntimeError) as mysql_ctx:
                ecommerce_app.normalize_database_url("mysql://user:HiddenSecret@host/db")
            self.assertNotIn("HiddenSecret", str(mysql_ctx.exception))
            self.assertEqual(
                ecommerce_app.normalize_database_url(
                    "postgres://u:p@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require"
                ),
                "postgresql+psycopg://u:p@ep-cool.neon.tech/neondb?sslmode=require&channel_binding=require",
            )

        # 5. Local development without DATABASE_URL still resolves to SQLite fallback
        with patch.dict(os.environ, {"FLASK_ENV": "development"}, clear=False):
            os.environ.pop("RENDER", None)
            self.assertEqual(ecommerce_app.normalize_database_url(None), "sqlite:///zachify.db")
            self.assertEqual(ecommerce_app.normalize_database_url("sqlite:///custom.db"), "sqlite:///custom.db")

    def test_cloudinary_config_and_production_requirement(self):
        # 1. CLOUDINARY_URL configuration succeeds and malformed URL is rejected
        with patch.dict(os.environ, {"CLOUDINARY_URL": "cloudinary://apiKey1:apiSecret1@cloudOne"}, clear=False):
            for k in ("CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"):
                os.environ.pop(k, None)
            self.assertTrue(ecommerce_app.is_cloudinary_configured())
            cld = ecommerce_app._configure_cloudinary()
            self.assertEqual(cld.config().cloud_name, "cloudOne")
            self.assertEqual(cld.config().api_key, "apiKey1")

        with patch.dict(os.environ, {"CLOUDINARY_URL": "not-a-valid-url"}, clear=False):
            self.assertFalse(ecommerce_app.is_cloudinary_configured())

        # 2. Individual CLOUDINARY_* credentials succeed without CLOUDINARY_URL
        with patch.dict(
            os.environ,
            {
                "CLOUDINARY_CLOUD_NAME": "cloudTwo",
                "CLOUDINARY_API_KEY": "apiKey2",
                "CLOUDINARY_API_SECRET": "apiSecret2",
            },
            clear=False,
        ):
            os.environ.pop("CLOUDINARY_URL", None)
            self.assertTrue(ecommerce_app.is_cloudinary_configured())
            cld2 = ecommerce_app._configure_cloudinary()
            self.assertEqual(cld2.config().cloud_name, "cloudTwo")
            self.assertEqual(cld2.config().api_key, "apiKey2")

        # 3. Missing Cloudinary in production fails clearly (both startup import and upload_image_asset)
        env_no_cld = os.environ.copy()
        env_no_cld["FLASK_ENV"] = "production"
        env_no_cld["SECRET_KEY"] = "test-prod-secret-value-123"
        env_no_cld["DATABASE_URL"] = "postgresql://user:pass@localhost:5432/zachify_test?sslmode=require&connect_timeout=1"
        for k in ("CLOUDINARY_URL", "CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET", "RENDER"):
            env_no_cld.pop(k, None)

        cld_fail_res = subprocess.run(
            [sys.executable, "-c", "import app"],
            cwd=ROOT_DIR,
            env=env_no_cld,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(cld_fail_res.returncode, 0)
        self.assertIn("Cloudinary configuration is required in production.", cld_fail_res.stderr)

        with patch.dict(os.environ, {"FLASK_ENV": "production"}, clear=False):
            for k in ("CLOUDINARY_URL", "CLOUDINARY_CLOUD_NAME", "CLOUDINARY_API_KEY", "CLOUDINARY_API_SECRET"):
                os.environ.pop(k, None)
            from werkzeug.datastructures import FileStorage
            dummy_file = FileStorage(stream=io.BytesIO(VALID_PNG_BYTES), filename="test.png")
            with self.assertRaises(RuntimeError) as cld_ctx:
                ecommerce_app.upload_image_asset(dummy_file, "product")
            self.assertIn("Cloudinary configuration is required in production.", str(cld_ctx.exception))

    def test_deployment_artifacts_and_gitignore_present(self):
        for fname in ("requirements.txt", "Procfile", ".env.example", ".gitignore", "README.md", ".python-version"):
            self.assertTrue(os.path.exists(os.path.join(ROOT_DIR, fname)), f"Missing {fname}")

        with open(os.path.join(ROOT_DIR, ".python-version"), "r", encoding="utf-8") as fh:
            self.assertEqual(fh.read().strip(), "3.12.8")

        with open(os.path.join(ROOT_DIR, "requirements.txt"), "r", encoding="utf-8") as fh:
            reqs = fh.read()
        for pkg in ("gunicorn", "psycopg[binary]", "Flask-Migrate", "cloudinary", "python-dotenv", "Flask-WTF"):
            self.assertIn(pkg, reqs)

        with open(os.path.join(ROOT_DIR, "Procfile"), "r", encoding="utf-8") as fh:
            proc = fh.read()
        self.assertIn("gunicorn app:app", proc)

        with open(os.path.join(ROOT_DIR, ".gitignore"), "r", encoding="utf-8") as fh:
            gi = fh.read()
        for pattern in (".env", "*.db", "instance/", "venv/", "static/uploads/payments/"):
            self.assertIn(pattern, gi)


if __name__ == "__main__":
    unittest.main()
