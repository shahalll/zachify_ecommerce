import os
import sys
import unittest
from datetime import datetime

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import app as ecommerce_app


class AdvancedSearchFilteringTests(unittest.TestCase):
    def setUp(self):
        ecommerce_app.configure_test_database()
        self.client = ecommerce_app.app.test_client()

        with ecommerce_app.app.app_context():
            ecommerce_app.db.drop_all()
            ecommerce_app.db.create_all()

            # Create Customer User
            self.user = ecommerce_app.User(
                username="customer_tester",
                email="customer@example.com",
                password=ecommerce_app.generate_password_hash("password123"),
                is_admin=False,
            )
            ecommerce_app.db.session.add(self.user)

            # Create Products with distinct attributes
            self.p1 = ecommerce_app.Product(
                name="Dell Inspiron 15 Laptop",
                price=55000.0,
                image="laptop.jpg",
                category="Electronics",
                description="Intel Core i7 laptop with 16GB RAM for multitasking.",
                stock=8,
            )
            self.p2 = ecommerce_app.Product(
                name="Sony Wireless Headphones",
                price=4800.0,
                image="headphone.jpg",
                category="Electronics",
                description="Lightweight Bluetooth audio headphones with deep bass.",
                stock=12,
            )
            self.p3 = ecommerce_app.Product(
                name="Converse High Top Shoes",
                price=3200.0,
                image="shoe.jpg",
                category="Fashion",
                description="Classic black canvas sneakers for daily fashion.",
                stock=5,
            )
            self.p4 = ecommerce_app.Product(
                name="Smart Stainless Steel Water Bottle",
                price=1500.0,
                image="bottle.jpg",
                category="Home & Kitchen",
                description="Vacuum insulated temperature display hydration bottle.",
                stock=0,  # Out of stock
            )

            ecommerce_app.db.session.add_all([self.p1, self.p2, self.p3, self.p4])
            ecommerce_app.db.session.commit()

            self.p1_id = self.p1.id
            self.p2_id = self.p2.id
            self.p3_id = self.p3.id
            self.p4_id = self.p4.id

            # Add Reviews: p2 gets rating 5, p1 gets rating 3
            rev1 = ecommerce_app.Review(
                user_id=self.user.id,
                product_id=self.p2_id,
                rating=5,
                comment="Exceptional sound quality!",
            )
            rev2 = ecommerce_app.Review(
                user_id=self.user.id,
                product_id=self.p1_id,
                rating=3,
                comment="Decent laptop, could be faster.",
            )
            ecommerce_app.db.session.add_all([rev1, rev2])
            ecommerce_app.db.session.commit()

    # --- 1. SEARCH TESTS ---
    def test_search_by_exact_name(self):
        res = self.client.get("/products?search=Dell+Inspiron+15+Laptop")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertNotIn(b"Converse High Top Shoes", res.data)

    def test_search_case_insensitivity(self):
        res = self.client.get("/products?search=sony")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Sony Wireless Headphones", res.data)

        res_upper = self.client.get("/products?search=SONY")
        self.assertEqual(res_upper.status_code, 200)
        self.assertIn(b"Sony Wireless Headphones", res_upper.data)

    def test_search_partial_name(self):
        res = self.client.get("/products?search=headphone")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertNotIn(b"Dell Inspiron 15 Laptop", res.data)

    def test_search_by_description(self):
        res = self.client.get("/products?search=multitasking")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)

    def test_search_by_category_term(self):
        res = self.client.get("/products?search=Fashion")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Converse High Top Shoes", res.data)

    def test_search_non_existent(self):
        res = self.client.get("/products?search=nonexistentproductxyz")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"No products found", res.data)
        self.assertIn(b"0 products found", res.data)

    # --- 2. CATEGORY TESTS ---
    def test_filter_by_category(self):
        res = self.client.get("/products?category=Electronics")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertNotIn(b"Converse High Top Shoes", res.data)

    def test_filter_by_category_all(self):
        res = self.client.get("/products?category=all")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertIn(b"Converse High Top Shoes", res.data)

    # --- 3. PRICE RANGE TESTS ---
    def test_filter_by_min_price(self):
        res = self.client.get("/products?min_price=5000")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertNotIn(b"Sony Wireless Headphones", res.data)
        self.assertNotIn(b"Converse High Top Shoes", res.data)

    def test_filter_by_max_price(self):
        res = self.client.get("/products?max_price=3500")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Converse High Top Shoes", res.data)
        self.assertIn(b"Smart Stainless Steel Water Bottle", res.data)
        self.assertNotIn(b"Dell Inspiron 15 Laptop", res.data)

    def test_filter_by_min_and_max_price(self):
        res = self.client.get("/products?min_price=3000&max_price=5000")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertIn(b"Converse High Top Shoes", res.data)
        self.assertNotIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertNotIn(b"Smart Stainless Steel Water Bottle", res.data)

    def test_price_min_greater_than_max(self):
        res = self.client.get("/products?min_price=50000&max_price=1000")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Minimum price cannot be greater than maximum price", res.data)
        self.assertIn(b"0 products found", res.data)

    def test_negative_price(self):
        res = self.client.get("/products?min_price=-500")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Minimum price cannot be negative", res.data)

    def test_invalid_price_string(self):
        res = self.client.get("/products?min_price=invalid")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Invalid minimum price value", res.data)

    # --- 4. AVAILABILITY TESTS ---
    def test_filter_in_stock(self):
        res = self.client.get("/products?availability=in_stock")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertIn(b"Converse High Top Shoes", res.data)
        self.assertNotIn(b"Smart Stainless Steel Water Bottle", res.data)

    def test_filter_out_of_stock(self):
        res = self.client.get("/products?availability=out_of_stock")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Smart Stainless Steel Water Bottle", res.data)
        self.assertNotIn(b"Dell Inspiron 15 Laptop", res.data)

    # --- 5. SORTING TESTS ---
    def test_sort_price_low_to_high(self):
        res = self.client.get("/products?sort=price_asc")
        self.assertEqual(res.status_code, 200)
        data = res.data.decode("utf-8")
        bottle_pos = data.find("Smart Stainless Steel Water Bottle")
        converse_pos = data.find("Converse High Top Shoes")
        sony_pos = data.find("Sony Wireless Headphones")
        dell_pos = data.find("Dell Inspiron 15 Laptop")
        self.assertTrue(bottle_pos < converse_pos < sony_pos < dell_pos)

    def test_sort_price_high_to_low(self):
        res = self.client.get("/products?sort=price_desc")
        self.assertEqual(res.status_code, 200)
        data = res.data.decode("utf-8")
        bottle_pos = data.find("Smart Stainless Steel Water Bottle")
        converse_pos = data.find("Converse High Top Shoes")
        sony_pos = data.find("Sony Wireless Headphones")
        dell_pos = data.find("Dell Inspiron 15 Laptop")
        self.assertTrue(dell_pos < sony_pos < converse_pos < bottle_pos)

    def test_sort_highest_rated(self):
        res = self.client.get("/products?sort=rating")
        self.assertEqual(res.status_code, 200)
        data = res.data.decode("utf-8")
        sony_pos = data.find("Sony Wireless Headphones")  # 5.0 rating
        dell_pos = data.find("Dell Inspiron 15 Laptop")    # 3.0 rating
        self.assertTrue(sony_pos < dell_pos)

    # --- 6. COMBINED FILTERS ---
    def test_combined_filters(self):
        res = self.client.get(
            "/products?search=audio&category=Electronics&min_price=1000&max_price=10000&availability=in_stock&sort=price_desc"
        )
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertNotIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertNotIn(b"Converse High Top Shoes", res.data)
        self.assertNotIn(b"Smart Stainless Steel Water Bottle", res.data)

    # --- 7. CLEAR FILTERS & UI STATE PRESERVATION ---
    def test_clear_filters_returns_all(self):
        res = self.client.get("/products")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"4 products found", res.data)
        self.assertIn(b"Dell Inspiron 15 Laptop", res.data)
        self.assertIn(b"Sony Wireless Headphones", res.data)
        self.assertIn(b"Converse High Top Shoes", res.data)
        self.assertIn(b"Smart Stainless Steel Water Bottle", res.data)

    def test_preserved_filter_values_in_form(self):
        res = self.client.get("/products?search=laptop&category=Electronics&min_price=10000&max_price=80000&availability=in_stock&sort=price_asc")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b'value="laptop"', res.data)
        self.assertIn(b'value="10000"', res.data)
        self.assertIn(b'value="80000"', res.data)

    # --- 8. SEARCH ROUTE INTEGRATION ---
    def test_search_route_redirects_to_products(self):
        res = self.client.get("/search?q=Headphones")
        self.assertEqual(res.status_code, 302)
        self.assertIn("/products", res.headers["Location"])
        self.assertIn("search=Headphones", res.headers["Location"])

    def test_search_results_template_renders_real_ratings_and_layout_safe_filter_js(self):
        from flask import render_template

        with ecommerce_app.app.app_context():
            products = ecommerce_app.Product.query.order_by(ecommerce_app.Product.id.asc()).all()
            categories = sorted({p.category for p in products if p.category})
            with ecommerce_app.app.test_request_context("/search?q=Laptop"):
                html = render_template(
                    "search_results.html",
                    products=products,
                    search_query="Laptop",
                    categories=categories,
                    wishlist_ids=set(),
                    cart_count=0,
                    wishlist_count=0,
                    current_user=None,
                )

        # Real ratings for reviewed products and clean empty state for unreviewed products
        self.assertNotIn("(4.8)", html)
        self.assertIn("5.0 · 1 review", html)
        self.assertIn("3.0 · 1 review", html)
        self.assertIn("(No reviews yet)", html)
        self.assertIn("☆☆☆☆☆", html)
        self.assertIn("out-of-stock", html)

        # Filter JS clears inline display instead of forcing 'block' over card flex layout
        self.assertIn("card.style.display = matches ? '' : 'none';", html)
        self.assertIn("card.setAttribute('aria-hidden', matches ? 'false' : 'true');", html)
        self.assertNotIn("card.style.display = matches ? 'block' : 'none';", html)


if __name__ == "__main__":
    unittest.main()
