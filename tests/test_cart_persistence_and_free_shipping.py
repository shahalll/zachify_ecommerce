import io
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class CartPersistenceAndFreeShippingTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            settings = ecommerce_app.PaymentSetting.get_settings()
            settings.is_upi_enabled = True
            settings.is_cod_enabled = True

            self.user_a = ecommerce_app.User(
                username="buyer_alpha",
                email="alpha@example.com",
                password=ecommerce_app.generate_password_hash("AlphaPass123!"),
                is_admin=False,
            )
            self.user_b = ecommerce_app.User(
                username="buyer_beta",
                email="beta@example.com",
                password=ecommerce_app.generate_password_hash("BetaPass123!"),
                is_admin=False,
            )
            self.admin = ecommerce_app.User(
                username="shop_admin",
                email="shopadmin@example.com",
                password=ecommerce_app.generate_password_hash("AdminPass123!"),
                is_admin=True,
            )
            self.p_small = ecommerce_app.Product(
                name="Wireless Mouse",
                price=1500.0,
                image="laptop.jpg",
                category="electronics",
                description="Ergonomic wireless mouse",
                stock=10,
                is_active=True,
            )
            self.p_medium = ecommerce_app.Product(
                name="Studio Monitor",
                price=35000.0,
                image="laptop.jpg",
                category="electronics",
                description="4K creator monitor",
                stock=5,
                is_active=True,
            )
            self.p_large = ecommerce_app.Product(
                name="Creator Laptop",
                price=60000.0,
                image="laptop.jpg",
                category="electronics",
                description="High-performance laptop",
                stock=4,
                is_active=True,
            )

            ecommerce_app.db.session.add_all([
                self.user_a,
                self.user_b,
                self.admin,
                self.p_small,
                self.p_medium,
                self.p_large,
            ])
            ecommerce_app.db.session.commit()

            self.user_a_id = self.user_a.id
            self.user_b_id = self.user_b.id
            self.admin_id = self.admin.id
            self.p_small_id = self.p_small.id
            self.p_medium_id = self.p_medium.id
            self.p_large_id = self.p_large.id

    def _login(self, email, password):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=False,
        )

    def _logout(self):
        return self.client.post("/logout", follow_redirects=False)

    # ------------------------------------------------------------------
    # ISSUE 1: CART PERSISTENCE TESTS
    # ------------------------------------------------------------------

    def test_cart_persists_across_logout_and_login_with_exact_quantities(self):
        """Logged-in user cart items and quantities persist in DB across logout and re-login."""
        res_login = self._login("alpha@example.com", "AlphaPass123!")
        self.assertEqual(res_login.status_code, 302)

        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "3"})
        self.client.post(f"/add_to_cart/{self.p_medium_id}", data={"quantity": "1"})

        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 3, self.p_medium_id: 1})

        # Logout clears session completely
        self._logout()
        with self.client.session_transaction() as sess:
            self.assertNotIn("user_id", sess)
            self.assertEqual(sess.get("cart", {}), {})

        # Logged-out cart page is empty
        guest_cart = self.client.get("/cart")
        self.assertIn(b"Your cart is empty", guest_cart.data)

        # Log back in -> exact DB cart is restored
        self._login("alpha@example.com", "AlphaPass123!")
        cart_res = self.client.get("/cart")
        self.assertEqual(cart_res.status_code, 200)
        self.assertIn(b"Wireless Mouse", cart_res.data)
        self.assertIn(b"Studio Monitor", cart_res.data)
        # 3 * 1500 + 1 * 35000 = 39500 subtotal, 10% discount = 3950, shipping = 0 -> 35550.00
        self.assertIn(b"35550.00", cart_res.data)

        with self.client.session_transaction() as sess:
            self.assertEqual(sess.get("cart"), {str(self.p_small_id): 3, str(self.p_medium_id): 1})

    def test_carts_are_strictly_isolated_between_different_users(self):
        """Different users never see each other's persisted cart items."""
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "2"})
        self._logout()

        self._login("beta@example.com", "BetaPass123!")
        beta_cart = self.client.get("/cart")
        self.assertNotIn(b"Wireless Mouse", beta_cart.data)
        self.assertIn(b"Your cart is empty", beta_cart.data)

        self.client.post(f"/add_to_cart/{self.p_large_id}", data={"quantity": "1"})
        self._logout()

        # Re-login as Alpha -> still has only Wireless Mouse x2
        self._login("alpha@example.com", "AlphaPass123!")
        alpha_cart = self.client.get("/cart")
        self.assertIn(b"Wireless Mouse", alpha_cart.data)
        self.assertNotIn(b"Creator Laptop", alpha_cart.data)

    def test_quantity_updates_and_item_removal_persist_across_sessions(self):
        """Increasing, decreasing, and removing cart items persists across logout/login."""
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "2"})
        self.client.post(f"/add_to_cart/{self.p_medium_id}", data={"quantity": "2"})

        self.client.post(f"/increase_quantity/{self.p_small_id}")  # small -> 3
        self.client.post(f"/decrease_quantity/{self.p_medium_id}")  # medium -> 1
        self.client.post(f"/remove_from_cart/{self.p_medium_id}")  # medium removed

        self._logout()
        self._login("alpha@example.com", "AlphaPass123!")

        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 3})

        cart_res = self.client.get("/cart")
        self.assertIn(b"Wireless Mouse", cart_res.data)
        self.assertNotIn(b"Studio Monitor", cart_res.data)
        self.assertIn(b"4500.00", cart_res.data)

    def test_guest_cart_merges_on_login_without_duplicating_on_relogin(self):
        """Guest cart items merge into user's DB cart on login; re-login without logout does not double quantities."""
        # User A already has 1 Wireless Mouse saved in DB
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "1"})
        self._logout()

        # Anonymous guest adds 2 Wireless Mouse + 1 Studio Monitor
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "2"})
        self.client.post(f"/add_to_cart/{self.p_medium_id}", data={"quantity": "1"})

        # Login merges guest items -> 1 + 2 = 3 Wireless Mouse, 1 Studio Monitor
        self._login("alpha@example.com", "AlphaPass123!")
        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 3, self.p_medium_id: 1})

        # Re-login while already authenticated in the same session must NOT double quantities
        self._login("alpha@example.com", "AlphaPass123!")
        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 3, self.p_medium_id: 1})

    def test_successful_checkout_clears_persistent_cart_and_failed_checkout_preserves_it(self):
        """Failed checkout preserves DB & session cart; successful checkout clears both."""
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "2"})

        # 1. Failed checkout (UPI missing UTR & screenshot) -> cart preserved
        fail_res = self.client.post(
            "/checkout",
            data={
                "full_name": "Alpha Buyer",
                "email": "alpha@example.com",
                "phone": "9876543210",
                "address": "12 MG Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin": "560001",
                "payment_method": "upi",
            },
            follow_redirects=True,
        )
        self.assertEqual(fail_res.status_code, 200)
        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 2})

        # 2. Failed checkout (DB commit error) -> cart preserved via rollback
        with patch.object(ecommerce_app.db.session, "commit", side_effect=RuntimeError("db failure")):
            err_res = self.client.post(
                "/checkout",
                data={
                    "full_name": "Alpha Buyer",
                    "email": "alpha@example.com",
                    "phone": "9876543210",
                    "address": "12 MG Road",
                    "city": "Bengaluru",
                    "state": "Karnataka",
                    "pin": "560001",
                    "payment_method": "cod",
                },
                follow_redirects=True,
            )
            self.assertEqual(err_res.status_code, 200)

        with ecommerce_app.app.app_context():
            rows = ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual({r.product_id: r.quantity for r in rows}, {self.p_small_id: 2})

        # 3. Successful COD checkout -> DB cart and session cart both cleared
        ok_res = self.client.post(
            "/checkout",
            data={
                "full_name": "Alpha Buyer",
                "email": "alpha@example.com",
                "phone": "9876543210",
                "address": "12 MG Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin": "560001",
                "payment_method": "cod",
            },
            follow_redirects=False,
        )
        self.assertEqual(ok_res.status_code, 302)

        with ecommerce_app.app.app_context():
            self.assertEqual(ecommerce_app.CartItem.query.filter_by(user_id=self.user_a_id).count(), 0)

        # Logout and log back in -> cart remains empty
        self._logout()
        self._login("alpha@example.com", "AlphaPass123!")
        self.assertIn(b"Your cart is empty", self.client.get("/cart").data)

    # ------------------------------------------------------------------
    # ISSUE 2: ZERO SHIPPING CHARGES TESTS
    # ------------------------------------------------------------------

    def test_shipping_is_permanently_zero_and_discount_threshold_preserved(self):
        """Shipping is ₹0 across all order tiers while the 10% discount at >= ₹30,000 still applies."""
        self.assertEqual(ecommerce_app.calculate_order_totals(0), (0, 0, 0.0))
        self.assertEqual(ecommerce_app.calculate_order_totals(1500), (0, 0, 1500.0))
        self.assertEqual(ecommerce_app.calculate_order_totals(29999), (0, 0, 29999.0))
        self.assertEqual(ecommerce_app.calculate_order_totals(30000), (0, 3000.0, 27000.0))
        self.assertEqual(ecommerce_app.calculate_order_totals(35000), (0, 3500.0, 31500.0))
        self.assertEqual(ecommerce_app.calculate_order_totals(60000), (0, 6000.0, 54000.0))

    def test_upi_and_cod_checkouts_exclude_shipping_and_show_free_shipping(self):
        """Small UPI & COD orders charge ₹0 shipping, show 'Free Shipping', and preserve historical orders."""
        # Historical order created previously with old ₹299 shipping (1500 + 299 = 1799)
        with ecommerce_app.app.app_context():
            old_order = ecommerce_app.Order(
                user_id=self.user_a_id,
                order_number="ZACH-OLD-299",
                total_amount=1799.0,
                status="Delivered",
                payment_method="Cash on Delivery",
                payment_status="Paid",
            )
            ecommerce_app.db.session.add(old_order)
            ecommerce_app.db.session.flush()
            ecommerce_app.db.session.add(
                ecommerce_app.OrderItem(
                    order_id=old_order.id,
                    product_id=self.p_small_id,
                    product_name="Wireless Mouse",
                    product_image="laptop.jpg",
                    quantity=1,
                    unit_price=1500.0,
                    total_price=1500.0,
                )
            )
            ecommerce_app.db.session.commit()
            old_order_id = old_order.id

        # COD small order (₹1,500)
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "1"})

        cart_html = self.client.get("/cart").get_data(as_text=True)
        checkout_html = self.client.get("/checkout").get_data(as_text=True)
        self.assertIn("Free Shipping", cart_html)
        self.assertIn("Free Shipping", checkout_html)
        self.assertNotIn("299.00", cart_html)
        self.assertNotIn("1799.00", checkout_html)

        cod_res = self.client.post(
            "/checkout",
            data={
                "full_name": "Alpha Buyer",
                "email": "alpha@example.com",
                "phone": "9876543210",
                "address": "12 MG Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin": "560001",
                "payment_method": "cod",
            },
            follow_redirects=True,
        )
        self.assertEqual(cod_res.status_code, 200)
        cod_html = cod_res.get_data(as_text=True)
        self.assertIn("Free Shipping", cod_html)
        self.assertIn("1500.00", cod_html)

        # UPI small order (₹1,500) with screenshot
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "1"})
        fake_png = io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\x00" * 24)
        upi_res = self.client.post(
            "/checkout",
            data={
                "full_name": "Alpha Buyer",
                "email": "alpha@example.com",
                "phone": "9876543210",
                "address": "12 MG Road",
                "city": "Bengaluru",
                "state": "Karnataka",
                "pin": "560001",
                "payment_method": "upi",
                "payment_reference": "UTR1234567890",
                "payment_screenshot": (fake_png, "proof.png"),
            },
            content_type="multipart/form-data",
            follow_redirects=True,
        )
        self.assertEqual(upi_res.status_code, 200)
        self.assertIn("Free Shipping", upi_res.get_data(as_text=True))

        with ecommerce_app.app.app_context():
            # Old historical order preserved untouched
            preserved_old = ecommerce_app.db.session.get(ecommerce_app.Order, old_order_id)
            self.assertEqual(preserved_old.total_amount, 1799.0)

            new_orders = (
                ecommerce_app.Order.query.filter(
                    ecommerce_app.Order.user_id == self.user_a_id,
                    ecommerce_app.Order.id != old_order_id,
                )
                .order_by(ecommerce_app.Order.id.asc())
                .all()
            )
            self.assertEqual(len(new_orders), 2)
            self.assertEqual(new_orders[0].payment_method, "Cash on Delivery")
            self.assertEqual(new_orders[0].total_amount, 1500.0)
            self.assertEqual(new_orders[1].payment_method, "UPI")
            self.assertEqual(new_orders[1].total_amount, 1500.0)

    def test_order_success_free_shipping_display_for_new_and_historical_orders(self):
        """Free Shipping appears for zero-shipping orders (including >=30k/50k) but not historical ₹299-shipping orders."""
        def _seed_order(order_number, product_id, prod_name, unit_price, total_amount):
            order = ecommerce_app.Order(
                user_id=self.user_a_id,
                order_number=order_number,
                total_amount=total_amount,
                status="Delivered",
                payment_method="Cash on Delivery",
                payment_status="Paid",
            )
            ecommerce_app.db.session.add(order)
            ecommerce_app.db.session.flush()
            ecommerce_app.db.session.add(
                ecommerce_app.OrderItem(
                    order_id=order.id,
                    product_id=product_id,
                    product_name=prod_name,
                    product_image="laptop.jpg",
                    quantity=1,
                    unit_price=unit_price,
                    total_price=unit_price,
                )
            )
            return order

        with ecommerce_app.app.app_context():
            # 1. New zero-shipping order < 30k: subtotal 1500 -> total 1500
            o_new_small = _seed_order("ZACH-NEW-1500", self.p_small_id, "Wireless Mouse", 1500.0, 1500.0)
            # 2. New zero-shipping order 30k..50k: subtotal 35000, 10% discount -> total 31500
            o_new_mid = _seed_order("ZACH-NEW-31500", self.p_medium_id, "Studio Monitor", 35000.0, 31500.0)
            # 3. Historical order < 30k with ₹299 shipping: subtotal 1500 + 299 -> total 1799
            o_old_small = _seed_order("ZACH-OLD-1799", self.p_small_id, "Wireless Mouse", 1500.0, 1799.0)
            # 4. Historical order 30k..50k with ₹299 shipping & 10% discount: 35000 - 3500 + 299 -> total 31799
            o_old_mid = _seed_order("ZACH-OLD-31799", self.p_medium_id, "Studio Monitor", 35000.0, 31799.0)
            # 5. Historical order >= 50k (always free shipping): 60000 - 6000 -> total 54000
            o_old_large = _seed_order("ZACH-OLD-54000", self.p_large_id, "Creator Laptop", 60000.0, 54000.0)

            ecommerce_app.db.session.commit()
            ids = (o_new_small.id, o_new_mid.id, o_old_small.id, o_old_mid.id, o_old_large.id)
            expected_totals = (1500.0, 31500.0, 1799.0, 31799.0, 54000.0)

        self._login("alpha@example.com", "AlphaPass123!")

        res_new_small = self.client.get(f"/order-success/{ids[0]}").get_data(as_text=True)
        self.assertIn("Free Shipping", res_new_small)

        res_new_mid = self.client.get(f"/order-success/{ids[1]}").get_data(as_text=True)
        self.assertIn("Free Shipping", res_new_mid)

        res_old_small = self.client.get(f"/order-success/{ids[2]}").get_data(as_text=True)
        self.assertNotIn("Free Shipping", res_old_small)
        self.assertIn("1799.00", res_old_small)

        res_old_mid = self.client.get(f"/order-success/{ids[3]}").get_data(as_text=True)
        self.assertNotIn("Free Shipping", res_old_mid)
        self.assertIn("31799.00", res_old_mid)

        res_old_large = self.client.get(f"/order-success/{ids[4]}").get_data(as_text=True)
        self.assertIn("Free Shipping", res_old_large)
        self.assertIn("54000.00", res_old_large)

        # Historical order totals in DB remain untouched
        with ecommerce_app.app.app_context():
            for oid, expected in zip(ids, expected_totals):
                self.assertEqual(ecommerce_app.db.session.get(ecommerce_app.Order, oid).total_amount, expected)

    def test_inactive_cart_item_cannot_be_incremented_and_shows_unavailable_badge(self):
        """Deactivated product in persistent cart cannot be incremented and shows 'Currently Unavailable' in cart."""
        self._login("alpha@example.com", "AlphaPass123!")
        self.client.post(f"/add_to_cart/{self.p_small_id}", data={"quantity": "1"})

        with ecommerce_app.app.app_context():
            prod = ecommerce_app.db.session.get(ecommerce_app.Product, self.p_small_id)
            prod.is_active = False
            ecommerce_app.db.session.commit()

        inc_res = self.client.post(f"/increase_quantity/{self.p_small_id}", follow_redirects=True)
        self.assertEqual(inc_res.status_code, 200)
        html = inc_res.get_data(as_text=True)
        self.assertIn("is currently unavailable", html)
        self.assertIn("Currently Unavailable", html)

        with ecommerce_app.app.app_context():
            row = ecommerce_app.CartItem.query.filter_by(
                user_id=self.user_a_id, product_id=self.p_small_id
            ).first()
            self.assertEqual(row.quantity, 1)


if __name__ == "__main__":
    unittest.main()
