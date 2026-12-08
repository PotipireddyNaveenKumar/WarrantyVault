import re
from unittest.mock import patch
import unittest
from app import create_app
from extensions import db, limiter
from models import User, Product, Notification


class ProfileUIMODERNIZATIONTests(unittest.TestCase):
    """
    Focused test suite for modernized Profile & Account Settings:
    1. Profile information loads correctly with user data.
    2. Profile updates (name, phone, address) save correctly.
    3. Invalid profile data (e.g. missing name or invalid email) is rejected.
    4. Email change workflow initiates verification and preserves original until verified.
    5. Password change requires correct current password.
    6. Password policy is strictly enforced (rejects short, weak, or mismatched passwords).
    7. Invalid/missing CSRF requests are rejected.
    8. Unauthenticated access redirects to login.
    9. Unsupported preferences (themes, language, fake delete account) are not displayed.
    10. Emojis are completely removed from forms and buttons.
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

            self.user1 = User(name='Alice Administrator', email='alice_admin@example.com', phone='+1 555-0101', address='123 Security Way')
            self.user1.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user1)

            self.user2 = User(name='Bob Other', email='bob_other@example.com')
            self.user2.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, client, email, password):
        resp = client.get('/login')
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        csrf_token = csrf_match.group(1) if csrf_match else ''
        return client.post('/login', data={
            'email': email,
            'password': password,
            'csrf_token': csrf_token
        }, follow_redirects=True)

    def _get_csrf_token(self, client, url='/profile/'):
        resp = client.get(url)
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        return csrf_match.group(1) if csrf_match else ''

    def test_01_profile_information_loads_correctly(self):
        """Profile loads with genuine user details, initials, and stats."""
        from datetime import date
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Asset Alpha',
                brand='Dell',
                category='Laptop',
                purchase_date=date.today(),
                warranty_months=12
            )
            n = Notification(user_id=self.user1_id, title='Notice', message='Msg')
            db.session.add_all([p, n])
            db.session.commit()

        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/profile/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Alice Administrator', html)
        self.assertIn('alice_admin@example.com', html)
        self.assertIn('+1 555-0101', html)
        self.assertIn('123 Security Way', html)
        self.assertIn('AA', html)  # Initials from Alice Administrator
        self.assertIn('Registered Products', html)
        self.assertIn('Active Account', html)

    def test_02_profile_updates_save_correctly(self):
        """Updating name, phone, and address persists to database."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'update_profile',
            'name': 'Alice Senior Architect',
            'email': 'alice_admin@example.com',
            'phone': '+1 555-9999',
            'address': '456 Innovation Blvd'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn('Profile updated.', resp.get_data(as_text=True))

        with self.app.app_context():
            updated = db.session.get(User, self.user1_id)
            self.assertEqual(updated.name, 'Alice Senior Architect')
            self.assertEqual(updated.phone, '+1 555-9999')
            self.assertEqual(updated.address, '456 Innovation Blvd')

    def test_03_invalid_profile_data_rejected(self):
        """Missing name or invalid email format is rejected with flash errors."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        # Empty name
        r1 = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'update_profile',
            'name': '',
            'email': 'alice_admin@example.com'
        }, follow_redirects=True)
        self.assertIn('Name and email are required.', r1.get_data(as_text=True))

        # Invalid email
        r2 = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'update_profile',
            'name': 'Alice Name',
            'email': 'not-an-email'
        }, follow_redirects=True)
        self.assertIn('Please enter a valid email address.', r2.get_data(as_text=True))

    def test_04_email_change_verification_workflow(self):
        """Changing email dispatches verification link while preserving existing email until clicked."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        with patch('routes.profile.send_verification_email', return_value=(True, 'Sent')):
            resp = self.client.post('/profile/', data={
                'csrf_token': csrf_token,
                'action': 'update_profile',
                'name': 'Alice Administrator',
                'email': 'alice_new_email@example.com',
                'phone': '+1 555-0101',
                'address': '123 Security Way'
            }, follow_redirects=True)
            self.assertIn('verification link has been sent', resp.get_data(as_text=True))

        # Original email remains active
        with self.app.app_context():
            user = db.session.get(User, self.user1_id)
            self.assertEqual(user.email, 'alice_admin@example.com')
            token = user.get_email_change_token('alice_new_email@example.com')

        # Redeem token
        v_resp = self.client.get(f'/profile/verify-email/{token}', follow_redirects=True)
        self.assertEqual(v_resp.status_code, 200)
        self.assertIn('successfully verified and updated', v_resp.get_data(as_text=True))

        with self.app.app_context():
            user = db.session.get(User, self.user1_id)
            self.assertEqual(user.email, 'alice_new_email@example.com')

    def test_05_password_change_requires_current_password(self):
        """Incorrect current password blocks password update."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'change_password',
            'current_password': 'WrongPassword123!',
            'new_password': 'NewSecurePassword123!',
            'confirm_password': 'NewSecurePassword123!'
        }, follow_redirects=True)

        self.assertIn('Current password is incorrect.', resp.get_data(as_text=True))

    def test_06_password_policy_enforced(self):
        """Password policy enforces complexity rules and confirmation match."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        # Mismatched confirmation
        r1 = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'change_password',
            'current_password': 'CorrectHorseBatteryStaple123!',
            'new_password': 'NewSecurePassword123!',
            'confirm_password': 'DifferentPassword123!'
        }, follow_redirects=True)
        self.assertIn('Passwords do not match.', r1.get_data(as_text=True))

        # Too short / weak
        r2 = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'change_password',
            'current_password': 'CorrectHorseBatteryStaple123!',
            'new_password': 'short',
            'confirm_password': 'short'
        }, follow_redirects=True)
        self.assertIn('at least 8 characters', r2.get_data(as_text=True))

        # Valid password change succeeds
        r3 = self.client.post('/profile/', data={
            'csrf_token': csrf_token,
            'action': 'change_password',
            'current_password': 'CorrectHorseBatteryStaple123!',
            'new_password': 'BrandNewPassword123!',
            'confirm_password': 'BrandNewPassword123!'
        }, follow_redirects=True)
        self.assertIn('Password changed successfully.', r3.get_data(as_text=True))

    def test_07_invalid_csrf_rejected(self):
        """Missing or tampered CSRF token is rejected."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')

        resp = self.client.post('/profile/', data={
            'csrf_token': 'bad-csrf-token',
            'action': 'update_profile',
            'name': 'Attacker Name',
            'email': 'alice_admin@example.com'
        })
        self.assertEqual(resp.status_code, 400)

    def test_08_unauthenticated_user_redirected(self):
        """Unauthenticated GET /profile/ redirects to login."""
        resp = self.client.get('/profile/')
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))

    def test_09_no_unsupported_preferences_or_fake_delete(self):
        """Verify absence of unsupported preference toggles or fake delete account buttons."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/profile/')
        html = resp.get_data(as_text=True)

        self.assertNotIn('Delete Account', html)
        self.assertNotIn('Dark Mode', html)
        self.assertNotIn('Theme Preference', html)
        self.assertNotIn('Language Preference', html)
        self.assertNotIn('SMS Notifications', html)

    def test_10_no_emojis_in_profile_template(self):
        """Verify all emojis are eliminated from labels, titles, and buttons."""
        self._login(self.client, 'alice_admin@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/profile/')
        html = resp.get_data(as_text=True)

        # Check for eliminated emojis
        self.assertNotIn('👤', html)
        self.assertNotIn('🔒', html)
        self.assertNotIn('💾', html)
        self.assertNotIn('🔑', html)


if __name__ == '__main__':
    unittest.main()
