import io
import re
from datetime import date, timedelta
import unittest

from app import create_app
from extensions import db, limiter
from models import User, Product, Notification, ServiceHistory
from utils.scheduler import check_warranty_reminders


class RepairedWorkflowsComprehensiveTests(unittest.TestCase):
    """
    Comprehensive regression and verification test suite covering all 20 required workflows:
    1. Registration
    2. Login
    3. Invalid credentials
    4. Logout
    5. Account switching
    6. Session invalidation
    7. Password reset & token reuse prevention
    8. Product CRUD
    9. Product ownership & isolation
    10. Image upload validation
    11. Invoice upload validation
    12. Safe attachment replacement
    13. Unauthorized document access protection
    14. Warranty calculations
    15. Notification generation
    16. Duplicate reminder prevention
    17. Service history & validation
    18. Search and filtering
    19. CSRF protection
    20. Rate limiting enforcement
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            limiter.reset()

            # Pre-seed User A
            self.user_a = User(name='Alice User', email='alice@example.com', phone='1112223333')
            self.user_a.set_password('Password123!')
            db.session.add(self.user_a)

            # Pre-seed User B
            self.user_b = User(name='Bob User', email='bob@example.com', phone='4445556666')
            self.user_b.set_password('Password123!')
            db.session.add(self.user_b)

            db.session.commit()
            self.user_a_id = self.user_a.id
            self.user_b_id = self.user_b.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()
            try:
                limiter.reset()
            except Exception:
                pass

    def get_csrf_token(self, client, url='/login'):
        resp = client.get(url)
        match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.data.decode('utf-8'))
        if match:
            return match.group(1)
        raise ValueError(f"Could not extract csrf_token from {url}")

    # 1. Registration
    def test_01_registration_success_and_duplicate_rejection(self):
        client = self.app.test_client()
        token = self.get_csrf_token(client, '/register')
        reg_resp = client.post('/register', data={
            'csrf_token': token,
            'name': 'Charlie',
            'email': 'charlie@example.com',
            'phone': '9998887777',
            'password': 'Password123!',
            'confirm_password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(reg_resp.status_code, 200)
        self.assertIn(b'Account created. Please log in.', reg_resp.data)

        # Duplicate email
        token2 = self.get_csrf_token(client, '/register')
        dup_resp = client.post('/register', data={
            'csrf_token': token2,
            'name': 'Charlie Duplicate',
            'email': 'charlie@example.com',
            'phone': '9998887777',
            'password': 'Password123!',
            'confirm_password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(dup_resp.status_code, 200)
        self.assertIn(b'This email is already registered.', dup_resp.data)

    # 2 & 3. Login and Invalid Credentials
    def test_02_login_and_invalid_credentials(self):
        client = self.app.test_client()
        token = self.get_csrf_token(client, '/login')

        # Invalid password
        fail_resp = client.post('/login', data={
            'csrf_token': token,
            'email': 'alice@example.com',
            'password': 'WrongPassword123!'
        }, follow_redirects=True)
        self.assertEqual(fail_resp.status_code, 200)
        self.assertIn(b'Invalid email or password.', fail_resp.data)

        # Valid login
        token2 = self.get_csrf_token(client, '/login')
        ok_resp = client.post('/login', data={
            'csrf_token': token2,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(ok_resp.status_code, 200)
        self.assertIn(b'Welcome back, Alice User!', ok_resp.data)

    # 4 & 5. Logout and Account Switching
    def test_04_logout_and_account_switching_in_same_browser(self):
        client = self.app.test_client()

        # 1. Log in as Alice
        token_a = self.get_csrf_token(client, '/login')
        client.post('/login', data={
            'csrf_token': token_a,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)

        dash_a = client.get('/dashboard')
        self.assertEqual(dash_a.status_code, 200)
        # Check Anti-cache header
        self.assertIn('no-store', dash_a.headers.get('Cache-Control', ''))

        # 2. Logout Alice with CSRF POST
        token_out = self.get_csrf_token(client, '/dashboard')
        out_resp = client.post('/logout', data={'csrf_token': token_out}, follow_redirects=True)
        self.assertEqual(out_resp.status_code, 200)
        self.assertIn(b'You have been logged out.', out_resp.data)

        # 3. Log in as Bob
        token_b = self.get_csrf_token(client, '/login')
        resp_b = client.post('/login', data={
            'csrf_token': token_b,
            'email': 'bob@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(resp_b.status_code, 200)
        self.assertIn(b'Welcome back, Bob User!', resp_b.data)
        self.assertNotIn(b'Alice User', resp_b.data)

    # 6. Session Invalidation on Password Change
    def test_06_session_invalidation_after_password_change(self):
        # Client 1 logs in
        client1 = self.app.test_client()
        token1 = self.get_csrf_token(client1, '/login')
        client1.post('/login', data={
            'csrf_token': token1,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(client1.get('/dashboard').status_code, 200)

        # Client 2 logs in as same user (simulating second device/session)
        client2 = self.app.test_client()
        token2 = self.get_csrf_token(client2, '/login')
        client2.post('/login', data={
            'csrf_token': token2,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(client2.get('/dashboard').status_code, 200)

        # Client 1 changes password via profile
        token_prof = self.get_csrf_token(client1, '/profile/')
        client1.post('/profile/', data={
            'csrf_token': token_prof,
            'action': 'change_password',
            'current_password': 'Password123!',
            'new_password': 'NewPassword123!',
            'confirm_password': 'NewPassword123!'
        }, follow_redirects=True)

        # Client 1's active session is updated and works
        self.assertEqual(client1.get('/dashboard').status_code, 200)

        # Client 2's session had old password fingerprint and must now be rejected
        c2_dash = client2.get('/dashboard', follow_redirects=False)
        self.assertEqual(c2_dash.status_code, 302)
        self.assertIn('/login', c2_dash.headers.get('Location', ''))

    # 7. Password Reset and Token Invalidation
    def test_07_password_reset_flow_and_token_invalidation(self):
        with self.app.app_context():
            u = db.session.get(User, self.user_a_id)
            token = u.get_reset_token()

        client = self.app.test_client()
        csrf_tok = self.get_csrf_token(client, f'/reset-password/{token}')

        # Perform password reset
        reset_resp = client.post(f'/reset-password/{token}', data={
            'csrf_token': csrf_tok,
            'new_password': 'BrandNewPassword123!',
            'confirm_password': 'BrandNewPassword123!'
        }, follow_redirects=True)
        self.assertEqual(reset_resp.status_code, 200)
        self.assertIn(b'Your password has been reset successfully.', reset_resp.data)

        # Attempt to reuse the same token
        reuse_resp = client.get(f'/reset-password/{token}', follow_redirects=True)
        self.assertIn(b'The password reset link is invalid or has already been used.', reuse_resp.data)

    # 8, 9, 10, 11, 12, 13. Product CRUD, Ownership, File Uploads, Safe Replacement, Document Protection
    def test_08_product_crud_uploads_safe_replacement_and_security(self):
        client_a = self.app.test_client()
        token_a = self.get_csrf_token(client_a, '/login')
        client_a.post('/login', data={
            'csrf_token': token_a,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)

        # Valid PNG and PDF bytes
        png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
        pdf_bytes = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'

        # 1. Product Add with Uploads
        add_token = self.get_csrf_token(client_a, '/products/add')
        add_resp = client_a.post('/products/add', data={
            'csrf_token': add_token,
            'product_name': 'Smart TV 55',
            'brand': 'Sony',
            'category': 'TV / Display',
            'purchase_date': date.today().isoformat(),
            'warranty_months': '24',
            'purchase_price': '699.99',
            'product_image': (io.BytesIO(png_bytes), 'tv.png'),
            'invoice_document': (io.BytesIO(pdf_bytes), 'receipt.pdf'),
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertEqual(add_resp.status_code, 200)

        with self.app.app_context():
            prod = Product.query.filter_by(product_name='Smart TV 55').first()
            self.assertIsNotNone(prod)
            prod_id = prod.id
            orig_image = prod.product_image
            orig_doc = prod.invoice_document
            self.assertIsNotNone(orig_image)
            self.assertIsNotNone(orig_doc)

        # 2. View Product Detail & Download Attachments
        self.assertEqual(client_a.get(f'/products/{prod_id}').status_code, 200)
        self.assertEqual(client_a.get(f'/products/{prod_id}/attachment/image').status_code, 200)
        self.assertEqual(client_a.get(f'/products/{prod_id}/attachment/invoice').status_code, 200)

        # 3. Unauthorized Document Access (User B attempts access)
        client_b = self.app.test_client()
        token_b = self.get_csrf_token(client_b, '/login')
        client_b.post('/login', data={
            'csrf_token': token_b,
            'email': 'bob@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)

        self.assertEqual(client_b.get(f'/products/{prod_id}').status_code, 404)
        self.assertEqual(client_b.get(f'/products/{prod_id}/attachment/image').status_code, 404)
        self.assertEqual(client_b.get(f'/products/{prod_id}/attachment/invoice').status_code, 404)

        # 4. Safe Attachment Replacement: Corrupt replacement rejected, original preserved
        edit_token = self.get_csrf_token(client_a, f'/products/{prod_id}/edit')
        corrupt_bytes = b'NOT_A_REAL_IMAGE'
        edit_fail_resp = client_a.post(f'/products/{prod_id}/edit', data={
            'csrf_token': edit_token,
            'product_name': 'Smart TV 55 Updated',
            'brand': 'Sony',
            'category': 'TV / Display',
            'purchase_date': date.today().isoformat(),
            'warranty_months': '24',
            'purchase_price': '699.99',
            'product_image': (io.BytesIO(corrupt_bytes), 'fake.png'),
        }, content_type='multipart/form-data', follow_redirects=True)
        self.assertIn(b'Invalid product image format', edit_fail_resp.data)

        # Verify original image was preserved
        with self.app.app_context():
            prod_check = db.session.get(Product, prod_id)
            self.assertEqual(prod_check.product_image, orig_image)

        # 5. Product Delete
        del_token = self.get_csrf_token(client_a, f'/products/{prod_id}')
        del_resp = client_a.post(f'/products/{prod_id}/delete', data={'csrf_token': del_token}, follow_redirects=True)
        self.assertEqual(del_resp.status_code, 200)
        with self.app.app_context():
            self.assertIsNone(db.session.get(Product, prod_id))

    # 14, 15, 16. Warranty calculations, Notifications, and Duplicate Prevention
    def test_14_warranty_calculations_and_reminder_scheduler(self):
        with self.app.app_context():
            today = date.today()
            # 30 days remaining
            p30 = Product(user_id=self.user_a_id, product_name='P30', brand='B', category='C',
                          purchase_date=today - timedelta(days=335), warranty_months=12)
            p30.compute_expiry()
            p30.warranty_expiry_date = today + timedelta(days=30)

            # 1 day remaining
            p1 = Product(user_id=self.user_a_id, product_name='P1', brand='B', category='C',
                         purchase_date=today - timedelta(days=364), warranty_months=12)
            p1.compute_expiry()
            p1.warranty_expiry_date = today + timedelta(days=1)

            # Expired
            pexp = Product(user_id=self.user_a_id, product_name='PExp', brand='B', category='C',
                           purchase_date=today - timedelta(days=400), warranty_months=12)
            pexp.compute_expiry()

            db.session.add_all([p30, p1, pexp])
            db.session.commit()

            self.assertEqual(p30.warranty_status, 'expiring_soon')
            self.assertEqual(p1.warranty_status, 'expiring_soon')
            self.assertEqual(pexp.warranty_status, 'expired')

            # Run scheduler
            summary1 = check_warranty_reminders(target_date=today)
            self.assertGreaterEqual(summary1['reminders_created'], 2)

            # Re-run scheduler: duplicate prevention
            summary2 = check_warranty_reminders(target_date=today)
            self.assertEqual(summary2['reminders_created'], 0)
            self.assertGreaterEqual(summary2['duplicates_skipped'], 2)

    # 17. Service History and Negative Cost Validation
    def test_17_service_history_crud_and_validation(self):
        client = self.app.test_client()
        token = self.get_csrf_token(client, '/login')
        client.post('/login', data={
            'csrf_token': token,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)

        with self.app.app_context():
            p = Product(user_id=self.user_a_id, product_name='Fridge', brand='Whirlpool', category='Refrigerator',
                        purchase_date=date.today(), warranty_months=12)
            p.compute_expiry()
            db.session.add(p)
            db.session.commit()
            prod_id = p.id

        # Negative cost rejection
        token_serv = self.get_csrf_token(client, f'/service/{prod_id}')
        neg_resp = client.post(f'/service/{prod_id}/add', data={
            'csrf_token': token_serv,
            'service_date': date.today().isoformat(),
            'issue': 'Motor failure',
            'repair_cost': '-50.00'
        }, follow_redirects=True)
        self.assertIn(b'Repair cost cannot be negative.', neg_resp.data)

        # Valid service entry
        token_serv2 = self.get_csrf_token(client, f'/service/{prod_id}')
        ok_resp = client.post(f'/service/{prod_id}/add', data={
            'csrf_token': token_serv2,
            'service_date': date.today().isoformat(),
            'issue': 'Motor failure',
            'repair_cost': '120.00'
        }, follow_redirects=True)
        self.assertIn(b'Service record saved.', ok_resp.data)

        with self.app.app_context():
            rec = ServiceHistory.query.filter_by(product_id=prod_id).first()
            self.assertIsNotNone(rec)
            self.assertEqual(rec.repair_cost, 120.00)

    # 18. Search and Filtering
    def test_18_search_and_filtering(self):
        client = self.app.test_client()
        token = self.get_csrf_token(client, '/login')
        client.post('/login', data={
            'csrf_token': token,
            'email': 'alice@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)

        with self.app.app_context():
            p1 = Product(user_id=self.user_a_id, product_name='iPhone 15 Pro', brand='Apple',
                         category='Mobile Phone / Smartphone', purchase_date=date.today(), warranty_months=12)
            p2 = Product(user_id=self.user_a_id, product_name='MacBook Pro', brand='Apple',
                         category='Laptop / Computer', purchase_date=date.today(), warranty_months=12)
            p1.compute_expiry()
            p2.compute_expiry()
            db.session.add_all([p1, p2])
            db.session.commit()

        # Search by query
        s_resp = client.get('/products/?q=iPhone')
        self.assertEqual(s_resp.status_code, 200)
        self.assertIn(b'iPhone 15 Pro', s_resp.data)
        self.assertNotIn(b'MacBook Pro', s_resp.data)

        # Filter by category
        f_resp = client.get('/products/?category=Laptop+%2F+Computer')
        self.assertEqual(f_resp.status_code, 200)
        self.assertIn(b'MacBook Pro', f_resp.data)
        self.assertNotIn(b'iPhone 15 Pro', f_resp.data)

    # 19. CSRF Protection Enforced
    def test_19_csrf_protection_enforcement(self):
        client = self.app.test_client()
        # Post to login without CSRF token
        resp = client.post('/login', data={'email': 'alice@example.com', 'password': 'Password123!'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

    # 20. Rate Limiting Enforced
    def test_20_rate_limiting_enforcement(self):
        # Configure app with strict rate limits
        rl_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
            'RATELIMIT_LOGIN': '2/minute',
        })
        rl_client = rl_app.test_client()
        with rl_app.app_context():
            db.create_all()
            limiter.reset()

        r1 = rl_client.post('/login', data={'email': 'alice@example.com', 'password': 'wrong'})
        r2 = rl_client.post('/login', data={'email': 'alice@example.com', 'password': 'wrong'})
        r3 = rl_client.post('/login', data={'email': 'alice@example.com', 'password': 'wrong'})

        self.assertIn(r1.status_code, (200, 302))
        self.assertIn(r2.status_code, (200, 302))
        self.assertEqual(r3.status_code, 429)
        self.assertIn(b'Too Many Requests', r3.data)


if __name__ == '__main__':
    unittest.main()

