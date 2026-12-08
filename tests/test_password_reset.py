import unittest
from flask import current_app
from app import create_app
from extensions import db
from models import User


class PasswordResetSecurityTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'test-secret-key-for-password-reset',
            'PASSWORD_RESET_SALT': 'test-salt-wv-reset'
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            user = User(name='Alice Tester', email='alice@example.com')
            user.set_password('OriginalPassword123')
            db.session.add(user)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_cannot_change_password_directly_at_forgot_password(self):
        """Verify that POSTing password fields to /forgot-password does not change password."""
        response = self.client.post('/forgot-password', data={
            'email': 'alice@example.com',
            'new_password': 'HackedPassword999',
            'confirm_password': 'HackedPassword999'
        }, follow_redirects=True)

        self.assertEqual(response.status_code, 200)
        # Check that original password is still intact
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            self.assertTrue(user.check_password('OriginalPassword123'))
            self.assertFalse(user.check_password('HackedPassword999'))

    def test_generic_response_prevents_account_enumeration(self):
        """Verify that existing and non-existent emails return identical responses."""
        resp_existing = self.client.post('/forgot-password', data={
            'email': 'alice@example.com'
        }, follow_redirects=True)

        resp_nonexistent = self.client.post('/forgot-password', data={
            'email': 'nonexistent@example.com'
        }, follow_redirects=True)

        self.assertEqual(resp_existing.status_code, 200)
        self.assertEqual(resp_nonexistent.status_code, 200)
        expected_msg = b'If an account with that email exists and password recovery services are enabled, instructions will be processed.'
        self.assertIn(expected_msg, resp_existing.data)
        self.assertIn(expected_msg, resp_nonexistent.data)

    def test_valid_token_allows_password_reset(self):
        """Verify that a valid token allows resetting password with >= 8 chars."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        # Access reset page
        get_resp = self.client.get(f'/reset-password/{token}')
        self.assertEqual(get_resp.status_code, 200)
        self.assertIn(b'Set New Password', get_resp.data)

        # Submit new password >= 8 characters
        post_resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'BrandNewPassword2026',
            'confirm_password': 'BrandNewPassword2026'
        }, follow_redirects=True)

        self.assertEqual(post_resp.status_code, 200)
        self.assertIn(b'Your password has been reset successfully. Please log in.', post_resp.data)

        # Verify old password fails and new password succeeds
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            self.assertFalse(user.check_password('OriginalPassword123'))
            self.assertTrue(user.check_password('BrandNewPassword2026'))

    def test_single_use_token_cannot_be_reused(self):
        """Verify that a token cannot be used a second time after password was reset."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        # First use succeeds
        first_resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'SecondPassword2026',
            'confirm_password': 'SecondPassword2026'
        }, follow_redirects=True)
        self.assertEqual(first_resp.status_code, 200)
        self.assertIn(b'Your password has been reset successfully.', first_resp.data)

        # Replay attempt with same token must fail
        second_resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'ThirdPasswordAttempt',
            'confirm_password': 'ThirdPasswordAttempt'
        }, follow_redirects=True)
        self.assertEqual(second_resp.status_code, 200)
        self.assertIn(b'The password reset link is invalid or has already been used.', second_resp.data)

        # Verify third password was NOT applied
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            self.assertTrue(user.check_password('SecondPassword2026'))
            self.assertFalse(user.check_password('ThirdPasswordAttempt'))

    def test_expired_token_is_rejected(self):
        """Verify that an expired token cannot be used to reset passwords."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        # Simulate expiration by testing verify_reset_token with max_age=-1
        with self.app.app_context():
            verified_user, error = User.verify_reset_token(token, max_age=-1)
            self.assertIsNone(verified_user)
            self.assertEqual(error, 'expired')

        # When accessed with expired config
        self.app.config['PASSWORD_RESET_MAX_AGE'] = -1
        resp = self.client.get(f'/reset-password/{token}', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'The password reset link has expired. Please request a new one.', resp.data)

    def test_tampered_token_is_rejected(self):
        """Verify that a forged or tampered token is rejected."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        tampered_token = token[:-5] + 'xxxxx'
        resp = self.client.get(f'/reset-password/{tampered_token}', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'The password reset link is invalid or has already been used.', resp.data)

    def test_short_password_rejected(self):
        """Verify that passwords shorter than 8 characters are rejected."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'short',
            'confirm_password': 'short'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Password must be at least 8 characters long.', resp.data)

        # Password remains unchanged
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            self.assertTrue(user.check_password('OriginalPassword123'))

    def test_mismatched_password_rejected(self):
        """Verify that mismatched password confirmation is rejected."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'ValidPassword123',
            'confirm_password': 'MismatchedPassword999'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Passwords do not match.', resp.data)

        # Password remains unchanged
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            self.assertTrue(user.check_password('OriginalPassword123'))

    def test_cli_generate_reset_link(self):
        """Verify that CLI command generates a valid working token for development."""
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=['auth', 'generate-reset-link', 'alice@example.com'])
        self.assertEqual(result.exit_code, 0)
        self.assertIn('Password reset token for alice@example.com:', result.output)
        self.assertIn('/reset-password/', result.output)


if __name__ == '__main__':
    unittest.main()
