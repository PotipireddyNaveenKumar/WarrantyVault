import os
import re
from pathlib import Path
import unittest
from app import create_app
from extensions import db, limiter
from models import User


class RateLimitingSecurityTests(unittest.TestCase):
    """
    Test suite for Task 16: Authentication endpoint rate limiting,
    brute-force defense, CSRF preservation, and privacy protections.
    """

    def setUp(self):
        base_path = Path(__file__).resolve().parent.parent
        self.test_upload_dir = base_path / 'tests_ratelimit_upload_tmp'
        self.test_upload_dir.mkdir(parents=True, exist_ok=True)

        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'test-secret-key-for-rate-limiting-checks!!',
            'PASSWORD_RESET_SALT': 'test-salt-wv-ratelimit',
            'UPLOAD_FOLDER': str(self.test_upload_dir),
            'RATELIMIT_LOGIN': '3/minute',
            'RATELIMIT_FORGOT_PASSWORD': '2/minute',
            'RATELIMIT_RESET_PASSWORD': '2/minute',
            'RATELIMIT_HEADERS_ENABLED': True
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            limiter.reset()
            db.create_all()
            user = User(name='Alice Limiter', email='alice@example.com', phone='5551234567')
            user.set_password('CorrectPassword123')
            db.session.add(user)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
            limiter.reset()

        if hasattr(self, 'test_upload_dir') and self.test_upload_dir.exists():
            for f in self.test_upload_dir.iterdir():
                try:
                    f.unlink()
                except OSError:
                    pass
            try:
                self.test_upload_dir.rmdir()
            except OSError:
                pass

    # -------------------------------------------------------------
    # 1. Login rate limit triggers
    # -------------------------------------------------------------
    def test_login_rate_limit_triggers(self):
        """Verify that POSTing to /login beyond the limit triggers HTTP 429."""
        # 3 allowed requests
        for i in range(3):
            resp = self.client.post('/login', data={
                'email': 'alice@example.com',
                'password': f'WrongAttempt{i}'
            })
            self.assertEqual(resp.status_code, 200, f"Attempt {i+1} should succeed normally")

        # 4th request must be blocked
        blocked_resp = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'WrongAttemptBlocked'
        })
        self.assertEqual(blocked_resp.status_code, 429)

    # -------------------------------------------------------------
    # 2. Requests below login limit succeed normally
    # -------------------------------------------------------------
    def test_requests_below_login_limit_succeed_normally(self):
        """Verify that requests under the login rate limit succeed, and GET does not consume quota."""
        # GET requests to load login page do not consume the POST rate limit
        for _ in range(5):
            get_resp = self.client.get('/login')
            self.assertEqual(get_resp.status_code, 200)

        # POST requests below quota succeed
        resp1 = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'WrongPassword1'
        })
        self.assertEqual(resp1.status_code, 200)

        resp2 = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'WrongPassword2'
        })
        self.assertEqual(resp2.status_code, 200)

    # -------------------------------------------------------------
    # 3. Forgot-password rate limit triggers
    # -------------------------------------------------------------
    def test_forgot_password_rate_limit_triggers(self):
        """Verify that POSTing to /forgot-password beyond the limit triggers HTTP 429."""
        # 2 allowed requests
        for i in range(2):
            resp = self.client.post('/forgot-password', data={
                'email': 'alice@example.com'
            })
            # Normal response is 302 redirect to login
            self.assertEqual(resp.status_code, 302, f"Attempt {i+1} should redirect normally")

        # 3rd request exceeds 2/minute limit
        blocked_resp = self.client.post('/forgot-password', data={
            'email': 'alice@example.com'
        })
        self.assertEqual(blocked_resp.status_code, 429)

    # -------------------------------------------------------------
    # 4. Password-reset submission rate limit triggers
    # -------------------------------------------------------------
    def test_password_reset_submission_rate_limit_triggers(self):
        """Verify that password-reset token submissions/verifications beyond the limit trigger HTTP 429."""
        with self.app.app_context():
            user = User.query.filter_by(email='alice@example.com').first()
            token = user.get_reset_token()

        # 2 allowed submissions
        for i in range(2):
            resp = self.client.post(f'/reset-password/{token}', data={
                'new_password': f'short{i}',
                'confirm_password': f'short{i}'
            })
            self.assertEqual(resp.status_code, 200, f"Attempt {i+1} should be processed")

        # 3rd submission exceeds 2/minute limit
        blocked_resp = self.client.post(f'/reset-password/{token}', data={
            'new_password': 'BrandNewPassword123',
            'confirm_password': 'BrandNewPassword123'
        })
        self.assertEqual(blocked_resp.status_code, 429)

    def test_password_reset_token_verification_rate_limit(self):
        """Verify that token verification probing via GET beyond the limit triggers HTTP 429."""
        # 2 allowed token verification attempts
        for i in range(2):
            resp = self.client.get(f'/reset-password/probing-fake-token-{i}')
            # Redirects to forgot-password with error flash
            self.assertEqual(resp.status_code, 302)

        # 3rd token verification attempt is rate limited
        blocked_resp = self.client.get('/reset-password/probing-fake-token-blocked')
        self.assertEqual(blocked_resp.status_code, 429)

    # -------------------------------------------------------------
    # 5. HTTP 429 response format, body, and headers
    # -------------------------------------------------------------
    def test_http_429_response_format_and_headers(self):
        """Verify that HTTP 429 returns styled HTML, security headers, and Retry-After."""
        for _ in range(3):
            self.client.post('/login', data={'email': 'alice@example.com', 'password': 'bad'})

        blocked_resp = self.client.post('/login', data={'email': 'alice@example.com', 'password': 'bad'})
        self.assertEqual(blocked_resp.status_code, 429)

        # Body contains user-friendly error text
        body = blocked_resp.get_data(as_text=True)
        self.assertIn('Too Many Requests', body)
        self.assertIn('temporarily exceeded', body)

        # Standard security headers are retained
        self.assertEqual(blocked_resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(blocked_resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertIn("default-src 'self'", blocked_resp.headers.get('Content-Security-Policy', ''))

        # Rate limit headers are present
        self.assertIsNotNone(blocked_resp.headers.get('Retry-After'))
        self.assertEqual(blocked_resp.headers.get('X-RateLimit-Limit'), '3')

    # -------------------------------------------------------------
    # 6. Existing CSRF protection remains active
    # -------------------------------------------------------------
    def test_csrf_protection_remains_active(self):
        """Verify that CSRF validation is enforced alongside rate limiting."""
        csrf_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'SECRET_KEY': 'csrf-active-test-key-32-chars-long!!',
            'RATELIMIT_LOGIN': '2/minute'
        })
        csrf_client = csrf_app.test_client()

        with csrf_app.app_context():
            limiter.reset()
            db.create_all()

        # Missing CSRF token returns HTTP 400
        resp_no_csrf = csrf_client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'AnyPassword'
        })
        self.assertEqual(resp_no_csrf.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp_no_csrf.data)

        # Valid CSRF token is accepted and tracked by rate limiter
        get_resp = csrf_client.get('/login')
        token_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', get_resp.get_data(as_text=True))
        self.assertIsNotNone(token_match)
        token = token_match.group(1)

        # 2 attempts with CSRF token pass
        r1 = csrf_client.post('/login', data={'csrf_token': token, 'email': 'a@b.com', 'password': 'p'})
        self.assertEqual(r1.status_code, 200)
        r2 = csrf_client.post('/login', data={'csrf_token': token, 'email': 'a@b.com', 'password': 'p'})
        self.assertEqual(r2.status_code, 200)

        # 3rd attempt is rate limited (429)
        r3 = csrf_client.post('/login', data={'csrf_token': token, 'email': 'a@b.com', 'password': 'p'})
        self.assertEqual(r3.status_code, 429)

        with csrf_app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
            limiter.reset()

    # -------------------------------------------------------------
    # 7. Account existence is not revealed
    # -------------------------------------------------------------
    def test_account_existence_not_revealed(self):
        """Verify that responses do not reveal whether an account exists."""
        # Below limit: forgot-password returns identical responses for existing & non-existing users
        resp_exist = self.client.post('/forgot-password', data={'email': 'alice@example.com'}, follow_redirects=True)
        resp_nonexist = self.client.post('/forgot-password', data={'email': 'nonexistent@example.com'}, follow_redirects=True)

        expected_msg = 'If an account with that email exists and password recovery services are enabled, instructions will be processed.'
        self.assertIn(expected_msg, resp_exist.get_data(as_text=True))
        self.assertIn(expected_msg, resp_nonexist.get_data(as_text=True))

        # At limit: 429 response provides no user or account hints
        resp_blocked = self.client.post('/forgot-password', data={'email': 'alice@example.com'})
        self.assertEqual(resp_blocked.status_code, 429)
        blocked_body = resp_blocked.get_data(as_text=True)
        self.assertNotIn('alice@example.com', blocked_body)
        self.assertNotIn('User', blocked_body)

    # -------------------------------------------------------------
    # 8. Valid authentication works below the limit
    # -------------------------------------------------------------
    def test_valid_authentication_below_limit(self):
        """Verify that a legitimate user can authenticate when within rate limits."""
        resp = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'CorrectPassword123'
        }, follow_redirects=False)

        # Successfully authenticated -> 302 redirect to dashboard
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/dashboard', resp.headers.get('Location', ''))

    # -------------------------------------------------------------
    # 9. Rate limit configuration can be overridden
    # -------------------------------------------------------------
    def test_rate_limit_configuration_override(self):
        """Verify that rate limits can be overridden via config or disabled completely."""
        # Override to 1/minute
        app_custom = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'override-key-test-32-chars-long!!',
            'RATELIMIT_LOGIN': '1/minute'
        })
        client_custom = app_custom.test_client()
        with app_custom.app_context():
            limiter.reset()
            db.create_all()

        r1 = client_custom.post('/login', data={'email': 'a@b.com', 'password': 'p'})
        self.assertEqual(r1.status_code, 200)
        r2 = client_custom.post('/login', data={'email': 'a@b.com', 'password': 'p'})
        self.assertEqual(r2.status_code, 429)

        with app_custom.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
            limiter.reset()

        # Disable rate limiting with RATELIMIT_ENABLED = False
        app_disabled = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'disabled-key-test-32-chars-long!!',
            'RATELIMIT_ENABLED': False,
            'RATELIMIT_LOGIN': '1/minute'
        })
        client_disabled = app_disabled.test_client()
        with app_disabled.app_context():
            limiter.reset()
            db.create_all()

        for _ in range(5):
            r = client_disabled.post('/login', data={'email': 'a@b.com', 'password': 'p'})
            self.assertEqual(r.status_code, 200)

        with app_disabled.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
            limiter.reset()

    # -------------------------------------------------------------
    # 10. Avoid trusting arbitrary forwarded IP headers (Spoofing defense)
    # -------------------------------------------------------------
    def test_forwarded_ip_header_not_trusted_by_default(self):
        """Verify that spoofed X-Forwarded-For headers do not bypass rate limits when BEHIND_PROXY is disabled."""
        # Default app has BEHIND_PROXY=False.
        # Sending different X-Forwarded-For headers should still hit the same limit bucket based on remote_addr.
        for i in range(3):
            resp = self.client.post('/login', data={
                'email': 'alice@example.com',
                'password': 'bad'
            }, headers={'X-Forwarded-For': f'198.51.100.{i+1}'})
            self.assertEqual(resp.status_code, 200)

        # 4th request with another spoofed IP must still be blocked
        blocked_resp = self.client.post('/login', data={
            'email': 'alice@example.com',
            'password': 'bad'
        }, headers={'X-Forwarded-For': '198.51.100.99'})
        self.assertEqual(blocked_resp.status_code, 429)

    # -------------------------------------------------------------
    # 11. Test execution does not modify persistent database or uploads
    # -------------------------------------------------------------
    def test_test_execution_preserves_persistent_storage(self):
        """Verify that running tests touches only in-memory database and temporary directories."""
        base_dir = Path(__file__).resolve().parent.parent
        real_db = base_dir / 'warrantyvault.db'
        real_uploads = base_dir / 'uploads'

        if real_db.exists():
            stat_before = real_db.stat()
            # Perform operations on test app
            self.client.post('/login', data={'email': 'alice@example.com', 'password': 'p'})
            stat_after = real_db.stat()
            self.assertEqual(stat_before.st_size, stat_after.st_size)
            self.assertEqual(stat_before.st_mtime, stat_after.st_mtime)

        if real_uploads.exists():
            count_before = len(list(real_uploads.iterdir()))
            self.client.post('/login', data={'email': 'alice@example.com', 'password': 'p'})
            count_after = len(list(real_uploads.iterdir()))
            self.assertEqual(count_before, count_after)


if __name__ == '__main__':
    unittest.main()
