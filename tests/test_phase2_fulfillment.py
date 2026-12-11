import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class Phase2MeeshoFulfillmentTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            self.customer = ecommerce_app.User(
                username="phase2_buyer",
                email="phase2buyer@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.other_customer = ecommerce_app.User(
                username="phase2_other",
                email="phase2other@example.com",
                password=ecommerce_app.generate_password_hash("pass123"),
                is_admin=False,
                created_at=datetime.utcnow(),
            )
            self.admin = ecommerce_app.User(
                username="phase2_admin",
                email="phase2admin@example.com",
                password=ecommerce_app.generate_password_hash("admin123"),
                is_admin=True,
                created_at=datetime.utcnow(),
            )
            self.prod1 = ecommerce_app.Product(
                name="Meesho Silk Kurta",
                price=1299.0,
                image="shoe.jpg",
                category="fashion",
                description="Embroidered kurta",
                stock=10,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/silk-kurta",
                source_price=699.0,
                is_active=True,
            )
            self.prod2 = ecommerce_app.Product(
                name="Bluetooth Neckband",
                price=899.0,
                image="headphone.jpg",
                category="electronics",
                description="Wireless audio neckband",
                stock=15,
                source_platform="Meesho",
                source_product_url="https://www.meesho.com/s/p/neckband",
                source_price=449.0,
                is_active=True,
            )
            ecommerce_app.db.session.add_all([self.customer, self.other_customer, self.admin, self.prod1, self.prod2])
            ecommerce_app.db.session.commit()

            self.customer_id = self.customer.id
            self.other_customer_id = self.other_customer.id
            self.admin_id = self.admin.id
            self.prod1_id = self.prod1.id
            self.prod2_id = self.prod2.id

    def login_admin(self):
        with self.client.session_transaction() as sess:
            sess["user_id"] = self.admin_id
            sess["username"] = "phase2_admin"

    def login_customer(self, uid=None):
        with self.client.session_transaction() as sess:
            sess.pop("_flashes", None)
            sess["user_id"] = uid or self.customer_id
            sess["username"] = "phase2_buyer"

    def _create_order(
        self,
        order_number,
        payment_method="Cash on Delivery",
        payment_status="Pending",
        status="Pending",
        products=None,
    ):
        products = products or [(self.prod1_id, "Meesho Silk Kurta", 1299.0, 699.0)]
        with ecommerce_app.app.app_context():
            order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number=order_number,
                status=status,
                total_amount=sum(p[2] for p in products),
                shipping_full_name="Aarav Nair",
                shipping_email="phase2buyer@example.com",
                shipping_phone="9876543210",
                shipping_address="15 MG Road",
                shipping_city="Kochi",
                shipping_state="Kerala",
                shipping_pin="682001",
                payment_method=payment_method,
                payment_status=payment_status,
                created_at=datetime.utcnow(),
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            ful_ids = []
            for pid, pname, uprice, scost in products:
                item = ecommerce_app.OrderItem(
                    order_id=order.id,
                    product_id=pid,
                    product_name=pname,
                    product_image="shoe.jpg",
                    quantity=1,
                    unit_price=uprice,
                    total_price=uprice,
                )
                ecommerce_app.db.session.add(item)
                ecommerce_app.db.session.flush()
                ful = ecommerce_app.OrderFulfillment(
                    order_id=order.id,
                    order_item_id=item.id,
                    product_name=pname,
                    supplier="Meesho",
                    supplier_product_url="https://www.meesho.com/s/p/item",
                    supplier_unit_cost=scost,
                    fulfillment_status="Not Ordered",
                )
                ecommerce_app.db.session.add(ful)
                ecommerce_app.db.session.flush()
                ful_ids.append(ful.id)
            ecommerce_app.db.session.commit()
            return order.id, ful_ids

    # 1. COD fulfillment eligibility (without marking COD as Paid)
    def test_cod_fulfillment_eligibility_and_cancelled_exclusion(self):
        cod_ok_id, _ = self._create_order("ZACH-COD-OK", payment_method="Cash on Delivery", payment_status="Pending", status="Pending")
        cod_cancelled_id, _ = self._create_order("ZACH-COD-CANC", payment_method="Cash on Delivery", payment_status="Pending", status="Cancelled")
        cod_failed_id, _ = self._create_order("ZACH-COD-FAIL", payment_method="Cash on Delivery", payment_status="Failed", status="Pending")

        with ecommerce_app.app.app_context():
            cod_ok = ecommerce_app.db.session.get(ecommerce_app.Order, cod_ok_id)
            cod_canc = ecommerce_app.db.session.get(ecommerce_app.Order, cod_cancelled_id)
            cod_fail = ecommerce_app.db.session.get(ecommerce_app.Order, cod_failed_id)

            self.assertTrue(cod_ok.is_ready_to_fulfill)
            self.assertEqual(cod_ok.payment_status, "Pending")  # Never treated as Paid
            self.assertFalse(cod_canc.is_ready_to_fulfill)
            self.assertFalse(cod_fail.is_ready_to_fulfill)

        self.login_admin()
        res = self.client.get("/admin/orders?fulfillment_status=ready_to_fulfill")
        html = res.get_data(as_text=True)
        self.assertIn("ZACH-COD-OK", html)
        self.assertNotIn("ZACH-COD-CANC", html)
        self.assertNotIn("ZACH-COD-FAIL", html)

    # 2. Prepaid fulfillment eligibility
    def test_prepaid_fulfillment_eligibility(self):
        upi_verifying_id, _ = self._create_order("ZACH-UPI-WAIT", payment_method="UPI", payment_status="Verification Required")
        upi_paid_id, _ = self._create_order("ZACH-UPI-PAID", payment_method="UPI", payment_status="Paid")
        upi_failed_id, _ = self._create_order("ZACH-UPI-FAIL", payment_method="UPI", payment_status="Failed")

        with ecommerce_app.app.app_context():
            self.assertFalse(ecommerce_app.db.session.get(ecommerce_app.Order, upi_verifying_id).is_ready_to_fulfill)
            self.assertTrue(ecommerce_app.db.session.get(ecommerce_app.Order, upi_paid_id).is_ready_to_fulfill)
            self.assertFalse(ecommerce_app.db.session.get(ecommerce_app.Order, upi_failed_id).is_ready_to_fulfill)

    # 3 & 4 & 5. Multi-item partial shipment, partial delivery, and parent order sync
    def test_multi_item_partial_shipment_delivery_and_parent_sync(self):
        order_id, ful_ids = self._create_order(
            "ZACH-MULTI-01",
            payment_method="UPI",
            payment_status="Paid",
            status="Processing",
            products=[
                (self.prod1_id, "Meesho Silk Kurta", 1299.0, 699.0),
                (self.prod2_id, "Bluetooth Neckband", 899.0, 449.0),
            ],
        )
        f1_id, f2_id = ful_ids

        self.login_admin()

        # Item 1 Shipped, Item 2 Not Ordered -> Partially Shipped
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f1_id,
                "supplier": "Meesho",
                "courier_name": "Delhivery",
                "tracking_number": "DLV-111",
                "tracking_url": "https://track.delhivery.com/DLV-111",
                "fulfillment_status": "Shipped",
            },
        )
        with ecommerce_app.app.app_context():
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            self.assertEqual(o.effective_fulfillment_status, "Partially Shipped")
            self.assertEqual(o.status, "Shipped")

        # Item 1 Delivered, Item 2 still Not Ordered -> Partially Delivered; parent NOT prematurely Delivered
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f1_id,
                "supplier": "Meesho",
                "courier_name": "Delhivery",
                "tracking_number": "DLV-111",
                "tracking_url": "https://track.delhivery.com/DLV-111",
                "fulfillment_status": "Delivered",
            },
        )
        with ecommerce_app.app.app_context():
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            self.assertEqual(o.effective_fulfillment_status, "Partially Delivered")
            self.assertNotEqual(o.status, "Delivered")

        # Item 2 Delivered -> NOW both delivered -> effective Delivered & parent order Delivered
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f2_id,
                "supplier": "Meesho",
                "courier_name": "Shadowfax",
                "tracking_number": "SHD-222",
                "tracking_url": "https://track.shadowfax.in/SHD-222",
                "fulfillment_status": "Delivered",
            },
        )
        with ecommerce_app.app.app_context():
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            self.assertEqual(o.effective_fulfillment_status, "Delivered")
            self.assertEqual(o.status, "Delivered")

    # 6. Multiple customer tracking cards without exposing supplier info
    def test_customer_sees_multiple_tracking_cards_without_supplier_leaks(self):
        order_id, ful_ids = self._create_order(
            "ZACH-TRACK-2",
            payment_method="Cash on Delivery",
            payment_status="Pending",
            status="Shipped",
            products=[
                (self.prod1_id, "Meesho Silk Kurta", 1299.0, 699.0),
                (self.prod2_id, "Bluetooth Neckband", 899.0, 449.0),
            ],
        )
        f1_id, f2_id = ful_ids

        self.login_admin()
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f1_id,
                "supplier": "Meesho",
                "supplier_order_id": "SECRET-MSH-101",
                "supplier_unit_cost": "699.0",
                "fulfillment_notes": "PRIVATE_ADMIN_NOTE_A",
                "courier_name": "Delhivery",
                "tracking_number": "AWB-KURTA-1",
                "tracking_url": "https://track.delhivery.com/AWB-KURTA-1",
                "fulfillment_status": "Shipped",
            },
        )
        self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": f2_id,
                "supplier": "Meesho",
                "supplier_order_id": "SECRET-MSH-202",
                "supplier_unit_cost": "449.0",
                "fulfillment_notes": "PRIVATE_ADMIN_NOTE_B",
                "courier_name": "Xpressbees",
                "tracking_number": "AWB-NECK-2",
                "tracking_url": "https://track.xpressbees.com/AWB-NECK-2",
                "fulfillment_status": "Ordered on Meesho",
            },
        )

        self.login_customer()
        res = self.client.get(f"/order/{order_id}")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        # Both tracking cards visible
        self.assertEqual(html.count("customer-shipment-card"), 2)
        self.assertIn("Delhivery", html)
        self.assertIn("AWB-KURTA-1", html)
        self.assertIn("https://track.delhivery.com/AWB-KURTA-1", html)
        self.assertIn("Xpressbees", html)
        self.assertIn("AWB-NECK-2", html)
        self.assertIn("https://track.xpressbees.com/AWB-NECK-2", html)

        # COD-appropriate wording (never says Payment Confirmed Pending)
        self.assertIn("Pay on Delivery", html)
        self.assertNotIn("Payment Confirmed", html)

        # Safe fulfillment label ("Preparing Order" instead of "Ordered on Meesho")
        self.assertIn("Preparing Order", html)
        self.assertNotIn("Ordered on Meesho", html)

        # Zero supplier leaks
        self.assertNotIn("SECRET-MSH-101", html)
        self.assertNotIn("SECRET-MSH-202", html)
        self.assertNotIn("PRIVATE_ADMIN_NOTE_A", html)
        self.assertNotIn("PRIVATE_ADMIN_NOTE_B", html)
        self.assertNotIn("699.0", html)
        self.assertNotIn("449.0", html)

    # 7. Cancelled and Returned fulfillment states on customer view
    def test_cancelled_and_returned_customer_states(self):
        canc_id, ful_c = self._create_order("ZACH-CANC-STATE", status="Cancelled")
        ret_id, ful_r = self._create_order("ZACH-RET-STATE", payment_method="UPI", payment_status="Paid", status="Delivered")

        self.login_admin()
        self.client.post(
            f"/admin/order/{canc_id}/fulfillment",
            data={"fulfillment_id": ful_c[0], "supplier": "Meesho", "fulfillment_status": "Cancelled"},
        )
        self.client.post(
            f"/admin/order/{ret_id}/fulfillment",
            data={"fulfillment_id": ful_r[0], "supplier": "Meesho", "fulfillment_status": "Returned"},
        )

        self.login_customer()
        canc_html = self.client.get(f"/order/{canc_id}").get_data(as_text=True)
        self.assertIn("Order Cancelled", canc_html)

        ret_html = self.client.get(f"/order/{ret_id}").get_data(as_text=True)
        self.assertIn("Returned", ret_html)

    # 8. Supplier order ID search & 10. Admin summary counts stay overall
    def test_supplier_order_id_search_and_overall_summary_counts(self):
        o1_id, f1 = self._create_order("ZACH-SRCH-1", payment_method="UPI", payment_status="Paid", status="Shipped")
        o2_id, _ = self._create_order("ZACH-SRCH-2", payment_method="Cash on Delivery", payment_status="Pending", status="Delivered")

        self.login_admin()
        self.client.post(
            f"/admin/order/{o1_id}/fulfillment",
            data={
                "fulfillment_id": f1[0],
                "supplier": "Meesho",
                "supplier_order_id": "MSH-SEARCH-99881",
                "fulfillment_status": "Shipped",
            },
        )

        res = self.client.get("/admin/orders?q=MSH-SEARCH-99881")
        self.assertEqual(res.status_code, 200)
        html = res.get_data(as_text=True)

        # Filtered table shows only matching order
        self.assertIn("ZACH-SRCH-1", html)
        self.assertNotIn("ZACH-SRCH-2", html)
        self.assertIn("Orders List (1)", html)

        # Summary cards show OVERALL counts (2 total, 1 shipped, 1 delivered)
        self.assertIn("<h2>2</h2>\n            <p>Total Orders</p>", html)
        self.assertIn("<h2>1</h2>\n            <p>Shipped</p>", html)
        self.assertIn("<h2>1</h2>\n            <p>Delivered</p>", html)

    # 9. Tracking URL backend validation
    def test_tracking_url_validation_rejects_invalid_and_accepts_http_https(self):
        order_id, ful_ids = self._create_order("ZACH-URL-TEST", payment_method="UPI", payment_status="Paid")
        self.login_admin()

        for bad_url in ["javascript:alert(1)", "ftp://files.example.com/123", "not a valid url", "delhivery.com/no-scheme"]:
            res = self.client.post(
                f"/admin/order/{order_id}/fulfillment",
                data={
                    "fulfillment_id": ful_ids[0],
                    "supplier": "Meesho",
                    "tracking_url": bad_url,
                    "fulfillment_status": "Shipped",
                },
                follow_redirects=True,
            )
            self.assertIn(b"Invalid tracking URL", res.data)
            with ecommerce_app.app.app_context():
                ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, ful_ids[0])
                self.assertIsNone(ful.tracking_url)

        # Valid HTTPS URL succeeds
        res_ok = self.client.post(
            f"/admin/order/{order_id}/fulfillment",
            data={
                "fulfillment_id": ful_ids[0],
                "supplier": "Meesho",
                "tracking_url": "https://track.delhivery.com/AWB-VALID-1",
                "fulfillment_status": "Shipped",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_ok.status_code, 200)
        with ecommerce_app.app.app_context():
            ful = ecommerce_app.db.session.get(ecommerce_app.OrderFulfillment, ful_ids[0])
            self.assertEqual(ful.tracking_url, "https://track.delhivery.com/AWB-VALID-1")

    # 11. Admin WhatsApp link, GET read-only safety, duplicate fulfillment prevention & authorization
    def test_admin_whatsapp_link_no_duplicate_fulfillments_and_auth(self):
        order_id, ful_ids = self._create_order("ZACH-WA-ADMIN", payment_method="Cash on Delivery", payment_status="Pending")

        # Configure WhatsApp number
        with ecommerce_app.app.app_context():
            st = ecommerce_app.PaymentSetting.get_settings()
            st.whatsapp_number = "+91 9000011111"
            ecommerce_app.db.session.commit()

            # Calling ensure_order_fulfillments twice does not duplicate rows
            o = ecommerce_app.db.session.get(ecommerce_app.Order, order_id)
            ecommerce_app.ensure_order_fulfillments(o)
            ecommerce_app.ensure_order_fulfillments(o)
            self.assertEqual(ecommerce_app.OrderFulfillment.query.filter_by(order_id=order_id).count(), 1)

        # GET /admin/orders does not create DB records for legacy order lacking fulfillment
        with ecommerce_app.app.app_context():
            legacy_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-GET-READONLY",
                status="Pending",
                total_amount=500.0,
            )
            ecommerce_app.db.session.add(legacy_order)
            ecommerce_app.db.session.flush()
            ecommerce_app.db.session.add(
                ecommerce_app.OrderItem(
                    order_id=legacy_order.id,
                    product_id=self.prod1_id,
                    product_name="Meesho Silk Kurta",
                    product_image="shoe.jpg",
                    quantity=1,
                    unit_price=500.0,
                    total_price=500.0,
                )
            )
            ecommerce_app.db.session.commit()
            legacy_id = legacy_order.id

        self.login_admin()
        self.client.get("/admin/orders")
        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.OrderFulfillment.query.filter_by(order_id=legacy_id).count(), 0)

        # Admin order details includes WhatsApp customer link
        details_html = self.client.get(f"/admin/order/{order_id}").get_data(as_text=True)
        self.assertIn("contactCustomerWhatsAppBtn", details_html)
        self.assertIn("https://wa.me/919876543210?text=", details_html)

        # Non-admin customer blocked from all admin fulfillment actions
        self.login_customer()
        self.assertEqual(
            self.client.post(f"/admin/order/{order_id}/fulfillment", data={"fulfillment_id": ful_ids[0]}).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/admin/order/{order_id}/fulfillment/{ful_ids[0]}/mark-ordered").status_code,
            403,
        )

    # 12. Part A Cleanup: GET /admin/order/<id> never mutates DB; POST init is authorized, CSRF-protected, and idempotent
    def test_admin_order_details_get_is_readonly_and_post_init_works(self):
        with ecommerce_app.app.app_context():
            legacy_order = ecommerce_app.Order(
                user_id=self.customer_id,
                order_number="ZACH-LEGACY-RO",
                status="Pending",
                total_amount=1299.0,
            )
            ecommerce_app.db.session.add(legacy_order)
            ecommerce_app.db.session.flush()
            item = ecommerce_app.OrderItem(
                order_id=legacy_order.id,
                product_id=self.prod1_id,
                product_name="Meesho Silk Kurta",
                product_image="shoe.jpg",
                quantity=1,
                unit_price=1299.0,
                total_price=1299.0,
            )
            ecommerce_app.db.session.add(item)
            ecommerce_app.db.session.commit()
            legacy_id = legacy_order.id
            legacy_item_id = item.id

        # Guest & customer cannot call POST /fulfillment/init
        self.assertEqual(self.client.post(f"/admin/order/{legacy_id}/fulfillment/init").status_code, 302)
        self.login_customer()
        self.assertEqual(self.client.post(f"/admin/order/{legacy_id}/fulfillment/init").status_code, 403)

        # Admin GET /admin/order/<id> renders cleanly without writing DB records
        self.login_admin()
        res_get = self.client.get(f"/admin/order/{legacy_id}")
        self.assertEqual(res_get.status_code, 200)
        self.assertIn(b"Initialize Fulfillment Records", res_get.data)
        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.OrderFulfillment.query.filter_by(order_id=legacy_id).count(), 0)

        # GET on /fulfillment/init is disallowed
        self.assertEqual(self.client.get(f"/admin/order/{legacy_id}/fulfillment/init").status_code, 405)

        # CSRF enforced on /fulfillment/init
        ecommerce_app.app.config["WTF_CSRF_ENABLED"] = True
        try:
            self.assertEqual(self.client.post(f"/admin/order/{legacy_id}/fulfillment/init").status_code, 400)
        finally:
            ecommerce_app.app.config["WTF_CSRF_ENABLED"] = False

        # Saving fulfillment directly via order_item_id creates exactly 1 fulfillment record
        res_save = self.client.post(
            f"/admin/order/{legacy_id}/fulfillment",
            data={
                "order_item_id": legacy_item_id,
                "supplier": "Meesho",
                "supplier_order_id": "MSH-LEGACY-OK",
                "fulfillment_status": "Ordered on Meesho",
            },
            follow_redirects=True,
        )
        self.assertEqual(res_save.status_code, 200)
        self.client.post(f"/admin/order/{legacy_id}/fulfillment/init", follow_redirects=True)
        with ecommerce_app.app.app_context():
            fulfillments = ecommerce_app.OrderFulfillment.query.filter_by(order_id=legacy_id).all()
            self.assertEqual(len(fulfillments), 1)
            self.assertEqual(fulfillments[0].supplier_order_id, "MSH-LEGACY-OK")


if __name__ == "__main__":
    unittest.main()
