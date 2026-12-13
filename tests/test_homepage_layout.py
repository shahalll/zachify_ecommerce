import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class HomepageLayoutAndResponsiveTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            self.customer = ecommerce_app.User(
                username="layout_buyer",
                email="layoutbuyer@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.admin = ecommerce_app.User(
                username="layout_admin",
                email="layoutadmin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            self.products = [
                ecommerce_app.Product(
                    name="Ultra Laptop Pro 16",
                    price=64999.0,
                    image="laptop.jpg",
                    category="electronics",
                    description="Short laptop description.",
                    stock=8,
                    is_active=True,
                ),
                ecommerce_app.Product(
                    name="Studio Noise Cancelling Wireless Over-Ear Headphones Edition 2026",
                    price=4999.0,
                    image="headphone.jpg",
                    category="electronics",
                    description=(
                        "Extended multi-line product description testing consistent card heights "
                        "and balanced button alignment across neighboring grid items."
                    ),
                    stock=12,
                    is_active=True,
                ),
                ecommerce_app.Product(
                    name="Classic Canvas Sneakers",
                    price=2499.0,
                    image="shoe.jpg",
                    category="fashion",
                    description="Comfortable everyday footwear.",
                    stock=5,
                    is_active=True,
                ),
            ]
            ecommerce_app.db.session.add_all([self.customer, self.admin, *self.products])
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.admin_id = self.admin.id

    def test_homepage_sections_navbar_and_cards_render_cleanly(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Core navbar & mobile navigation elements
        self.assertIn('id="siteNavbar"', html)
        self.assertIn('id="primaryNavLinks"', html)
        self.assertIn('id="navMenuToggle"', html)
        self.assertIn('aria-current="page"', html)

        # Cache-busted stylesheet reference
        self.assertIn('/static/css/style.css?v=', html)

        # Homepage sections
        for marker in (
            'class="hero"',
            'class="hero-left"',
            'class="hero-right"',
            'class="hero-laptop"',
            'class="hero-headphone"',
            'class="hero-watch"',
            'class="categories"',
            'class="category-grid"',
            'class="products"',
            'class="product-container"',
            'class="features"',
            'class="features-grid"',
            'class="footer"',
        ):
            self.assertIn(marker, html)

        # Hero images include alt text and card actions remain intact
        self.assertIn('alt="Featured laptop"', html)
        self.assertIn('alt="Wireless headphones"', html)
        self.assertIn('alt="Smartwatch"', html)
        self.assertEqual(html.count('class="card"'), 3)
        self.assertEqual(html.count('class="cart-btn"'), 3)
        self.assertEqual(html.count('class="view-details-btn"'), 3)
        self.assertEqual(html.count("<footer"), 1)

    def test_homepage_renders_cleanly_for_admin_and_empty_catalogue(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "layout_admin"

        admin_resp = self.client.get("/")
        self.assertEqual(admin_resp.status_code, 200)
        self.assertIn("/admin", admin_resp.get_data(as_text=True))

        with ecommerce_app.app.app_context():
            ecommerce_app.Product.query.update({"is_active": False})
            ecommerce_app.db.session.commit()

        empty_resp = self.client.get("/")
        self.assertEqual(empty_resp.status_code, 200)
        empty_html = empty_resp.get_data(as_text=True)
        self.assertIn('class="empty-message"', empty_html)
        self.assertIn("Our Catalogue is Coming Soon", empty_html)

    def test_public_pages_render_without_jinja_errors(self):
        for path in ("/", "/products", "/about", "/contact", "/login", "/register", "/cart"):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, msg=f"Unexpected status {resp.status_code} on {path}")

    def test_layout_css_consolidation_and_responsive_breakpoints_present(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            "overflow-x: clip;",
            "grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);",
            "padding: 64px 24px 18px;",
            "grid-template-columns: repeat(4, minmax(0, 1fr));",
            "@media (max-width: 1320px)",
            "@media (max-width: 1150px)",
            "@media (max-width: 960px)",
            "@media (max-width: 640px)",
            ".nav-menu-toggle",
        ):
            self.assertIn(snippet, css)
        self.assertEqual(css.count("{"), css.count("}"))


if __name__ == "__main__":
    unittest.main()
