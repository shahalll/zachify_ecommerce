import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class EmptyCataloguePreparationTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            self.customer = ecommerce_app.User(
                username="cat_buyer",
                email="catbuyer@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.admin = ecommerce_app.User(
                username="cat_admin",
                email="catadmin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            self.sample_prod = ecommerce_app.Product(
                name="Sample Demo Laptop",
                price=55000.0,
                image="laptop.jpg",
                category="electronics",
                description="Demo laptop tied to historical order",
                stock=5,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/demo-laptop",
                source_price=48000.0,
                is_active=False,
            )
            ecommerce_app.db.session.add_all([self.customer, self.admin, self.sample_prod])
            ecommerce_app.db.session.commit()

            # Historical order referencing the deactivated sample product
            self.order = ecommerce_app.Order(
                order_number="ZAC-HIST-001",
                user_id=self.customer.id,
                total_amount=55000.0,
                shipping_full_name="Cat Buyer",
                shipping_phone="9876543210",
                shipping_address="123 Main Street",
                shipping_city="Mumbai",
                shipping_state="MH",
                shipping_pin="400001",
                payment_method="Cash on Delivery",
                payment_status="Pending",
                status="Delivered",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(self.order)
            ecommerce_app.db.session.flush()

            self.order_item = ecommerce_app.OrderItem(
                order_id=self.order.id,
                product_id=self.sample_prod.id,
                product_name="Sample Demo Laptop",
                product_image="laptop.jpg",
                quantity=1,
                unit_price=55000.0,
                total_price=55000.0,
            )
            ecommerce_app.db.session.add(self.order_item)
            ecommerce_app.db.session.flush()

            self.fulfillment = ecommerce_app.OrderFulfillment(
                order_id=self.order.id,
                order_item_id=self.order_item.id,
                product_name="Sample Demo Laptop",
                supplier="Meesho",
                supplier_product_url="https://www.meesho.com/s/p/demo-laptop",
                supplier_unit_cost=48000.0,
                fulfillment_status="Delivered",
            )
            ecommerce_app.db.session.add(self.fulfillment)

            # Even if a legacy wishlist row exists for an inactive product, it should stay hidden
            self.wishlist_entry = ecommerce_app.Wishlist(
                user_id=self.customer.id,
                product_id=self.sample_prod.id,
            )
            ecommerce_app.db.session.add(self.wishlist_entry)
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.admin_id = self.admin.id
            self.sample_prod_id = self.sample_prod.id
            self.order_id = self.order.id

    def login_customer(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.customer_id
            sess["username"] = "cat_buyer"

    def login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "cat_admin"

    def test_empty_catalogue_pages_hide_deactivated_products_and_show_proper_messages(self):
        # Homepage shows empty-catalogue message and omits deactivated product
        home_resp = self.client.get("/")
        self.assertEqual(home_resp.status_code, 200)
        home_html = home_resp.get_data(as_text=True)
        self.assertIn("Our Catalogue is Coming Soon", home_html)
        self.assertNotIn("Sample Demo Laptop", home_html)

        # Products page shows empty-catalogue message instead of misleading Clear Filters prompt
        products_resp = self.client.get("/products")
        self.assertEqual(products_resp.status_code, 200)
        products_html = products_resp.get_data(as_text=True)
        self.assertIn("No Products Available Yet", products_html)
        self.assertIn("Our product catalogue is currently empty", products_html)
        self.assertNotIn("Sample Demo Laptop", products_html)

        # AJAX filter request also returns the empty catalogue partial cleanly
        ajax_resp = self.client.get("/products", headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertEqual(ajax_resp.status_code, 200)
        self.assertIn("No Products Available Yet", ajax_resp.get_data(as_text=True))

        # Search suggestions return empty array
        sug_resp = self.client.get("/search/suggestions?q=Laptop")
        self.assertEqual(sug_resp.status_code, 200)
        self.assertEqual(sug_resp.get_json(), [])

        # Deactivated product detail is 404 for guests and customers, wishlist hides inactive items
        self.assertEqual(self.client.get(f"/product/{self.sample_prod_id}").status_code, 404)
        self.login_customer()
        self.assertEqual(self.client.get(f"/product/{self.sample_prod_id}").status_code, 404)

        wishlist_resp = self.client.get("/wishlist")
        self.assertEqual(wishlist_resp.status_code, 200)
        wishlist_html = wishlist_resp.get_data(as_text=True)
        self.assertIn("Your Wishlist is Empty", wishlist_html)
        self.assertNotIn("Sample Demo Laptop", wishlist_html)

    def test_historical_orders_remain_intact_with_deactivated_sample_products(self):
        self.login_customer()
        orders_resp = self.client.get("/orders")
        self.assertEqual(orders_resp.status_code, 200)
        self.assertIn("ZAC-HIST-001", orders_resp.get_data(as_text=True))

        detail_resp = self.client.get(f"/order/{self.order_id}")
        self.assertEqual(detail_resp.status_code, 200)
        detail_html = detail_resp.get_data(as_text=True)
        self.assertIn("ZAC-HIST-001", detail_html)
        self.assertIn("Sample Demo Laptop", detail_html)

        self.login_admin()
        admin_detail_resp = self.client.get(f"/admin/order/{self.order_id}")
        self.assertEqual(admin_detail_resp.status_code, 200)
        admin_html = admin_detail_resp.get_data(as_text=True)
        self.assertIn("ZAC-HIST-001", admin_html)
        self.assertIn("Sample Demo Laptop", admin_html)

    def test_admin_can_add_edit_activate_and_deactivate_new_real_product(self):
        self.login_admin()

        # Admin products page still works and lists the deactivated sample item
        list_resp = self.client.get("/admin/products")
        self.assertEqual(list_resp.status_code, 200)
        self.assertIn("Sample Demo Laptop", list_resp.get_data(as_text=True))

        # 1. Add a real business product starting from an empty active catalogue
        add_resp = self.client.post(
            "/admin/product/add",
            data={
                "name": "Real Business Ceramic Mug",
                "category": "home",
                "price": "499",
                "stock": "20",
                "image": "https://example.com/mug.jpg",
                "description": "Handcrafted matte ceramic mug.",
                "source_platform": "Meesho",
                "source_price": "249",
                "is_active": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(add_resp.status_code, 302)

        with ecommerce_app.app.app_context():
            new_prod = ecommerce_app.Product.query.filter_by(name="Real Business Ceramic Mug").first()
            self.assertIsNotNone(new_prod)
            self.assertTrue(new_prod.is_active)
            new_prod_id = new_prod.id

        # Visible on public homepage & products page
        self.assertIn("Real Business Ceramic Mug", self.client.get("/").get_data(as_text=True))
        self.assertIn("Real Business Ceramic Mug", self.client.get("/products").get_data(as_text=True))

        # 2. Edit product
        edit_resp = self.client.post(
            f"/admin/product/{new_prod_id}/edit",
            data={
                "name": "Real Business Ceramic Mug Pro",
                "category": "home",
                "price": "549",
                "stock": "18",
                "image": "https://example.com/mug-pro.jpg",
                "description": "Updated handcrafted matte ceramic mug.",
                "source_platform": "Meesho",
                "source_price": "260",
                "is_active": "1",
            },
            follow_redirects=False,
        )
        self.assertEqual(edit_resp.status_code, 302)
        with ecommerce_app.app.app_context():
            updated = ecommerce_app.db.session.get(ecommerce_app.Product, new_prod_id)
            self.assertEqual(updated.name, "Real Business Ceramic Mug Pro")
            self.assertEqual(updated.price, 549.0)

        # 3. Deactivate via toggle -> disappears from public store
        deact_resp = self.client.post(f"/admin/product/{new_prod_id}/toggle-status", follow_redirects=True)
        self.assertEqual(deact_resp.status_code, 200)
        products_html = self.client.get("/products").get_data(as_text=True)
        self.assertNotIn("Real Business Ceramic Mug Pro", products_html)
        self.assertIn("No Products Available Yet", products_html)

        # 4. Reactivate via toggle -> returns to public store
        react_resp = self.client.post(f"/admin/product/{new_prod_id}/toggle-status", follow_redirects=True)
        self.assertEqual(react_resp.status_code, 200)
        self.assertIn("Real Business Ceramic Mug Pro", self.client.get("/products").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
