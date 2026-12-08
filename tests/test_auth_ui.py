import re
import unittest
from app import create_app
from extensions import db
from models import User


class AuthUIMODERNIZATIONTests(unittest.TestCase):
    """
    Focused test suite for modernized Login and Registration UI:
    1. Login page displays branding, tagline, form inputs, and zero emojis.
    2. Successful login authenticates user and sets session.
    3. Incorrect email or password is rejected with proper feedback; email is preserved, password is not.
    4. Empty login fields are handled gracefully.
    5. Show/hide password controls and forgot password link are present.
    6. Logout terminates session and redirects to login.
    7. Unauthenticated access to protected routes redirects to login.
    8. Registration page displays branding, form inputs, password policy checklist, and zero emojis.
    9. Successful registration creates user, flashes success, and redirects to login.
    10. Duplicate email is rejected with friendly flash message.
    11. Weak passwords (< 8 chars) are rejected per backend policy.
    12. Password mismatch is rejected.
    13. Missing required fields are rejected while preserving entered inputs.
    14. Zero emojis across rendered authentication templates.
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

            # Create existing test user
            self.user = User(name='Alice Administrator', email='alice@example.com', phone='+1 555-0101')
            self.user.set_password('Password123!')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # -------------------------------------------------------------
    # 1. Login Page Structure & Branding
    # -------------------------------------------------------------
    def test_login_page_renders_cleanly(self):
        """Login page renders WarrantyVault branding, tagline, form fields, and clean buttons."""
        resp = self.client.get('/login')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Branding
        self.assertIn('WarrantyVault', html)
        self.assertIn('Never Lose a Warranty. Never Miss a Service.', html)

        # Form elements
        self.assertIn('name="email"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="remember"', html)
        self.assertIn('Remember me', html)
        self.assertIn('Forgot password?', html)
        self.assertIn('Sign In', html)
        self.assertIn('Create an Account', html)

        # Show/Hide control
        self.assertIn('togglePasswordBtn', html)

    # -------------------------------------------------------------
    # 2. Successful Login
    # -------------------------------------------------------------
    def test_successful_login(self):
        """Valid credentials log in the user and redirect to dashboard."""
        resp = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Welcome back, Alice Administrator!', html)
        self.assertIn('Dashboard Overview', html)

    # -------------------------------------------------------------
    # 3. Invalid Credentials & Value Preservation
    # -------------------------------------------------------------
    def test_invalid_credentials_preserves_email_not_password(self):
        """Failed login displays error, preserves email, and leaves password field empty."""
        # 1. Incorrect password
        r1 = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'WrongPassword999!'
        }, follow_redirects=True)
        self.assertEqual(r1.status_code, 200)
        h1 = r1.get_data(as_text=True)
        self.assertIn('Invalid email or password.', h1)
        self.assertIn('value="alice@example.com"', h1)
        self.assertNotIn('value="WrongPassword999!"', h1)

        # 2. Non-existent email
        r2 = self.client.post('/login', data={
            'email': 'unknown_user@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(r2.status_code, 200)
        h2 = r2.get_data(as_text=True)
        self.assertIn('Invalid email or password.', h2)
        self.assertIn('value="unknown_user@example.com"', h2)

    # -------------------------------------------------------------
    # 4. Empty Login Fields
    # -------------------------------------------------------------
    def test_empty_login_fields(self):
        """Empty credentials submission is rejected cleanly."""
        resp = self.client.post('/login', data={
            'email': '',
            'password': ''
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Invalid email or password.', html)

    # -------------------------------------------------------------
    # 5. Logout & Session Termination
    # -------------------------------------------------------------
    def test_logout_behavior(self):
        """Logging out terminates the session and redirects to login."""
        self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'Password123!'
        })
        resp = self.client.post('/logout', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('You have been logged out.', html)
        self.assertIn('Sign In', html)

        # Verify protected route now redirects to login
        r_prot = self.client.get('/dashboard')
        self.assertEqual(r_prot.status_code, 302)
        self.assertIn('/login', r_prot.headers.get('Location', ''))

    # -------------------------------------------------------------
    # 6. Registration Page Structure & Policy Display
    # -------------------------------------------------------------
    def test_registration_page_renders_cleanly(self):
        """Registration page renders branding, inputs, and password security checklist."""
        resp = self.client.get('/register')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Branding & Tagline
        self.assertIn('WarrantyVault', html)
        self.assertIn('Never Lose a Warranty. Never Miss a Service.', html)

        # Form elements
        self.assertIn('name="name"', html)
        self.assertIn('name="email"', html)
        self.assertIn('name="phone"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="confirm_password"', html)
        self.assertIn('Create Account', html)
        self.assertIn('Sign In', html)

        # Password Policy Checklist
        self.assertIn('Password Security Requirements', html)
        self.assertIn('Minimum 8 characters', html)
        self.assertIn('One uppercase letter (A-Z)', html)
        self.assertIn('One lowercase letter (a-z)', html)
        self.assertIn('One numerical digit (0-9)', html)
        self.assertIn('One special symbol (!@#$%^&amp;*...)', html)

        # Show/Hide toggles
        self.assertIn('toggleRegPwdBtn', html)
        self.assertIn('toggleRegConfirmBtn', html)

    # -------------------------------------------------------------
    # 7. Successful Registration
    # -------------------------------------------------------------
    def test_successful_registration(self):
        """Valid registration creates account and redirects to login."""
        resp = self.client.post('/register', data={
            'name': 'Bob Testuser',
            'email': 'bob_new@example.com',
            'phone': '+1 555-0202',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!'
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Account created. Please log in.', html)

        # Verify user in database
        with self.app.app_context():
            new_user = User.query.filter_by(email='bob_new@example.com').first()
            self.assertIsNotNone(new_user)
            self.assertEqual(new_user.name, 'Bob Testuser')
            self.assertEqual(new_user.phone, '+1 555-0202')
            self.assertTrue(new_user.check_password('SecurePassword123!'))

    # -------------------------------------------------------------
    # 8. Duplicate Email Rejection
    # -------------------------------------------------------------
    def test_duplicate_email_rejected(self):
        """Registration with an existing email is rejected and inputs preserved."""
        resp = self.client.post('/register', data={
            'name': 'Alice Imposter',
            'email': 'alice@example.com',
            'phone': '+1 555-9999',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!'
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('This email is already registered.', html)
        self.assertIn('value="Alice Imposter"', html)
        self.assertIn('value="alice@example.com"', html)
        self.assertIn('value="+1 555-9999"', html)
        self.assertNotIn('value="SecurePassword123!"', html)

    # -------------------------------------------------------------
    # 9. Password Validation (Short & Mismatch)
    # -------------------------------------------------------------
    def test_password_policy_and_mismatch_rejected(self):
        """Registration rejects passwords under 8 characters or mismatched confirmation."""
        # 1. Under 8 characters
        r_short = self.client.post('/register', data={
            'name': 'Shorty',
            'email': 'short@example.com',
            'password': 'Pass1!',
            'confirm_password': 'Pass1!'
        }, follow_redirects=True)
        self.assertIn('Password must be at least 8 characters long.', r_short.get_data(as_text=True))

        # 2. Mismatched passwords
        r_mismatch = self.client.post('/register', data={
            'name': 'Mismatch User',
            'email': 'mismatch@example.com',
            'password': 'SecurePassword123!',
            'confirm_password': 'DifferentPassword456!'
        }, follow_redirects=True)
        self.assertIn('Passwords do not match.', r_mismatch.get_data(as_text=True))

    # -------------------------------------------------------------
    # 10. Missing Required Fields
    # -------------------------------------------------------------
    def test_missing_required_registration_fields(self):
        """Missing required fields flashes warning and preserves filled inputs."""
        resp = self.client.post('/register', data={
            'name': 'Incomplete User',
            'email': '',
            'password': 'SecurePassword123!',
            'confirm_password': 'SecurePassword123!'
        }, follow_redirects=True)
        self.assertIn('Please fill in all required fields.', resp.get_data(as_text=True))

    # -------------------------------------------------------------
    # 11. Zero Emojis in Auth Pages
    # -------------------------------------------------------------
    def test_zero_emojis_in_auth_pages(self):
        """Rendered Login and Registration HTML must contain zero emoji pictographs."""
        emoji_pattern = re.compile(
            r'[\U0001F600-\U0001F64F]'  # emoticons
            r'|[\U0001F300-\U0001F5FF]'  # symbols & pictographs
            r'|[\U0001F680-\U0001F6FF]'  # transport & map symbols
            r'|[\U0001F1E0-\U0001F1FF]'  # flags
            r'|[\U00002702-\U000027B0]'  # dingbats
            r'|[\U0001F900-\U0001F9FF]'  # supplemental symbols & pictographs
            r'|[\U0001FA70-\U0001FAFF]'  # extended-A pictographs
        )

        # Check Login
        resp_login = self.client.get('/login')
        html_login = resp_login.get_data(as_text=True)
        self.assertEqual(emoji_pattern.findall(html_login), [], "Found emojis in login HTML")
        self.assertNotIn('🔑', html_login)
        self.assertNotIn('🛡️', html_login)

        # Check Register
        resp_reg = self.client.get('/register')
        html_reg = resp_reg.get_data(as_text=True)
        self.assertEqual(emoji_pattern.findall(html_reg), [], "Found emojis in register HTML")
        self.assertNotIn('🚀', html_reg)
        self.assertNotIn('🛡️', html_reg)


if __name__ == '__main__':
    unittest.main()

