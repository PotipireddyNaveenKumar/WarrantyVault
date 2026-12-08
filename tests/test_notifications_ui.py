import re
from datetime import datetime, date, timedelta, timezone
import unittest
from app import create_app
from extensions import db, limiter
from models import User, Product, Notification


class NotificationsUIMODERNIZATIONTests(unittest.TestCase):
    """
    Focused test suite for modernized Alerts & Notifications page:
    1. Empty notification state rendering.
    2. Read and unread notifications display and KPI summary accuracy.
    3. Expiring and expired warranty alerts styling and badges.
    4. Mark single notification as read.
    5. Mark single notification as unread.
    6. Mark all notifications as read.
    7. Delete notification.
    8. Related product navigation links.
    9. Cross-user notification access protection (404 on unauthorized action).
    10. Filtering by category/status and sorting by newest/oldest.
    11. Zero emojis and CSP nonce compliance.
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
            'UPLOAD_FOLDER': 'test_uploads',
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            limiter.reset()

            self.user1 = User(name='Alice Alert', email='alice_alert@example.com')
            self.user1.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user1)

            self.user2 = User(name='Bob Intruder', email='bob_alert@example.com')
            self.user2.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, client, email, password):
        resp = client.get('/login')
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        csrf_token = csrf_match.group(1) if csrf_match else ''
        return client.post('/login', data={
            'email': email,
            'password': password,
            'csrf_token': csrf_token
        }, follow_redirects=True)

    def _get_csrf_token(self, client, url='/notifications/'):
        resp = client.get(url)
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        return csrf_match.group(1) if csrf_match else ''

    def test_01_empty_notification_state(self):
        """User with no notifications sees modern empty state with zero fake records."""
        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')

        resp = self.client.get('/notifications/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Alerts &amp; Notifications', html)
        self.assertIn('No Notifications', html)
        self.assertIn('All Caught Up', html)
        self.assertIn('Total Alerts', html)
        self.assertIn('<span class="notif-kpi-value">0</span>', html)
        # Ensure no table rows or fake notification cards
        self.assertNotIn('notif-card border-', html)

    def test_02_read_and_unread_notifications_display(self):
        """Verify accurate display of read vs unread notifications and KPI cards."""
        with self.app.app_context():
            n1 = Notification(
                user_id=self.user1_id,
                title='Welcome to WarrantyVault',
                message='Your account is configured.',
                notification_type='success',
                is_read=True
            )
            n2 = Notification(
                user_id=self.user1_id,
                title='System Maintenance',
                message='Scheduled cloud sync on Sunday.',
                notification_type='info',
                is_read=False
            )
            db.session.add_all([n1, n2])
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')

        resp = self.client.get('/notifications/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('1 Unread', html)
        self.assertIn('Welcome to WarrantyVault', html)
        self.assertIn('System Maintenance', html)
        self.assertIn('<span class="notif-badge-status unread">Unread</span>', html)
        self.assertIn('<span class="notif-badge-status read">Read</span>', html)

    def test_03_expiring_and_expired_warranty_alerts(self):
        """Verify distinct styling and KPI counts for expiring vs expired alerts."""
        with self.app.app_context():
            prod = Product(
                user_id=self.user1_id,
                product_name='ThinkPad X1',
                brand='Lenovo',
                category='Laptop',
                purchase_date=date.today() - timedelta(days=360),
                warranty_months=12,
                warranty_expiry_date=date.today() + timedelta(days=5)
            )
            db.session.add(prod)
            db.session.commit()

            n_expiring = Notification(
                user_id=self.user1_id,
                product_id=prod.id,
                title='Warranty Reminder – ThinkPad X1',
                message='Your warranty expires in 5 days.',
                notification_type='warning',
                is_read=False
            )
            n_expired = Notification(
                user_id=self.user1_id,
                product_id=prod.id,
                title='Warranty Expired – ThinkPad X1',
                message='Warranty coverage has expired.',
                notification_type='danger',
                is_read=False
            )
            db.session.add_all([n_expiring, n_expired])
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')

        resp = self.client.get('/notifications/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Check badges
        self.assertIn('Warranty Expired', html)
        self.assertIn('Expiring Soon', html)
        self.assertIn('border-danger', html)
        self.assertIn('border-warning', html)

    def test_04_mark_single_notification_read(self):
        """Mark as Read updates state and decrements unread counter."""
        with self.app.app_context():
            n = Notification(
                user_id=self.user1_id,
                title='Firmware Update',
                message='New device firmware available.',
                notification_type='info',
                is_read=False
            )
            db.session.add(n)
            db.session.commit()
            n_id = n.id

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post(f'/notifications/mark-read/{n_id}', data={'csrf_token': csrf_token}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        with self.app.app_context():
            updated = db.session.get(Notification, n_id)
            self.assertTrue(updated.is_read)

    def test_05_mark_single_notification_unread(self):
        """Mark as Unread flips an already read notification back to unread."""
        with self.app.app_context():
            n = Notification(
                user_id=self.user1_id,
                title='Archive Policy',
                message='Review asset storage limits.',
                notification_type='info',
                is_read=True
            )
            db.session.add(n)
            db.session.commit()
            n_id = n.id

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post(f'/notifications/mark-unread/{n_id}', data={'csrf_token': csrf_token}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        with self.app.app_context():
            updated = db.session.get(Notification, n_id)
            self.assertFalse(updated.is_read)

    def test_06_mark_all_as_read(self):
        """Mark all as read updates all unread notifications for current user."""
        with self.app.app_context():
            n1 = Notification(user_id=self.user1_id, title='Alert 1', message='M1', is_read=False)
            n2 = Notification(user_id=self.user1_id, title='Alert 2', message='M2', is_read=False)
            db.session.add_all([n1, n2])
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post('/notifications/mark-all-read', data={'csrf_token': csrf_token}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        with self.app.app_context():
            unread_count = Notification.query.filter_by(user_id=self.user1_id, is_read=False).count()
            self.assertEqual(unread_count, 0)

    def test_07_delete_notification(self):
        """Delete removes notification from database cleanly."""
        with self.app.app_context():
            n = Notification(user_id=self.user1_id, title='Obsolete Notice', message='Delete me', is_read=True)
            db.session.add(n)
            db.session.commit()
            n_id = n.id

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        resp = self.client.post(f'/notifications/delete/{n_id}', data={'csrf_token': csrf_token}, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        with self.app.app_context():
            self.assertIsNone(db.session.get(Notification, n_id))

    def test_08_related_product_navigation(self):
        """Linked notification displays product badge and navigation link."""
        with self.app.app_context():
            prod = Product(
                user_id=self.user1_id,
                product_name='Sony Headphones WH-1000XM5',
                brand='Sony',
                category='Audio',
                purchase_date=date.today(),
                warranty_months=24,
                warranty_expiry_date=date.today() + timedelta(days=730)
            )
            db.session.add(prod)
            db.session.commit()
            prod_id = prod.id

            n = Notification(
                user_id=self.user1_id,
                product_id=prod.id,
                title='Product Registered',
                message='Sony Headphones registered.',
                notification_type='success'
            )
            db.session.add(n)
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')

        resp = self.client.get('/notifications/')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Sony Headphones WH-1000XM5', html)
        self.assertIn(f'/products/{prod_id}', html)
        self.assertIn('View Product', html)

    def test_09_cross_user_protection(self):
        """User B cannot mark-read, mark-unread, or delete User A's notifications."""
        with self.app.app_context():
            n_alice = Notification(
                user_id=self.user1_id,
                title='Alice Private Alert',
                message='Confidential info.',
                notification_type='info',
                is_read=False
            )
            db.session.add(n_alice)
            db.session.commit()
            alice_nid = n_alice.id

        # Login as Bob
        self._login(self.client, 'bob_alert@example.com', 'CorrectHorseBatteryStaple123!')
        csrf_token = self._get_csrf_token(self.client)

        # Bob cannot see Alice's alert
        resp = self.client.get('/notifications/')
        self.assertNotIn('Alice Private Alert', resp.get_data(as_text=True))

        # Bob cannot mark read
        r1 = self.client.post(f'/notifications/mark-read/{alice_nid}', data={'csrf_token': csrf_token})
        self.assertEqual(r1.status_code, 404)

        # Bob cannot mark unread
        r2 = self.client.post(f'/notifications/mark-unread/{alice_nid}', data={'csrf_token': csrf_token})
        self.assertEqual(r2.status_code, 404)

        # Bob cannot delete
        r3 = self.client.post(f'/notifications/delete/{alice_nid}', data={'csrf_token': csrf_token})
        self.assertEqual(r3.status_code, 404)

        # Alice's alert remains unread and present
        with self.app.app_context():
            n_check = db.session.get(Notification, alice_nid)
            self.assertIsNotNone(n_check)
            self.assertFalse(n_check.is_read)

    def test_10_filtering_and_sorting(self):
        """Filter tabs and sorting parameters filter lists correctly."""
        with self.app.app_context():
            now = datetime.now(timezone.utc)
            n_read = Notification(
                user_id=self.user1_id,
                title='Older Read Item',
                message='M1',
                is_read=True,
                notification_type='info',
                created_at=now - timedelta(days=3)
            )
            n_unread = Notification(
                user_id=self.user1_id,
                title='Newer Unread Item',
                message='M2',
                is_read=False,
                notification_type='warning',
                created_at=now - timedelta(days=1)
            )
            db.session.add_all([n_read, n_unread])
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')

        # Filter: unread
        resp_unread = self.client.get('/notifications/?filter=unread')
        html_unread = resp_unread.get_data(as_text=True)
        self.assertIn('Newer Unread Item', html_unread)
        self.assertNotIn('Older Read Item', html_unread)

        # Filter: read
        resp_read = self.client.get('/notifications/?filter=read')
        html_read = resp_read.get_data(as_text=True)
        self.assertIn('Older Read Item', html_read)
        self.assertNotIn('Newer Unread Item', html_read)

        # Sort: oldest first
        resp_sort = self.client.get('/notifications/?sort=oldest')
        html_sort = resp_sort.get_data(as_text=True)
        idx_older = html_sort.find('Older Read Item')
        idx_newer = html_sort.find('Newer Unread Item')
        self.assertTrue(idx_older < idx_newer, "Older item should appear before newer item when sort=oldest")

    def test_11_no_emojis_and_csp_compliance(self):
        """Verify absence of emojis in buttons/labels and presence of CSP nonce on scripts."""
        with self.app.app_context():
            n = Notification(
                user_id=self.user1_id,
                title='System Test',
                message='Test notice',
                notification_type='info',
                is_read=False
            )
            db.session.add(n)
            db.session.commit()

        self._login(self.client, 'alice_alert@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get('/notifications/')
        html = resp.get_data(as_text=True)

        # Ensure no legacy emojis in UI buttons or empty states
        self.assertNotIn('✓ Mark All as Read', html)
        self.assertNotIn('🔔', html)

        # Ensure CSP nonce on script tag
        self.assertIn('nonce="', html)
        self.assertNotIn('onclick=', html.lower())
        self.assertNotIn('onsubmit=', html.lower())


if __name__ == '__main__':
    unittest.main()

