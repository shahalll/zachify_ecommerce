import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class AdminProductManagementTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            # Normal Customer
            self.customer = ecommerce_app.User(
                username="customer_user",
                email="customer@example.com",
                password=ecommerce_app.generate_password_hash("customer123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            # Admin User
            self.admin = ecommerce_app.User(
                username="admin_user",
                email="admin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            # Initial Products
            self.product1 = ecommerce_app.Product(
                name="Dell Inspiron 15",
                price=55000.0,
                image="laptop.jpg",
                category="electronics",
                description="Core i5 16GB RAM laptop",
                stock=10,
            )
            self.product2 = ecommerce_app.Product(
                name="Converse Sneaker",
                price=2999.0,
                image="shoe.jpg",
                category="fashion",
                description="Comfortable daily sneakers",
                stock=2,
            )
            self.product3 = ecommerce_app.Product(
                name="Sold Out Headphones",
                price=1999.0,
                image="headphone.jpg",
                category="electronics",
                description="Bluetooth wireless headphones",
                stock=0,
            )

            ecommerce_app.db.session.add_all([
                self.customer,
                self.admin,
                self.product1,
                self.product2,
                self.product3,
            ])
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.admin_id = self.admin.id
            self.p1_id = self.product1.id
            self.p2_id = self.product2.id
            self.p3_id = self.product3.id

    def test_security_guest_redirected_to_login(self):
        """Logged out users must be redirected to /login for all admin product management endpoints."""
        get_endpoints = [
            "/admin/products",
            "/admin/product/add",
            f"/admin/product/{self.p1_id}/edit",
            f"/edit_product/{self.p1_id}",
        ]
        for url in get_endpoints:
            res = self.client.get(url, follow_redirects=False)
            self.assertEqual(res.status_code, 302, f"Failed for {url}")
            self.assertIn("/login", res.headers["Location"])

        post_endpoints = [
            f"/admin/product/{self.p1_id}/delete",
            f"/delete_product/{self.p1_id}",
        ]
        for url in post_endpoints:
            res = self.client.post(url, follow_redirects=False)
            self.assertEqual(res.status_code, 302, f"Failed for {url}")
            self.assertIn("/login", res.headers["Location"])

    def test_security_normal_customer_denied_access(self):
        """Non-admin logged in customer must receive 403 Forbidden on all admin product management routes."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.customer_id
                session["username"] = "customer_user"

            get_endpoints = [
                "/admin/products",
                "/admin/product/add",
                f"/admin/product/{self.p1_id}/edit",
                f"/edit_product/{self.p1_id}",
            ]
            for url in get_endpoints:
                res = client.get(url)
                self.assertEqual(res.status_code, 403, f"Expected 403 Forbidden for {url}")

            post_endpoints = [
                f"/admin/product/{self.p1_id}/delete",
                f"/delete_product/{self.p1_id}",
            ]
            for url in post_endpoints:
                res = client.post(url)
                self.assertEqual(res.status_code, 403, f"Expected 403 Forbidden for {url}")

    def test_admin_can_view_products_page(self):
        """Admin can access /admin/products and view catalog metrics and products."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            res = client.get("/admin/products")
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Product Catalog", res.data)
            self.assertIn(b"Dell Inspiron 15", res.data)
            self.assertIn(b"Converse Sneaker", res.data)
            self.assertIn(b"Sold Out Headphones", res.data)
            self.assertIn(b"In Stock", res.data)
            self.assertIn(b"Low Stock", res.data)
            self.assertIn(b"Out of Stock", res.data)
            self.assertIn(b"Add New Product", res.data)
            self.assertIn(b"Edit", res.data)
            self.assertIn(b"Delete", res.data)

    def test_admin_search_and_filter_products(self):
        """Admin can search and filter products by keyword or category."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Search by keyword
            res = client.get("/admin/products?q=Sneaker")
            self.assertEqual(res.status_code, 200)
            self.assertIn(b"Converse Sneaker", res.data)
            self.assertNotIn(b"Dell Inspiron 15", res.data)

            # Filter by category
            res_cat = client.get("/admin/products?category=electronics")
            self.assertEqual(res_cat.status_code, 200)
            self.assertIn(b"Dell Inspiron 15", res_cat.data)
            self.assertIn(b"Sold Out Headphones", res_cat.data)
            self.assertNotIn(b"Converse Sneaker", res_cat.data)

    def test_admin_add_product_validation_and_creation(self):
        """Admin can create a new product with proper validation."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Test validation: missing required field
            res_invalid = client.post(
                "/admin/product/add",
                data={
                    "name": "",
                    "category": "electronics",
                    "price": "49999",
                    "stock": "5",
                    "image": "phone.jpg",
                    "description": "A new phone",
                },
                follow_redirects=True,
            )
            self.assertEqual(res_invalid.status_code, 200)
            self.assertIn(b"Please fill in all required product fields", res_invalid.data)

            # Test validation: invalid price
            res_bad_price = client.post(
                "/admin/product/add",
                data={
                    "name": "Invalid Price Phone",
                    "category": "electronics",
                    "price": "-100",
                    "stock": "5",
                    "image": "phone.jpg",
                    "description": "A new phone",
                },
                follow_redirects=True,
            )
            self.assertEqual(res_bad_price.status_code, 200)
            self.assertIn(b"Price must be greater than 0", res_bad_price.data)

            # Test successful product creation
            res_success = client.post(
                "/admin/product/add",
                data={
                    "name": "iPad Pro M4",
                    "category": "electronics",
                    "price": "89999.00",
                    "stock": "8",
                    "image": "ipad.jpg",
                    "description": "Ultra retina XDR display",
                },
                follow_redirects=False,
            )
            self.assertEqual(res_success.status_code, 302)
            self.assertIn("/admin/products", res_success.headers["Location"])

            with ecommerce_app.app.app_context():
                created = ecommerce_app.Product.query.filter_by(name="iPad Pro M4").first()
                self.assertIsNotNone(created)
                self.assertEqual(created.price, 89999.00)
                self.assertEqual(created.stock, 8)
                self.assertEqual(created.category, "electronics")

    def test_admin_edit_product(self):
        """Admin can load and edit product details."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # GET edit form
            get_res = client.get(f"/admin/product/{self.p1_id}/edit")
            self.assertEqual(get_res.status_code, 200)
            self.assertIn(b"Edit Product", get_res.data)
            self.assertIn(b"Dell Inspiron 15", get_res.data)

            # POST valid edit
            post_res = client.post(
                f"/admin/product/{self.p1_id}/edit",
                data={
                    "name": "Dell Inspiron 15 (2026 Edition)",
                    "category": "electronics",
                    "price": "59999.00",
                    "stock": "14",
                    "image": "laptop-new.jpg",
                    "description": "Updated specs with 32GB RAM",
                },
                follow_redirects=False,
            )
            self.assertEqual(post_res.status_code, 302)
            self.assertIn("/admin/products", post_res.headers["Location"])

            with ecommerce_app.app.app_context():
                updated = ecommerce_app.Product.query.get(self.p1_id)
                self.assertEqual(updated.name, "Dell Inspiron 15 (2026 Edition)")
                self.assertEqual(updated.price, 59999.00)
                self.assertEqual(updated.stock, 14)
                self.assertEqual(updated.image, "laptop-new.jpg")

    def test_admin_delete_product_safely_with_orders(self):
        """Deleting a product must safely preserve historical order items and not crash."""
        with ecommerce_app.app.app_context():
            # Create an order referencing product 1
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-HIST-001",
                total_amount=55000.0,
                status="Processing",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()

            order_item = ecommerce_app.OrderItem(
                order_id=order.id,
                product_id=self.p1_id,
                product_name="Dell Inspiron 15",
                product_image="laptop.jpg",
                quantity=1,
                unit_price=55000.0,
                total_price=55000.0,
            )
            wishlist_entry = ecommerce_app.Wishlist(
                user_id=self.customer_id,
                product_id=self.p1_id,
            )
            ecommerce_app.db.session.add_all([order_item, wishlist_entry])
            ecommerce_app.db.session.commit()
            order_id = order.id
            order_item_id = order_item.id

        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Delete product 1
            del_res = client.post(f"/admin/product/{self.p1_id}/delete", follow_redirects=False)
            self.assertEqual(del_res.status_code, 302)

            with ecommerce_app.app.app_context():
                # Product is deleted from catalog
                deleted_product = ecommerce_app.Product.query.get(self.p1_id)
                self.assertIsNone(deleted_product)

                # Wishlist reference is cleanly removed
                wishlist_item = ecommerce_app.Wishlist.query.filter_by(product_id=self.p1_id).first()
                self.assertIsNone(wishlist_item)

                # Order and OrderItem historical snapshot remain completely intact
                hist_order = ecommerce_app.Order.query.get(order_id)
                self.assertIsNotNone(hist_order)
                self.assertEqual(hist_order.total_amount, 55000.0)

    def test_product_profit_and_margin_calculation(self):
        """Profit and margin calculations work correctly and handle edge cases safely."""
        with ecommerce_app.app.app_context():
            # Standard product with source price
            p_normal = ecommerce_app.Product(
                name="Profitable Item",
                price=1000.0,
                source_price=700.0,
                image="item.jpg",
                category="test",
                description="test",
                stock=5,
            )
            self.assertEqual(p_normal.estimated_profit, 300.0)
            self.assertEqual(p_normal.profit_margin, 30.0)

            # Product without source price (None)
            p_no_source = ecommerce_app.Product(
                name="No Source Item",
                price=1000.0,
                source_price=None,
                image="item.jpg",
                category="test",
                description="test",
                stock=5,
            )
            self.assertIsNone(p_no_source.estimated_profit)
            self.assertIsNone(p_no_source.profit_margin)

            # Product with 0 source price
            p_free_source = ecommerce_app.Product(
                name="Free Source Item",
                price=500.0,
                source_price=0.0,
                image="item.jpg",
                category="test",
                description="test",
                stock=5,
            )
            self.assertEqual(p_free_source.estimated_profit, 500.0)
            self.assertEqual(p_free_source.profit_margin, 100.0)

            # Product sold at a loss (selling < source)
            p_loss = ecommerce_app.Product(
                name="Loss Item",
                price=800.0,
                source_price=1000.0,
                image="item.jpg",
                category="test",
                description="test",
                stock=5,
            )
            self.assertEqual(p_loss.estimated_profit, -200.0)
            self.assertEqual(p_loss.profit_margin, -25.0)

    def test_admin_create_product_with_meesho_source_info(self):
        """Admin can create a product with Meesho source information and active status."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Validation: negative source price
            res_bad_source = client.post(
                "/admin/product/add",
                data={
                    "name": "Bad Source Product",
                    "category": "fashion",
                    "price": "1499.00",
                    "stock": "10",
                    "image": "shirt.jpg",
                    "description": "Cotton shirt",
                    "source_platform": "Meesho",
                    "source_price": "-50.00",
                    "is_active": "1",
                },
                follow_redirects=True,
            )
            self.assertIn(b"Source price cannot be negative", res_bad_source.data)

            # Validation: invalid URL
            res_bad_url = client.post(
                "/admin/product/add",
                data={
                    "name": "Bad URL Product",
                    "category": "fashion",
                    "price": "1499.00",
                    "stock": "10",
                    "image": "shirt.jpg",
                    "description": "Cotton shirt",
                    "source_platform": "Meesho",
                    "source_product_url": "ftp://not-a-valid-http-url",
                    "source_price": "899.00",
                    "is_active": "1",
                },
                follow_redirects=True,
            )
            self.assertIn(b"Source product URL must start with http:// or https://", res_bad_url.data)

            # Successful creation with Meesho source details
            res_success = client.post(
                "/admin/product/add",
                data={
                    "name": "Meesho Cotton Kurti",
                    "category": "fashion",
                    "price": "1299.00",
                    "stock": "20",
                    "image": "kurti.jpg",
                    "description": "Handcrafted premium cotton kurti",
                    "source_platform": "Meesho",
                    "source_product_url": "https://www.meesho.com/s/p/cotton-kurti-123",
                    "source_price": "649.00",
                    "is_active": "1",
                },
                follow_redirects=False,
            )
            self.assertEqual(res_success.status_code, 302)

            with ecommerce_app.app.app_context():
                created = ecommerce_app.Product.query.filter_by(name="Meesho Cotton Kurti").first()
                self.assertIsNotNone(created)
                self.assertEqual(created.source_platform, "Meesho")
                self.assertEqual(created.source_product_url, "https://www.meesho.com/s/p/cotton-kurti-123")
                self.assertEqual(created.source_price, 649.00)
                self.assertTrue(created.is_active)
                self.assertEqual(created.estimated_profit, 650.00)
                self.assertEqual(created.profit_margin, 50.0)

    def test_admin_edit_product_meesho_source_and_status(self):
        """Admin can edit Meesho source fields and toggle active status."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Edit product 2 to add Meesho source info and make inactive
            post_res = client.post(
                f"/admin/product/{self.p2_id}/edit",
                data={
                    "name": "Converse Sneaker (Updated)",
                    "category": "fashion",
                    "price": "3499.00",
                    "stock": "15",
                    "image": "shoe.jpg",
                    "description": "Updated Converse Sneaker",
                    "source_platform": "Meesho",
                    "source_product_url": "https://www.meesho.com/s/p/converse-sneaker-002",
                    "source_price": "2199.00",
                    # Omit is_active to simulate unchecked checkbox (inactive)
                },
                follow_redirects=False,
            )
            self.assertEqual(post_res.status_code, 302)

            with ecommerce_app.app.app_context():
                updated = ecommerce_app.Product.query.get(self.p2_id)
                self.assertEqual(updated.name, "Converse Sneaker (Updated)")
                self.assertEqual(updated.source_platform, "Meesho")
                self.assertEqual(updated.source_product_url, "https://www.meesho.com/s/p/converse-sneaker-002")
                self.assertEqual(updated.source_price, 2199.00)
                self.assertFalse(updated.is_active)
                self.assertEqual(updated.estimated_profit, 1300.00)

    def test_admin_toggle_product_status(self):
        """Admin can quickly toggle active / inactive status via the dedicated route."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            # Initially product 1 is active
            with ecommerce_app.app.app_context():
                p1 = ecommerce_app.Product.query.get(self.p1_id)
                self.assertTrue(p1.is_active)

            # Toggle to inactive
            res1 = client.post(f"/admin/product/{self.p1_id}/toggle-status", follow_redirects=False)
            self.assertEqual(res1.status_code, 302)

            with ecommerce_app.app.app_context():
                p1 = ecommerce_app.Product.query.get(self.p1_id)
                self.assertFalse(p1.is_active)

            # Toggle back to active
            res2 = client.post(f"/admin/product/{self.p1_id}/toggle-status", follow_redirects=False)
            self.assertEqual(res2.status_code, 302)

            with ecommerce_app.app.app_context():
                p1 = ecommerce_app.Product.query.get(self.p1_id)
                self.assertTrue(p1.is_active)

    def test_inactive_product_hidden_from_public_storefront(self):
        """Inactive products must not appear on home, catalog, or search suggestions."""
        with ecommerce_app.app.app_context():
            # Set product 2 to inactive
            p2 = ecommerce_app.Product.query.get(self.p2_id)
            p2.is_active = False
            ecommerce_app.db.session.commit()

        # Check Home page
        res_home = self.client.get("/")
        self.assertEqual(res_home.status_code, 200)
        self.assertIn(b"Dell Inspiron 15", res_home.data)
        self.assertNotIn(b"Converse Sneaker", res_home.data)

        # Check Products Catalog page
        res_products = self.client.get("/products")
        self.assertEqual(res_products.status_code, 200)
        self.assertIn(b"Dell Inspiron 15", res_products.data)
        self.assertNotIn(b"Converse Sneaker", res_products.data)

        # Check Search Suggestions API
        res_sugg = self.client.get("/search/suggestions?q=Sneaker")
        self.assertEqual(res_sugg.status_code, 200)
        sugg_data = res_sugg.get_json()
        self.assertEqual(len(sugg_data), 0)

    def test_inactive_product_detail_page_access(self):
        """Customer receives 404 when viewing inactive product; Admin can preview it."""
        with ecommerce_app.app.app_context():
            p2 = ecommerce_app.Product.query.get(self.p2_id)
            p2.is_active = False
            ecommerce_app.db.session.commit()

        # Guest user -> 404
        res_guest = self.client.get(f"/product/{self.p2_id}")
        self.assertEqual(res_guest.status_code, 404)

        # Normal logged-in customer -> 404
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.customer_id
                session["username"] = "customer_user"
            res_cust = client.get(f"/product/{self.p2_id}")
            self.assertEqual(res_cust.status_code, 404)

        # Admin user -> 200 OK
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"
            res_admin = client.get(f"/product/{self.p2_id}")
            self.assertEqual(res_admin.status_code, 200)
            self.assertIn(b"Converse Sneaker", res_admin.data)

    def test_inactive_product_cannot_be_added_to_cart_or_purchased(self):
        """Inactive products cannot be added to cart or checked out."""
        with ecommerce_app.app.app_context():
            p2 = ecommerce_app.Product.query.get(self.p2_id)
            p2.is_active = False
            ecommerce_app.db.session.commit()

        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.customer_id
                session["username"] = "customer_user"

            # 1. Attempt to add inactive product to cart -> should be blocked
            add_res = client.post(f"/add_to_cart/{self.p2_id}", follow_redirects=True)
            self.assertIn(b"is currently unavailable", add_res.data)

            with client.session_transaction() as session:
                cart = session.get("cart", {})
                self.assertNotIn(str(self.p2_id), cart)

            # 2. If an inactive product somehow existed in the session cart, checkout must reject it
            with client.session_transaction() as session:
                session["cart"] = {str(self.p2_id): 1}

            checkout_res = client.post(
                "/checkout",
                data={
                    "full_name": "Customer Test",
                    "email": "customer@example.com",
                    "phone": "9876543210",
                    "address": "123 Main St",
                    "city": "Mumbai",
                    "state": "Maharashtra",
                    "pin": "400001",
                    "payment_method": "cod",
                },
                follow_redirects=True,
            )
            self.assertIn(b"is no longer available", checkout_res.data)

            # Ensure no order was created
            with ecommerce_app.app.app_context():
                orders = ecommerce_app.Order.query.filter_by(user_id=self.customer_id).all()
                self.assertEqual(len(orders), 0)

    def test_sourcing_and_profit_not_leaked_to_customers(self):
        """Customer-facing product page and catalog must never expose source prices or profit margins."""
        with ecommerce_app.app.app_context():
            p1 = ecommerce_app.Product.query.get(self.p1_id)
            p1.source_platform = "Meesho"
            p1.source_product_url = "https://www.meesho.com/secret-supplier-link"
            p1.source_price = 45000.00
            ecommerce_app.db.session.commit()

        # Customer views product detail
        res_detail = self.client.get(f"/product/{self.p1_id}")
        self.assertEqual(res_detail.status_code, 200)
        self.assertIn(b"55000", res_detail.data)  # Selling price visible
        self.assertNotIn(b"45000", res_detail.data)  # Source price NOT leaked
        self.assertNotIn(b"secret-supplier-link", res_detail.data)  # Source URL NOT leaked
        self.assertNotIn(b"10000", res_detail.data)  # Profit amount NOT leaked

        # Customer views catalog
        res_cat = self.client.get("/products")
        self.assertEqual(res_cat.status_code, 200)
        self.assertNotIn(b"45000", res_cat.data)
        self.assertNotIn(b"secret-supplier-link", res_cat.data)

    def test_admin_delete_modal_uses_safe_data_attributes(self):
        """Admin dashboard and product listing use safe data attributes rather than inline onclick JS concatenation."""
        with ecommerce_app.app.app_context():
            special_prod = ecommerce_app.Product(
                name='Laptop "16" & \'Pro\' <script>alert(1)</script>',
                price=12999.0,
                image="laptop.jpg",
                category="electronics",
                description="Special character test product",
                stock=3,
                is_active=True,
            )
            ecommerce_app.db.session.add(special_prod)
            ecommerce_app.db.session.commit()
            special_id = special_prod.id

        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.admin_id
                session["username"] = "admin_user"

            for path in ("/admin", "/admin/products"):
                html = client.get(path).get_data(as_text=True)
                self.assertNotIn('onclick="openDeleteModal(', html, msg=f"Unsafe inline onclick found on {path}")
                self.assertIn('class="delete-btn js-delete-product-btn"', html, msg=f"Missing safe class on {path}")
                self.assertIn(f'data-product-id="{special_id}"', html, msg=f"Missing data-product-id on {path}")
                self.assertIn("data-product-name=", html, msg=f"Missing data-product-name on {path}")
                self.assertNotIn("<script>alert(1)</script>", html, msg=f"Unescaped script tag found on {path}")

            del_res = client.post(f"/admin/product/{special_id}/delete", follow_redirects=False)
            self.assertEqual(del_res.status_code, 302)

        with ecommerce_app.app.app_context():
            self.assertIsNone(ecommerce_app.db.session.get(ecommerce_app.Product, special_id))


if __name__ == "__main__":
    unittest.main()

