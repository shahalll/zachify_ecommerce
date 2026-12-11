import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class MeeshoFulfillmentTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()
        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            # Customer 1
            self.customer = ecommerce_app.User(
                username="customer_one",
                email="customer1@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            # Customer 2
            self.customer2 = ecommerce_app.User(
                username="customer_two",
                email="customer2@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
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
            # Product A with Meesho Sourcing Data
            self.product_a = ecommerce_app.Product(
                name="Meesho Silk Saree",
                price=999.0,
                image="saree.jpg",
                category="fashion",
                description="Traditional partywear saree",
                stock=10,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/silk-saree-101",
                source_price=499.0,
                is_active=True,
            )
            # Product B with Meesho Sourcing Data
            self.product_b = ecommerce_app.Product(
                name="Wireless Earbuds",
                price=1499.0,
                image="earbuds.jpg",
                category="electronics",
                description="Bluetooth 5.3 earbuds",
                stock=20,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/earbuds-202",
                source_price=699.0,
                is_active=True,
            )

            ecommerce_app.db.session.add_all([self.customer, self.customer2, self.admin, self.product_a, self.product_b])
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.customer2_id = self.customer2.id
            self.admin_id = self.admin.id
            self.product_a_id = self.product_a.id
            self.product_b_id = self.product_b.id

            # Create an Order for Customer 1 with Shipping Details
            self.order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-2026-TEST01",
                status="Processing",
                total_amount=999.0,
                shipping_full_name="Muhammed Shahal",
                shipping_phone="9876543210",
                shipping_email="customer1@example.com",
                shipping_address="Green Valley Villa, 4th Cross",
                shipping_city="Manjeri",
                shipping_state="Kerala",
                shipping_pin="676121",
                payment_method="UPI",
                payment_status="Paid",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(self.order)
            ecommerce_app.db.session.flush()

            self.order_item_a = ecommerce_app.OrderItem(
                order_id=self.order.id,
                product_id=self.product_a_id,
                product_name="Meesho Silk Saree",
                product_image="saree.jpg",
                quantity=1,
                unit_price=999.0,
                total_price=999.0,
            )
            ecommerce_app.db.session.add(self.order_item_a)
            ecommerce_app.db.session.flush()

            # Ensure fulfillment snapshot
            self.fulfillment_a = ecommerce_app.OrderFulfillment(
                order_id=self.order.id,
                order_item_id=self.order_item_a.id,
                product_name="Meesho Silk Saree",
                supplier="Meesho",
                supplier_product_url="https://www.meesho.com/s/p/silk-saree-101",
                supplier_unit_cost=499.0,
                fulfillment_status="Not Ordered",
            )
            ecommerce_app.db.session.add(self.fulfillment_a)
            ecommerce_app.db.session.commit()

            self.order_id = self.order.id
            self.fulfillment_a_id = self.fulfillment_a.id

    def login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "admin_user"
            sess["is_admin"] = True

    def login_customer(self, customer_id=None, username="customer_one"):
        with self.client.session_transaction() as sess:
            sess["user_id"] = customer_id or self.customer_id
            sess["username"] = username
            sess["is_admin"] = False

    def logout(self):
        with self.client.session_transaction() as sess:
            sess.clear()

    # 1. Admin can view fulfillment section
    def test_admin_can_view_fulfillment_section(self):
        self.login_admin()
        res = self.client.get(f"/admin/order/{self.order_id}")
        self.assertEqual(res.status_code, 200)
        html = res.data.decode("utf-8")
        self.assertIn("MEESHO FULFILLMENT &amp; TRACKING", html)
        self.assertIn("Supplier Order ID", html)
        self.assertIn("Actual Supplier Cost", html)
        self.assertIn("Courier Partner", html)
        self.assertIn("AWB / Tracking Number", html)
        self.assertIn("Save Fulfillment Details", html)

    # 2. Normal customer cannot access fulfillment-edit endpoint
    def test_customer_cannot_access_fulfillment_endpoint(self):
        self.login_customer()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "fulfillment_status": "Ordered on Meesho",
            "supplier_order_id": "HACKED-123",
        }, follow_redirects=False)
        self.assertIn(res.status_code, [302, 403])

    # 3. Guest cannot access fulfillment-edit endpoint
    def test_guest_cannot_access_fulfillment_endpoint(self):
        self.logout()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "fulfillment_status": "Ordered on Meesho",
        }, follow_redirects=False)
        self.assertEqual(res.status_code, 302)
        self.assertIn("/login", res.headers.get("Location", ""))

    # 4. Admin can save Meesho Order ID
    def test_admin_can_save_meesho_order_id(self):
        self.login_admin()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "supplier_order_id": "MSH-998877",
            "fulfillment_status": "Ordered on Meesho",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.supplier_order_id, "MSH-998877")
            self.assertEqual(ful.fulfillment_status, "Ordered on Meesho")
            self.assertIsNotNone(ful.ordered_at)

    # 5. Admin can save supplier cost and verify gross profit calculation
    def test_admin_can_save_supplier_cost_and_profit(self):
        self.login_admin()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "supplier_unit_cost": "450.0",
            "fulfillment_status": "Ordered on Meesho",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.supplier_unit_cost, 450.0)
            # Selling price is 999, cost is 450 -> Profit = 549
            self.assertEqual(ful.gross_profit, 549.0)

    # 6. Admin can save courier partner
    def test_admin_can_save_courier_partner(self):
        self.login_admin()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "courier_name": "Delhivery Express",
            "fulfillment_status": "Shipped",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.courier_name, "Delhivery Express")
            self.assertEqual(ful.fulfillment_status, "Shipped")
            self.assertIsNotNone(ful.shipped_at)

    # 7. Admin can save tracking number
    def test_admin_can_save_tracking_number(self):
        self.login_admin()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "tracking_number": "AWB-1234567890",
            "fulfillment_status": "Shipped",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.tracking_number, "AWB-1234567890")

    # 8. Admin can save tracking URL
    def test_admin_can_save_tracking_url(self):
        self.login_admin()
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "tracking_url": "https://www.delhivery.com/track/package/AWB123",
            "fulfillment_status": "Shipped",
        }, follow_redirects=True)
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.tracking_url, "https://www.delhivery.com/track/package/AWB123")

    # 9. Admin can update fulfillment status lifecycle
    def test_admin_update_fulfillment_lifecycle(self):
        self.login_admin()
        statuses = ["Ordered on Meesho", "Shipped", "Out for Delivery", "Delivered"]
        for st in statuses:
            res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
                "fulfillment_id": self.fulfillment_a_id,
                "supplier": "Meesho",
                "fulfillment_status": st,
            }, follow_redirects=True)
            self.assertEqual(res.status_code, 200)

            with ecommerce_app.app.app_context():
                ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
                self.assertEqual(ful.fulfillment_status, st)

    # 10. Customer can see safe fulfillment status and delivery progress
    def test_customer_sees_safe_fulfillment_status(self):
        # Admin sets courier and tracking
        self.login_admin()
        self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "supplier_order_id": "PRIVATE_MEESHO_SECRET_999",
            "supplier_unit_cost": "450.0",
            "courier_name": "Shadowfax Logistics",
            "tracking_number": "SHD-98765432",
            "tracking_url": "https://track.shadowfax.in/SHD98765432",
            "fulfillment_status": "Shipped",
        }, follow_redirects=True)

        # Customer views order
        self.login_customer()
        res = self.client.get(f"/order/{self.order_id}")
        self.assertEqual(res.status_code, 200)
        html = res.data.decode("utf-8")

        self.assertIn("Delivery Progress", html)
        self.assertIn("Shadowfax Logistics", html)
        self.assertIn("SHD-98765432", html)
        self.assertIn("https://track.shadowfax.in/SHD98765432", html)
        self.assertIn("Track Shipment", html)

    # 11. Customer CANNOT see supplier cost
    def test_customer_cannot_see_supplier_cost(self):
        self.login_customer()
        res = self.client.get(f"/order/{self.order_id}")
        html = res.data.decode("utf-8")
        self.assertNotIn("499.0", html)
        self.assertNotIn("450.0", html)
        self.assertNotIn("Meesho Cost", html)
        self.assertNotIn("Supplier Cost", html)

    # 12. Customer CANNOT see profit or admin notes
    def test_customer_cannot_see_profit_or_supplier_order_id(self):
        self.login_admin()
        self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "supplier": "Meesho",
            "supplier_order_id": "SECRET-MEESHO-ID-777",
            "fulfillment_notes": "PRIVATE_SUPPLIER_ADMIN_NOTE_XYZ",
            "fulfillment_status": "Ordered on Meesho",
        }, follow_redirects=True)

        self.login_customer()
        res = self.client.get(f"/order/{self.order_id}")
        html = res.data.decode("utf-8")
        self.assertNotIn("SECRET-MEESHO-ID-777", html)
        self.assertNotIn("PRIVATE_SUPPLIER_ADMIN_NOTE_XYZ", html)
        self.assertNotIn("Gross Product Profit", html)
        self.assertNotIn("Actual profit", html)

    # 13. Copy-address functionality is rendered correctly on Admin Order Details
    def test_copy_address_rendered_on_admin(self):
        self.login_admin()
        res = self.client.get(f"/admin/order/{self.order_id}")
        html = res.data.decode("utf-8")
        self.assertIn("Copy Full Address", html)
        self.assertIn("data-address=", html)
        self.assertIn("Muhammed Shahal", html)
        self.assertIn("9876543210", html)
        self.assertIn("Manjeri", html)
        self.assertIn("676121", html)

    # 14. Meesho product link is rendered correctly for admin and opens in new tab
    def test_meesho_product_link_rendered(self):
        self.login_admin()
        res = self.client.get(f"/admin/order/{self.order_id}")
        html = res.data.decode("utf-8")
        self.assertIn("Open Meesho Product", html)
        self.assertIn("https://www.meesho.com/s/p/silk-saree-101", html)
        self.assertIn('target="_blank"', html)

    # 15. Existing orders without fulfillment records stay read-only on GET and backfill via controlled POST
    def test_existing_orders_without_fulfillments_backfilled(self):
        with ecommerce_app.app.app_context():
            legacy_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-LEGACY-001",
                status="Pending",
                total_amount=1499.0,
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(legacy_order)
            ecommerce_app.db.session.flush()

            item = ecommerce_app.OrderItem(
                order_id=legacy_order.id,
                product_id=self.product_b_id,
                product_name="Wireless Earbuds",
                product_image="earbuds.jpg",
                quantity=1,
                unit_price=1499.0,
                total_price=1499.0,
            )
            ecommerce_app.db.session.add(item)
            ecommerce_app.db.session.commit()
            legacy_order_id = legacy_order.id

        self.login_admin()
        res = self.client.get(f"/admin/order/{legacy_order_id}")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Initialize Fulfillment Records", res.data)

        # GET must NOT modify database records
        with ecommerce_app.app.app_context():
            lo = ecommerce_app.db.session.get(ecommerce_app.Order, legacy_order_id)
            self.assertEqual(len(lo.fulfillments), 0)

        # Controlled POST initializes missing fulfillment records without duplicates
        res_init = self.client.post(f"/admin/order/{legacy_order_id}/fulfillment/init", follow_redirects=True)
        self.assertEqual(res_init.status_code, 200)
        self.client.post(f"/admin/order/{legacy_order_id}/fulfillment/init", follow_redirects=True)

        with ecommerce_app.app.app_context():
            lo = ecommerce_app.db.session.get(ecommerce_app.Order, legacy_order_id)
            self.assertEqual(len(lo.fulfillments), 1)
            self.assertEqual(lo.effective_fulfillment_status, "Not Ordered")
            self.assertEqual(lo.fulfillments[0].supplier_product_url, "https://www.meesho.com/s/p/earbuds-202")

    # 16. Multi-product orders support distinct supplier order IDs and tracking
    def test_multi_product_order_separate_fulfillments(self):
        with ecommerce_app.app.app_context():
            multi_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-MULTI-ITEM",
                status="Processing",
                total_amount=2498.0,
                payment_status="Paid",
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(multi_order)
            ecommerce_app.db.session.flush()

            item1 = ecommerce_app.OrderItem(
                order_id=multi_order.id,
                product_id=self.product_a_id,
                product_name="Meesho Silk Saree",
                product_image="saree.jpg",
                quantity=1,
                unit_price=999.0,
                total_price=999.0,
            )
            item2 = ecommerce_app.OrderItem(
                order_id=multi_order.id,
                product_id=self.product_b_id,
                product_name="Wireless Earbuds",
                product_image="earbuds.jpg",
                quantity=1,
                unit_price=1499.0,
                total_price=1499.0,
            )
            ecommerce_app.db.session.add_all([item1, item2])
            ecommerce_app.db.session.flush()

            ful1 = ecommerce_app.OrderFulfillment(
                order_id=multi_order.id,
                order_item_id=item1.id,
                product_name="Meesho Silk Saree",
                supplier="Meesho",
                supplier_order_id="MSH-SAREE-111",
                supplier_unit_cost=450.0,
                fulfillment_status="Delivered",
            )
            ful2 = ecommerce_app.OrderFulfillment(
                order_id=multi_order.id,
                order_item_id=item2.id,
                product_name="Wireless Earbuds",
                supplier="Meesho",
                supplier_order_id="MSH-EARBUD-222",
                supplier_unit_cost=650.0,
                fulfillment_status="Shipped",
            )
            ecommerce_app.db.session.add_all([ful1, ful2])
            ecommerce_app.db.session.commit()
            m_id = multi_order.id
            f1_id = ful1.id
            f2_id = ful2.id

        with ecommerce_app.app.app_context():
            mo = ecommerce_app.db.session.get(ecommerce_app.Order, m_id)
            self.assertEqual(len(mo.fulfillments), 2)
            self.assertEqual(mo.effective_fulfillment_status, "Shipped")
            f1 = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, f1_id)
            f2 = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, f2_id)
            self.assertEqual(f1.supplier_order_id, "MSH-SAREE-111")
            self.assertEqual(f2.supplier_order_id, "MSH-EARBUD-222")

    # 17. Ready to Fulfill logic verification
    def test_ready_to_fulfill_computed_property(self):
        with ecommerce_app.app.app_context():
            ord_obj = ecommerce_app.db.session.get(ecommerce_app.Order, self.order_id)
            self.assertEqual(ord_obj.payment_status, "Paid")
            self.assertEqual(ord_obj.effective_fulfillment_status, "Not Ordered")
            self.assertTrue(ord_obj.is_ready_to_fulfill)

        self.login_admin()
        res = self.client.get("/admin/orders")
        html = res.data.decode("utf-8")
        self.assertIn("Ready to Fulfill", html)

    # 18. Customer A cannot access or view Customer B's order
    def test_customer_order_ownership_isolation(self):
        self.login_customer(customer_id=self.customer2_id, username="customer_two")
        res = self.client.get(f"/order/{self.order_id}")
        self.assertEqual(res.status_code, 404)

    # 19. Customer cannot forge POST to update fulfillment
    def test_customer_cannot_forge_post_to_update_fulfillment(self):
        self.login_customer(customer_id=self.customer_id)
        res = self.client.post(f"/admin/order/{self.order_id}/fulfillment", data={
            "fulfillment_id": self.fulfillment_a_id,
            "fulfillment_status": "Delivered",
            "supplier_order_id": "FORGED_ID",
        })
        self.assertIn(res.status_code, [302, 403])

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertNotEqual(ful.supplier_order_id, "FORGED_ID")

    # 20. Admin can use dedicated Mark as Ordered quick action route
    def test_admin_mark_as_ordered_quick_action_dedicated_route(self):
        self.login_admin()
        res = self.client.post(
            f"/admin/order/{self.order_id}/fulfillment/{self.fulfillment_a_id}/mark-ordered",
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)
        html = res.data.decode("utf-8")
        self.assertIn("marked as &#39;Ordered on Meesho&#39;!", html)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.fulfillment_status, "Ordered on Meesho")
            self.assertIsNotNone(ful.ordered_at)

            ord_obj = ecommerce_app.db.session.get(ecommerce_app.Order, self.order_id)
            self.assertEqual(ord_obj.status, "Processing")

    # 21. Admin can use Mark as Ordered quick action from inside the form
    def test_admin_mark_as_ordered_quick_action_form_override(self):
        self.login_admin()
        res = self.client.post(
            f"/admin/order/{self.order_id}/fulfillment",
            data={
                "fulfillment_id": self.fulfillment_a_id,
                "supplier": "Meesho",
                "supplier_order_id": "MSH-QUICK-FORM-99",
                "fulfillment_status": "Not Ordered",  # dropdown was left at default
                "quick_mark_ordered": "1",  # quick action button was clicked
            },
            follow_redirects=True,
        )
        self.assertEqual(res.status_code, 200)

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.fulfillment_status, "Ordered on Meesho")
            self.assertEqual(ful.supplier_order_id, "MSH-QUICK-FORM-99")
            self.assertIsNotNone(ful.ordered_at)

    # 22. Admin can view, edit, and save the Meesho product URL on the order details page
    def test_admin_can_edit_and_save_meesho_url(self):
        self.login_admin()

        # Step A: View order and ensure editable supplier_product_url input is present
        res_view = self.client.get(f"/admin/order/{self.order_id}")
        self.assertEqual(res_view.status_code, 200)
        html_view = res_view.data.decode("utf-8")
        self.assertIn('name="supplier_product_url"', html_view)
        self.assertIn("https://www.meesho.com/s/p/silk-saree-101", html_view)

        # Step B: Admin updates to a new Meesho product URL
        updated_url = "https://www.meesho.com/s/p/updated-silk-saree-2026"
        res_update = self.client.post(
            f"/admin/order/{self.order_id}/fulfillment",
            data={
                "fulfillment_id": self.fulfillment_a_id,
                "supplier": "Meesho",
                "supplier_product_url": updated_url,
                "fulfillment_status": "Not Ordered",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_update.status_code, 200)

        # Step C: Verify persistence in database
        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.supplier_product_url, updated_url)

        # Step D: Verify new URL is rendered on order page and Open Meesho links to it
        res_refresh = self.client.get(f"/admin/order/{self.order_id}")
        html_refresh = res_refresh.data.decode("utf-8")
        self.assertIn(updated_url, html_refresh)

    # 23. Customer cannot access the dedicated Mark as Ordered route
    def test_customer_cannot_mark_as_ordered_quick_action(self):
        self.login_customer(customer_id=self.customer_id)
        res = self.client.post(
            f"/admin/order/{self.order_id}/fulfillment/{self.fulfillment_a_id}/mark-ordered",
            follow_redirects=False,
        )
        self.assertIn(res.status_code, [302, 403])

        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, self.fulfillment_a_id)
            self.assertEqual(ful.fulfillment_status, "Not Ordered")


if __name__ == "__main__":
    unittest.main()

