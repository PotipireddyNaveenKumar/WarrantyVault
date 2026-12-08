import re
import unittest
from flask import abort
from app import create_app
from extensions import db
from models import User


class ErrorPagesUIModernizationTests(unittest.TestCase):
    """
    Focused QA & verification test suite for modernized Error Pages UI:
    1. 400 Bad Request renders title, message, actions, and 400 status.
    2. 403 Access Denied renders title, message, actions, and 403 status.
    3. 404 Page Not Found renders title, message, actions, and 404 status.
    4. 500 Something Went Wrong renders title, message, actions, reference ID, and 500 status.
    5. 503 Temporarily Unavailable renders title, message, refresh action, and 503 status.
    6. Authenticated vs unauthenticated navigation behavior verified.
    7. Sensitive internal details (traceback, SQL, secrets) strictly excluded from all error pages.
    8. Zero emojis across all 5 error pages.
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
            self.user = User(name='Error Tester', email='errortester@example.com')
            self.user.set_password('Password123!')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

        # Register test trigger routes for 400, 403, 500, 503
        @self.app.route('/trigger-400')
        def trigger_400():
            abort(400)

        @self.app.route('/trigger-403')
        def trigger_403():
            abort(403)

        @self.app.route('/trigger-500')
        def trigger_500():
            abort(500)

        @self.app.route('/trigger-503')
        def trigger_503():
            abort(503)

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # 1. 400 Bad Request
    def test_400_bad_request_rendering(self):
        resp = self.client.get('/trigger-400')
        self.assertEqual(resp.status_code, 400)
        html = resp.get_data(as_text=True)

        self.assertIn('Bad Request', html)
        self.assertIn('The request could not be processed. Check the information and try again.', html)
        self.assertIn('Return to Home', html)
        self.assertIn('Go Back', html)

    # 2. 403 Access Denied
    def test_403_access_denied_rendering(self):
        resp = self.client.get('/trigger-403')
        self.assertEqual(resp.status_code, 403)
        html = resp.get_data(as_text=True)

        self.assertIn('Access Denied', html)
        self.assertIn('You do not have permission to access this resource.', html)
        self.assertIn('Return to Home', html)
        self.assertIn('Sign In', html)

    # 3. 404 Page Not Found
    def test_404_page_not_found_rendering(self):
        resp = self.client.get('/nonexistent-url-path-test-404')
        self.assertEqual(resp.status_code, 404)
        html = resp.get_data(as_text=True)

        self.assertIn('Page Not Found', html)
        self.assertIn('The page or resource you requested could not be found.', html)
        self.assertIn('Return to Home', html)
        self.assertIn('Go Back', html)

    # 4. 500 Internal Server Error
    def test_500_something_went_wrong_rendering(self):
        resp = self.client.get('/trigger-500')
        self.assertEqual(resp.status_code, 500)
        html = resp.get_data(as_text=True)

        self.assertIn('Something Went Wrong', html)
        self.assertIn('An unexpected server error occurred. Please try again later.', html)
        self.assertIn('Reference ID:', html)
        self.assertIn('Return to Home', html)

    # 5. 503 Temporarily Unavailable
    def test_503_service_unavailable_rendering(self):
        resp = self.client.get('/trigger-503')
        self.assertEqual(resp.status_code, 503)
        html = resp.get_data(as_text=True)

        self.assertIn('Temporarily Unavailable', html)
        self.assertIn('The service is temporarily unavailable. Please try again later.', html)
        self.assertIn('Refresh Page', html)
        self.assertIn('Return to Home', html)

    # 6. Authenticated user navigation
    def test_authenticated_user_navigation_on_errors(self):
        with self.client:
            self.client.post('/login', data={
                'email': 'errortester@example.com',
                'password': 'Password123!'
            })

            # Check 404 as authenticated user
            resp_404 = self.client.get('/nonexistent-404-authenticated')
            self.assertEqual(resp_404.status_code, 404)
            html_404 = resp_404.get_data(as_text=True)
            self.assertIn('Return to Dashboard', html_404)

            # Check 403 as authenticated user
            resp_403 = self.client.get('/trigger-403')
            self.assertEqual(resp_403.status_code, 403)
            html_403 = resp_403.get_data(as_text=True)
            self.assertIn('Return to Dashboard', html_403)

    # 7. No sensitive information exposure
    def test_no_sensitive_info_exposed_on_errors(self):
        for route in ['/trigger-400', '/trigger-403', '/nonexistent-404', '/trigger-500', '/trigger-503']:
            resp = self.client.get(route)
            html = resp.get_data(as_text=True)

            self.assertNotIn('Traceback (most recent call last)', html)
            self.assertNotIn('File "', html)
            self.assertNotIn('SELECT * FROM', html)
            self.assertNotIn('password_hash', html)
            self.assertNotIn('SECRET_KEY', html)

    # 8. Zero emojis across all 5 error pages
    def test_zero_emojis_across_error_pages(self):
        emoji_pattern = re.compile(
            r'[\U0001F300-\U0001F6FF'
            r'\U0001F900-\U0001F9FF'
            r'\U0001FA70-\U0001FAFF'
            r'\U00002702-\U000027B0'
            r'\U000024C2-\U0001F251]'
        )

        for route in ['/trigger-400', '/trigger-403', '/nonexistent-404', '/trigger-500', '/trigger-503']:
            resp = self.client.get(route)
            html = resp.get_data(as_text=True)
            error_content_match = re.search(r'<div class="error-wrapper">([\s\S]*?)</div>\s*</div>', html)
            self.assertIsNotNone(error_content_match, f"Could not find error-wrapper in {route}")
            content = error_content_match.group(0)
            emojis_found = emoji_pattern.findall(content)
            self.assertEqual(emojis_found, [], f"Found forbidden emojis on {route}: {emojis_found}")


if __name__ == '__main__':
    unittest.main()

