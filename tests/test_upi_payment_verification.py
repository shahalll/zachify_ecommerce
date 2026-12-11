import io
import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class UpiPaymentVerificationTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            # Create Users
            self.customer1 = ecommerce_app.User(
                username="customer1",
                email="cust1@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
            )
            self.customer2 = ecommerce_app.User(
                username="customer2",
                email="cust2@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
            )
            self.admin = ecommerce_app.User(
                username="adminuser",
                email="admin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
            )

            # Create Products
            self.product = ecommerce_app.Product(
                name="Wireless Headphones",
                price=1999.0,
                image="headphone.jpg",
                category="electronics",
                description="Bluetooth wireless headphones",
                stock=10,
                is_active=True,
            )

            ecommerce_app.db.session.add_all([self.customer1, self.customer2, self.admin, self.product])
            ecommerce_app.db.session.commit()

            self.c1_id = self.customer1.id
            self.c2_id = self.customer2.id
            self.admin_id = self.admin.id
            self.prod_id = self.product.id

            # Initialize Payment Settings
            self.settings = ecommerce_app.PaymentSetting.get_settings()
            self.settings.upi_id = "teststore@upi"
            self.settings.is_upi_enabled = True
            self.settings.is_cod_enabled = True
            ecommerce_app.db.session.commit()

    def test_upi_settings_get_and_post_by_admin(self):
        """Admin can access and update UPI configuration settings and upload QR image."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "adminuser"

            # GET Settings page
            res = client.get("/admin/payment-settings")
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"UPI Payment Configuration", res.data)
            self.assertIn(b"teststore@upi", res.data)

            # POST update settings with valid PNG header QR image
            fake_qr_data = io.BytesIO(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-qr-image-content")
            res_post = client.post(
                "/admin/payment-settings",
                data={
                    "upi_id": "merchant.zachify@okhdfcbank",
                    "upi_instructions": "1. Scan QR and Pay exact amount.\n2. Submit screenshot.",
                    "is_upi_enabled": "1",
                    "is_cod_enabled": "1",
                    "upi_qr_image": (fake_qr_data, "store_qr.png"),
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )
            self.assertEqual(res_post.status_code, 200)
            self.assertIn(b"UPI Payment settings updated successfully", res_post.data)

            # Verify database persistence
            with ecommerce_app.app.app_context():
                updated_settings = ecommerce_app.PaymentSetting.get_settings()
                self.assertEqual(updated_settings.upi_id, "merchant.zachify@okhdfcbank")
                self.assertTrue(updated_settings.is_upi_enabled)
                self.assertTrue(updated_settings.upi_qr_image.endswith(".png"))

    def test_guest_and_customer_denied_admin_payment_settings(self):
        """Guests are redirected to login and non-admin customers receive 403 on payment settings."""
        # Guest
        res_guest = self.client.get("/admin/payment-settings")
        self.assertEqual(res_guest.status_code, 302)
        self.assertIn("/login", res_guest.headers["Location"])

        # Customer (non-admin)
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"

            res_customer = client.get("/admin/payment-settings")
            self.assertEqual(res_customer.status_code, 403)

    def test_upi_option_visibility_toggled_by_settings(self):
        """Checkout shows UPI when enabled and hides UPI when disabled."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"
                session["cart"] = {str(self.prod_id): 1}

            # 1. Enabled
            res_enabled = client.get("/checkout")
            self.assertEqual(res_enabled.status_code, 200)
            self.assertIn(b"Pay via UPI", res_enabled.data)
            self.assertIn(b"teststore@upi", res_enabled.data)

            # 2. Disabled
            with ecommerce_app.app.app_context():
                settings = ecommerce_app.PaymentSetting.get_settings()
                settings.is_upi_enabled = False
                ecommerce_app.db.session.commit()

            res_disabled = client.get("/checkout")
            self.assertEqual(res_disabled.status_code, 200)
            self.assertNotIn(b"Pay via UPI", res_disabled.data)

    def test_create_upi_order_with_screenshot_and_utr_starts_as_verification_required(self):
        """UPI order with screenshot and UTR is saved with status 'Verification Required', not 'Paid'."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"
                session["cart"] = {str(self.prod_id): 1}

            fake_screenshot = io.BytesIO(b"\xff\xd8\xff\xe0\x00\x10JFIFfake-payment-screenshot-data")
            res = client.post(
                "/checkout",
                data={
                    "full_name": "Aarav Sharma",
                    "email": "cust1@example.com",
                    "phone": "9876543210",
                    "address": "42 Marine Drive",
                    "city": "Mumbai",
                    "state": "Maharashtra",
                    "pin": "400001",
                    "payment_method": "upi",
                    "payment_reference": "UPI987654321012",
                    "payment_screenshot": (fake_screenshot, "screenshot.jpg"),
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Order Placed Successfully", res.data)
            self.assertIn(b"Payment Verification", res.data)

            # Verify in database
            with ecommerce_app.app.app_context():
                order = ecommerce_app.Order.query.filter_by(user_id=self.c1_id).first()
                self.assertIsNotNone(order)
                self.assertEqual(order.payment_method, "UPI")
                self.assertEqual(order.payment_status, "Verification Required")
                self.assertEqual(order.payment_reference, "UPI987654321012")
                self.assertIsNotNone(order.payment_screenshot)
                self.assertTrue(order.payment_screenshot.endswith(".jpg"))
                self.assertIsNone(order.payment_verified_at)

    def test_invalid_screenshot_file_type_is_rejected(self):
        """Uploading an invalid file extension (e.g. .exe, .py) is rejected and no order created."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"
                session["cart"] = {str(self.prod_id): 1}

            fake_malicious_file = io.BytesIO(b"malicious-script-content")
            res = client.post(
                "/checkout",
                data={
                    "full_name": "Aarav Sharma",
                    "email": "cust1@example.com",
                    "phone": "9876543210",
                    "address": "42 Marine Drive",
                    "city": "Mumbai",
                    "state": "Maharashtra",
                    "pin": "400001",
                    "payment_method": "upi",
                    "payment_reference": "UTR123",
                    "payment_screenshot": (fake_malicious_file, "exploit.exe"),
                },
                content_type="multipart/form-data",
                follow_redirects=True,
            )
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Invalid screenshot image format", res.data)

            with ecommerce_app.app.app_context():
                order_count = ecommerce_app.Order.query.count()
                self.assertEqual(order_count, 0)

    def test_admin_manual_payment_verification_confirm_and_reject(self):
        """Admin can view payment details, manually confirm payment -> 'Paid', or reject payment -> 'Failed'."""
        # 1. Create a test UPI order
        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order(
                user_id=self.c1_id,
                order_number="ZACH-TEST101",
                total_amount=1999.0,
                status="Pending",
                shipping_full_name="Aarav Sharma",
                shipping_email="cust1@example.com",
                shipping_phone="9876543210",
                shipping_address="42 Marine Drive",
                shipping_city="Mumbai",
                shipping_state="Maharashtra",
                shipping_pin="400001",
                payment_method="UPI",
                payment_status="Verification Required",
                payment_reference="423456789012",
                payment_screenshot="pay_scr_sample.jpg",
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.commit()
            order_id = order.id

        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "adminuser"

            # View admin order details
            res = client.get(f"/admin/order/{order_id}")
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Payment &amp; Verification", res.data)
            self.assertIn(b"423456789012", res.data)
            self.assertIn(b"Verification Required", res.data)
            self.assertIn(b"Confirm Payment", res.data)

            # Confirm payment
            res_confirm = client.post(
                f"/admin/order/{order_id}/verify-payment",
                data={"action": "confirm", "admin_notes": "Verified in HDFC Bank UPI app"},
                follow_redirects=True,
            )
            self.assertEqual(res_confirm.status_code, 200)
            self.assertIn(b"verified and confirmed as", res_confirm.data)

            # Verify in DB
            with ecommerce_app.app.app_context():
                verified_order = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
                self.assertEqual(verified_order.payment_status, "Paid")
                self.assertIsNotNone(verified_order.payment_verified_at)
                self.assertEqual(verified_order.payment_notes, "Verified in HDFC Bank UPI app")

            # Reject payment
            res_reject = client.post(
                f"/admin/order/{order_id}/verify-payment",
                data={"action": "reject", "admin_notes": "Amount mismatch"},
                follow_redirects=True,
            )
            self.assertEqual(res_reject.status_code, 200)
            self.assertIn(b"marked as &#39;Failed&#39;", res_reject.data)

            with ecommerce_app.app.app_context():
                failed_order = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
                self.assertEqual(failed_order.payment_status, "Failed")

    def test_customer_cannot_verify_payment_or_tamper_paid_status(self):
        """Normal customers cannot trigger verify-payment endpoint or inject payment_status='Paid'."""
        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order(
                user_id=self.c1_id,
                order_number="ZACH-TEST102",
                total_amount=1999.0,
                status="Pending",
                payment_method="UPI",
                payment_status="Verification Required",
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.commit()
            order_id = order.id

        # Customer tries to call admin verify-payment
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"

            res = client.post(
                f"/admin/order/{order_id}/verify-payment",
                data={"action": "confirm"},
            )
            self.assertEqual(res.status_code, 403)

            # Verify DB unchanged
            with ecommerce_app.app.app_context():
                check_order = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
                self.assertEqual(check_order.payment_status, "Verification Required")

    def test_customer_can_view_own_payment_status_and_cannot_view_others(self):
        """Customer sees their own payment status; customer 2 receives 404 when accessing customer 1's order."""
        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order(
                user_id=self.c1_id,
                order_number="ZACH-TEST103",
                total_amount=1999.0,
                status="Pending",
                payment_method="UPI",
                payment_status="Paid",
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.commit()
            order_id = order.id

        # Customer 1 view
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c1_id
                session["username"] = "customer1"

            res1 = client.get(f"/order_details/{order_id}")
            self.assertEqual(res1.status_code, 200)
            self.assertIn(b"Paid", res1.data)

        # Customer 2 view (forbidden/404)
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.c2_id
                session["username"] = "customer2"

            res2 = client.get(f"/order_details/{order_id}")
            self.assertEqual(res2.status_code, 404)

    def test_admin_can_save_and_normalize_whatsapp_number(self):
        """Admin can save, normalize, edit, and clear WhatsApp Business Number."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "adminuser"

            # 1. View settings page and confirm input exists
            res_get = client.get("/admin/payment-settings")
            self.assertEqual(res_get.status_code, 200)
            self.assertIn(b"WhatsApp Business Number", res_get.data)
            self.assertIn(b"Used for WhatsApp contact and ordering buttons on the Zachify website.", res_get.data)

            # 2. Save 10-digit Indian number: 9876543210 -> +91 9876543210
            res_post1 = client.post(
                "/admin/payment-settings",
                data={
                    "upi_id": "teststore@upi",
                    "whatsapp_number": "9876543210",
                    "is_upi_enabled": "1",
                    "is_cod_enabled": "1",
                },
                follow_redirects=True,
            )
            self.assertEqual(res_post1.status_code, 200)

            with ecommerce_app.app.app_context():
                st = ecommerce_app.PaymentSetting.get_settings()
                self.assertEqual(st.whatsapp_number, "+91 9876543210")
                self.assertEqual(st.whatsapp_digits, "919876543210")

            # 3. Save formatted number with +91: +91 9123456789 -> +91 9123456789
            res_post2 = client.post(
                "/admin/payment-settings",
                data={
                    "upi_id": "teststore@upi",
                    "whatsapp_number": "+91 9123456789",
                    "is_upi_enabled": "1",
                    "is_cod_enabled": "1",
                },
                follow_redirects=True,
            )
            self.assertEqual(res_post2.status_code, 200)

            with ecommerce_app.app.app_context():
                st = ecommerce_app.PaymentSetting.get_settings()
                self.assertEqual(st.whatsapp_number, "+91 9123456789")

            # 4. Clear the number by submitting empty string
            res_post3 = client.post(
                "/admin/payment-settings",
                data={
                    "upi_id": "teststore@upi",
                    "whatsapp_number": "",
                    "is_upi_enabled": "1",
                    "is_cod_enabled": "1",
                },
                follow_redirects=True,
            )
            self.assertEqual(res_post3.status_code, 200)

            with ecommerce_app.app.app_context():
                st = ecommerce_app.PaymentSetting.get_settings()
                self.assertEqual(st.whatsapp_number, "")

    def test_whatsapp_number_invalid_format_rejected(self):
        """Invalid short numbers are rejected with a flash message."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "adminuser"

            res = client.post(
                "/admin/payment-settings",
                data={
                    "upi_id": "teststore@upi",
                    "whatsapp_number": "12345",
                    "is_upi_enabled": "1",
                },
                follow_redirects=True,
            )
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Invalid WhatsApp number format", res.data)


if __name__ == "__main__":
    unittest.main()
