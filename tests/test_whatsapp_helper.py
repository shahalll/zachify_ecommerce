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


if __name__ == "__main__":
    unittest.main()
