import re
from datetime import date, timedelta
import unittest
from app import create_app
from extensions import db
from models import User, Product, Notification


class DashboardUIMODERNIZATIONTests(unittest.TestCase):
    """
    Focused test suite for modernized WarrantyVault Dashboard:
    1. Dashboard displays personalized greeting with current user name.
    2. KPI summary cards display accurate counts for Total, Active, Expiring Soon, and Expired.
    3. Warranty portfolio health bar and legend reflect accurate counts and percentages.
    4. 30 registered products render smoothly with correct breakdowns and up to 5 upcoming expirations.
    5. Zero products state displays appropriate empty states for overview, upcoming, and categories.
    6. Zero notifications state displays 'No recent alerts logged.'
    7. Products with missing/undated warranty expiry (unknown) are handled safely and shown in legend.
    8. Quick action shortcuts (Add Product, Scan Barcode, View Products, View Alerts) are present and valid.
    9. Strict cross-user data isolation is enforced for KPIs, upcoming list, and notification feeds.
    10. Emojis are completely removed (zero emojis in rendered HTML).
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # User 1: Primary test user
            self.user1 = User(name='Naveen Kumar', email='naveen@example.com')
            self.user1.set_password('Password123!')
            db.session.add(self.user1)

            # User 2: Secondary isolation user
            self.user2 = User(name='Other Owner', email='other@example.com')
            self.user2.set_password('Password123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def _login(self, email, password='Password123!'):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def _create_product(self, user_id, name, brand='BrandX', category='Electronics',
                        days_from_today=None, expiry_date=None, purchase_date=None):
        if expiry_date is not None:
            w_expiry = expiry_date
        elif days_from_today is not None:
            w_expiry = date.today() + timedelta(days=days_from_today)
        else:
            w_expiry = None

        p_date = purchase_date or (date.today() - timedelta(days=180))

        prod = Product(
            user_id=user_id,
            product_name=name,
            brand=brand,
            category=category,
            purchase_date=p_date,
            warranty_months=12,
            warranty_expiry_date=w_expiry
        )
        db.session.add(prod)
        db.session.commit()
        return prod

    def _create_notification(self, user_id, title, message='Warranty alert', product_id=None, is_read=False):
        notif = Notification(
            user_id=user_id,
            product_id=product_id,
            title=title,
            message=message,
            notification_type='warranty_expiring',
            is_read=is_read
        )
        db.session.add(notif)
        db.session.commit()
        return notif

    # -------------------------------------------------------------
    # 1. Welcome Header and Basic Structure
    # -------------------------------------------------------------
    def test_dashboard_welcome_header_and_navigation(self):
        """Dashboard renders personalized greeting and action buttons."""
        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Dashboard Overview', html)
        self.assertIn('Welcome back, Naveen Kumar!', html)
        self.assertIn('Add Product', html)
        self.assertIn('All Products', html)

    # -------------------------------------------------------------
    # 2. 30 Products User Scenario
    # -------------------------------------------------------------
    def test_dashboard_with_30_products(self):
        """User with 30 products displays exact KPI counts, health progress bar, upcoming items, and categories."""
        with self.app.app_context():
            # Create 19 Active products (> 30 days)
            for i in range(1, 20):
                self._create_product(
                    user_id=self.user1_id,
                    name=f'Active Device {i}',
                    brand='Apple' if i % 2 == 0 else 'Sony',
                    category='Electronics' if i <= 10 else 'Home Appliances',
                    days_from_today=60 + i
                )

            # Create 5 Expiring Soon products (0 to 30 days)
            for i in range(1, 6):
                self._create_product(
                    user_id=self.user1_id,
                    name=f'Expiring Device {i}',
                    brand='Dell',
                    category='Computers',
                    days_from_today=i * 5  # 5, 10, 15, 20, 25 days
                )

            # Create 6 Expired products (< 0 days)
            for i in range(1, 7):
                self._create_product(
                    user_id=self.user1_id,
                    name=f'Expired Device {i}',
                    brand='Samsung',
                    category='Smartphones',
                    days_from_today=-(i * 10)
                )

            # Add 3 notifications
            for i in range(1, 4):
                self._create_notification(
                    user_id=self.user1_id,
                    title=f'Warranty Notice {i}',
                    is_read=(i == 1)
                )

        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # KPI stat checks
        self.assertIn('<div class="stat-val">30</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--success)">19</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--warning)">5</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--danger)">6</div>', html)

        # Portfolio Health card
        self.assertIn('Warranty Portfolio Health', html)
        self.assertIn('30 Registered Assets', html)
        self.assertIn('Active:</strong> 19 (63.3%)', html)
        self.assertIn('Expiring Soon:</strong> 5 (16.7%)', html)
        self.assertIn('Expired:</strong> 6 (20.0%)', html)

        # Upcoming table shows 5 expiring products
        self.assertIn('Expiring Device 1', html)
        self.assertIn('Expiring Device 5', html)
        self.assertIn('Products Expiring Soon (Next 30 Days)', html)

        # Categories card
        self.assertIn('Electronics', html)
        self.assertIn('Home Appliances', html)
        self.assertIn('Computers', html)
        self.assertIn('Smartphones', html)

        # Recent alerts card
        self.assertIn('Warranty Notice 3', html)
        self.assertIn('Warranty Notice 2', html)
        self.assertIn('Warranty Notice 1', html)

    # -------------------------------------------------------------
    # 3. Zero Products Scenario
    # -------------------------------------------------------------
    def test_dashboard_with_zero_products(self):
        """User with zero products shows 0 stats and friendly empty states."""
        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # All stats 0
        self.assertIn('<div class="stat-val">0</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--success)">0</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--warning)">0</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--danger)">0</div>', html)

        # Portfolio health card should be hidden when total == 0
        self.assertNotIn('Warranty Portfolio Health', html)

        # Upcoming empty state
        self.assertIn('All your product warranties are active and healthy! None expiring within 30 days.', html)

        # Categories empty state
        self.assertIn('No product categories registered yet.', html)
        self.assertIn('Add Your First Product', html)

    # -------------------------------------------------------------
    # 4. Zero Notifications Scenario
    # -------------------------------------------------------------
    def test_dashboard_with_zero_notifications(self):
        """User with no notifications sees the empty alert message."""
        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('No recent alerts logged.', html)

    # -------------------------------------------------------------
    # 5. Missing / Undated Expiry Dates (Unknown Status)
    # -------------------------------------------------------------
    def test_dashboard_with_undated_products(self):
        """Products with no expiry date are categorized as unknown without causing errors."""
        with self.app.app_context():
            self._create_product(user_id=self.user1_id, name='Undated Asset 1', days_from_today=None)
            self._create_product(user_id=self.user1_id, name='Active Asset 2', days_from_today=120)

        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('<div class="stat-val">2</div>', html)
        self.assertIn('<div class="stat-val" style="color:var(--success)">1</div>', html)
        # Undated legend appears in portfolio health
        self.assertIn('Undated:</strong> 1 (50.0%)', html)
        self.assertIn('seg-unknown', html)

    # -------------------------------------------------------------
    # 6. Quick Action Hub Removal & Header Buttons
    # -------------------------------------------------------------
    def test_dashboard_quick_actions_hub_removed(self):
        """Dashboard must not render the removed Quick Actions Hub tiles, while keeping header actions intact."""
        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Removed quick action tiles and classes
        self.assertNotIn('quick-actions-bar', html)
        self.assertNotIn('Scan Barcode / QR', html)
        self.assertNotIn('Register new asset', html)
        self.assertNotIn('Camera auto-detect', html)
        self.assertNotIn('Browse full inventory', html)

        # Header action buttons must remain active
        self.assertIn('Add Product', html)
        self.assertIn('All Products', html)

    # -------------------------------------------------------------
    # 7. Cross-User Isolation
    # -------------------------------------------------------------
    def test_dashboard_cross_user_isolation(self):
        """User 1 cannot see User 2's products, notifications, or counts."""
        with self.app.app_context():
            self._create_product(user_id=self.user1_id, name='User1 Product', days_from_today=10)
            self._create_notification(user_id=self.user1_id, title='User1 Alert')

            self._create_product(user_id=self.user2_id, name='Secret User2 Product', days_from_today=5)
            self._create_notification(user_id=self.user2_id, title='Secret User2 Alert')

        # Log in as User 1
        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html1 = resp.get_data(as_text=True)

        self.assertIn('User1 Product', html1)
        self.assertIn('User1 Alert', html1)
        self.assertNotIn('Secret User2 Product', html1)
        self.assertNotIn('Secret User2 Alert', html1)
        self.assertIn('<div class="stat-val">1</div>', html1)

        # Log in as User 2
        self._login('other@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html2 = resp.get_data(as_text=True)

        self.assertIn('Secret User2 Product', html2)
        self.assertIn('Secret User2 Alert', html2)
        self.assertNotIn('User1 Product', html2)
        self.assertNotIn('User1 Alert', html2)
        self.assertIn('<div class="stat-val">1</div>', html2)

    # -------------------------------------------------------------
    # 8. Unauthenticated User Redirect
    # -------------------------------------------------------------
    def test_unauthenticated_dashboard_redirects_to_login(self):
        """Anonymous user trying to access dashboard is redirected to login."""
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))

    # -------------------------------------------------------------
    # 9. Zero Emojis Enforced
    # -------------------------------------------------------------
    def test_dashboard_zero_emojis(self):
        """Rendered dashboard container and template must contain zero emojis."""
        with self.app.app_context():
            self._create_product(user_id=self.user1_id, name='Test Laptop', days_from_today=15)
            self._create_notification(user_id=self.user1_id, title='Test Alert')

        self._login('naveen@example.com')
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Extract the dashboard container
        container_match = re.search(r'<div class="dashboard-container">([\s\S]*?)</div>\s*</div>\s*</main>', html)
        content_to_check = container_match.group(1) if container_match else html

        # Standard Unicode emoji pictorial ranges
        emoji_pattern = re.compile(
            r'[\U0001F600-\U0001F64F]'  # emoticons
            r'|[\U0001F300-\U0001F5FF]'  # symbols & pictographs
            r'|[\U0001F680-\U0001F6FF]'  # transport & map symbols
            r'|[\U0001F1E0-\U0001F1FF]'  # flags
            r'|[\U00002702-\U000027B0]'  # dingbats
            r'|[\U0001F900-\U0001F9FF]'  # supplemental symbols & pictographs
            r'|[\U0001FA70-\U0001FAFF]'  # extended-A pictographs
        )
        emojis_found = emoji_pattern.findall(content_to_check)
        self.assertEqual(emojis_found, [], f"Found emojis in rendered dashboard: {emojis_found}")

        # Also check common legacy dashboard emojis explicitly
        for legacy_emoji in ['📊', '📦', '⚠️', '🚨', '✅', '❌', '🕒', '🔔', '📅', '🎉']:
            self.assertNotIn(legacy_emoji, html, f"Found legacy emoji {legacy_emoji} in dashboard HTML")


if __name__ == '__main__':
    unittest.main()
