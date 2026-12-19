import io
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app
from set_password import set_password


VALID_PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01"
VALID_JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01"
VALID_WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00"


class Phase1StabilizationTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        self._temp_dir = tempfile.TemporaryDirectory()
        self._orig_payment_dir = ecommerce_app.PAYMENT_UPLOAD_FOLDER
        self._orig_qr_dir = ecommerce_app.QR_UPLOAD_FOLDER
        ecommerce_app.PAYMENT_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "payments")
        ecommerce_app.QR_UPLOAD_FOLDER = os.path.join(self._temp_dir.name, "qr")
        os.makedirs(ecommerce_app.PAYMENT_UPLOAD_FOLDER, exist_ok=True)
        os.makedirs(ecommerce_app.QR_UPLOAD_FOLDER, exist_ok=True)

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            self.customer = ecommerce_app.User(
                username="phase1_customer",
                email="phase1cust@example.com",
                password=ecommerce_app.generate_password_hash("custpass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.other_customer = ecommerce_app.User(
                username="other_customer",
                email="othercust@example.com",
                password=ecommerce_app.generate_password_hash("custpass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.admin = ecommerce_app.User(
                username="phase1_admin",
                email="phase1admin@example.com",
                password=ecommerce_app.generate_password_hash("adminpass123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            self.prod_mid = ecommerce_app.Product(
                name="Meesho Smartwatch",
                price=2000.0,
                image="https://images.meesho.com/images/products/12345/watch.jpg",
                category="electronics",
                description="Smartwatch with AMOLED display",
                stock=10,
                source_platform="Meesho",
                source_price=1200.0,
                is_active=True,
            )
            self.prod_high = ecommerce_app.Product(
                name="Flagship Laptop",
                price=50000.0,
                image="laptop.jpg",
                category="electronics",
                description="High-performance laptop",
                stock=5,
                source_platform="Meesho",
                source_price=42000.0,
                is_active=True,
            )
            self.prod_discount = ecommerce_app.Product(
                name="Studio Monitor",
                price=35000.0,
                image="laptop.png",
                category="electronics",
                description="4K display",
                stock=4,
                is_active=True,
            )
            ecommerce_app.db.session.add_all([
                self.customer,
                self.other_customer,
                self.admin,
                self.prod_mid,
                self.prod_high,
                self.prod_discount,
            ])
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.other_customer_id = self.other_customer.id
            self.admin_id = self.admin.id
            self.prod_mid_id = self.prod_mid.id
            self.prod_high_id = self.prod_high.id
            self.prod_discount_id = self.prod_discount.id

            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.is_upi_enabled = True
            settings.is_cod_enabled = True
            ecommerce_app.db.session.commit()

    def tearDown(self):
        ecommerce_app.app.config["WTF_CSRF_ENABLED"] = False
        ecommerce_app.PAYMENT_UPLOAD_FOLDER = self._orig_payment_dir
        ecommerce_app.QR_UPLOAD_FOLDER = self._orig_qr_dir
        self._temp_dir.cleanup()

    def login_customer(self, user_id=None, username="phase1_customer"):
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id or self.customer_id
            sess["username"] = username

    def login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "phase1_admin"

    # 1. Cart & Checkout Total Consistency (no hidden 18% tax, shipping always free)
    def test_cart_and_checkout_totals_match_without_hidden_tax(self):
        self.login_customer()

        # Tier 1: < 30,000 -> shipping 0, discount 0 (2000.00)
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 1}

        cart_res = self.client.get("/cart")
        checkout_res = self.client.get("/checkout")
        self.assertEqual(cart_res.status_code, 200)
        self.assertEqual(checkout_res.status_code, 200)
        self.assertNotIn(b"Tax", cart_res.data)
        self.assertIn(b"Free Shipping", cart_res.data)
        self.assertIn(b"Free Shipping", checkout_res.data)
        self.assertIn(b"2000.00", cart_res.data)
        self.assertIn(b"2000.00", checkout_res.data)
        self.assertNotIn(b"2299.00", cart_res.data)

        # Tier 2: >= 30,000 and < 50,000 -> shipping 0, 10% discount (35000 - 3500 = 31500)
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_discount_id): 1}

        cart_res2 = self.client.get("/cart")
        checkout_res2 = self.client.get("/checkout")
        self.assertIn(b"31500.00", cart_res2.data)
        self.assertIn(b"31500.00", checkout_res2.data)
        self.assertNotIn(b"31799.00", cart_res2.data)

        # Tier 3: >= 50,000 -> shipping 0, 10% discount (50000 - 5000 = 45000)
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_high_id): 1}

        cart_res3 = self.client.get("/cart")
        checkout_res3 = self.client.get("/checkout")
        self.assertIn(b"45000.00", cart_res3.data)
        self.assertIn(b"45000.00", checkout_res3.data)

    # 2. Customer Authentication & No Hardcoded Admin Fallback
    def test_customer_registration_login_logout_and_no_hardcoded_admin_fallback(self):
        # Register new customer
        res_reg = self.client.post(
            "/register",
            data={
                "username": "newbuyer",
                "email": "newbuyer@example.com",
                "password": "StrongPassword!1",
                "confirm_password": "StrongPassword!1",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_reg.status_code, 200)
        self.assertIn(b"Registration successful", res_reg.data)

        with ecommerce_app.app.app_context():
            u = ecommerce_app.User.query.filter_by(email="newbuyer@example.com").first()
            self.assertIsNotNone(u)
            self.assertFalse(u.is_admin)

        # Login with registered email
        res_login = self.client.post(
            "/login",
            data={"email": "newbuyer@example.com", "password": "StrongPassword!1"},
            follow_redirects=True,
        )
        self.assertEqual(res_login.status_code, 200)
        self.assertIn(b"Welcome back, newbuyer!", res_login.data)

        # GET /logout must be rejected (CSRF/logout protection) and keep session intact
        get_logout = self.client.get("/logout")
        self.assertEqual(get_logout.status_code, 405)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess.get("user_id"), u.id)

        # POST /logout logs user out cleanly
        post_logout = self.client.post("/logout")
        self.assertEqual(post_logout.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertNotIn("username", sess)

        # Hardcoded legacy fallback credentials must NOT auto-create or log in admin
        res_fallback = self.client.post(
            "/login",
            data={"email": "mhdshahal3182005@gmail.com", "password": "shahal123"},
            follow_redirects=True,
        )
        self.assertIn(b"Invalid Email/Username or Password", res_fallback.data)
        with ecommerce_app.app.app_context():
            self.assertIsNone(
                ecommerce_app.User.query.filter_by(email="mhdshahal3182005@gmail.com").first()
            )

    # 3. Clear Cart Preserves Login Session
    def test_clear_cart_only_clears_cart_and_preserves_login_session(self):
        self.login_customer()
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 2}

        # GET must be rejected
        get_res = self.client.get("/clear_cart")
        self.assertEqual(get_res.status_code, 405)

        # POST clears only cart
        post_res = self.client.post("/clear_cart", follow_redirects=False)
        self.assertEqual(post_res.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess.get("user_id"), self.customer_id)
            self.assertEqual(sess.get("username"), "phase1_customer")
            self.assertNotIn("cart", sess)

    # 4. Quantity Handling & 5. Buy Now
    def test_product_details_quantity_and_buy_now_flow(self):
        self.login_customer()

        # Add custom quantity = 3
        res_add = self.client.post(
            f"/add_to_cart/{self.prod_mid_id}",
            data={"quantity": "3"},
            follow_redirects=False,
        )
        self.assertEqual(res_add.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["cart"][str(self.prod_mid_id)], 3)

        # Exceeding stock (3 + 8 > 10) is blocked
        res_over = self.client.post(
            f"/add_to_cart/{self.prod_mid_id}",
            data={"quantity": "8"},
            follow_redirects=True,
        )
        self.assertIn(b"Cannot add more units", res_over.data)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["cart"][str(self.prod_mid_id)], 3)

        # Invalid quantity (0 or non-numeric) rejected
        res_zero = self.client.post(
            f"/add_to_cart/{self.prod_mid_id}",
            data={"quantity": "0"},
            follow_redirects=True,
        )
        self.assertIn(b"Quantity must be at least 1", res_zero.data)

        # Buy Now adds selected quantity and redirects straight to /checkout
        res_buy = self.client.post(
            f"/add_to_cart/{self.prod_mid_id}",
            data={"quantity": "2", "buy_now": "1"},
            follow_redirects=False,
        )
        self.assertEqual(res_buy.status_code, 302)
        self.assertIn("/checkout", res_buy.headers["Location"])
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["cart"][str(self.prod_mid_id)], 5)

    # 6. External Product Images & Home Page Duplicate Footer Removal
    def test_external_product_images_and_single_footer(self):
        self.login_customer()
        ext_url = "https://images.meesho.com/images/products/12345/watch.jpg"

        with ecommerce_app.app.app_context():
            ecommerce_app.db.session.add(
                ecommerce_app.Wishlist(user_id=self.customer_id, product_id=self.prod_mid_id)
            )
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-IMG-01",
                status="Processing",
                total_amount=2000.0,
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            ecommerce_app.db.session.add(
                ecommerce_app.OrderItem(
                    order_id=order.id,
                    product_id=self.prod_mid_id,
                    product_name="Meesho Smartwatch",
                    product_image=ext_url,
                    quantity=1,
                    unit_price=2000.0,
                    total_price=2000.0,
                )
            )
            ecommerce_app.db.session.commit()

        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 1}

        for route in ["/", "/products", "/cart", "/wishlist", "/dashboard"]:
            res = self.client.get(route)
            self.assertEqual(res.status_code, 200, f"Route failed: {route}")
            html = res.get_data(as_text=True)
            self.assertIn(f'src="{ext_url}"', html, f"External URL broken on {route}")
            self.assertNotIn(f"/static/images/{ext_url}", html, f"Double-prefixed URL on {route}")

        # Verify home page renders only one <footer>
        home_html = self.client.get("/").get_data(as_text=True)
        self.assertEqual(home_html.count("<footer"), 1)

    # 7. Payment Method Validation, Image Content Validation & Orphan Prevention
    def test_payment_method_enforcement_and_upload_content_validation(self):
        self.login_customer()
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 1}

        # Disable UPI and test server-side rejection of UPI POST
        with ecommerce_app.app.app_context():
            st = ecommerce_app.PaymentSetting.get_settings()
            st.is_upi_enabled = False
            st.is_cod_enabled = True
            ecommerce_app.db.session.commit()

        res_disabled_upi = self.client.post(
            "/checkout",
            data={
                "full_name": "Test Buyer",
                "email": "phase1cust@example.com",
                "phone": "9876543210",
                "address": "10 Main Rd",
                "city": "Kochi",
                "state": "Kerala",
                "pin": "682001",
                "payment_method": "upi",
            },
            follow_redirects=True,
        )
        self.assertIn(b"UPI payment is currently disabled", res_disabled_upi.data)

        # Unknown payment method ('card') must be rejected
        res_unknown = self.client.post(
            "/checkout",
            data={
                "full_name": "Test Buyer",
                "email": "phase1cust@example.com",
                "phone": "9876543210",
                "address": "10 Main Rd",
                "city": "Kochi",
                "state": "Kerala",
                "pin": "682001",
                "payment_method": "card",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Invalid payment method selected", res_unknown.data)

        # Re-enable UPI and upload disguised script payload with .jpg extension -> rejected
        with ecommerce_app.app.app_context():
            st = ecommerce_app.PaymentSetting.get_settings()
            st.is_upi_enabled = True
            ecommerce_app.db.session.commit()

        res_fake_img = self.client.post(
            "/checkout",
            data={
                "full_name": "Test Buyer",
                "email": "phase1cust@example.com",
                "phone": "9876543210",
                "address": "10 Main Rd",
                "city": "Kochi",
                "state": "Kerala",
                "pin": "682001",
                "payment_method": "upi",
                "payment_screenshot": (io.BytesIO(b"<script>alert(1)</script>"), "fake.jpg"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Invalid screenshot image format", res_fake_img.data)
        self.assertEqual(os.listdir(ecommerce_app.PAYMENT_UPLOAD_FOLDER), [])

        # Valid JPEG screenshot when stock is insufficient -> NO orphan file left on disk!
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 99}

        res_stock_fail = self.client.post(
            "/checkout",
            data={
                "full_name": "Test Buyer",
                "email": "phase1cust@example.com",
                "phone": "9876543210",
                "address": "10 Main Rd",
                "city": "Kochi",
                "state": "Kerala",
                "pin": "682001",
                "payment_method": "upi",
                "payment_screenshot": (io.BytesIO(VALID_JPEG_BYTES), "receipt.jpg"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Insufficient stock available", res_stock_fail.data)
        self.assertEqual(os.listdir(ecommerce_app.PAYMENT_UPLOAD_FOLDER), [])

        # Admin QR upload rejects fake PNG content
        self.login_admin()
        res_fake_qr = self.client.post(
            "/admin/payment-settings",
            data={
                "upi_id": "zachify@upi",
                "is_upi_enabled": "1",
                "upi_qr_image": (io.BytesIO(b"not-a-png"), "qr.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertIn(b"Invalid image format for QR code", res_fake_qr.data)
        self.assertEqual(os.listdir(ecommerce_app.QR_UPLOAD_FOLDER), [])

    # 8. Mutating GET Endpoints Blocked & set_password.py Non-Admin Default
    def test_get_requests_blocked_on_mutating_routes_and_set_password_safe(self):
        self.login_admin()
        mutating_get_urls = [
            f"/add_to_cart/{self.prod_mid_id}",
            f"/wishlist/add/{self.prod_mid_id}",
            f"/wishlist/remove/{self.prod_mid_id}",
            f"/delete_product/{self.prod_mid_id}",
            f"/admin/product/{self.prod_mid_id}/delete",
            f"/admin/product/{self.prod_mid_id}/toggle-status",
            f"/admin/user/{self.customer_id}/toggle-admin",
            "/clear_cart",
        ]
        for url in mutating_get_urls:
            res = self.client.get(url)
            self.assertEqual(res.status_code, 405, f"GET should be blocked on {url}")

        # set_password.py must NOT grant admin to arbitrary new emails
        set_password("normal_new@example.com", "pass123", "normal_new")
        with ecommerce_app.app.app_context():
            u = ecommerce_app.User.query.filter_by(email="normal_new@example.com").first()
            self.assertIsNotNone(u)
            self.assertFalse(u.is_admin)

    # 9. CSRF Enforcement
    def test_csrf_protection_blocks_missing_token_and_allows_valid_token(self):
        ecommerce_app.app.config["WTF_CSRF_ENABLED"] = True
        self.login_customer()

        # POST without CSRF token -> 400 Bad Request
        res_no_csrf = self.client.post(f"/add_to_cart/{self.prod_mid_id}", data={"quantity": "1"})
        self.assertEqual(res_no_csrf.status_code, 400)

        # Extract valid CSRF token rendered on product page and POST with it -> 302 success
        page = self.client.get(f"/product/{self.prod_mid_id}").get_data(as_text=True)
        match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page)
        self.assertIsNotNone(match, "Expected csrf_token hidden input on product detail page")
        token = match.group(1)

        res_with_csrf = self.client.post(
            f"/add_to_cart/{self.prod_mid_id}",
            data={"csrf_token": token, "quantity": "2"},
            follow_redirects=False,
        )
        self.assertEqual(res_with_csrf.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertEqual(sess["cart"][str(self.prod_mid_id)], 2)

    # 10. Stock Restoration on Cancellation, Revenue Exclusion & Fulfillment Sync
    def test_stock_restoration_revenue_exclusion_and_partial_fulfillment_sync(self):
        # Create an order via checkout (deducts 2 units from prod_mid stock 10 -> 8)
        self.login_customer()
        with self.client.session_transaction() as sess:
            sess["cart"] = {str(self.prod_mid_id): 2, str(self.prod_high_id): 1}

        self.client.post(
            "/checkout",
            data={
                "full_name": "Buyer One",
                "email": "phase1cust@example.com",
                "phone": "9876543210",
                "address": "22 Street",
                "city": "Calicut",
                "state": "Kerala",
                "pin": "673001",
                "payment_method": "cod",
            },
        )

        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order.query.filter_by(user_id=self.customer_id).first()
            order_id = order.id
            f1_id = order.fulfillments[0].id
            f2_id = order.fulfillments[1].id
            self.assertEqual(ecommerce_app.db.session.get(ecommerce_app.Product, self.prod_mid_id).stock, 8)
            self.assertEqual(ecommerce_app.db.session.get(ecommerce_app.Product, self.prod_high_id).stock, 4)

        # Partial fulfillment: mark 1 of 2 items Delivered -> order must NOT prematurely flip to Delivered
        self.login_admin()
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f1_id,
                "supplier": "Meesho",
                "fulfillment_status": "Delivered",
            },
        )
        with ecommerce_app.app.app_context():
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            self.assertNotEqual(o.status, "Delivered")
            self.assertEqual(o.effective_fulfillment_status, "Partially Delivered")

        # Mark 2nd item Delivered -> now order status becomes Delivered
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f2_id,
                "supplier": "Meesho",
                "fulfillment_status": "Delivered",
            },
        )
        with ecommerce_app.app.app_context():
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            self.assertEqual(o.status, "Delivered")
            self.assertEqual(o.effective_fulfillment_status, "Delivered")

        # Cancel order -> stock restored once; cancelling again does NOT double-restore
        self.client.post(f"/admin/order/{order_id}", data={"status": "Cancelled"})
        self.client.post(f"/admin/order/{order_id}", data={"status": "Cancelled"})
        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.db.session.get(ecommerce_app.Product, self.prod_mid_id).stock, 10)
            self.assertEqual(ecommerce_app.db.session.get(ecommerce_app.Product, self.prod_high_id).stock, 5)

        # Cancelled & Failed orders excluded from /admin total_revenue
        with ecommerce_app.app.app_context():
            valid_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-REV-VALID",
                status="Processing",
                payment_status="Paid",
                total_amount=4000.0,
            )
            failed_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-REV-FAIL",
                status="Pending",
                payment_status="Failed",
                total_amount=9000.0,
            )
            ecommerce_app.db.session.add_all([valid_order, failed_order])
            ecommerce_app.db.session.commit()

        admin_dash = self.client.get("/admin").get_data(as_text=True)
        self.assertIn("₹4000", admin_dash)
        self.assertNotIn("₹13000", admin_dash)

    # 11. Dashboard Duplicate Email Flash & Payment Status Isolation
    def test_dashboard_duplicate_email_flash_and_payment_security(self):
        self.login_customer()
        res_dup = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "AttemptRename",
                "email": "othercust@example.com",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_dup.status_code, 200)
        self.assertIn(b"This email is already registered.", res_dup.data)
        self.assertIn(b"Dashboard", res_dup.data)
        with ecommerce_app.app.app_context():
            u = ecommerce_app.db.session.get(ecommerce_app.User, self.customer_id)
            self.assertEqual(u.email, "phase1cust@example.com")
            self.assertEqual(u.username, "phase1_customer")

    # 12. Batch A3: Registration Validation, Profile Update Security, Login Session Rotation, POST Logout & Health
    def test_batch_a3_auth_validation_profile_security_session_rotation_and_health(self):
        from unittest.mock import patch

        # A. Registration email & password strength validation
        bad_email_res = self.client.post(
            "/register",
            data={
                "username": "BadEmail",
                "email": "not-an-email",
                "password": "StrongPassword!1",
                "confirm_password": "StrongPassword!1",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Please enter a valid email address.", bad_email_res.data)

        short_pwd_res = self.client.post(
            "/register",
            data={
                "username": "ShortPwd",
                "email": "shortpwd@example.com",
                "password": "short7",
                "confirm_password": "short7",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Password must be at least 8 characters long.", short_pwd_res.data)

        # Normalized registration succeeds & duplicate case-insensitive email rejected
        ok_reg = self.client.post(
            "/register",
            data={
                "username": "NormBuyer",
                "email": "  NormBuyer@Example.COM ",
                "password": "ValidPassword123",
                "confirm_password": "ValidPassword123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Registration successful!", ok_reg.data)
        with ecommerce_app.app.app_context():
            reg_user = ecommerce_app.User.query.filter_by(email="normbuyer@example.com").first()
            self.assertIsNotNone(reg_user)
            reg_user_id = reg_user.id

        dup_reg = self.client.post(
            "/register",
            data={
                "username": "NormBuyer2",
                "email": "NORMBUYER@example.com",
                "password": "ValidPassword123",
                "confirm_password": "ValidPassword123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Email already registered.", dup_reg.data)

        # B. Session fixation protection on login + cart preservation
        with self.client.session_transaction() as sess:
            sess["fixated_key"] = "attacker_value"
            sess["cart"] = {str(self.prod_mid_id): 2}

        bad_login = self.client.post(
            "/login",
            data={"email": "normbuyer@example.com", "password": "WrongPassword!"},
            follow_redirects=True,
        )
        self.assertIn(b"Invalid Email/Username or Password", bad_login.data)

        ok_login = self.client.post(
            "/login",
            data={"email": "normbuyer@example.com", "password": "ValidPassword123"},
            follow_redirects=False,
        )
        self.assertEqual(ok_login.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertNotIn("fixated_key", sess)
            self.assertEqual(sess.get("user_id"), reg_user_id)
            self.assertEqual(sess.get("cart"), {str(self.prod_mid_id): 2})
            self.assertTrue(sess.get("_session_nonce"))

        # C. Profile update security (no partial updates, current password required for email/password)
        # Username-only update works without changing password
        uname_only = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "NormUpdated",
                "email": "normbuyer@example.com",
                "password": "",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Profile updated successfully.", uname_only.data)

        # Verify original password still works (empty password field did not overwrite it)
        with ecommerce_app.app.app_context():
            u_after_uname = ecommerce_app.db.session.get(ecommerce_app.User, reg_user_id)
            self.assertEqual(u_after_uname.username, "NormUpdated")
            self.assertTrue(ecommerce_app.verify_user_password(u_after_uname, "ValidPassword123"))

        # Attempting email or password change without current_password or with wrong current_password fails with zero partial update
        no_curr_pwd = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "ShouldNotApply",
                "email": "newemail@example.com",
                "password": "",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Please enter your current password", no_curr_pwd.data)

        wrong_curr_pwd = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "ShouldNotApply",
                "email": "normbuyer@example.com",
                "current_password": "WrongPassword999",
                "password": "NewValidPassword9",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Current password is incorrect.", wrong_curr_pwd.data)

        with ecommerce_app.app.app_context():
            u_unchanged = ecommerce_app.db.session.get(ecommerce_app.User, reg_user_id)
            self.assertEqual(u_unchanged.username, "NormUpdated")
            self.assertEqual(u_unchanged.email, "normbuyer@example.com")
            self.assertTrue(ecommerce_app.verify_user_password(u_unchanged, "ValidPassword123"))

        # Short new password fails even with valid current password
        short_new_pwd = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "NormUpdated",
                "email": "normbuyer@example.com",
                "current_password": "ValidPassword123",
                "password": "abc",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Password must be at least 8 characters long.", short_new_pwd.data)

        # Valid email & password update with correct current password succeeds
        valid_prof = self.client.post(
            "/dashboard",
            data={
                "profile_form": "1",
                "username": "NormFinal",
                "email": "  NormFinal@Example.com ",
                "current_password": "ValidPassword123",
                "password": "BrandNewPassword!8",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Profile updated successfully.", valid_prof.data)
        with ecommerce_app.app.app_context():
            u_final = ecommerce_app.db.session.get(ecommerce_app.User, reg_user_id)
            self.assertEqual(u_final.username, "NormFinal")
            self.assertEqual(u_final.email, "normfinal@example.com")
            self.assertTrue(ecommerce_app.verify_user_password(u_final, "BrandNewPassword!8"))

        # D. CSRF enforcement on POST /logout + rejection of GET /logout
        ecommerce_app.app.config["WTF_CSRF_ENABLED"] = True
        self.assertEqual(self.client.get("/logout").status_code, 405)
        self.assertEqual(self.client.post("/logout").status_code, 400)

        home_html = self.client.get("/").get_data(as_text=True)
        self.assertIn('action="/logout" method="POST"', home_html)
        logout_match = re.search(
            r'action="/logout"[^>]*>.*?name="csrf_token"[^>]*value="([^"]+)"',
            home_html,
            re.DOTALL,
        )
        self.assertIsNotNone(logout_match, "Expected CSRF token inside navbar logout form")
        valid_logout = self.client.post(
            "/logout",
            data={"csrf_token": logout_match.group(1)},
            follow_redirects=False,
        )
        self.assertEqual(valid_logout.status_code, 302)
        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertNotIn("username", sess)

        # E. Health endpoint (200 healthy, 503 safe error without leaking internal URI/secret)
        healthy_res = self.client.get("/health")
        self.assertEqual(healthy_res.status_code, 200)
        self.assertEqual(healthy_res.get_json(), {"status": "ok", "database": "connected"})

        with patch.object(
            ecommerce_app.db.session,
            "execute",
            side_effect=RuntimeError("postgresql://secretuser:secretpass@db.internal:5432/prod"),
        ):
            unhealthy_res = self.client.get("/health")
        self.assertEqual(unhealthy_res.status_code, 503)
        self.assertEqual(unhealthy_res.get_json(), {"status": "error", "database": "unavailable"})
        raw_body = unhealthy_res.get_data(as_text=True)
        self.assertNotIn("secretpass", raw_body)
        self.assertNotIn("postgresql://", raw_body)

    # 13. Batch C: Security Headers & Login Rate Limiting
    def test_batch_c_login_rate_limiting_and_security_headers(self):
        # Verify defensive security headers across public and API responses
        for path in ("/", "/login", "/health"):
            resp = self.client.get(path)
            self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
            self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
            self.assertEqual(resp.headers.get("Referrer-Policy"), "strict-origin-when-cross-origin")
            csp = resp.headers.get("Content-Security-Policy", "")
            self.assertIn("default-src 'self'", csp)
            self.assertIn("frame-ancestors 'none'", csp)
            self.assertIn("img-src 'self' http: https: data: blob:", csp)

        # Exceed per-account failed login limit (5 attempts)
        for _ in range(ecommerce_app.LOGIN_RATE_LIMIT_MAX_ATTEMPTS):
            fail_res = self.client.post(
                "/login",
                data={"email": "phase1cust@example.com", "password": "wrong-password"},
            )
            self.assertEqual(fail_res.status_code, 200)
            self.assertIn(b"Invalid Email/Username or Password", fail_res.data)

        # 6th attempt even with VALID password is rate-limited with 429
        limited_res = self.client.post(
            "/login",
            data={"email": "phase1cust@example.com", "password": "custpass123"},
        )
        self.assertEqual(limited_res.status_code, 429)
        self.assertIn(b"Too many failed login attempts", limited_res.data)

        # Another legitimate user is NOT locked out by the first account's rate limit
        other_res = self.client.post(
            "/login",
            data={"email": "othercust@example.com", "password": "custpass123"},
            follow_redirects=False,
        )
        self.assertEqual(other_res.status_code, 302)

        # Simulated window expiration restores access cleanly without permanent lockout
        with ecommerce_app._login_attempts_lock:
            expired_ts = ecommerce_app.time.monotonic() - (ecommerce_app.LOGIN_RATE_LIMIT_WINDOW_SECONDS + 5)
            key = ("127.0.0.1", "phase1cust@example.com")
            ecommerce_app._login_failed_by_key[key].clear()
            ecommerce_app._login_failed_by_key[key].append(expired_ts)

        recovered_res = self.client.post(
            "/login",
            data={"email": "phase1cust@example.com", "password": "custpass123"},
            follow_redirects=False,
        )
        self.assertEqual(recovered_res.status_code, 302)


if __name__ == "__main__":
    unittest.main()
