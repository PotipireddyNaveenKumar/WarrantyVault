import re
import unittest
from datetime import date
from flask import url_for

from app import create_app
from extensions import db
from models import User, Product


class SecurityHeadersTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'BEHIND_PROXY': False,
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            user = User(name='Header User', email='headers@example.com')
            user.set_password('Password123')
            db.session.add(user)
            db.session.commit()
            self.user_id = user.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def get_csrf_token(self, get_url='/login'):
        resp = self.client.get(get_url)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.data.decode('utf-8'))
        return match.group(1) if match else None

    def login(self, email='headers@example.com', password='Password123'):
        token = self.get_csrf_token('/login')
        return self.client.post('/login', data={
            'csrf_token': token,
            'email': email,
            'password': password
        }, follow_redirects=True)

    # -------------------------------------------------------------
    # 1. Normal HTML responses include required baseline headers
    # -------------------------------------------------------------
    def test_baseline_security_headers_on_html_responses(self):
        """Normal HTML pages must include X-Content-Type-Options, X-Frame-Options, Referrer-Policy, and CSP."""
        for path in ['/', '/login', '/register']:
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, f"Failed GET {path}")
            self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
            self.assertEqual(resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
            self.assertEqual(resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
            self.assertIn('Content-Security-Policy', resp.headers)

    # -------------------------------------------------------------
    # 2. 404 responses include baseline headers
    # -------------------------------------------------------------
    def test_baseline_security_headers_on_404_responses(self):
        """404 responses (non-existent route or abort(404)) must include baseline security headers."""
        resp = self.client.get('/nonexistent-page-404-check')
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
        self.assertIn('Content-Security-Policy', resp.headers)

    # -------------------------------------------------------------
    # 3. 413 responses include baseline headers
    # -------------------------------------------------------------
    def test_baseline_security_headers_on_413_responses(self):
        """413 (Payload Too Large) responses must include baseline security headers."""
        app_413 = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'MAX_CONTENT_LENGTH': 100,
            'WTF_CSRF_ENABLED': False,
        })
        client_413 = app_413.test_client()
        with app_413.app_context():
            db.create_all()

        resp = client_413.post('/login', data='A' * 500, content_type='text/plain')
        self.assertEqual(resp.status_code, 413)
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
        self.assertIn('Content-Security-Policy', resp.headers)

        with app_413.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # -------------------------------------------------------------
    # 4. CSRF error responses include baseline headers
    # -------------------------------------------------------------
    def test_baseline_security_headers_on_csrf_error_responses(self):
        """CSRF validation failure (HTTP 400) must include baseline security headers."""
        resp = self.client.post('/login', data={'email': 'headers@example.com', 'password': 'Password123'})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
        self.assertIn('Content-Security-Policy', resp.headers)

    # -------------------------------------------------------------
    # 5. Flask-served static responses receive applicable headers
    # -------------------------------------------------------------
    def test_baseline_security_headers_on_static_files(self):
        """Static file responses served through Flask must receive security headers."""
        resp = self.client.get('/static/css/style.css')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers.get('X-Content-Type-Options'), 'nosniff')
        self.assertEqual(resp.headers.get('X-Frame-Options'), 'SAMEORIGIN')
        self.assertEqual(resp.headers.get('Referrer-Policy'), 'strict-origin-when-cross-origin')
        self.assertIn('Content-Security-Policy', resp.headers)

    # -------------------------------------------------------------
    # 6. CSP includes frame-ancestors 'self' and no unsafe-eval
    # -------------------------------------------------------------
    def test_csp_frame_ancestors_and_no_unsafe_eval(self):
        """CSP must include frame-ancestors 'self' and must NOT contain 'unsafe-eval'."""
        resp = self.client.get('/')
        csp = resp.headers.get('Content-Security-Policy', '')

        self.assertIn("frame-ancestors 'self'", csp)
        self.assertNotIn("'unsafe-eval'", csp)
        self.assertIn("default-src 'self'", csp)
        self.assertIn("base-uri 'self'", csp)
        self.assertIn("form-action 'self'", csp)

    # -------------------------------------------------------------
    # 7. CSP allows actual origins needed by existing features
    # -------------------------------------------------------------
    def test_csp_allows_required_origins(self):
        """CSP must explicitly permit the 4 external CDN origins and data: images used by the app."""
        resp = self.client.get('/')
        csp = resp.headers.get('Content-Security-Policy', '')

        # External script CDNs
        self.assertIn("https://unpkg.com", csp)
        self.assertIn("https://cdn.jsdelivr.net", csp)
        self.assertIn("https://cdnjs.cloudflare.com", csp)

        # Google Fonts
        self.assertIn("https://fonts.googleapis.com", csp)
        self.assertIn("https://fonts.gstatic.com", csp)

        # Image data URIs (used by QR scanner preview and canvas barcode generation)
        self.assertIn("data:", csp)

    # -------------------------------------------------------------
    # 8. HSTS is not issued on ordinary local HTTP responses
    # -------------------------------------------------------------
    def test_hsts_not_issued_on_ordinary_http(self):
        """Strict-Transport-Security must NOT be issued on ordinary local HTTP responses."""
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(
            resp.headers.get('Strict-Transport-Security'),
            "HSTS must not be set on plaintext HTTP connections."
        )

    # -------------------------------------------------------------
    # 9. Proxy support is disabled by default
    # -------------------------------------------------------------
    def test_proxy_support_disabled_by_default(self):
        """When BEHIND_PROXY is False (default), X-Forwarded headers must be ignored."""
        # Client sends forwarded headers to default application instance
        resp = self.client.get('/', headers={
            'X-Forwarded-Proto': 'https',
            'X-Forwarded-Host': 'external-proxy.example.com',
            'X-Forwarded-For': '203.0.113.195'
        })
        self.assertEqual(resp.status_code, 200)
        # HSTS must NOT be present because proxy was not trusted and request is not secure
        self.assertIsNone(resp.headers.get('Strict-Transport-Security'))

    # -------------------------------------------------------------
    # 10. Proxy support can be enabled explicitly
    # -------------------------------------------------------------
    def test_proxy_support_enabled_explicitly(self):
        """When BEHIND_PROXY is True, ProxyFix updates scheme/host and enables HSTS for HTTPS."""
        app_proxy = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'BEHIND_PROXY': True,
            'PROXY_NUM_HOPS': 1,
            'WTF_CSRF_ENABLED': False,
        })
        client_proxy = app_proxy.test_client()

        with app_proxy.app_context():
            db.create_all()

            # Test route to inspect request properties
            @app_proxy.route('/test-proxy-context')
            def proxy_context():
                from flask import request
                return {
                    'scheme': request.scheme,
                    'is_secure': request.is_secure,
                    'host': request.host,
                    'external_url': url_for('proxy_context', _external=True)
                }

        # Request via HTTPS proxy
        resp = client_proxy.get('/test-proxy-context', headers={
            'X-Forwarded-Proto': 'https',
            'X-Forwarded-Host': 'warrantyvault.example.com',
            'X-Forwarded-For': '198.51.100.24'
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json
        self.assertEqual(data['scheme'], 'https')
        self.assertTrue(data['is_secure'])
        self.assertEqual(data['host'], 'warrantyvault.example.com')
        self.assertTrue(data['external_url'].startswith('https://warrantyvault.example.com/'))

        # Because request is secure HTTPS, HSTS header must now be present
        hsts = resp.headers.get('Strict-Transport-Security')
        self.assertIsNotNone(hsts)
        self.assertEqual(hsts, 'max-age=31536000')
        self.assertNotIn('includeSubDomains', hsts)

        with app_proxy.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # -------------------------------------------------------------
    # 11. Existing CSRF, authentication, redirect validation, and private documents remain intact
    # -------------------------------------------------------------
    def test_existing_security_and_auth_features_intact(self):
        """Existing security features (CSRF, login, redirect check, private document access) remain intact."""
        # 1. Login with valid credentials and CSRF
        login_resp = self.login('headers@example.com', 'Password123')
        self.assertEqual(login_resp.status_code, 200)
        self.assertIn('Dashboard Overview', login_resp.data.decode('utf-8'))

        # 2. Open-redirect prevention on login
        anon_client = self.app.test_client()
        resp_login_page = anon_client.get('/login')
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp_login_page.data.decode('utf-8'))
        token = match.group(1)

        evil_redirect_resp = anon_client.post('/login', data={
            'csrf_token': token,
            'email': 'headers@example.com',
            'password': 'Password123'
        }, query_string={'next': 'https://evil.com/phishing'}, follow_redirects=False)
        self.assertEqual(evil_redirect_resp.status_code, 302)
        # Must redirect to dashboard, NOT evil.com
        self.assertNotIn('evil.com', evil_redirect_resp.headers.get('Location', ''))

        # 3. Direct static upload access remains blocked
        blocked_resp = self.client.get('/static/uploads/some_document.pdf')
        self.assertEqual(blocked_resp.status_code, 404)

        # 4. POST-only logout requirement
        get_logout_resp = self.client.get('/logout')
        self.assertEqual(get_logout_resp.status_code, 405)


if __name__ == '__main__':
    unittest.main()
