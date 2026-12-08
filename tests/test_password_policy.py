import unittest
from app import create_app
from extensions import db
from models import User, validate_password_policy, MIN_PASSWORD_LENGTH


class PasswordPolicyTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            self.user = User(name='Alice Policy', email='alice.policy@example.com', phone='1234567890')
            self.user.set_password('OriginalPass123')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def _login(self, email='alice.policy@example.com', password='OriginalPass123'):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    # --------------------------------------------------------------------------
    # 1. Seven-character password rejected during registration
    # --------------------------------------------------------------------------
    def test_registration_rejects_seven_character_password(self):
        """Registration must reject passwords under 8 characters."""
        resp = self.client.post('/register', data={
            'name': 'Bob Tester',
            'email': 'bob.tester@example.com',
            'phone': '5551234567',
            'password': '1234567',
            'confirm_password': '1234567'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Password must be at least 8 characters long.', resp.data)

        with self.app.app_context():
            user = User.query.filter_by(email='bob.tester@example.com').first()
            self.assertIsNone(user, "User with short password must not be created in database.")

    # --------------------------------------------------------------------------
    # 2. Eight-character password accepted during registration
    # --------------------------------------------------------------------------
    def test_registration_accepts_eight_character_password(self):
        """Registration must accept valid passwords with exactly 8 characters."""
        resp = self.client.post('/register', data={
            'name': 'Charlie Tester',
            'email': 'charlie.tester@example.com',
            'phone': '5551234568',
            'password': '8charpwd',
            'confirm_password': '8charpwd'
        }, follow_redirects=False)

        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))

        with self.app.app_context():
            user = User.query.filter_by(email='charlie.tester@example.com').first()
            self.assertIsNotNone(user)
            self.assertTrue(user.check_password('8charpwd'))

    # --------------------------------------------------------------------------
    # 3. Seven-character password rejected during password reset
    # --------------------------------------------------------------------------
    def test_password_reset_rejects_seven_character_password(self):
        """Password reset must reject passwords under 8 characters."""
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            token = u.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': '1234567',
            'confirm_password': '1234567'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Password must be at least 8 characters long.', resp.data)

        # Existing password must remain unchanged
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertTrue(u.check_password('OriginalPass123'))
            self.assertFalse(u.check_password('1234567'))

    # --------------------------------------------------------------------------
    # 4. Eight-character password accepted during password reset
    # --------------------------------------------------------------------------
    def test_password_reset_accepts_eight_character_password(self):
        """Password reset must accept valid passwords with 8 characters."""
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            token = u.get_reset_token()

        resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'resetpw8',
            'confirm_password': 'resetpw8'
        }, follow_redirects=False)

        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertFalse(u.check_password('OriginalPass123'))
            self.assertTrue(u.check_password('resetpw8'))

    # --------------------------------------------------------------------------
    # 5. Seven-character password rejected during profile password change
    # --------------------------------------------------------------------------
    def test_profile_change_password_rejects_seven_character_password(self):
        """Profile password change must reject passwords under 8 characters."""
        self._login()
        resp = self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'short7c',
            'confirm_password': 'short7c'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Password must be at least 8 characters long.', resp.data)

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertTrue(u.check_password('OriginalPass123'))
            self.assertFalse(u.check_password('short7c'))

    # --------------------------------------------------------------------------
    # 6. Eight-character password accepted during profile password change
    # --------------------------------------------------------------------------
    def test_profile_change_password_accepts_eight_character_password(self):
        """Profile password change must accept passwords with 8 characters."""
        self._login()
        resp = self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'prof8pwd',
            'confirm_password': 'prof8pwd'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Password changed successfully.', resp.data)

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertFalse(u.check_password('OriginalPass123'))
            self.assertTrue(u.check_password('prof8pwd'))

    # --------------------------------------------------------------------------
    # 7. Password confirmation mismatch is rejected
    # --------------------------------------------------------------------------
    def test_password_confirmation_mismatch_rejected(self):
        """Mismatched passwords must be rejected across registration, reset, and profile."""
        # 1. Registration mismatch
        resp_reg = self.client.post('/register', data={
            'name': 'Mismatch Tester',
            'email': 'mismatch@example.com',
            'password': 'ValidPassword123',
            'confirm_password': 'DifferentPassword456'
        }, follow_redirects=True)
        self.assertIn(b'Passwords do not match.', resp_reg.data)

        # 2. Reset password mismatch
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            token = u.get_reset_token()

        resp_reset = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'ValidPassword123',
            'confirm_password': 'DifferentPassword456'
        }, follow_redirects=True)
        self.assertIn(b'Passwords do not match.', resp_reset.data)

        # 3. Profile change mismatch
        self._login()
        resp_prof = self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'ValidPassword123',
            'confirm_password': 'DifferentPassword456'
        }, follow_redirects=True)
        self.assertIn(b'Passwords do not match.', resp_prof.data)

    # --------------------------------------------------------------------------
    # 8. Failed validation leaves existing password unchanged
    # --------------------------------------------------------------------------
    def test_failed_validation_leaves_existing_password_unchanged(self):
        """A failed validation attempt must leave the stored password hash completely unchanged."""
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            initial_hash = u.password_hash

        self._login()

        # Attempt 1: short password
        self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'short',
            'confirm_password': 'short'
        }, follow_redirects=True)

        # Attempt 2: wrong current password
        self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'WrongCurrentPassword',
            'new_password': 'ValidNewPassword123',
            'confirm_password': 'ValidNewPassword123'
        }, follow_redirects=True)

        # Attempt 3: mismatched confirm password
        self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'ValidNewPassword123',
            'confirm_password': 'MismatchedPassword'
        }, follow_redirects=True)

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertEqual(u.password_hash, initial_hash, "Password hash must not change upon validation failure.")
            self.assertTrue(u.check_password('OriginalPass123'))

    # --------------------------------------------------------------------------
    # 9. Successful password change updates password hash
    # --------------------------------------------------------------------------
    def test_successful_password_change_updates_password_hash(self):
        """A successful password change updates the stored hash and allows authentication with new password."""
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            initial_hash = u.password_hash

        self._login()
        resp = self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': 'BrandNewPassword2026',
            'confirm_password': 'BrandNewPassword2026'
        }, follow_redirects=True)
        self.assertIn(b'Password changed successfully.', resp.data)

        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            self.assertNotEqual(u.password_hash, initial_hash)
            self.assertFalse(u.check_password('OriginalPass123'))
            self.assertTrue(u.check_password('BrandNewPassword2026'))

    # --------------------------------------------------------------------------
    # 10. Existing authentication and login behavior remains functional
    # --------------------------------------------------------------------------
    def test_existing_authentication_and_login_functional(self):
        """Standard login with valid credentials succeeds; invalid credentials fail cleanly."""
        fresh_client = self.app.test_client()

        # Invalid login fails
        resp_invalid = fresh_client.post('/login', data={
            'email': 'alice.policy@example.com',
            'password': 'WrongPassword123'
        }, follow_redirects=True)
        self.assertEqual(resp_invalid.status_code, 200)
        self.assertIn(b'Invalid email or password.', resp_invalid.data)

        # Valid login succeeds and redirects to dashboard
        resp_valid = fresh_client.post('/login', data={
            'email': 'alice.policy@example.com',
            'password': 'OriginalPass123'
        }, follow_redirects=False)
        self.assertEqual(resp_valid.status_code, 302)
        self.assertIn('/dashboard', resp_valid.headers.get('Location', ''))

    # --------------------------------------------------------------------------
    # 11. Eight spaces rejected
    # --------------------------------------------------------------------------
    def test_eight_spaces_rejected(self):
        """Passwords consisting only of spaces must be rejected across all routes and model setters."""
        eight_spaces = '        '

        # Centralized policy check
        is_valid, msg = validate_password_policy(eight_spaces)
        self.assertFalse(is_valid)
        self.assertIn('whitespace', msg.lower())

        # Model setter check
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            with self.assertRaises(ValueError):
                u.set_password(eight_spaces)

        # Registration route check
        resp_reg = self.client.post('/register', data={
            'name': 'Spaces User',
            'email': 'spaces.user@example.com',
            'password': eight_spaces,
            'confirm_password': eight_spaces
        }, follow_redirects=True)
        self.assertEqual(resp_reg.status_code, 200)
        self.assertIn(b'Password cannot consist only of whitespace.', resp_reg.data)

        # Password reset route check
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            token = u.get_reset_token()
        resp_reset = self.client.post(f'/reset-password/{token}', data={
            'new_password': eight_spaces,
            'confirm_password': eight_spaces
        }, follow_redirects=True)
        self.assertEqual(resp_reset.status_code, 200)
        self.assertIn(b'Password cannot consist only of whitespace.', resp_reset.data)

        # Profile change route check
        self._login()
        resp_prof = self.client.post('/profile/', data={
            'action': 'change_password',
            'current_password': 'OriginalPass123',
            'new_password': eight_spaces,
            'confirm_password': eight_spaces
        }, follow_redirects=True)
        self.assertEqual(resp_prof.status_code, 200)
        self.assertIn(b'Password cannot consist only of whitespace.', resp_prof.data)

    # --------------------------------------------------------------------------
    # 12. Tabs and newline-only passwords rejected
    # --------------------------------------------------------------------------
    def test_tabs_and_newline_only_passwords_rejected(self):
        """Passwords containing only tabs, newlines, or mixed whitespace characters must be rejected."""
        whitespace_payloads = [
            '\t\t\t\t\t\t\t\t',          # 8 tabs
            '\n\n\n\n\n\n\n\n',          # 8 newlines
            '\r\n\r\n\r\n\r\n',          # 4 CRLF pairs (8 chars)
            ' \t \n \t \n ',             # mixed spaces, tabs, newlines
        ]

        for ws in whitespace_payloads:
            with self.subTest(payload=repr(ws)):
                is_valid, msg = validate_password_policy(ws)
                self.assertFalse(is_valid)
                self.assertIn('whitespace', msg.lower())

                with self.app.app_context():
                    u = db.session.get(User, self.user_id)
                    with self.assertRaises(ValueError):
                        u.set_password(ws)

    # --------------------------------------------------------------------------
    # 13. Password containing leading/trailing spaces not silently modified
    # --------------------------------------------------------------------------
    def test_leading_trailing_spaces_legitimate_password_not_silently_modified(self):
        """Legitimate passwords with leading or trailing spaces are accepted and not silently stripped."""
        spaced_password = '  validpass2026  '  # 17 characters including spaces

        # Policy accepts
        is_valid, msg = validate_password_policy(spaced_password)
        self.assertTrue(is_valid)
        self.assertIsNone(msg)

        # Model sets without stripping
        with self.app.app_context():
            u = db.session.get(User, self.user_id)
            u.set_password(spaced_password)
            db.session.commit()

            # Exact match with spaces must succeed
            self.assertTrue(u.check_password(spaced_password))
            # Stripped version without spaces must fail (confirms spaces were preserved in hash)
            self.assertFalse(u.check_password('validpass2026'))
            self.assertFalse(u.check_password('validpass2026  '))
            self.assertFalse(u.check_password('  validpass2026'))


if __name__ == '__main__':
    unittest.main()
