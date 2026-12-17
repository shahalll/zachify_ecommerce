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
            "--nav-clearance: 112px;",
            "--nav-clearance: 156px;",
            "--nav-clearance: 148px;",
            ".nav-mobile-user",
            ".products-banner h1",
            ".products-banner p",
            ".contact-page h1",
            "max-height: min(360px, 55dvh);",
            "overflow-y: auto;",
            "overscroll-behavior: contain;",
            ".flash-container + :where(",
        ):
            self.assertIn(snippet, css)
        self.assertNotIn("h1 {\n\n    text-align: center;\n\n    margin-top: 60px;", css)
        self.assertEqual(css.count("{"), css.count("}"))

    def test_mobile_drawer_displays_username_only_when_logged_in(self):
        guest_html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn('class="nav-mobile-user"', guest_html)

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "layout_buyer"

        auth_html = self.client.get("/").get_data(as_text=True)
        self.assertIn('class="nav-mobile-user"', auth_html)
        self.assertIn("layout_buyer", auth_html)

    def test_stage2_batch1_details_reviews_and_edit_review_css(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        self.assertNotIn("..details-image-wrapper", css)
        for snippet in (
            ".details-image-wrapper {",
            "grid-template-columns: 340px 1fr;",
            ".edit-review-card {",
            ".edit-review-product-preview {",
            ".preview-media {",
            "width: 78px;",
            "object-fit: cover;",
            ".preview-info {",
            ".preview-category {",
            ".review-form .form-label {",
        ):
            self.assertIn(snippet, css)

        media_960_idx = css.rfind("@media (max-width: 960px)")
        self.assertNotEqual(media_960_idx, -1)
        media_960_block = css[media_960_idx:]
        self.assertIn(".reviews-layout-grid", media_960_block)
        self.assertIn("grid-template-columns: 1fr;", media_960_block)
        self.assertEqual(css.count("{"), css.count("}"))

    def test_stage2_batch2_admin_tables_have_scroll_wrappers_and_css(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            ".admin-table-scroll {",
            "overflow-x: auto;",
            "-webkit-overflow-scrolling: touch;",
            "min-width: 780px;",
            "min-width: 960px;",
            "min-width: 680px;",
            ".admin-order-grid > div {",
            ".table-card:not(.admin-orders-card)",
        ):
            self.assertIn(snippet, css)
        self.assertEqual(css.count("{"), css.count("}"))

        with ecommerce_app.app.app_context():
            product = ecommerce_app.Product.query.first()
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ORD-LAYOUT-100",
                status="Processing",
                total_amount=64999.0,
                shipping_full_name="Layout Buyer",
                shipping_email="layoutbuyer@example.com",
                shipping_phone="9876543210",
                shipping_address="123 Layout Ave",
                shipping_city="Mumbai",
                shipping_state="MH",
                shipping_pin="400001",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name=product.name,
                product_image=product.image,
                quantity=1,
                unit_price=64999.0,
                total_price=64999.0,
            )
            review = ecommerce_app.Review(
                user_id=self.customer_id,
                product_id=product.id,
                rating=5,
                comment="Solid layout check.",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add_all([item, review])
            ecommerce_app.db.session.commit()
            order_id = order.id

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "layout_admin"

        checks = [
            ("/admin", ('class="admin-table-scroll"', 'id="dashboardProductTable"', "Source Price", "Est. Profit")),
            ("/admin/products", ('class="admin-table-scroll"', 'id="productsTable"', "Selling Price", "Est. Profit")),
            ("/admin/users", ('class="admin-table-scroll"', "Email Address", "Admin Status")),
            ("/admin/reviews", ('class="admin-table-scroll"', "Feedback / Comment", "Customer")),
            (f"/admin/user/{self.customer_id}", ('class="admin-table-scroll"', "ORD-LAYOUT-100", "Total Amount")),
            (f"/admin/order/{order_id}", ('class="admin-table-scroll"', "Meesho Cost", "Supplier Link")),
        ]
        for path, markers in checks:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, msg=f"Expected 200 for {path}")
            html = resp.get_data(as_text=True)
            for marker in markers:
                self.assertIn(marker, html, msg=f"Missing {marker} on {path}")

    def test_stage2_batch3_search_results_cards_css_scoping(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            ":is(.products, .search-results-page) .card {",
            ":is(.products, .search-results-page) .product-image {",
            ":is(.products, .search-results-page) .product-info {",
            ":is(.products, .search-results-page) .card-actions {",
            ":is(.products, .search-results-page) .cart-btn {",
            ":is(.products, .search-results-page) .view-details-btn {",
            ":is(.products, .search-results-page) .rating .rating-stars {",
            ":is(.products, .search-results-page) .rating .rating-stars-empty {",
            ".stock-dot {",
            "overflow-wrap: anywhere;",
        ):
            self.assertIn(snippet, css)

        self.assertEqual(css.count(".empty-search-state {"), 1)
        self.assertIn(".search-results-page {", css[css.rfind("@media (max-width: 960px)"):])
        self.assertIn(".search-results-page {", css[css.rfind("@media (max-width: 640px)"):])
        self.assertEqual(css.count("{"), css.count("}"))

    def test_stage2_batch4_checkout_upi_and_cart_responsive_css(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            ".cart-shell {",
            "grid-template-columns: minmax(0, 1.6fr) minmax(0, 0.9fr);",
            "grid-template-columns: 220px minmax(0, 1fr);",
            "object-fit: contain;",
            "grid-template-columns: minmax(0, 1.35fr) minmax(0, 0.95fr);",
            ".upi-details-box {",
            ".upi-qr-and-info {",
            ".upi-id-panel {",
            ".upi-copy-row {",
            ".upi-id-input {",
            ".upi-verification-grid {",
            "grid-template-columns: repeat(2, minmax(0, 1fr));",
            ".upi-file-input {",
            ".screenshot-preview-box {",
        ):
            self.assertIn(snippet, css)

        media_720_idx = css.rfind("@media (max-width: 720px)")
        self.assertNotEqual(media_720_idx, -1)
        media_720_block = css[media_720_idx:css.find(".search-results-page", media_720_idx)]
        self.assertIn(".upi-verification-grid", media_720_block)
        self.assertIn("grid-template-columns: 1fr;", media_720_block)

        media_640_block = css[css.rfind("@media (max-width: 640px)"):]
        self.assertIn(".cart-page,\n    .checkout-page", media_640_block)
        self.assertIn(".upi-details-box", media_640_block)
        self.assertEqual(css.count("{"), css.count("}"))

    def test_stage2_batch5_product_details_and_reviews_responsive_css(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        # Desktop layout and glow containment preserved
        self.assertIn("grid-template-columns: 340px 1fr;", css)
        self.assertIn(".user-review-header {", css)
        self.assertIn(".user-review-actions {", css)
        self.assertIn(".review-card-footer {", css)

        # Tablet breakpoint removes fixed 660px min-height and scales ambient glow
        media_1024_idx = css.find("@media (max-width: 1024px)")
        self.assertNotEqual(media_1024_idx, -1)
        media_1024_block = css[media_1024_idx:css.find("@media (max-width: 768px)", media_1024_idx)]
        self.assertIn(".details-image-container", media_1024_block)
        self.assertIn(".details-info", media_1024_block)
        self.assertIn("min-height: auto;", media_1024_block)
        self.assertIn("width: min(100%, 360px);", media_1024_block)

        # Preserves Batch 1 reviews collapse at 960px and tightens mobile product details/reviews at 640px
        media_960_block = css[css.rfind("@media (max-width: 960px)"):]
        self.assertIn(".reviews-layout-grid", media_960_block)
        self.assertIn("grid-template-columns: 1fr;", media_960_block)

        media_640_block = css[css.rfind("@media (max-width: 640px)"):]
        self.assertIn(".product-details-container {", media_640_block)
        self.assertIn("width: min(100%, 260px);", media_640_block)
        self.assertIn(".reviews-section {", media_640_block)
        self.assertIn(".review-meta-right {", media_640_block)
        self.assertEqual(css.count("{"), css.count("}"))

    def test_stage2_batch6_admin_controls_mobile_navbar_and_sticky_footer(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            "min-height: 100dvh;",
            ".site-main {",
            "flex: 1 0 auto;",
            "margin-top: auto;",
            "width: min(100%, 280px);",
            ".admin-row-wrap {",
            ".admin-visibility-box {",
            ".admin-toggle-row {",
            ".admin-qr-preview {",
            ".admin-card-actions {",
            ".admin-fulfillment-body {",
            ".admin-fulfillment-item {",
            ".admin-verify-actions {",
            "@media (max-width: 400px)",
        ):
            self.assertIn(snippet, css)

        media_640_idx = css.rfind("@media (max-width: 640px)")
        media_400_idx = css.rfind("@media (max-width: 400px)")
        media_640_block = css[media_640_idx:media_400_idx]
        self.assertIn("flex-wrap: nowrap;", media_640_block)
        self.assertIn("width: 100% !important;", media_640_block)
        self.assertIn(".admin-fulfillment-item {", media_640_block)
        self.assertEqual(css.count("{"), css.count("}"))

        # Sticky footer wrapper renders on public short page
        contact_html = self.client.get("/contact").get_data(as_text=True)
        self.assertIn('<main class="site-main">', contact_html)
        self.assertIn('<footer class="footer">', contact_html)

        with ecommerce_app.app.app_context():
            product = ecommerce_app.Product.query.first()
            product_id = product.id
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ORD-BATCH6-01",
                status="Pending",
                total_amount=64999.0,
                shipping_full_name="Batch Six",
                shipping_email="batch6@example.com",
                shipping_phone="9876543210",
                shipping_address="10 Main St",
                shipping_city="Mumbai",
                shipping_state="MH",
                shipping_pin="400001",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=product_id,
                product_name=product.name,
                product_image=product.image,
                quantity=1,
                unit_price=64999.0,
                total_price=64999.0,
            )
            ecommerce_app.db.session.add(item)
            ecommerce_app.db.session.commit()
            order_id = order.id

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "layout_admin"

        admin_checks = [
            ("/admin/products/add", ('class="admin-row-wrap"', 'class="form-group-full admin-visibility-box"')),
            (f"/admin/product/{product_id}/edit", ('class="admin-row-wrap"', 'class="form-group-full admin-visibility-box"')),
            ("/admin/payment-settings", ('class="admin-toggle-row"', 'class="admin-qr-preview"')),
            (f"/admin/order/{order_id}", ('class="admin-card-actions"', 'class="admin-fulfillment-body"', 'class="admin-fulfillment-item', 'class="admin-verify-actions"')),
        ]
        for path, markers in admin_checks:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, msg=f"Expected 200 for {path}")
            html = resp.get_data(as_text=True)
            for marker in markers:
                self.assertIn(marker, html, msg=f"Missing {marker} on {path}")

    def test_stage2_batch7_customer_dashboard_orders_and_tracking_responsive(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            ".dashboard-hero-content {",
            "flex: 1 1 180px;",
            "@media (max-width: 780px)",
            ".order-progress-track-wrap {",
            "grid-template-columns: repeat(6, minmax(0, 1fr));",
            "grid-template-columns: repeat(3, minmax(0, 1fr));",
            "grid-template-columns: repeat(2, minmax(0, 1fr));",
            ".orders-table-wrapper {",
            "overflow-x: auto;",
            ".order-header .back-btn {",
            ".order-item .order-product {",
            ".order-info-row > strong,",
        ):
            self.assertIn(snippet, css)

        media_640_idx = css.rfind("@media (max-width: 640px)")
        media_400_idx = css.rfind("@media (max-width: 400px)")
        media_640_block = css[media_640_idx:media_400_idx]
        self.assertIn(".order-progress-steps {", media_640_block)
        self.assertIn(".order-info-row {", media_640_block)
        self.assertIn(".cust-order-row td {", media_640_block)
        self.assertEqual(css.count("{"), css.count("}"))

        with ecommerce_app.app.app_context():
            product = ecommerce_app.Product.query.first()
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ORD-BATCH7-01",
                status="Shipped",
                payment_method="UPI",
                payment_status="Paid",
                total_amount=64999.0,
                shipping_full_name="Customer Seven",
                shipping_email="customer7@example.com",
                shipping_phone="9876543210",
                shipping_address="42 Tracking Way, Phase 2",
                shipping_city="Mumbai",
                shipping_state="Maharashtra",
                shipping_pin="400001",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name=product.name,
                product_image=product.image,
                quantity=1,
                unit_price=64999.0,
                total_price=64999.0,
            )
            ecommerce_app.db.session.add(item)
            ecommerce_app.db.session.commit()
            order_id = order.id

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "layout_buyer"

        dash_html = self.client.get("/dashboard").get_data(as_text=True)
        self.assertIn('class="dashboard-hero-content"', dash_html)
        self.assertIn('class="dashboard-meta-pill"', dash_html)

        orders_html = self.client.get("/orders").get_data(as_text=True)
        self.assertIn('class="orders-table-wrapper"', orders_html)
        self.assertIn("ORD-BATCH7-01", orders_html)

        details_html = self.client.get(f"/order_details/{order_id}").get_data(as_text=True)
        for marker in (
            'class="order-progress-track-wrap"',
            'class="order-progress-steps"',
            'class="order-step-item"',
            'class="order-step-circle"',
            "Order Placed",
            "Payment Confirmed",
            "Order Processing",
            "Shipped",
            "Out for Delivery",
            "Delivered",
        ):
            self.assertIn(marker, details_html)

        success_html = self.client.get(f"/order-success/{order_id}").get_data(as_text=True)
        self.assertIn('class="order-success-shell"', success_html)
        self.assertIn('class="success-item-row"', success_html)
        self.assertIn("ORD-BATCH7-01", success_html)

    def test_stage2_batch8_storefront_polish_ratings_and_responsive_css(self):
        css_path = os.path.join(ROOT_DIR, "static", "css", "style.css")
        with open(css_path, "r", encoding="utf-8") as fh:
            css = fh.read()

        for snippet in (
            "grid-template-columns: repeat(auto-fit, minmax(min(100%, 280px), 1fr));",
            ".wishlist-page .rating {",
            ".wishlist-page .rating .rating-stars-empty {",
            ".wishlist-product-title {",
            "overflow-wrap: anywhere;",
            "object-fit: contain;",
            "font-size: clamp(1.7rem, 5vw, 2.375rem);",
            "font-size: clamp(2.15rem, 6vw, 4rem);",
            ".results-toolbar {",
            ".results-meta {",
            ".results-badge {",
        ):
            self.assertIn(snippet, css)

        media_960_idx = css.rfind("@media (max-width: 960px)")
        media_640_idx = css.rfind("@media (max-width: 640px)")
        media_400_idx = css.rfind("@media (max-width: 400px)")
        media_960_block = css[media_960_idx:media_640_idx]
        media_640_block = css[media_640_idx:media_400_idx]
        media_400_block = css[media_400_idx:]

        self.assertIn("grid-template-columns: repeat(3, minmax(0, 1fr));", media_960_block)
        self.assertIn(".category-card img {", media_960_block)
        for mobile_sel in (
            ".wishlist-page {",
            ".login-wrapper {",
            ".login-card {",
            ".price-inputs-wrapper {",
            ".results-toolbar {",
            ".about-page {",
        ):
            self.assertIn(mobile_sel, media_640_block)
        self.assertIn(".login-card {", media_400_block)
        self.assertIn(".price-inputs-wrapper {", media_400_block)
        self.assertEqual(css.count("{"), css.count("}"))

        with ecommerce_app.app.app_context():
            active_products = ecommerce_app.Product.query.order_by(ecommerce_app.Product.id.asc()).all()
            reviewed_product = active_products[0]
            unreviewed_product = active_products[1]
            review = ecommerce_app.Review(
                product_id=reviewed_product.id,
                user_id=self.customer_id,
                rating=4,
                comment="Great build and battery life.",
                created_at=datetime.utcnow(),
            )
            wishlist_reviewed = ecommerce_app.Wishlist(
                user_id=self.customer_id,
                product_id=reviewed_product.id,
            )
            wishlist_unreviewed = ecommerce_app.Wishlist(
                user_id=self.customer_id,
                product_id=unreviewed_product.id,
            )
            ecommerce_app.db.session.add_all([review, wishlist_reviewed, wishlist_unreviewed])
            ecommerce_app.db.session.commit()

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "layout_buyer"

        for path in ("/", "/products", "/wishlist"):
            html = self.client.get(path).get_data(as_text=True)
            self.assertNotIn("(4.8)", html, msg=f"Hardcoded 4.8 found on {path}")
            self.assertNotIn("★★★★★", html, msg=f"Misleading filled stars found on {path}")
            self.assertIn("★★★★☆", html, msg=f"Missing real 4-star rating on {path}")
            self.assertIn("4.0 · 1 review", html, msg=f"Missing real rating count on {path}")
            self.assertIn("☆☆☆☆☆", html, msg=f"Missing empty stars on {path}")
            self.assertIn("(No reviews yet)", html, msg=f"Missing no-reviews state on {path}")

        products_html = self.client.get("/products").get_data(as_text=True)
        self.assertIn('class="results-toolbar"', products_html)
        self.assertIn('class="results-meta"', products_html)
        self.assertIn('class="results-badge"', products_html)
        self.assertIn('class="price-inputs-wrapper"', products_html)

        about_html = self.client.get("/about").get_data(as_text=True)
        self.assertIn("electronics, accessories", about_html)
        self.assertNotIn("electronics,accessories", about_html)

        with self.client.session_transaction() as sess:
            sess.clear()

        for auth_path in ("/login", "/register"):
            auth_resp = self.client.get(auth_path)
            self.assertEqual(auth_resp.status_code, 200)
            auth_html = auth_resp.get_data(as_text=True)
            self.assertIn('class="login-wrapper"', auth_html)
            self.assertIn('class="login-card"', auth_html)
            self.assertIn('class="login-header"', auth_html)

    def test_batch_c_product_image_url_standardization_across_templates(self):
        cld_url = "https://res.cloudinary.com/demo/image/upload/v1/zachify/watch.jpg"
        with ecommerce_app.app.test_request_context():
            self.assertEqual(ecommerce_app.product_image_url(None), "/static/images/laptop.jpg")
            self.assertEqual(ecommerce_app.product_image_url("   "), "/static/images/laptop.jpg")
            self.assertEqual(ecommerce_app.product_image_url("laptop.png"), "/static/images/laptop.png")
            self.assertEqual(ecommerce_app.product_image_url("/static/custom.png"), "/static/custom.png")
            self.assertEqual(ecommerce_app.product_image_url(cld_url), cld_url)

        with ecommerce_app.app.app_context():
            prod = ecommerce_app.Product.query.order_by(ecommerce_app.Product.id.asc()).first()
            prod.image = cld_url
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ORD-BATCHC-IMG",
                status="Processing",
                payment_method="Cash on Delivery",
                payment_status="Pending",
                total_amount=prod.price,
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=prod.id,
                product_name=prod.name,
                product_image=cld_url,
                quantity=1,
                unit_price=prod.price,
                total_price=prod.price,
            )
            review = ecommerce_app.Review(
                user_id=self.customer_id,
                product_id=prod.id,
                rating=5,
                comment="Great image rendering.",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add_all([item, review])
            ecommerce_app.db.session.commit()
            prod_id = prod.id
            order_id = order.id
            review_id = review.id

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "layout_buyer"
            sess["cart"] = {str(prod_id): 1}

        for path in (
            f"/product/{prod_id}",
            "/checkout",
            f"/order-success/{order_id}",
            "/orders",
            f"/order_details/{order_id}",
            f"/review/{review_id}/edit",
        ):
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn(f'src="{cld_url}"', html, msg=f"Missing standardized image URL on {path}")
            self.assertNotIn(f"/static/images/{cld_url}", html, msg=f"Double-prefixed URL on {path}")

        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "layout_admin"

        for admin_path in (
            "/admin",
            f"/admin/order/{order_id}",
            f"/admin/product/{prod_id}/edit",
        ):
            html = self.client.get(admin_path).get_data(as_text=True)
            self.assertIn(f'src="{cld_url}"', html, msg=f"Missing standardized image URL on {admin_path}")
            self.assertNotIn(f"/static/images/{cld_url}", html, msg=f"Double-prefixed URL on {admin_path}")


if __name__ == "__main__":
    unittest.main()
