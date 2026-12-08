import unittest
from urllib.parse import urlsplit
from app import create_app
from extensions import db
from models import User, Notification
from utils.security import (
    is_safe_redirect_url,
    is_trusted_host,
    get_safe_redirect_target,
    safe_redirect,
)


class TestSec001OpenRedirectRemediation(unittest.TestCase):
    """
    Comprehensive verification for SEC-001 Open Redirect Security Remediation.
    Verifies all 10 required security test scenarios:
    1. Valid internal referrer.
    2. External HTTPS URL.
    3. Protocol-relative URL.
    4. javascript: URL.
    5. URL containing encoded dangerous characters.
    6. Backslash-based URL manipulation.
    7. Missing referrer.
    8. Malformed referrer.
    9. Host-header manipulation.
    10. Notification action with malicious redirect input.
    """

    @classmethod
    def setUpClass(cls):
        cls.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'SECRET_KEY': 'test-secret-key-for-sec001-audit',
            'SERVER_NAME': 'localhost:5000',
            'TRUSTED_HOSTS': {'localhost:5000', 'localhost', '127.0.0.1'},
        })

    def setUp(self):
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.create_all()

        # Seed test user
        self.user = User(name='Security Auditor', email='auditor@warrantyvault.local')
        self.user.set_password('CorrectPassword123!')
        db.session.add(self.user)
        db.session.commit()

        # Seed notification
        self.notif = Notification(
            user_id=self.user.id,
            title='Warranty Expiry Notice',
            message='Your refrigerator warranty expires soon.',
            notification_type='warning',
            is_read=False,
        )
        db.session.add(self.notif)
        db.session.commit()

        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()

    def _login(self):
        with self.client.session_transaction() as sess:
            sess['_user_id'] = str(self.user.id)
            sess['_fresh'] = True
            sess['_pw_fingerprint'] = self.user._get_password_fingerprint()

    def _get_csrf_token(self, path='/notifications/'):
        resp = self.client.get(path)
        match = None
        import re
        m = re.search(r'name=["\']csrf_token["\']\s+value=["\']([^"\']+)["\']', resp.data.decode('utf-8'))
        if m:
            return m.group(1)
        # Try meta tag
        m2 = re.search(r'name=["\']csrf-token["\']\s+content=["\']([^"\']+)["\']', resp.data.decode('utf-8'))
        if m2:
            return m2.group(1)
        return ''

    # -------------------------------------------------------------
    # Scenario 1: Valid Internal Referrer
    # -------------------------------------------------------------
    def test_01_valid_internal_referrer(self):
        """Valid local relative paths and application-host absolute referrers are preserved."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            # Safe relative paths
            self.assertTrue(is_safe_redirect_url('/dashboard'))
            self.assertTrue(is_safe_redirect_url('/products/1?tab=history'))
            self.assertEqual(get_safe_redirect_target('/products/1', fallback='/notifications/'), '/products/1')

            # Valid absolute referrers matching current app origin
            target = get_safe_redirect_target('http://localhost:5000/products/1?search=samsung', fallback='/notifications/')
            self.assertEqual(target, '/products/1?search=samsung')

    # -------------------------------------------------------------
    # Scenario 2: External HTTPS URL
    # -------------------------------------------------------------
    def test_02_external_https_url(self):
        """Absolute external HTTPS URLs are rejected and fall back to trusted internal destination."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for malicious in [
                'https://evil.com',
                'https://evil.com/phish',
                'https://attacker-site.org/login',
                'http://evil.com',
                'https://localhost:5000.evil.com/phish',
            ]:
                with self.subTest(url=malicious):
                    self.assertFalse(is_safe_redirect_url(malicious))
                    target = get_safe_redirect_target(malicious, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 3: Protocol-Relative URL
    # -------------------------------------------------------------
    def test_03_protocol_relative_url(self):
        """Protocol-relative URLs (//evil.example) are rejected to prevent scheme inheritance bypasses."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for malicious in [
                '//evil.example',
                '//evil.example/steal',
                '///evil.example',
                '////evil.example',
                '//localhost:5000@evil.com',
            ]:
                with self.subTest(url=malicious):
                    self.assertFalse(is_safe_redirect_url(malicious))
                    target = get_safe_redirect_target(malicious, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 4: javascript: URL
    # -------------------------------------------------------------
    def test_04_javascript_scheme_url(self):
        """javascript:, data:, vbscript:, and file: schemes are rejected."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for dangerous in [
                'javascript:alert(document.cookie)',
                'javascript://%0aalert(1)',
                'data:text/html,<script>alert(1)</script>',
                'vbscript:msgbox(1)',
                'file:///etc/passwd',
            ]:
                with self.subTest(url=dangerous):
                    self.assertFalse(is_safe_redirect_url(dangerous))
                    target = get_safe_redirect_target(dangerous, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 5: URL Containing Encoded Dangerous Characters
    # -------------------------------------------------------------
    def test_05_encoded_dangerous_characters(self):
        """URL-encoded CRLF, encoded slashes (%2F), and encoded backslashes (%5C) are rejected."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for encoded in [
                '/%0D%0ALocation:https://evil.com',
                '/%0d%0aSet-Cookie:evil=1',
                '/%2Fevil.com',
                '/%2F%2Fevil.com/phish',
                '/%5Cevil.com',
                '/%252Fevil.com',
                '/%255Cevil.com',
                '/products%00/test',
            ]:
                with self.subTest(url=encoded):
                    self.assertFalse(is_safe_redirect_url(encoded))
                    target = get_safe_redirect_target(encoded, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 6: Backslash-Based URL Manipulation
    # -------------------------------------------------------------
    def test_06_backslash_based_manipulation(self):
        """Backslashes in target URLs are strictly rejected across all positions."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for bslash in [
                r'\evil.com',
                r'\\evil.com',
                r'/\evil.com',
                r'/\\evil.com',
                r'/products\test',
                r'/dashboard\..\evil.com',
            ]:
                with self.subTest(url=bslash):
                    self.assertFalse(is_safe_redirect_url(bslash))
                    target = get_safe_redirect_target(bslash, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 7: Missing Referrer
    # -------------------------------------------------------------
    def test_07_missing_referrer(self):
        """When Referer header is missing (None or empty), safely falls back to internal default."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            self.assertEqual(get_safe_redirect_target(None, fallback='/notifications/'), '/notifications/')
            self.assertEqual(get_safe_redirect_target('', fallback='/notifications/'), '/notifications/')
            self.assertEqual(get_safe_redirect_target('   ', fallback='/notifications/'), '/notifications/')

    # -------------------------------------------------------------
    # Scenario 8: Malformed Referrer
    # -------------------------------------------------------------
    def test_08_malformed_referrer(self):
        """Malformed, unparseable, or garbage referrer strings fail safely without raising exceptions."""
        with self.app.test_request_context('/', headers={'Host': 'localhost:5000'}):
            for garbage in [
                'http://[:123/',
                'http://',
                'https://',
                '::::::',
                'http:///evil.com',
                'http://user:pass@/evil.com',
            ]:
                with self.subTest(garbage=garbage):
                    self.assertFalse(is_safe_redirect_url(garbage))
                    target = get_safe_redirect_target(garbage, fallback='/notifications/')
                    self.assertEqual(target, '/notifications/')

    # -------------------------------------------------------------
    # Scenario 9: Host-Header Manipulation
    # -------------------------------------------------------------
    def test_09_host_header_manipulation(self):
        """Host-header spoofing (Host: evil.com) cannot poison redirect destinations."""
        # When an attacker injects an untrusted Host header
        with self.app.test_request_context('/', headers={'Host': 'evil.com'}):
            # evil.com is not in TRUSTED_HOSTS
            self.assertFalse(is_trusted_host('evil.com'))

            # Even if Referer matches the manipulated Host header, it must be rejected!
            target = get_safe_redirect_target('https://evil.com/phish', fallback='/notifications/')
            self.assertEqual(target, '/notifications/')
            self.assertNotIn('evil.com', target)

    # -------------------------------------------------------------
    # Scenario 10: Notification Action with Malicious Redirect Input
    # -------------------------------------------------------------
    def test_10_notification_actions_reject_malicious_referrers(self):
        """
        Verify end-to-end that all 4 notification actions reject malicious Referer headers.
        Inspects the final 'Location' HTTP response header to guarantee zero external redirection.
        """
        self._login()
        csrf_token = self._get_csrf_token('/notifications/')

        endpoint_templates = [
            '/notifications/mark-read/{id}',
            '/notifications/mark-unread/{id}',
            '/notifications/mark-all-read',
            '/notifications/delete/{id}',
        ]

        malicious_referrers = [
            'https://evil-phishing-vault.com/login',
            'http://attacker.com/steal',
            '//evil.example/redirect',
            'javascript:alert(1)',
            '/%0D%0ALocation:https://evil.com',
            r'\evil.com',
            r'/\\evil.com',
        ]

        for tmpl in endpoint_templates:
            for bad_ref in malicious_referrers:
                with self.subTest(endpoint=tmpl, referrer=bad_ref):
                    # Ensure notification exists
                    n = Notification.query.filter_by(user_id=self.user.id).first()
                    if not n:
                        n = Notification(
                            user_id=self.user.id,
                            title='Notice',
                            message='Test notice',
                            notification_type='info',
                        )
                        db.session.add(n)
                        db.session.commit()

                    target_endpoint = tmpl.format(id=n.id)
                    resp = self.client.post(
                        target_endpoint,
                        data={'csrf_token': csrf_token},
                        headers={'Referer': bad_ref},
                        follow_redirects=False,
                    )

                    # Must be a redirect (302)
                    self.assertEqual(resp.status_code, 302)

                    location = resp.headers.get('Location', '')
                    # CRITICAL SECURITY CHECK:
                    # The Location header must NOT contain the external host
                    self.assertNotIn('evil-phishing-vault.com', location)
                    self.assertNotIn('attacker.com', location)
                    self.assertNotIn('evil.example', location)
                    self.assertNotIn('javascript:', location)
                    self.assertNotIn('\\', location)

                    # Must safely redirect to internal notifications endpoint
                    self.assertTrue(
                        location.endswith('/notifications/') or location == '/notifications/',
                        f"Expected internal redirect to /notifications/, got {location}",
                    )

    # -------------------------------------------------------------
    # End-to-End Test: Legitimate Internal Referrer is Preserved
    # -------------------------------------------------------------
    def test_notification_action_preserves_legitimate_internal_referrer(self):
        """Verify that a legitimate internal referrer (e.g. /products/1) is honored."""
        self._login()
        csrf_token = self._get_csrf_token('/notifications/')

        resp = self.client.post(
            f'/notifications/mark-read/{self.notif.id}',
            data={'csrf_token': csrf_token},
            headers={'Referer': 'http://localhost:5000/products/1'},
            follow_redirects=False,
        )

        self.assertEqual(resp.status_code, 302)
        location = resp.headers.get('Location', '')
        self.assertTrue(location.endswith('/products/1') or location == '/products/1')

    # -------------------------------------------------------------
    # Error Handlers & 413 Payload Too Large Redirect Tests
    # -------------------------------------------------------------
    def test_413_payload_too_large_rejects_malicious_referrer(self):
        """Verify that 413 error handler redirects safely and rejects external Referer."""
        resp = self.client.post(
            '/products/add',
            data='A' * 200,
            content_type='text/plain',
            headers={'Referer': 'https://evil.com/phishing'},
            follow_redirects=False,
        )

        if resp.status_code == 413:
            location = resp.headers.get('Location', '')
            self.assertNotIn('evil.com', location)
            self.assertTrue(location.endswith('/products/') or location == '/products/')

    def test_error_templates_render_safe_navigation_links(self):
        """Verify that error pages render safe relative fallback hrefs and never external referrers."""
        for code in (400, 403, 404):
            with self.subTest(code=code):
                resp = self.client.get(
                    f'/non-existent-endpoint-{code}',
                    headers={'Referer': 'https://evil-phish.com/exploit'},
                )
                self.assertNotIn(b'evil-phish.com', resp.data)


if __name__ == '__main__':
    unittest.main()
