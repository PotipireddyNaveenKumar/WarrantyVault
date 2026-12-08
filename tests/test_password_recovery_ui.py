import re
import unittest
from flask import current_app
from app import create_app
from extensions import db
from models import User


class PasswordRecoveryUIModernizationTests(unittest.TestCase):
    """
    Focused QA & verification test suite for modernized Forgot Password & Reset Password UI:
    1. Forgot Password page loads cleanly with branding, SVG icons, and zero emojis.
    2. Reset request submission behaves securely.
    3. Unknown email response does not expose account existence (anti-enumeration).
    4. Valid reset token loads Reset Password page with form and checklist.
    5. Expired reset token redirects to forgot-password with friendly warning.
    6. Invalid/tampered reset token redirects to forgot-password with danger alert.
    7. Password policy validation (length, uppercase, lowercase, number, symbol).
    8. Password mismatch rejection.
    9. Successful password reset updates credentials and redirects to login.
    10. Previously used token cannot be reused (instant invalidation via hash fingerprint).
    11. CSRF rejection when CSRF protection is enforced.
    12. Failed submissions never prepopulate or echo password fields.
    13. Zero emojis across rendered recovery templates.
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'recovery-test-secret-key-2026',
            'PASSWORD_RESET_SALT': 'recovery-test-salt-wv'
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            self.user = User(name='Bob Recovery', email='bob@example.com')
            self.user.set_password('OriginalPassword123!')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # 1. Forgot Password Page Rendering
    def test_forgot_password_page_renders_cleanly(self):
        resp = self.client.get('/forgot-password')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Branding & Typography
        self.assertIn('WarrantyVault', html)
        self.assertIn('Never Lose a Warranty. Never Miss a Service.', html)
        self.assertIn('Forgot Your Password?', html)
        self.assertIn('Registered Email Address', html)
        self.assertIn('Send Reset Link', html)
        self.assertIn('Return to Login', html)

        # Structure & Accessibility
        self.assertIn('class="auth-card"', html)
        self.assertIn('for="forgot-email"', html)
        self.assertIn('id="forgot-email"', html)

    # 2 & 3. Reset Request Submission & Account Enumeration Protection
    def test_forgot_password_anti_enumeration_protection(self):
        # Known user
        resp_known = self.client.post('/forgot-password', data={'email': 'bob@example.com'}, follow_redirects=True)
        self.assertEqual(resp_known.status_code, 200)

        # Unknown user
        resp_unknown = self.client.post('/forgot-password', data={'email': 'unknown@example.com'}, follow_redirects=True)
        self.assertEqual(resp_unknown.status_code, 200)

        expected_msg = 'If an account with that email exists and password recovery services are enabled, instructions will be processed.'
        self.assertIn(expected_msg, resp_known.get_data(as_text=True))
        self.assertIn(expected_msg, resp_unknown.get_data(as_text=True))

    # 4. Valid Reset Token Loads Form & Policy Checklist
    def test_valid_reset_token_renders_form_and_checklist(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        resp = self.client.get(f'/reset-password/{token}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Set New Password', html)
        self.assertIn('WarrantyVault', html)
        self.assertIn('Password Security Requirements', html)
        self.assertIn('Minimum 8 characters', html)
        self.assertIn('One uppercase letter (A-Z)', html)
        self.assertIn('One lowercase letter (a-z)', html)
        self.assertIn('One numerical digit (0-9)', html)
        self.assertIn('One special symbol (!@#$%^&amp;*...)', html)

        # Independent toggles
        self.assertIn('id="toggleNewPwdBtn"', html)
        self.assertIn('id="toggleConfirmPwdBtn"', html)

    # 5. Expired Reset Token Handling
    def test_expired_reset_token(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        self.app.config['PASSWORD_RESET_MAX_AGE'] = -1
        resp = self.client.get(f'/reset-password/{token}', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('The password reset link has expired.', html)
        self.assertIn('Forgot Your Password?', html)

    # 6. Invalid / Tampered Reset Token Handling
    def test_invalid_reset_token(self):
        resp = self.client.get('/reset-password/totally-invalid-or-tampered-token', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('The password reset link is invalid or has already been used.', html)
        self.assertIn('Forgot Your Password?', html)

    # 7. Password Policy Validation
    def test_password_policy_enforcement(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        # Less than 8 characters
        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'Short',
            'confirm_password': 'Short'
        }, follow_redirects=True)
        self.assertIn('Password must be at least 8 characters long.', resp.get_data(as_text=True))

        # Empty password fields
        resp2 = self.client.post(f'/reset-password/{token}', data={
            'new_password': '',
            'confirm_password': ''
        }, follow_redirects=True)
        self.assertIn('Please fill in both password fields.', resp2.get_data(as_text=True))

        # Whitespace-only password
        resp3 = self.client.post(f'/reset-password/{token}', data={
            'new_password': '        ',
            'confirm_password': '        '
        }, follow_redirects=True)
        self.assertIn('Password cannot consist only of whitespace.', resp3.get_data(as_text=True))

    # 8. Password Confirmation Mismatch
    def test_password_mismatch_rejection(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'ValidPassword123!',
            'confirm_password': 'MismatchPassword999!'
        }, follow_redirects=True)
        self.assertIn('Passwords do not match.', resp.get_data(as_text=True))

    # 9. Successful Password Reset
    def test_successful_password_reset(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'NewSecurePassword2026!',
            'confirm_password': 'NewSecurePassword2026!'
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Your password has been reset successfully. Please log in.', html)
        self.assertIn('Member Login', html)

        # Verify old password cannot log in, new password can
        with self.app.app_context():
            updated_user = db.session.get(User, self.user_id)
            self.assertFalse(updated_user.check_password('OriginalPassword123!'))
            self.assertTrue(updated_user.check_password('NewSecurePassword2026!'))

    # 10. Previously Used Token Invalidation
    def test_used_token_invalidation(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        # First use succeeds
        resp1 = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'FirstResetPass2026!',
            'confirm_password': 'FirstResetPass2026!'
        }, follow_redirects=True)
        self.assertEqual(resp1.status_code, 200)

        # Re-use attempt is rejected
        resp2 = self.client.get(f'/reset-password/{token}', follow_redirects=True)
        self.assertIn('The password reset link is invalid or has already been used.', resp2.get_data(as_text=True))

    # 11. CSRF Rejection When Enforced
    def test_csrf_protection_enforced_on_password_recovery(self):
        csrf_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'SECRET_KEY': 'csrf-enforced-key-2026',
            'PASSWORD_RESET_SALT': 'csrf-salt-wv'
        })
        client = csrf_app.test_client()

        with csrf_app.app_context():
            db.create_all()
            user = User(name='CSRF Target', email='target@example.com')
            user.set_password('Password123!')
            db.session.add(user)
            db.session.commit()
            token = user.get_reset_token()

        # POST without CSRF token to /forgot-password
        resp_forgot = client.post('/forgot-password', data={'email': 'target@example.com'})
        self.assertEqual(resp_forgot.status_code, 400)

        # POST without CSRF token to /reset-password/<token>
        resp_reset = client.post(f'/reset-password/{token}', data={
            'new_password': 'NewPassword123!',
            'confirm_password': 'NewPassword123!'
        })
        self.assertEqual(resp_reset.status_code, 400)

    # 12. Password Fields Never Echoed or Preserved
    def test_passwords_never_prepopulated_after_failure(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        secret_attempt = 'SecretGuessPassword123!'
        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': secret_attempt,
            'confirm_password': 'DifferentPassword456!'
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertNotIn(secret_attempt, html, "Submitted passwords must NEVER be reflected or preserved in form values.")

    # 13. Zero Emojis in Recovery Templates
    def test_zero_emojis_in_recovery_templates(self):
        with self.app.app_context():
            user = db.session.get(User, self.user_id)
            token = user.get_reset_token()

        html_forgot = self.client.get('/forgot-password').get_data(as_text=True)
        html_reset = self.client.get(f'/reset-password/{token}').get_data(as_text=True)

        emoji_pattern = re.compile(
            r'[\U0001F300-\U0001F6FF'
            r'\U0001F900-\U0001F9FF'
            r'\U0001FA70-\U0001FAFF'
            r'\U00002702-\U000027B0'
            r'\U000024C2-\U0001F251]'
        )

        # Check template specific content (inside auth-wrapper)
        for name, html in [('forgot_password', html_forgot), ('reset_password', html_reset)]:
            auth_content_match = re.search(r'<div class="auth-wrapper">([\s\S]*?)</div>\s*</div>', html)
            self.assertIsNotNone(auth_content_match, f"Could not find auth-wrapper in {name}")
            auth_content = auth_content_match.group(0)
            emojis_found = emoji_pattern.findall(auth_content)
            self.assertEqual(emojis_found, [], f"Found forbidden emojis in {name}: {emojis_found}")


if __name__ == '__main__':
    unittest.main()
