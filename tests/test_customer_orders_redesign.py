import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class CustomerOrdersRedesignTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            # Create User 1 (Primary test customer)
            self.user1 = ecommerce_app.User(
                username="zach_customer",
                email="zach@example.com",
                password=ecommerce_app.generate_password_hash("password123"),
                created_at=datetime.utcnow(),
            )
            # Create User 2 (Different customer to verify isolation)
            self.user2 = ecommerce_app.User(
                username="other_customer",
                email="other@example.com",
                password=ecommerce_app.generate_password_hash("password123"),
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add_all([self.user1, self.user2])
            ecommerce_app.db.session.commit()

            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

            # Create sample products
            self.prod1 = ecommerce_app.Product(
                name="Dell Inspiron Laptop",
                price=55000.0,
                image="laptop.jpg",
                category="electronics",
                description="High performance laptop",
                stock=5,
            )
            self.prod2 = ecommerce_app.Product(
                name="Wireless Headphones",
                price=3499.0,
                image="headphone.jpg",
                category="electronics",
                description="Noise cancelling",
                stock=10,
            )
            ecommerce_app.db.session.add_all([self.prod1, self.prod2])
            ecommerce_app.db.session.commit()

            # Create Orders for User 1
            self.order1 = ecommerce_app.Order(
                user_id=self.user1_id,
                order_number="ZACH-ORD-101",
                status="Processing",
                total_amount=55000.0,
                payment_method="Cash on Delivery",
                payment_status="Pending",
                created_at=datetime.utcnow(),
            )
            self.order2 = ecommerce_app.Order(
                user_id=self.user1_id,
                order_number="ZACH-ORD-102",
                status="Delivered",
                total_amount=6998.0,
                payment_method="UPI / QR Code",
                payment_status="Paid",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add_all([self.order1, self.order2])
            ecommerce_app.db.session.commit()

            # Add OrderItems for Order 1
            item1 = ecommerce_app.OrderItem(
                order_id=self.order1.id,
                product_id=self.prod1.id,
                product_name=self.prod1.name,
                product_image=self.prod1.image,
                quantity=1,
                unit_price=55000.0,
                total_price=55000.0,
            )
            # Add OrderItems for Order 2 (Multiple items)
            item2 = ecommerce_app.OrderItem(
                order_id=self.order2.id,
                product_id=self.prod2.id,
                product_name=self.prod2.name,
                product_image=self.prod2.image,
                quantity=2,
                unit_price=3499.0,
                total_price=6998.0,
            )
            ecommerce_app.db.session.add_all([item1, item2])
            ecommerce_app.db.session.commit()

            # Create Order for User 2 (Should NOT be visible to User 1)
            self.order_other = ecommerce_app.Order(
                user_id=self.user2_id,
                order_number="ZACH-ORD-999-SECRET",
                status="Shipped",
                total_amount=99999.0,
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(self.order_other)
            ecommerce_app.db.session.commit()
            self.order1_id = self.order1.id
            self.order2_id = self.order2.id
            self.order_other_id = self.order_other.id

    def test_guest_redirected_to_login(self):
        """Guest visiting /orders must be redirected to login page."""
        response = self.client.get("/orders", follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/login", response.headers["Location"])

    def test_logged_in_customer_sees_only_own_orders(self):
        """Customer sees their own orders and NEVER other users' orders."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            response = client.get("/orders")
            self.assertEqual(response.status_code, 200)
            # User 1 orders visible
            self.assertIn(b"ZACH-ORD-101", response.data)
            self.assertIn(b"ZACH-ORD-102", response.data)
            self.assertIn(b"Dell Inspiron Laptop", response.data)
            self.assertIn(b"Wireless Headphones", response.data)
            # User 2 order NOT visible
            self.assertNotIn(b"ZACH-ORD-999-SECRET", response.data)
            # Customer ID must not be leaked
            self.assertNotIn(f"Customer ID: #{self.user1_id}".encode(), response.data)

    def test_summary_metrics_calculated_accurately(self):
        """Verify compact summary counts for total, processing, and delivered orders."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            response = client.get("/orders")
            self.assertEqual(response.status_code, 200)
            # Total orders: 2
            self.assertIn(b'id="summaryTotalOrders">2<', response.data)
            # Processing orders: 1
            self.assertIn(b'id="summaryProcessingOrders">1<', response.data)
            # Delivered orders: 1
            self.assertIn(b'id="summaryDeliveredOrders">1<', response.data)

    def test_server_side_search_filtering(self):
        """Verify searching by order number and product name."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            # Search by order number ZACH-ORD-101
            resp_search1 = client.get("/orders?q=101")
            self.assertEqual(resp_search1.status_code, 200)
            self.assertIn(b"ZACH-ORD-101", resp_search1.data)
            self.assertNotIn(b"ZACH-ORD-102", resp_search1.data)

            # Search by product name 'Headphones'
            resp_search2 = client.get("/orders?q=Headphones")
            self.assertEqual(resp_search2.status_code, 200)
            self.assertIn(b"ZACH-ORD-102", resp_search2.data)
            self.assertNotIn(b"ZACH-ORD-101", resp_search2.data)

    def test_server_side_status_filtering(self):
        """Verify filtering by order status."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            # Filter by Processing
            resp_proc = client.get("/orders?status=Processing")
            self.assertEqual(resp_proc.status_code, 200)
            self.assertIn(b"ZACH-ORD-101", resp_proc.data)
            self.assertNotIn(b"ZACH-ORD-102", resp_proc.data)

            # Filter by Delivered
            resp_del = client.get("/orders?status=Delivered")
            self.assertEqual(resp_del.status_code, 200)
            self.assertIn(b"ZACH-ORD-102", resp_del.data)
            self.assertNotIn(b"ZACH-ORD-101", resp_del.data)

    def test_empty_search_results_state(self):
        """Verify filter empty state when search returns no matches."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            response = client.get("/orders?q=NonExistentOrderXYZ")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"No matching orders found", response.data)
            self.assertIn(b"Clear All Filters", response.data)

    def test_zero_orders_empty_state(self):
        """Verify friendly empty state when a customer has placed zero orders."""
        with ecommerce_app.app.app_context():
            new_user = ecommerce_app.User(
                username="brand_new_user",
                email="brandnew@example.com",
                password=ecommerce_app.generate_password_hash("password123"),
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(new_user)
            ecommerce_app.db.session.commit()
            new_user_id = new_user.id

        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = new_user_id
                session["username"] = "brand_new_user"

            response = client.get("/orders")
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"No orders yet", response.data)
            self.assertIn(b"You haven't placed any orders yet.", response.data)
            self.assertIn(b"Browse Products", response.data)

    def test_view_details_link_and_detail_route(self):
        """Verify 'View Details' links to order_details page correctly."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            # Check orders list has link
            response = client.get("/orders")
            self.assertIn(f"/order_details/{self.order1_id}".encode(), response.data)

            # Follow to order details
            detail_resp = client.get(f"/order_details/{self.order1_id}")
            self.assertEqual(detail_resp.status_code, 200)
            self.assertIn(b"ZACH-ORD-101", detail_resp.data)
            self.assertIn(b"Dell Inspiron Laptop", detail_resp.data)

    def test_order_details_and_success_preserve_six_step_tracking_and_responsive_classes(self):
        """Verify 6-step tracker classes and customer order success layout render cleanly."""
        with self.client as client:
            with client.session_transaction() as session:
                session["user_id"] = self.user1_id
                session["username"] = "zach_customer"

            detail_html = client.get(f"/order_details/{self.order1_id}").get_data(as_text=True)
            self.assertEqual(detail_html.count('class="order-step-item"'), 6)
            self.assertEqual(detail_html.count('class="order-step-circle"'), 6)
            for step_text in ("Order Placed", "Order Processing", "Shipped", "Out for Delivery", "Delivered"):
                self.assertIn(step_text, detail_html)

            success_resp = client.get(f"/order-success/{self.order1_id}")
            self.assertEqual(success_resp.status_code, 200)
            success_html = success_resp.get_data(as_text=True)
            self.assertIn('class="order-success-shell"', success_html)
            self.assertIn('class="success-meta-grid"', success_html)
            self.assertIn("ZACH-ORD-101", success_html)


if __name__ == "__main__":
    unittest.main()
