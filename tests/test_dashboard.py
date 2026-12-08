from contextlib import contextmanager
from datetime import date, timedelta
import unittest

from flask import template_rendered
from app import create_app
from extensions import db
from models import User, Product


@contextmanager
def captured_templates(app):
    """Capture templates rendered during a request along with their context."""
    recorded = []

    def record(sender, template, context, **extra):
        recorded.append((template, context))

    template_rendered.connect(record, app)
    try:
        yield recorded
    finally:
        template_rendered.disconnect(record, app)


class DashboardUpcomingFilterTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Primary test user
            user = User(name='Dashboard User', email='user@example.com')
            user.set_password('Password123')
            db.session.add(user)

            # Secondary test user for isolation tests
            other_user = User(name='Other User', email='other@example.com')
            other_user.set_password('Password123')
            db.session.add(other_user)

            db.session.commit()
            self.user_id = user.id
            self.other_user_id = other_user.id

        # Log in as primary user
        self.login('user@example.com', 'Password123')

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def login(self, email, password):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def _create_product(self, user_id=None, name='Test Product', brand='BrandX',
                        category='Electronics', days_from_today=None, expiry_date=None):
        """Helper to create a product with a specific expiration relative to today."""
        if user_id is None:
            user_id = self.user_id

        if expiry_date is not None:
            w_expiry = expiry_date
        elif days_from_today is not None:
            w_expiry = date.today() + timedelta(days=days_from_today)
        else:
            w_expiry = None

        prod = Product(
            user_id=user_id,
            product_name=name,
            brand=brand,
            category=category,
            purchase_date=date.today() - timedelta(days=365),
            warranty_months=12,
            warranty_expiry_date=w_expiry
        )
        db.session.add(prod)
        db.session.commit()
        return prod

    # -------------------------------------------------------------
    # 1. Expired products excluded
    # -------------------------------------------------------------
    def test_expired_products_excluded_from_upcoming(self):
        """Expired products (days_remaining < 0) must NOT appear in upcoming list."""
        with self.app.app_context():
            self._create_product(name='Expired Yesterday', days_from_today=-1)
            self._create_product(name='Expired 10 Days Ago', days_from_today=-10)
            self._create_product(name='Expired 1 Year Ago', days_from_today=-365)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            # Context verification
            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 0, "Expired products must be excluded from upcoming list")
            self.assertEqual(context['expired'], 3)
            self.assertEqual(context['expiring_soon'], 0)
            self.assertEqual(context['total'], 3)

        # HTML verification
        html = resp.data.decode('utf-8')
        self.assertNotIn('Expired Yesterday', html)
        self.assertNotIn('Expired 10 Days Ago', html)
        self.assertNotIn('Expired 1 Year Ago', html)
        self.assertIn('All your product warranties are active and healthy! None expiring within 30 days.', html)

    # -------------------------------------------------------------
    # 2. Products expiring today included (days_remaining == 0)
    # -------------------------------------------------------------
    def test_today_expiring_product_included(self):
        """Products expiring today (days_remaining == 0) must be included in upcoming list."""
        with self.app.app_context():
            self._create_product(name='Expiring Today Product', days_from_today=0)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 1)
            self.assertEqual(upcoming[0].product_name, 'Expiring Today Product')
            self.assertEqual(upcoming[0].days_remaining, 0)
            self.assertEqual(context['expiring_soon'], 1)
            self.assertEqual(context['expired'], 0)

        html = resp.data.decode('utf-8')
        self.assertIn('Expiring Today Product', html)
        self.assertIn('Expiring Soon', html)

    # -------------------------------------------------------------
    # 3. Products expiring in 1, 7, 15, and 30 days included
    # -------------------------------------------------------------
    def test_upcoming_window_products_included_1_to_30_days(self):
        """Products expiring in 1, 7, 15, and 30 days must be included in upcoming list."""
        with self.app.app_context():
            self._create_product(name='Expires in 1 Day', days_from_today=1)
            self._create_product(name='Expires in 7 Days', days_from_today=7)
            self._create_product(name='Expires in 15 Days', days_from_today=15)
            self._create_product(name='Expires in 30 Days', days_from_today=30)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 4)
            upcoming_names = [p.product_name for p in upcoming]
            expected_names = [
                'Expires in 1 Day',
                'Expires in 7 Days',
                'Expires in 15 Days',
                'Expires in 30 Days'
            ]
            self.assertEqual(upcoming_names, expected_names)
            self.assertEqual(context['expiring_soon'], 4)
            self.assertEqual(context['active'], 0)
            self.assertEqual(context['expired'], 0)

        html = resp.data.decode('utf-8')
        for name in expected_names:
            self.assertIn(name, html)

    # -------------------------------------------------------------
    # 4. Products expiring in 31+ days excluded
    # -------------------------------------------------------------
    def test_over_30_days_products_excluded(self):
        """Products expiring in 31+ days must NOT appear in the upcoming list."""
        with self.app.app_context():
            self._create_product(name='Expires in 31 Days', days_from_today=31)
            self._create_product(name='Expires in 60 Days', days_from_today=60)
            self._create_product(name='Expires in 365 Days', days_from_today=365)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 0, "Products expiring in 31+ days must be excluded from upcoming list")
            self.assertEqual(context['active'], 3)
            self.assertEqual(context['expiring_soon'], 0)
            self.assertEqual(context['expired'], 0)

        html = resp.data.decode('utf-8')
        self.assertNotIn('Expires in 31 Days', html)
        self.assertNotIn('Expires in 60 Days', html)
        self.assertNotIn('Expires in 365 Days', html)
        self.assertIn('All your product warranties are active and healthy! None expiring within 30 days.', html)

    # -------------------------------------------------------------
    # 5. Products with missing expiry dates handled safely
    # -------------------------------------------------------------
    def test_missing_expiry_date_handled_safely(self):
        """Products with missing expiry dates (None) must be excluded without error."""
        with self.app.app_context():
            self._create_product(name='No Expiry Product', days_from_today=None)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 0)
            self.assertEqual(context['total'], 1)
            self.assertEqual(context['active'], 0)
            self.assertEqual(context['expiring_soon'], 0)
            self.assertEqual(context['expired'], 0)

        html = resp.data.decode('utf-8')
        self.assertNotIn('No Expiry Product', html)
        self.assertIn('All your product warranties are active and healthy!', html)

    # -------------------------------------------------------------
    # 6. Mixed product sets produce correct upcoming list and sorting
    # -------------------------------------------------------------
    def test_mixed_products_correct_upcoming_list_and_sorting(self):
        """Mixed set of products produces correct upcoming list, sorted ascending."""
        with self.app.app_context():
            # Expired products (should be excluded)
            self._create_product(name='Expired Old', days_from_today=-60)
            self._create_product(name='Expired Recent', days_from_today=-2)

            # Upcoming window products (should be included and sorted 0, 3, 14, 29)
            self._create_product(name='Expiring in 29 Days', days_from_today=29)
            self._create_product(name='Expiring in 3 Days', days_from_today=3)
            self._create_product(name='Expiring Today', days_from_today=0)
            self._create_product(name='Expiring in 14 Days', days_from_today=14)

            # Active beyond window (should be excluded)
            self._create_product(name='Future Active 31', days_from_today=31)
            self._create_product(name='Future Active 120', days_from_today=120)

            # Missing expiry date (should be excluded)
            self._create_product(name='Missing Expiry', days_from_today=None)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            upcoming_names = [p.product_name for p in upcoming]
            upcoming_days = [p.days_remaining for p in upcoming]

            # Only 0, 3, 14, 29 must be present, in ascending order
            self.assertEqual(upcoming_days, [0, 3, 14, 29])
            self.assertEqual(upcoming_names, [
                'Expiring Today',
                'Expiring in 3 Days',
                'Expiring in 14 Days',
                'Expiring in 29 Days'
            ])

            # Excluded check
            self.assertNotIn('Expired Old', upcoming_names)
            self.assertNotIn('Expired Recent', upcoming_names)
            self.assertNotIn('Future Active 31', upcoming_names)
            self.assertNotIn('Future Active 120', upcoming_names)
            self.assertNotIn('Missing Expiry', upcoming_names)

            # Stat counts consistency
            self.assertEqual(context['total'], 9)
            self.assertEqual(context['expired'], 2)        # -60, -2
            self.assertEqual(context['expiring_soon'], 4)  # 0, 3, 14, 29
            self.assertEqual(context['active'], 2)         # 31, 120

    # -------------------------------------------------------------
    # 7. Five-product limit preserved
    # -------------------------------------------------------------
    def test_five_product_limit_enforced(self):
        """When more than 5 products are expiring soon, upcoming must limit to nearest 5."""
        with self.app.app_context():
            # Create 8 products expiring in 1, 3, 5, 7, 9, 11, 13, 15 days
            for d in [15, 11, 3, 9, 1, 13, 5, 7]:
                self._create_product(name=f'Product Day {d}', days_from_today=d)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 5, "Upcoming list must be capped at 5 products")

            # Check that the 5 products are the earliest expirations: 1, 3, 5, 7, 9
            upcoming_days = [p.days_remaining for p in upcoming]
            self.assertEqual(upcoming_days, [1, 3, 5, 7, 9])

            # The remaining products (11, 13, 15) are NOT in the slice [:5]
            upcoming_names = [p.product_name for p in upcoming]
            self.assertNotIn('Product Day 11', upcoming_names)
            self.assertNotIn('Product Day 13', upcoming_names)
            self.assertNotIn('Product Day 15', upcoming_names)

            # But expiring_soon stat counter includes all 8
            self.assertEqual(context['expiring_soon'], 8)

    # -------------------------------------------------------------
    # 8. Empty-state message rendered when no products expire within 30 days
    # -------------------------------------------------------------
    def test_empty_state_rendered_when_no_upcoming_products(self):
        """Empty-state message rendered when user has no upcoming products."""
        # Case A: User has zero products
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')
        self.assertIn('All your product warranties are active and healthy! None expiring within 30 days.', html)
        self.assertNotIn('<th>Product</th>', html)

        # Case B: User has only expired and safely-active products
        with self.app.app_context():
            self._create_product(name='Expired Product A', days_from_today=-10)
            self._create_product(name='Far Future Product B', days_from_today=100)

        resp2 = self.client.get('/dashboard')
        self.assertEqual(resp2.status_code, 200)
        html2 = resp2.data.decode('utf-8')
        self.assertIn('All your product warranties are active and healthy! None expiring within 30 days.', html2)
        self.assertNotIn('<th>Product</th>', html2)

    # -------------------------------------------------------------
    # 9. Dashboard statistics match warranty-status rules
    # -------------------------------------------------------------
    def test_dashboard_statistics_match_warranty_status_rules(self):
        """Dashboard statistics (active, expiring_soon, expired) must match warranty_status."""
        with self.app.app_context():
            # 2 expired (< 0)
            self._create_product(name='Exp1', days_from_today=-1)
            self._create_product(name='Exp2', days_from_today=-30)
            # 3 expiring soon (0 <= days <= 30)
            self._create_product(name='Soon1', days_from_today=0)
            self._create_product(name='Soon2', days_from_today=15)
            self._create_product(name='Soon3', days_from_today=30)
            # 2 active (> 30)
            self._create_product(name='Act1', days_from_today=31)
            self._create_product(name='Act2', days_from_today=90)
            # 1 unknown (None)
            self._create_product(name='Unk1', days_from_today=None)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            self.assertEqual(context['total'], 8)
            self.assertEqual(context['expired'], 2)
            self.assertEqual(context['expiring_soon'], 3)
            self.assertEqual(context['active'], 2)

        html = resp.data.decode('utf-8')
        # Check stat card contents rendered in HTML
        self.assertIn('<div class="stat-val">8</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--danger)">2</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--warning)">3</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--success)">2</div>', html)

    # -------------------------------------------------------------
    # 10. User isolation
    # -------------------------------------------------------------
    def test_user_isolation_on_dashboard(self):
        """Dashboard must only show products owned by the authenticated user."""
        with self.app.app_context():
            # Other user's product expiring soon
            self._create_product(user_id=self.other_user_id, name="Other's Secret Product", days_from_today=5)
            # Current user's product expiring soon
            self._create_product(user_id=self.user_id, name="My Laptop", days_from_today=5)

        with captured_templates(self.app) as templates:
            resp = self.client.get('/dashboard')
            self.assertEqual(resp.status_code, 200)
            context = templates[0][1]

            upcoming = context['upcoming']
            self.assertEqual(len(upcoming), 1)
            self.assertEqual(upcoming[0].product_name, "My Laptop")
            self.assertEqual(context['total'], 1)
            self.assertEqual(context['expiring_soon'], 1)

        html = resp.data.decode('utf-8')
        self.assertIn("My Laptop", html)
        self.assertNotIn("Other's Secret Product", html)

    # -------------------------------------------------------------
    # 11. Unauthenticated redirect
    # -------------------------------------------------------------
    def test_unauthenticated_user_redirected_to_login(self):
        """Unauthenticated GET /dashboard must redirect to login."""
        # Open fresh client without logging in
        anonymous_client = self.app.test_client()
        resp = anonymous_client.get('/dashboard')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers['Location'])


if __name__ == '__main__':
    unittest.main()
