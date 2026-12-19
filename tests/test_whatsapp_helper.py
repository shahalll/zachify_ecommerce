import os
import sys
import unittest
from urllib.parse import quote

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class WhatsAppHelperTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()
            self.settings = ecommerce_app.PaymentSetting.get_settings()
            self.settings.whatsapp_number = ""
            ecommerce_app.db.session.commit()

    def test_01_normalize_indian_10_digit_number(self):
        """Test 1: Input '9876543210' -> Expected normalized '919876543210'."""
        result = ecommerce_app.normalize_whatsapp_number("9876543210")
        self.assertEqual(result, "919876543210")

    def test_02_normalize_indian_prefixed_plus91(self):
        """Test 2: Input '+91 9876543210' -> Expected normalized '919876543210'."""
        result = ecommerce_app.normalize_whatsapp_number("+91 9876543210")
        self.assertEqual(result, "919876543210")

    def test_03_normalize_indian_prefixed_91(self):
        """Test 3: Input '919876543210' -> Expected normalized '919876543210'."""
        result = ecommerce_app.normalize_whatsapp_number("919876543210")
        self.assertEqual(result, "919876543210")

    def test_03b_normalize_various_formats(self):
        """Verify formatted Indian numbers with dashes, spaces, brackets, leading 0, and international numbers."""
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("+91-98765-43210"), "919876543210")
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("+91 (987) 654-3210"), "919876543210")
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("09876543210"), "919876543210")
        # International number (US): doesn't blindly prepend 91
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("+1 (415) 555-2671"), "14155552671")
        # Empty/invalid
        self.assertEqual(ecommerce_app.normalize_whatsapp_number(""), "")
        self.assertEqual(ecommerce_app.normalize_whatsapp_number(None), "")
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("abc"), "")
        self.assertEqual(ecommerce_app.normalize_whatsapp_number("123"), "")

    def test_04_message_url_encoding_with_spaces_and_special_characters(self):
        """Test 4: Message containing spaces and special characters is properly URL-encoded."""
        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.whatsapp_number = "+91 9876543210"
            ecommerce_app.db.session.commit()

            message = "Hi Zachify, I'm interested in converse & sneakers! Order #101? [Price: 2,999]"
            url = ecommerce_app.build_whatsapp_url(message)

            self.assertIsNotNone(url)
            self.assertTrue(url.startswith("https://wa.me/919876543210?text="))

            # Verify encoded query parameter
            encoded_part = url.split("?text=")[1]
            expected_encoded = quote(message.strip())
            self.assertEqual(encoded_part, expected_encoded)

            # Ensure literal special characters that break URLs are encoded
            self.assertNotIn(" ", url)
            self.assertNotIn("#", encoded_part)
            self.assertNotIn("&", encoded_part)

    def test_05_no_whatsapp_number_configured_returns_safe_none(self):
        """Test 5: No WhatsApp number configured returns a safe None/empty result and does not crash."""
        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.whatsapp_number = ""
            ecommerce_app.db.session.commit()

            # Defaulting to unconfigured PaymentSetting
            url1 = ecommerce_app.build_whatsapp_url("Hello Zachify")
            self.assertIsNone(url1)

            # Passing empty or invalid phone_number explicitly
            url2 = ecommerce_app.build_whatsapp_url("Hello Zachify", phone_number="")
            self.assertIsNone(url2)

            url3 = ecommerce_app.build_whatsapp_url("Hello Zachify", phone_number=None)
            self.assertIsNone(url3)

            url4 = ecommerce_app.build_whatsapp_url("Hello Zachify", phone_number="123")
            self.assertIsNone(url4)

    def test_06_build_whatsapp_url_with_custom_phone_number(self):
        """Verify helper supports explicit phone number (e.g. admin contacting customer)."""
        url = ecommerce_app.build_whatsapp_url(
            message="Hi, this is Zachify regarding your order #ORD-12345.",
            phone_number="9876543210",
        )
        self.assertIsNotNone(url)
        self.assertTrue(url.startswith("https://wa.me/919876543210?text="))
        self.assertIn("ORD-12345", url)

    def test_07_build_whatsapp_url_without_message(self):
        """Verify helper without message generates a clean wa.me link without query params."""
        url = ecommerce_app.build_whatsapp_url(phone_number="+91 9876543210")
        self.assertEqual(url, "https://wa.me/919876543210")

    def test_08_template_availability(self):
        """Verify helper functions are available globally in Jinja template environment and context processor."""
        with ecommerce_app.app.test_request_context("/"):
            # Check Jinja globals
            self.assertIn("build_whatsapp_url", ecommerce_app.app.jinja_env.globals)
            self.assertIn("normalize_whatsapp_number", ecommerce_app.app.jinja_env.globals)

            # Check context processor
            ctx = ecommerce_app.cart_count()
            self.assertIn("build_whatsapp_url", ctx)
            self.assertIn("normalize_whatsapp_number", ctx)
            self.assertEqual(ctx["build_whatsapp_url"], ecommerce_app.build_whatsapp_url)

    def test_09_product_details_order_on_whatsapp_button_and_message(self):
        """Step 3 Test: Product details renders '💬 Order on WhatsApp' button with dynamic product message, proper encoding, and zero supplier leak."""
        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.whatsapp_number = "+91 9876543210"

            product = ecommerce_app.Product(
                name="Dell Inspiron 15",
                price=55000.0,
                image="laptop.jpg",
                category="electronics",
                description="Core i5 16GB RAM laptop",
                stock=10,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/dell-inspiron-15",
                source_price=42000.0,
                is_active=True,
            )
            ecommerce_app.db.session.add(product)
            ecommerce_app.db.session.commit()
            prod_id = product.id

        response = self.client.get(f"/product/{prod_id}")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        # 1. Product details page loads normally and existing actions exist
        self.assertIn("Add to Cart", html)
        self.assertIn("Buy Now", html)
        self.assertIn(f"/add_to_cart/{prod_id}", html)
        self.assertIn(f"/wishlist/add/{prod_id}", html)

        # 2. '💬 Order on WhatsApp' button appears
        self.assertIn("💬 Order on WhatsApp", html)
        self.assertIn('id="orderOnWhatsAppBtn"', html)
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener noreferrer"', html)

        # 3. WhatsApp URL points to configured number
        self.assertIn("https://wa.me/919876543210?text=", html)

        # 4. Product name and price are in the message, properly URL-encoded
        self.assertIn("Dell%20Inspiron%2015", html)
        self.assertIn("55000", html)

        # 5. Privacy: ZERO leak of supplier/Meesho information to the customer
        self.assertNotIn("42000", html)
        self.assertNotIn("https://www.meesho.com", html)
        self.assertNotIn("source_platform", html)
        self.assertNotIn("source_price", html)

    def test_10_product_details_without_whatsapp_number_configured(self):
        """Step 3 Test: When no WhatsApp number is configured, page loads normally, existing actions work, and WhatsApp button is safely hidden."""
        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.whatsapp_number = ""
            ecommerce_app.db.session.commit()

            product = ecommerce_app.Product(
                name="Noise ColorFit Pro",
                price=2499.0,
                image="watch.jpg",
                category="electronics",
                description="Smartwatch with fitness tracking",
                stock=8,
                is_active=True,
            )
            ecommerce_app.db.session.add(product)
            ecommerce_app.db.session.commit()
            prod_id = product.id

        response = self.client.get(f"/product/{prod_id}")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)

        # Page works normally
        self.assertIn("Noise ColorFit Pro", html)
        self.assertIn("Add to Cart", html)
        self.assertIn("Buy Now", html)

        # WhatsApp button is safely hidden and no broken wa.me link is rendered
        self.assertNotIn("orderOnWhatsAppBtn", html)
        self.assertNotIn("Order on WhatsApp", html)
        self.assertNotIn("https://wa.me/", html)

    def _create_customer_order_fixture(self, order_number="ZACH-ORD-991", payment_method="UPI", payment_status="Verification Required", whatsapp_number="+91 9876543210"):
        from werkzeug.security import generate_password_hash

        with ecommerce_app.app.app_context():
            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.whatsapp_number = whatsapp_number

            user = ecommerce_app.User(
                username="wa_customer",
                email="wa_customer@example.com",
                password=generate_password_hash("StrongPass123!"),
                is_admin=False,
            )
            ecommerce_app.db.session.add(user)

            product = ecommerce_app.Product(
                name="Zachify Wireless Buds",
                price=1999.0,
                image="buds.jpg",
                category="electronics",
                description="ANC earbuds",
                stock=10,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/secret-supplier-item",
                source_price=950.0,
                is_active=True,
            )
            ecommerce_app.db.session.add(product)
            ecommerce_app.db.session.flush()

            order = ecommerce_app.Order(
                user_id=user.id,
                order_number=order_number,
                total_amount=1999.0,
                status="Pending" if payment_status != "Failed" else "Cancelled",
                shipping_full_name="Aarav Mehta",
                shipping_phone="9988776655",
                shipping_address="12 MG Road",
                shipping_city="Bengaluru",
                shipping_state="Karnataka",
                shipping_pin="560001",
                payment_method=payment_method,
                payment_status=payment_status,
                payment_reference="UTR123456789" if payment_method == "UPI" else None,
                payment_screenshot="private/screenshots/secret_proof.png" if payment_method == "UPI" else None,
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()

            order_item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name=product.name,
                product_image=product.image,
                quantity=1,
                unit_price=1999.0,
                total_price=1999.0,
            )
            ecommerce_app.db.session.add(order_item)
            ecommerce_app.db.session.flush()

            fulfillment = ecommerce_app.OrderFulfillment(
                order_id=order.id,
                order_item_id=order_item.id,
                product_name=product.name,
                supplier="Meesho",
                supplier_product_url=product.source_product_url,
                supplier_order_id="MEESHO-SECRET-7788",
                supplier_unit_cost=950.0,
                fulfillment_notes="Internal admin margin note DO-NOT-EXPOSE",
                fulfillment_status="Not Ordered",
            )
            ecommerce_app.db.session.add(fulfillment)
            ecommerce_app.db.session.commit()
            return user.id, order.id

    def test_11_order_success_whatsapp_support_links_when_configured(self):
        """Order success renders clickable WhatsApp support link with order number, URL encoding, and new-tab attrs."""
        user_id, order_id = self._create_customer_order_fixture(
            order_number="ZACH-100 & A?",
            payment_method="UPI",
            payment_status="Verification Required",
            whatsapp_number="+91 9876543210",
        )
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id
            sess["username"] = "wa_customer"

        res = self.client.get(f"/order-success/{order_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        expected_msg = "Hi Zachify, I need assistance with my order #ZACH-100 & A? (order/payment verification)."
        expected_url = f"https://wa.me/919876543210?text={quote(expected_msg)}"

        self.assertIn('id="orderSuccessWhatsAppBtn"', html)
        self.assertIn('id="orderSuccessNoticeWhatsAppLink"', html)
        self.assertIn(expected_url, html)
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn("ZACH-100%20%26%20A%3F", html)
        # Ensure no private supplier/admin/screenshot fields leak
        self.assertNotIn("MEESHO-SECRET-7788", html)
        self.assertNotIn("DO-NOT-EXPOSE", html)
        self.assertNotIn("secret_proof.png", html)
        self.assertNotIn("meesho.com/s/p/secret-supplier-item", html)

    def test_12_order_details_whatsapp_support_links_and_privacy_when_configured(self):
        """Customer order details renders clickable WhatsApp support links with order number, encoding, and zero private leaks."""
        user_id, order_id = self._create_customer_order_fixture(
            order_number="ZACH-FAIL & 42?",
            payment_method="UPI",
            payment_status="Failed",
            whatsapp_number="+91 9876543210",
        )
        with self.client.session_transaction() as sess:
            sess["user_id"] = user_id
            sess["username"] = "wa_customer"

        res = self.client.get(f"/order/{order_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        expected_msg = "Hi Zachify, I need assistance with my order #ZACH-FAIL & 42?."
        expected_url = f"https://wa.me/919876543210?text={quote(expected_msg)}"

        self.assertIn('id="orderDetailsWhatsAppBtn"', html)
        self.assertIn('id="orderDetailsFailedWhatsAppLink"', html)
        self.assertIn(expected_url, html)
        self.assertIn('target="_blank"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn("%23ZACH-FAIL%20%26%2042%3F", html)
        # Strict privacy: no supplier info, internal notes, screenshots, or admin info exposed
        self.assertNotIn("MEESHO-SECRET-7788", html)
        self.assertNotIn("DO-NOT-EXPOSE", html)
        self.assertNotIn("secret_proof.png", html)
        self.assertNotIn("meesho.com/s/p/secret-supplier-item", html)
        self.assertNotIn("950.0", html)

    def test_13_order_pages_hide_whatsapp_links_when_unconfigured_or_invalid(self):
        """Order success and order details safely hide WhatsApp links when store number is missing or invalid."""
        for bad_number in ("", "12345"):
            with ecommerce_app.app.app_context():
                ecommerce_app.db.drop_all()
                ecommerce_app.db.create_all()
            user_id, order_id = self._create_customer_order_fixture(
                order_number="ZACH-NONE-101",
                payment_method="UPI",
                payment_status="Failed",
                whatsapp_number=bad_number,
            )
            with self.client.session_transaction() as sess:
                sess["user_id"] = user_id
                sess["username"] = "wa_customer"

            res_success = self.client.get(f"/order-success/{order_id}")
            self.assertEqual(res_success.status_code, 200)
            html_success = res_success.get_data(as_text=True)
            self.assertNotIn("orderSuccessWhatsAppBtn", html_success)
            self.assertNotIn("orderSuccessNoticeWhatsAppLink", html_success)
            self.assertNotIn("https://wa.me/", html_success)

            res_details = self.client.get(f"/order/{order_id}")
            self.assertEqual(res_details.status_code, 200)
            html_details = res_details.get_data(as_text=True)
            self.assertNotIn("orderDetailsWhatsAppBtn", html_details)
            self.assertNotIn("orderDetailsFailedWhatsAppLink", html_details)
            self.assertNotIn("https://wa.me/", html_details)


if __name__ == "__main__":
    unittest.main()
