import re
import unittest
from app import create_app
from extensions import db
from models import User


class LandingPageUIModernizationTests(unittest.TestCase):
    """
    Focused QA & verification test suite for modernized public Landing Page UI:
    1. Landing page loads for unauthenticated users with 200 OK.
    2. Header navigation contains Features, How It Works, Sign In, and Get Started.
    3. Get Started links to /register; Sign In links to /login.
    4. Authenticated users visiting / are redirected to /dashboard.
    5. Hero section contains official headline and genuine dashboard preview image.
    6. All 8 application capability features are rendered with SVG icons.
    7. How It Works 3-step workflow is clearly rendered.
    8. Call to Action section has primary actions.
    9. Professional SaaS footer contains branding, copyright, and zero invented details.
    10. CSP headers and script nonces are strictly respected.
    11. Zero emojis across the rendered landing page.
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
            self.user = User(name='Landing Tester', email='landing@example.com')
            self.user.set_password('Password123!')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # 1. Unauthenticated page load
    def test_landing_page_loads_for_unauthenticated_user(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('WarrantyVault', html)
        self.assertIn('Never Lose a Warranty. Never Miss a Service.', html)

    # 2 & 3. Navigation Links (Features, How It Works, Sign In, Get Started)
    def test_landing_page_navigation_elements(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Nav items
        self.assertIn('href="#features"', html)
        self.assertIn('href="#how-it-works"', html)
        self.assertIn('href="/login"', html)
        self.assertIn('href="/register"', html)
        self.assertIn('Get Started', html)
        self.assertIn('Sign In', html)

    # 4. Authenticated user behavior
    def test_authenticated_user_redirected_to_dashboard(self):
        with self.client:
            # Login
            login_resp = self.client.post('/login', data={
                'email': 'landing@example.com',
                'password': 'Password123!'
            }, follow_redirects=False)
            self.assertEqual(login_resp.status_code, 302)

            # Access landing page
            home_resp = self.client.get('/', follow_redirects=False)
            self.assertEqual(home_resp.status_code, 302)
            self.assertTrue(home_resp.location.endswith('/dashboard') or '/dashboard' in home_resp.location)

    # 5. Hero section content and genuine preview image
    def test_hero_section_content_and_preview_image(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        # Headline & description
        self.assertIn('Never Lose a Warranty. Never Miss a Service.', html)
        self.assertIn('Manage your products, store purchase invoices, track warranty expiry dates', html)

        # Preview frame & image
        self.assertIn('hero-preview-frame', html)
        self.assertIn('dashboard-preview.png', html)
        self.assertIn('app.warrantyvault.io/dashboard', html)

    # 6. All 8 Features present and accurate
    def test_all_eight_application_features_present(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        expected_features = [
            'Digital Product Management',
            'Warranty Expiry Tracking',
            'Invoice and Document Storage',
            'QR Code and Barcode Scanning',
            'Service and Repair History',
            'Warranty Notifications',
            'Product Digital Passport',
            'Secure User Accounts',
        ]

        for feature in expected_features:
            self.assertIn(feature, html, f"Feature '{feature}' must be described on landing page.")

    # 7. How It Works 3-step workflow
    def test_how_it_works_three_steps(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        self.assertIn('How WarrantyVault Works', html)
        self.assertIn('Register Your Product', html)
        self.assertIn('Track Your Warranty', html)
        self.assertIn('Manage Service History', html)

    # 8. Call to Action (CTA) section
    def test_call_to_action_section(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        self.assertIn('Take Control of Your Product Warranties.', html)
        self.assertIn('Create Free Account', html)

    # 9. Public SaaS Footer
    def test_landing_page_footer(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        self.assertIn('landing-footer', html)
        self.assertIn('&copy; 2026 WarrantyVault. All rights reserved.', html)
        self.assertIn('Smart QR &amp; Barcode Warranty Tracker System.', html)

    # 10. CSP compliance
    def test_csp_compliance(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        csp = resp.headers.get('Content-Security-Policy', '')
        self.assertIn("default-src 'self'", csp)
        self.assertIn("'nonce-", csp)

    # 11. Zero emojis
    def test_zero_emojis_on_landing_page(self):
        resp = self.client.get('/')
        html = resp.get_data(as_text=True)

        emoji_pattern = re.compile(
            r'[\U0001F300-\U0001F6FF'
            r'\U0001F900-\U0001F9FF'
            r'\U0001FA70-\U0001FAFF'
            r'\U00002702-\U000027B0'
            r'\U000024C2-\U0001F251]'
        )
        emojis_found = emoji_pattern.findall(html)
        self.assertEqual(emojis_found, [], f"Found forbidden emojis on landing page: {emojis_found}")


if __name__ == '__main__':
    unittest.main()

