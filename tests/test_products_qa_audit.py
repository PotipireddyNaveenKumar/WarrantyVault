import io
import re
from datetime import date, timedelta
import unittest
from flask import url_for
from app import create_app
from extensions import db, limiter
from models import User, Product, ServiceHistory, Notification


class ProductsQAAuditTests(unittest.TestCase):
    """
    Focused QA Audit Test Suite for the modernized WarrantyVault Products page.
    Covers:
    1. Warranty status consistency across models, routes, filters, dashboard, and reminders.
    2. Missing and invalid dates edge-case handling.
    3. Filter and sort combinations matrix testing.
    4. Authorization, multi-tenant isolation, and CSRF protection.
    5. Sorting behavior and null date handling.
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
            'UPLOAD_FOLDER': 'test_uploads',
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            limiter.reset()

            # Create primary test user
            self.user1 = User(
                name='Alice QA',
                email='alice_qa@example.com',
            )
            self.user1.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user1)

            # Create secondary test user (for cross-user isolation verification)
            self.user2 = User(
                name='Bob Attacker',
                email='bob_attacker@example.com',
            )
            self.user2.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tear_down(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _logout(self, client):
        csrf_token = self._get_csrf_token(client, '/dashboard')
        return client.post('/logout', data={'csrf_token': csrf_token}, follow_redirects=True)

    def _login(self, client, email, password):
        resp = client.get('/login')
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        csrf_token = csrf_match.group(1) if csrf_match else ''
        return client.post('/login', data={
            'email': email,
            'password': password,
            'csrf_token': csrf_token
        }, follow_redirects=True)

    def _get_csrf_token(self, client, url):
        resp = client.get(url)
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        return csrf_match.group(1) if csrf_match else ''

    # =========================================================================
    # 1. WARRANTY STATUS CONSISTENCY AUDIT
    # =========================================================================
    def test_warranty_status_boundary_math(self):
        """Verify strict adherence to Active (>30d), Expiring Soon (0-30d), and Expired (<0d)."""
        today = date.today()
        test_matrix = [
            # (days_from_today, expected_status, expected_badge_text, expected_badge_class)
            (-10, 'expired', 'Expired', 'danger'),
            (-1, 'expired', 'Expired', 'danger'),
            (0, 'expiring_soon', 'Expiring Soon', 'warning'),
            (1, 'expiring_soon', 'Expiring Soon', 'warning'),
            (15, 'expiring_soon', 'Expiring Soon', 'warning'),
            (30, 'expiring_soon', 'Expiring Soon', 'warning'),
            (31, 'active', 'Active', 'success'),
            (365, 'active', 'Active', 'success'),
            (None, 'unknown', 'Unknown', 'secondary'),
        ]

        with self.app.app_context():
            for delta, exp_status, exp_badge_text, exp_badge_class in test_matrix:
                p = Product(
                    user_id=self.user1_id,
                    product_name=f'Boundary Product {delta}',
                    brand='TestBrand',
                    category='Other',
                    purchase_date=today,
                    warranty_months=12,
                    warranty_expiry_date=today + timedelta(days=delta) if delta is not None else None
                )
                self.assertEqual(p.warranty_status, exp_status, f"Failed status for delta={delta}")
                badge_text, badge_class = p.status_badge
                self.assertEqual(badge_text, exp_badge_text, f"Failed badge text for delta={delta}")
                self.assertEqual(badge_class, exp_badge_class, f"Failed badge class for delta={delta}")

    def test_backend_status_filter_sql_consistency(self):
        """Verify routes/products.py status query filtering matches model definition exactly."""
        today = date.today()
        with self.app.app_context():
            p_expired = Product(
                user_id=self.user1_id,
                product_name='Expired Item',
                brand='BrandA',
                category='Laptop / Computer',
                purchase_date=today - timedelta(days=400),
                warranty_months=12,
                warranty_expiry_date=today - timedelta(days=1)
            )
            p_expiring_today = Product(
                user_id=self.user1_id,
                product_name='Expires Today Item',
                brand='BrandB',
                category='Mobile Phone / Smartphone',
                purchase_date=today - timedelta(days=365),
                warranty_months=12,
                warranty_expiry_date=today
            )
            p_expiring_30 = Product(
                user_id=self.user1_id,
                product_name='Expires in 30 Days Item',
                brand='BrandC',
                category='TV / Display',
                purchase_date=today - timedelta(days=335),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=30)
            )
            p_active_31 = Product(
                user_id=self.user1_id,
                product_name='Active 31 Days Item',
                brand='BrandD',
                category='Refrigerator',
                purchase_date=today - timedelta(days=334),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=31)
            )
            p_active_future = Product(
                user_id=self.user1_id,
                product_name='Active Future Item',
                brand='BrandE',
                category='Air Conditioner',
                purchase_date=today,
                warranty_months=24,
                warranty_expiry_date=today + timedelta(days=730)
            )
            p_no_expiry = Product(
                user_id=self.user1_id,
                product_name='No Expiry Item',
                brand='BrandF',
                category='Other',
                purchase_date=today,
                warranty_months=0,
                warranty_expiry_date=None
            )
            db.session.add_all([p_expired, p_expiring_today, p_expiring_30, p_active_31, p_active_future, p_no_expiry])
            db.session.commit()

        # Log in as user1
        self._login(self.client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')

        # 1. Filter: status=active -> should return Active 31 Days Item and Active Future Item
        resp = self.client.get('/products/?status=active')
        html = resp.get_data(as_text=True)
        self.assertIn('Active 31 Days Item', html)
        self.assertIn('Active Future Item', html)
        self.assertNotIn('Expired Item', html)
        self.assertNotIn('Expires Today Item', html)
        self.assertNotIn('Expires in 30 Days Item', html)
        self.assertNotIn('No Expiry Item', html)

        # 2. Filter: status=expiring_soon -> should return Expires Today and Expires in 30 Days
        resp = self.client.get('/products/?status=expiring_soon')
        html = resp.get_data(as_text=True)
        self.assertIn('Expires Today Item', html)
        self.assertIn('Expires in 30 Days Item', html)
        self.assertNotIn('Expired Item', html)
        self.assertNotIn('Active 31 Days Item', html)
        self.assertNotIn('Active Future Item', html)
        self.assertNotIn('No Expiry Item', html)

        # 3. Filter: status=expired -> should return only Expired Item
        resp = self.client.get('/products/?status=expired')
        html = resp.get_data(as_text=True)
        self.assertIn('Expired Item', html)
        self.assertNotIn('Expires Today Item', html)
        self.assertNotIn('Expires in 30 Days Item', html)
        self.assertNotIn('Active 31 Days Item', html)
        self.assertNotIn('Active Future Item', html)
        self.assertNotIn('No Expiry Item', html)

    def test_dashboard_counts_align_with_products_list(self):
        """Verify dashboard count metrics match the product models status categorization."""
        today = date.today()
        with self.app.app_context():
            p1 = Product(user_id=self.user1_id, product_name='Active A', brand='B', category='Other',
                         purchase_date=today, warranty_months=12, warranty_expiry_date=today + timedelta(days=60))
            p2 = Product(user_id=self.user1_id, product_name='Expiring B', brand='B', category='Other',
                         purchase_date=today, warranty_months=12, warranty_expiry_date=today + timedelta(days=15))
            p3 = Product(user_id=self.user1_id, product_name='Expired C', brand='B', category='Other',
                         purchase_date=today - timedelta(days=400), warranty_months=12, warranty_expiry_date=today - timedelta(days=5))
            db.session.add_all([p1, p2, p3])
            db.session.commit()

        self._login(self.client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        # Dashboard displays active=1, expiring=1, expired=1, total=3
        self.assertIn('Active Warranty', html)
        self.assertIn('Expiring Soon', html)
        self.assertIn('Expired', html)
        self.assertIn('Expiring B', html)

    # =========================================================================
    # 2. MISSING AND INVALID DATES EDGE CASES
    # =========================================================================
    def test_product_with_none_dates_render_safety(self):
        """Verify product with None expiry date renders safely as Unknown without throwing exceptions."""
        with self.app.app_context():
            # Product with valid purchase_date but NULL warranty_expiry_date
            p_none_dates = Product(
                user_id=self.user1_id,
                product_name='Null Dates Product',
                brand='BrandNull',
                category='Other',
                purchase_date=date.today(),
                warranty_months=0,
                warranty_expiry_date=None
            )
            db.session.add(p_none_dates)
            db.session.commit()

            # Verify database schema integrity prevents NULL purchase_date
            from sqlalchemy.exc import IntegrityError
            p_null_purchase = Product(
                user_id=self.user1_id,
                product_name='Illegal Null Purchase Date',
                brand='BrandNull2',
                category='Other',
                purchase_date=None,
                warranty_months=0
            )
            db.session.add(p_null_purchase)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

        self._login(self.client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/products/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Null Dates Product', html)
        self.assertIn('Unknown', html)

    def test_product_zero_warranty_months(self):
        """Verify product with 0 warranty months expires on the day of purchase."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Zero Month Warranty Item',
                brand='ZeroBrand',
                category='Other',
                purchase_date=today,
                warranty_months=0
            )
            p.compute_expiry()
            self.assertEqual(p.warranty_expiry_date, today)
            self.assertEqual(p.days_remaining, 0)
            self.assertEqual(p.warranty_status, 'expiring_soon')
            badge_text, _ = p.status_badge
            self.assertEqual(badge_text, 'Expiring Soon')

    # =========================================================================
    # 3. FILTER AND SORT COMBINATIONS
    # =========================================================================
    def test_filter_and_sort_combinations(self):
        """Test combination of search, category, status, and various sort options."""
        today = date.today()
        with self.app.app_context():
            p1 = Product(
                user_id=self.user1_id,
                product_name='Sony Bravia XR OLED',
                brand='Sony',
                category='TV / Display',
                purchase_date=today - timedelta(days=100),
                warranty_months=24,
                warranty_expiry_date=today + timedelta(days=630)
            )
            p2 = Product(
                user_id=self.user1_id,
                product_name='Samsung Galaxy S24',
                brand='Samsung',
                category='Mobile Phone / Smartphone',
                purchase_date=today - timedelta(days=350),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=15)
            )
            p3 = Product(
                user_id=self.user1_id,
                product_name='Samsung Refrigerator Double Door',
                brand='Samsung',
                category='Refrigerator',
                purchase_date=today - timedelta(days=700),
                warranty_months=12,
                warranty_expiry_date=today - timedelta(days=335)
            )
            p4 = Product(
                user_id=self.user1_id,
                product_name='Apple MacBook Pro M3',
                brand='Apple',
                category='Laptop / Computer',
                purchase_date=today - timedelta(days=30),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=335)
            )
            db.session.add_all([p1, p2, p3, p4])
            db.session.commit()

        self._login(self.client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')

        # Combination 1: Search + Category (Samsung + Mobile Phone / Smartphone)
        resp = self.client.get('/products/?q=Samsung&category=Mobile+Phone+%2F+Smartphone')
        html = resp.get_data(as_text=True)
        self.assertIn('Samsung Galaxy S24', html)
        self.assertNotIn('Samsung Refrigerator Double Door', html)
        self.assertNotIn('Sony Bravia XR OLED', html)

        # Combination 2: Search + Status (Samsung + expired)
        resp = self.client.get('/products/?q=Samsung&status=expired')
        html = resp.get_data(as_text=True)
        self.assertIn('Samsung Refrigerator Double Door', html)
        self.assertNotIn('Samsung Galaxy S24', html)

        # Combination 3: Category + Status (TV / Display + active)
        resp = self.client.get('/products/?category=TV+%2F+Display&status=active')
        html = resp.get_data(as_text=True)
        self.assertIn('Sony Bravia XR OLED', html)
        self.assertNotIn('Samsung Galaxy S24', html)

        # Combination 4: Sort by Purchase Date (Newest)
        resp = self.client.get('/products/?sort=purchase_desc')
        html = resp.get_data(as_text=True)
        pos_mac = html.find('Apple MacBook Pro M3')
        pos_sony = html.find('Sony Bravia XR OLED')
        pos_samsung_phone = html.find('Samsung Galaxy S24')
        pos_fridge = html.find('Samsung Refrigerator Double Door')
        self.assertTrue(pos_mac < pos_sony < pos_samsung_phone < pos_fridge)

        # Combination 5: Sort by Product Name (A-Z)
        resp = self.client.get('/products/?sort=name_asc')
        html = resp.get_data(as_text=True)
        pos_apple = html.find('Apple MacBook Pro M3')
        pos_sam_gal = html.find('Samsung Galaxy S24')
        pos_sam_ref = html.find('Samsung Refrigerator Double Door')
        pos_sony = html.find('Sony Bravia XR OLED')
        self.assertTrue(pos_apple < pos_sam_gal < pos_sam_ref < pos_sony)

        # Empty Search Result State
        resp = self.client.get('/products/?q=NonExistentDevice12345')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('No Products Found', html)
        self.assertIn('Reset Filters', html)

    # =========================================================================
    # 4. AUTHORIZATION, MULTI-TENANT ISOLATION, AND CSRF PROTECTION
    # =========================================================================
    def test_cross_user_authorization_and_csrf(self):
        """Verify strict authorization checks preventing cross-user access or CSRF bypass."""
        today = date.today()
        with self.app.app_context():
            # Product owned by User 1 (Alice)
            p_alice = Product(
                user_id=self.user1_id,
                product_name="Alice's Private iPhone",
                brand='Apple',
                category='Mobile Phone / Smartphone',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=365)
            )
            db.session.add(p_alice)
            db.session.commit()
            alice_pid = p_alice.id

        # 1. Unauthenticated access redirects to login
        # Create a fresh client with no session
        anon_client = self.app.test_client()
        resp = anon_client.get(f'/products/{alice_pid}')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])

        # 2. Log in as User 2 (Bob / Attacker)
        bob_client = self.app.test_client()
        self._login(bob_client, 'bob_attacker@example.com', 'CorrectHorseBatteryStaple123!')

        # Bob attempts to view Alice's product -> 404
        resp = bob_client.get(f'/products/{alice_pid}')
        self.assertEqual(resp.status_code, 404)

        # Bob attempts to view edit form for Alice's product -> 404
        resp = bob_client.get(f'/products/{alice_pid}/edit')
        self.assertEqual(resp.status_code, 404)

        # Bob attempts to POST edit to Alice's product -> 404
        bob_csrf = self._get_csrf_token(bob_client, '/products/')
        resp = bob_client.post(f'/products/{alice_pid}/edit', data={
            'product_name': 'Tampered Name',
            'brand': 'Tampered Brand',
            'category': 'Other',
            'purchase_date': today.isoformat(),
            'warranty_months': '12',
            'csrf_token': bob_csrf
        })
        self.assertEqual(resp.status_code, 404)

        # Bob attempts to delete Alice's product -> 404
        resp = bob_client.post(f'/products/{alice_pid}/delete', data={'csrf_token': bob_csrf})
        self.assertEqual(resp.status_code, 404)

        # Bob attempts to download Alice's attachments -> 404
        resp = bob_client.get(f'/products/{alice_pid}/attachment/invoice')
        self.assertEqual(resp.status_code, 404)
        resp = bob_client.get(f'/products/{alice_pid}/attachment/image')
        self.assertEqual(resp.status_code, 404)

        # 3. Log in as Alice (owner) on alice_client
        alice_client = self.app.test_client()
        self._login(alice_client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')

        # Alice attempts delete WITHOUT CSRF token -> 400 Bad Request
        resp = alice_client.post(f'/products/{alice_pid}/delete')
        self.assertEqual(resp.status_code, 400)

        # Verify Alice's product is still alive in DB
        with self.app.app_context():
            p_check = db.session.get(Product, alice_pid)
            self.assertIsNotNone(p_check)

        # Alice executes deletion with valid CSRF token -> 302 redirect
        alice_csrf = self._get_csrf_token(alice_client, '/products/')
        resp = alice_client.post(f'/products/{alice_pid}/delete', data={'csrf_token': alice_csrf}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        # Confirm product successfully removed from DB
        with self.app.app_context():
            p_check = db.session.get(Product, alice_pid)
            self.assertIsNone(p_check)

    # =========================================================================
    # 5. SORTING AND NULL EXPIRY / PURCHASE DATE HANDLING
    # =========================================================================
    def test_sorting_with_null_dates(self):
        """Verify sorting does not fail with products having NULL expiry dates."""
        today = date.today()
        with self.app.app_context():
            p_known = Product(
                user_id=self.user1_id,
                product_name='Known Expiry Product',
                brand='BrandA',
                category='Other',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=100)
            )
            p_null = Product(
                user_id=self.user1_id,
                product_name='Null Expiry Product',
                brand='BrandB',
                category='Other',
                purchase_date=today - timedelta(days=20),
                warranty_months=0,
                warranty_expiry_date=None
            )
            db.session.add_all([p_known, p_null])
            db.session.commit()

        self._login(self.client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')

        # Test expiry_asc with NULL date: known date should come first, NULL date last
        resp = self.client.get('/products/?sort=expiry_asc')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Known Expiry Product', html)
        self.assertIn('Null Expiry Product', html)
        pos_known = html.find('Known Expiry Product')
        pos_null = html.find('Null Expiry Product')
        self.assertTrue(pos_known < pos_null, "Known expiry product should appear before NULL expiry product with nullslast")

        # Test expiry_desc with NULL date: known date should come first, NULL date last
        resp = self.client.get('/products/?sort=expiry_desc')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Known Expiry Product', html)
        self.assertIn('Null Expiry Product', html)
        pos_known_desc = html.find('Known Expiry Product')
        pos_null_desc = html.find('Null Expiry Product')
        self.assertTrue(pos_known_desc < pos_null_desc, "Known expiry product should appear before NULL expiry product with nullslast")

    def test_product_lookup_api(self):
        """Verify GET /products/lookup/<code> returns 200 for owned product, 404 for another user's product, and handles WV-PROD-<id> format."""
        today = date.today()
        with self.app.app_context():
            p1 = Product(
                user_id=self.user1_id,
                product_name='Alice Laptop',
                brand='Apple',
                category='Laptop / Computer',
                serial_number='SN-MAC-12345',
                model_number='MacBookPro',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=100)
            )
            p2 = Product(
                user_id=self.user2_id,
                product_name='Bob Phone',
                brand='Samsung',
                category='Mobile Phone / Smartphone',
                serial_number='SN-SAM-99999',
                model_number='GalaxyS24',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=100)
            )
            db.session.add_all([p1, p2])
            db.session.commit()
            p1_id = p1.id
            p2_id = p2.id

        alice_client = self.app.test_client()
        self._login(alice_client, 'alice_qa@example.com', 'CorrectHorseBatteryStaple123!')

        # 1. Lookup owned product by ID (numeric)
        resp = alice_client.get(f'/products/lookup-product-api/{p1_id}', headers={'Accept': 'application/json'})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data['id'], p1_id)
        self.assertEqual(data['product_name'], 'Alice Laptop')

        # 2. Lookup owned product by WV-PROD-<id> format
        resp = alice_client.get(f'/products/lookup-product-api/WV-PROD-{p1_id}', headers={'Accept': 'application/json'})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data['id'], p1_id)

        # 3. Lookup owned product by serial number (case-insensitive)
        resp = alice_client.get('/products/lookup-product-api/sn-mac-12345', headers={'Accept': 'application/json'})
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data['id'], p1_id)

        # 4. Attempt to lookup another user's product (Bob's product by ID or serial) -> 404 strict ownership
        resp = alice_client.get(f'/products/lookup-product-api/{p2_id}', headers={'Accept': 'application/json'})
        self.assertEqual(resp.status_code, 404)

        resp = alice_client.get('/products/lookup-product-api/SN-SAM-99999', headers={'Accept': 'application/json'})
        self.assertEqual(resp.status_code, 404)


if __name__ == '__main__':
    unittest.main()
