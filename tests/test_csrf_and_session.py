import io
from pathlib import Path
import re
from datetime import date
from urllib.parse import urlsplit
import unittest
from app import create_app
from extensions import db
from models import User, Product
from routes.auth import is_safe_redirect_url


class CSRFAndSessionSecurityTests(unittest.TestCase):
    def setUp(self):
        base_path = Path(__file__).resolve().parent.parent
        self.test_upload_dir = base_path / 'tests_csrf_upload_tmp'
        self.test_upload_dir.mkdir(parents=True, exist_ok=True)

        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'SECRET_KEY': 'csrf-test-secret-key-32-chars-long!!',
            'UPLOAD_FOLDER': str(self.test_upload_dir)
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            user = User(name='CSRF Tester', email='csrftester@example.com', phone='1234567890')
            user.set_password('CsrfPassword123')
            db.session.add(user)
            db.session.commit()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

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

    def get_csrf_token(self, get_url='/login'):
        """Helper to fetch a page and parse the generated CSRF token from the form."""
        resp = self.client.get(get_url)
        self.assertEqual(resp.status_code, 200)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.data.decode('utf-8'))
        self.assertIsNotNone(match, f"CSRF token not found in form at {get_url}")
        return match.group(1)

    def login_with_csrf(self, email='csrftester@example.com', password='CsrfPassword123'):
        token = self.get_csrf_token('/login')
        return self.client.post('/login', data={
            'csrf_token': token,
            'email': email,
            'password': password
        }, follow_redirects=True)

    # -------------------------------------------------------------
    # 1. CSRF Token Enforcement (Missing & Invalid Token Rejections)
    # -------------------------------------------------------------
    def test_missing_csrf_token_rejected_on_login(self):
        """Verify that POSTing to /login without a CSRF token returns HTTP 400."""
        resp = self.client.post('/login', data={
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

    def test_invalid_csrf_token_rejected(self):
        """Verify that POSTing with an invalid / forged CSRF token returns HTTP 400."""
        # Establish a session by visiting the page first
        self.client.get('/login')
        resp = self.client.post('/login', data={
            'csrf_token': 'forged-or-tampered-token-value',
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

    def test_valid_csrf_token_accepted_on_login(self):
        """Verify that submitting a legitimate CSRF token succeeds."""
        token = self.get_csrf_token('/login')
        resp = self.client.post('/login', data={
            'csrf_token': token,
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        }, follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/dashboard', resp.headers.get('Location', ''))

    def test_missing_csrf_token_rejected_on_product_add(self):
        """Verify that authenticated state-changing actions reject missing CSRF tokens."""
        self.login_with_csrf()
        resp = self.client.post('/products/add', data={
            'product_name': 'TV Test',
            'brand': 'Sony',
            'category': 'TV / Display',
            'purchase_date': '2026-01-01',
            'warranty_months': '12'
        })
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

    def test_valid_csrf_token_accepted_on_product_add_multipart(self):
        """Verify that multipart form submission with valid CSRF token succeeds."""
        self.login_with_csrf()
        token = self.get_csrf_token('/products/add')

        png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4'
        resp = self.client.post('/products/add', data={
            'csrf_token': token,
            'product_name': 'Sony Bravia 4K',
            'brand': 'Sony',
            'category': 'TV / Display',
            'purchase_date': '2026-01-01',
            'warranty_months': '24',
            'product_image': (io.BytesIO(png_bytes), 'tv.png')
        }, content_type='multipart/form-data', follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'Sony Bravia 4K', resp.data)

    # -------------------------------------------------------------
    # 2. Secure Logout (Method & Token Enforcement)
    # -------------------------------------------------------------
    def test_get_logout_returns_405_method_not_allowed(self):
        """Verify that GET /logout is strictly rejected with HTTP 405 Method Not Allowed."""
        self.login_with_csrf()
        resp = self.client.get('/logout')
        self.assertEqual(resp.status_code, 405)

    def test_post_logout_without_csrf_rejected_with_400(self):
        """Verify that POST /logout without CSRF token returns HTTP 400."""
        self.login_with_csrf()
        resp = self.client.post('/logout')
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

    def test_post_logout_with_valid_csrf_token_succeeds(self):
        """Verify that POST /logout with valid CSRF token logs the user out."""
        self.login_with_csrf()
        token = self.get_csrf_token('/dashboard')
        resp = self.client.post('/logout', data={'csrf_token': token}, follow_redirects=False)
        self.assertEqual(resp.status_code, 302)
        self.assertIn('/login', resp.headers.get('Location', ''))

        # Verify session is destroyed: accessing protected route redirects to login
        dashboard_resp = self.client.get('/dashboard')
        self.assertEqual(dashboard_resp.status_code, 302)
        self.assertIn('/login', dashboard_resp.headers.get('Location', ''))

    # -------------------------------------------------------------
    # 3. Open Redirect Prevention Tests
    # -------------------------------------------------------------
    def test_open_redirect_validation_helper(self):
        """Verify is_safe_redirect_url rejects all forms of external/malicious URLs."""
        # Malicious targets
        self.assertFalse(is_safe_redirect_url('https://evil.com'))
        self.assertFalse(is_safe_redirect_url('http://evil.com/phish'))
        self.assertFalse(is_safe_redirect_url('//evil.com'))
        self.assertFalse(is_safe_redirect_url('//attacker.org/steal'))
        self.assertFalse(is_safe_redirect_url('\\evil.com'))
        self.assertFalse(is_safe_redirect_url('\\\\evil.com'))
        self.assertFalse(is_safe_redirect_url('/\\evil.com'))
        self.assertFalse(is_safe_redirect_url('javascript:alert(1)'))
        self.assertFalse(is_safe_redirect_url('data:text/html,<script>alert(1)</script>'))
        self.assertFalse(is_safe_redirect_url('/products\r\nLocation:evil.com'))
        self.assertFalse(is_safe_redirect_url('/products\0/test'))
        self.assertFalse(is_safe_redirect_url(''))
        self.assertFalse(is_safe_redirect_url(None))

        # Safe local relative targets
        self.assertTrue(is_safe_redirect_url('/dashboard'))
        self.assertTrue(is_safe_redirect_url('/products/'))
        self.assertTrue(is_safe_redirect_url('/products/add'))
        self.assertTrue(is_safe_redirect_url('/products/add?cat=TV'))
        self.assertTrue(is_safe_redirect_url('/service/1'))

    def test_login_open_redirect_rejected_in_route(self):
        """Verify that login next parameter rejects external redirection and falls back to dashboard."""
        token = self.get_csrf_token('/login?next=https://attacker-stealer.com')
        resp = self.client.post('/login?next=https://attacker-stealer.com', data={
            'csrf_token': token,
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        }, follow_redirects=False)

        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get('Location', '')
        self.assertNotIn('attacker-stealer.com', location)
        self.assertTrue(location.endswith('/dashboard') or location == '/dashboard')

    def test_login_protocol_relative_redirect_rejected(self):
        """Verify that //attacker.com is rejected and falls back to dashboard."""
        token = self.get_csrf_token('/login?next=//attacker.com')
        resp = self.client.post('/login?next=//attacker.com', data={
            'csrf_token': token,
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        }, follow_redirects=False)

        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get('Location', '')
        self.assertNotIn('attacker.com', location)
        self.assertTrue(location.endswith('/dashboard') or location == '/dashboard')

    def test_login_valid_next_redirect_accepted(self):
        """Verify that a legitimate local path in next parameter is honored."""
        token = self.get_csrf_token('/login?next=/products/')
        resp = self.client.post('/login?next=/products/', data={
            'csrf_token': token,
            'email': 'csrftester@example.com',
            'password': 'CsrfPassword123'
        }, follow_redirects=False)

        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.headers.get('Location', '').endswith('/products/'))

    # -------------------------------------------------------------
    # 4. Session & Cookie Security Attributes
    # -------------------------------------------------------------
    def test_session_cookie_settings_configured(self):
        """Verify that config has HttpOnly, SameSite=Lax, and proper Secure flags."""
        self.assertTrue(self.app.config.get('SESSION_COOKIE_HTTPONLY'))
        self.assertEqual(self.app.config.get('SESSION_COOKIE_SAMESITE'), 'Lax')
        self.assertTrue(self.app.config.get('REMEMBER_COOKIE_HTTPONLY'))
        self.assertEqual(self.app.config.get('REMEMBER_COOKIE_SAMESITE'), 'Lax')

    def test_session_cookie_headers_in_response(self):
        """Verify that session cookies in HTTP response contain HttpOnly and SameSite=Lax."""
        resp = self.client.get('/login')
        set_cookie = resp.headers.get('Set-Cookie', '')
        self.assertTrue(len(set_cookie) > 0, "Set-Cookie header should be present")

        cookie_str = set_cookie.lower()
        self.assertIn('httponly', cookie_str)
        self.assertIn('samesite=lax', cookie_str)

    def test_secure_cookie_configuration_in_production(self):
        """Verify that production environments enable SESSION_COOKIE_SECURE."""
        orig_env = self.app.config.get('SESSION_COOKIE_SECURE')
        try:
            # Simulate production config
            prod_app = create_app({
                'TESTING': True,
                'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                'SESSION_COOKIE_SECURE': True,
                'SECRET_KEY': 'csrf-test-secret-key-32-chars-long!!'
            })
            client = prod_app.test_client()
            resp = client.get('/login')
            set_cookie = resp.headers.get('Set-Cookie', '').lower()
            self.assertIn('secure', set_cookie)
        finally:
            self.app.config['SESSION_COOKIE_SECURE'] = orig_env


if __name__ == '__main__':
    unittest.main()

