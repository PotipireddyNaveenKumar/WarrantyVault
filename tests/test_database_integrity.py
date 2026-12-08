from datetime import date, timedelta
import unittest
from unittest.mock import patch
from sqlalchemy import text, inspect
from sqlalchemy.exc import IntegrityError

from app import create_app
from extensions import db
from models import User, Product, Notification, ServiceHistory
from routes.products import ensure_db_columns


class DatabaseIntegrityTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # User A
            self.user_a = User(name='User Alice', email='alice@example.com')
            self.user_a.set_password('Password123')
            db.session.add(self.user_a)

            # User B
            self.user_b = User(name='User Bob', email='bob@example.com')
            self.user_b.set_password('Password123')
            db.session.add(self.user_b)

            db.session.commit()
            self.user_a_id = self.user_a.id
            self.user_b_id = self.user_b.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def login(self, email='alice@example.com', password='Password123'):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def _create_product(self, user_id, name='Test Laptop', brand='Dell', days_from_today=30):
        prod = Product(
            user_id=user_id,
            product_name=name,
            brand=brand,
            category='Laptop / Computer',
            purchase_date=date.today() - timedelta(days=100),
            warranty_months=12,
            warranty_expiry_date=date.today() + timedelta(days=days_from_today)
        )
        db.session.add(prod)
        db.session.commit()
        return prod

    # -------------------------------------------------------------
    # 1. SQLite Foreign-Key Enforcement is Enabled
    # -------------------------------------------------------------
    def test_sqlite_foreign_key_enforcement_is_enabled(self):
        """Verify that PRAGMA foreign_keys is 1 on application database connections."""
        with self.app.app_context():
            val = db.session.execute(text('PRAGMA foreign_keys;')).scalar()
            self.assertEqual(val, 1, "SQLite foreign keys must be enabled (PRAGMA foreign_keys == 1).")

    # -------------------------------------------------------------
    # 2. Invalid Notification.user_id Values are Rejected
    # -------------------------------------------------------------
    def test_invalid_notification_user_id_rejected(self):
        """Inserting a Notification with a non-existent user_id must raise IntegrityError."""
        with self.app.app_context():
            bad_notif = Notification(
                user_id=99999,
                product_id=None,
                title='Ghost User Alert',
                message='This should fail referential integrity.'
            )
            db.session.add(bad_notif)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    # -------------------------------------------------------------
    # 3. Invalid Product.user_id Values are Rejected
    # -------------------------------------------------------------
    def test_invalid_product_user_id_rejected(self):
        """Inserting a Product with a non-existent user_id must raise IntegrityError."""
        with self.app.app_context():
            bad_prod = Product(
                user_id=99999,
                product_name='Ghost Product',
                brand='Phantom',
                category='Electronics',
                purchase_date=date.today(),
                warranty_months=12
            )
            db.session.add(bad_prod)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    # -------------------------------------------------------------
    # 4. Invalid ServiceHistory.product_id Values are Rejected
    # -------------------------------------------------------------
    def test_invalid_service_history_product_id_rejected(self):
        """Inserting a ServiceHistory record with a non-existent product_id must raise IntegrityError."""
        with self.app.app_context():
            bad_svc = ServiceHistory(
                product_id=99999,
                service_date=date.today(),
                issue='Ghost Repair'
            )
            db.session.add(bad_svc)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    # -------------------------------------------------------------
    # 5. Product Deletion Removes Only Associated Notifications and Service Records
    # -------------------------------------------------------------
    def test_product_deletion_cascades_only_associated_records(self):
        """Deleting a product deletes its notifications & service history, leaving other records intact."""
        with self.app.app_context():
            # Product 1 with notification and service record
            p1 = self._create_product(self.user_a_id, name='Product One')
            n1 = Notification(user_id=self.user_a_id, product_id=p1.id, title='Alert 1', message='Msg 1')
            s1 = ServiceHistory(product_id=p1.id, service_date=date.today(), issue='Issue 1')
            db.session.add_all([n1, s1])

            # Product 2 with notification and service record
            p2 = self._create_product(self.user_a_id, name='Product Two')
            n2 = Notification(user_id=self.user_a_id, product_id=p2.id, title='Alert 2', message='Msg 2')
            s2 = ServiceHistory(product_id=p2.id, service_date=date.today(), issue='Issue 2')
            db.session.add_all([n2, s2])

            # Unlinked notification for User A
            n_unlinked = Notification(user_id=self.user_a_id, product_id=None, title='Welcome', message='Hi')
            db.session.add(n_unlinked)
            db.session.commit()

            p1_id, p2_id = p1.id, p2.id
            n1_id, n2_id = n1.id, n2.id
            s1_id, s2_id = s1.id, s2.id
            n_unlinked_id = n_unlinked.id

        # Delete Product 1 via HTTP POST route
        self.login('alice@example.com', 'Password123')
        resp = self.client.post(f'/products/{p1_id}/delete', follow_redirects=True)
        self.assertEqual(resp.status_code, 200)

        with self.app.app_context():
            # Product 1 and its children must be gone
            self.assertIsNone(db.session.get(Product, p1_id))
            self.assertIsNone(db.session.get(Notification, n1_id))
            self.assertIsNone(db.session.get(ServiceHistory, s1_id))

            # Product 2 and its children must remain intact
            self.assertIsNotNone(db.session.get(Product, p2_id))
            self.assertIsNotNone(db.session.get(Notification, n2_id))
            self.assertIsNotNone(db.session.get(ServiceHistory, s2_id))

            # Unlinked notification must remain intact
            self.assertIsNotNone(db.session.get(Notification, n_unlinked_id))

    # -------------------------------------------------------------
    # 6. User Deletion Correctly Applies ORM Cascades
    # -------------------------------------------------------------
    def test_user_deletion_applies_orm_cascades(self):
        """Deleting a user removes their products, service history, and notifications."""
        with self.app.app_context():
            # Setup User B records
            pb = self._create_product(self.user_b_id, name='Bob Device')
            nb_linked = Notification(user_id=self.user_b_id, product_id=pb.id, title='Bob Alert', message='Msg')
            nb_unlinked = Notification(user_id=self.user_b_id, product_id=None, title='Bob Welcome', message='Hi')
            sb = ServiceHistory(product_id=pb.id, service_date=date.today(), issue='Bob Repair')
            db.session.add_all([nb_linked, nb_unlinked, sb])
            db.session.commit()

            pb_id = pb.id
            nb_linked_id = nb_linked.id
            nb_unlinked_id = nb_unlinked.id
            sb_id = sb.id

            # Also create User A records to ensure isolation
            pa = self._create_product(self.user_a_id, name='Alice Device')
            pa_id = pa.id

            # Delete User B via ORM
            user_b = db.session.get(User, self.user_b_id)
            db.session.delete(user_b)
            db.session.commit()

            # Verify User B and all dependent records are removed
            self.assertIsNone(db.session.get(User, self.user_b_id))
            self.assertIsNone(db.session.get(Product, pb_id))
            self.assertIsNone(db.session.get(Notification, nb_linked_id))
            self.assertIsNone(db.session.get(Notification, nb_unlinked_id))
            self.assertIsNone(db.session.get(ServiceHistory, sb_id))

            # Verify User A's records remain untouched
            self.assertIsNotNone(db.session.get(User, self.user_a_id))
            self.assertIsNotNone(db.session.get(Product, pa_id))

    # -------------------------------------------------------------
    # 7. Unlinked Notifications Remain When Product is Deleted
    # -------------------------------------------------------------
    def test_unlinked_notifications_remain_when_product_deleted(self):
        """Unlinked notifications (product_id=None) must not be deleted when a product is removed."""
        with self.app.app_context():
            p = self._create_product(self.user_a_id, name='Camera')
            p_id = p.id
            n_linked = Notification(user_id=self.user_a_id, product_id=p.id, title='Camera Warning', message='Msg')
            n_unlinked = Notification(user_id=self.user_a_id, product_id=None, title='Account Active', message='Welcome')
            db.session.add_all([n_linked, n_unlinked])
            db.session.commit()

            n_linked_id = n_linked.id
            n_unlinked_id = n_unlinked.id

            # Delete product via session
            prod_to_delete = db.session.get(Product, p_id)
            db.session.delete(prod_to_delete)
            db.session.commit()

            # Linked notification deleted
            self.assertIsNone(db.session.get(Notification, n_linked_id))
            # Unlinked notification remains
            remaining = db.session.get(Notification, n_unlinked_id)
            self.assertIsNotNone(remaining)
            self.assertIsNone(remaining.product_id)
            self.assertEqual(remaining.title, 'Account Active')

    # -------------------------------------------------------------
    # 8. User-Owned Unlinked Notifications are Removed When User is Deleted
    # -------------------------------------------------------------
    def test_user_unlinked_notifications_removed_when_user_deleted(self):
        """Deleting a user removes all their unlinked notifications."""
        with self.app.app_context():
            n_unlinked = Notification(user_id=self.user_b_id, product_id=None, title='Bob Unlinked', message='Hi')
            db.session.add(n_unlinked)
            db.session.commit()
            n_id = n_unlinked.id

            user = db.session.get(User, self.user_b_id)
            db.session.delete(user)
            db.session.commit()

            self.assertIsNone(db.session.get(Notification, n_id))

    # -------------------------------------------------------------
    # 9. Notification Pages Render Safely with Linked and Unlinked Notifications
    # -------------------------------------------------------------
    def test_notification_pages_render_safely_linked_and_unlinked(self):
        """Notification pages render cleanly for unlinked and linked notifications."""
        with self.app.app_context():
            p = self._create_product(self.user_a_id, name='Smart TV')
            n1 = Notification(user_id=self.user_a_id, product_id=p.id, title='TV Warranty Alert', message='Expiring')
            n2 = Notification(user_id=self.user_a_id, product_id=None, title='Welcome to Vault', message='Glad to have you')
            db.session.add_all([n1, n2])
            db.session.commit()
            p_id = p.id
            n2_id = n2.id

        self.login('alice@example.com', 'Password123')
        resp = self.client.get('/notifications/')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # Both notifications rendered
        self.assertIn('TV Warranty Alert', html)
        self.assertIn('Welcome to Vault', html)

        # Linked notification has "View Product →"
        self.assertIn(f'/products/{p_id}', html)
        self.assertIn('View Product →', html)

        # Unlinked notification can be marked as read and deleted
        resp_read = self.client.post(f'/notifications/mark-read/{n2_id}', follow_redirects=True)
        self.assertEqual(resp_read.status_code, 200)

        with self.app.app_context():
            updated = db.session.get(Notification, n2_id)
            self.assertTrue(updated.is_read)

        resp_del = self.client.post(f'/notifications/delete/{n2_id}', follow_redirects=True)
        self.assertEqual(resp_del.status_code, 200)

        with self.app.app_context():
            self.assertIsNone(db.session.get(Notification, n2_id))

    # -------------------------------------------------------------
    # 10. Product Routes Work Without Request-Time Schema Inspection
    # -------------------------------------------------------------
    def test_product_routes_work_without_request_time_schema_inspection(self):
        """Product list, add, detail, and edit routes work with zero calls to ensure_db_columns."""
        with self.app.app_context():
            p = self._create_product(self.user_a_id, name='Test Tablet')
            p_id = p.id

        self.login('alice@example.com', 'Password123')

        # Patch ensure_db_columns to verify it is NEVER called per request
        with patch('routes.products.ensure_db_columns') as mock_ensure:
            # 1. Product list
            r_list = self.client.get('/products/')
            self.assertEqual(r_list.status_code, 200)

            # 2. Product add GET
            r_add_get = self.client.get('/products/add')
            self.assertEqual(r_add_get.status_code, 200)

            # 3. Product add POST
            r_add_post = self.client.post('/products/add', data={
                'product_name': 'New Tablet',
                'brand': 'Apple',
                'category': 'Tablet',
                'purchase_date': '2026-01-01',
                'warranty_months': '12',
            }, follow_redirects=True)
            self.assertEqual(r_add_post.status_code, 200)

            # 4. Product detail GET
            r_detail = self.client.get(f'/products/{p_id}')
            self.assertEqual(r_detail.status_code, 200)

            # 5. Product edit GET
            r_edit_get = self.client.get(f'/products/{p_id}/edit')
            self.assertEqual(r_edit_get.status_code, 200)

            # 6. Product edit POST
            r_edit_post = self.client.post(f'/products/{p_id}/edit', data={
                'product_name': 'Updated Tablet',
                'brand': 'Apple',
                'category': 'Tablet',
                'purchase_date': '2026-01-01',
                'warranty_months': '24',
                'purchase_price': '499.99'
            }, follow_redirects=True)
            self.assertEqual(r_edit_post.status_code, 200)

            # Verify ensure_db_columns was never executed during any request
            self.assertEqual(mock_ensure.call_count, 0, "ensure_db_columns must not be called during requests.")

    # -------------------------------------------------------------
    # 11. Existing User and Product Access Controls Remain Intact
    # -------------------------------------------------------------
    def test_user_and_product_access_controls_intact(self):
        """User A cannot view, edit, or delete User B's product, service history, or notification."""
        with self.app.app_context():
            pb = self._create_product(self.user_b_id, name="Bob's Private Phone")
            nb = Notification(user_id=self.user_b_id, product_id=pb.id, title="Bob's Alert", message='Secret')
            sb = ServiceHistory(product_id=pb.id, service_date=date.today(), issue="Screen repair")
            db.session.add_all([nb, sb])
            db.session.commit()
            pb_id = pb.id
            nb_id = nb.id
            sb_id = sb.id

        # Log in as Alice
        self.login('alice@example.com', 'Password123')

        # Alice cannot view Bob's product
        r = self.client.get(f'/products/{pb_id}')
        self.assertEqual(r.status_code, 404)

        # Alice cannot edit Bob's product
        r = self.client.get(f'/products/{pb_id}/edit')
        self.assertEqual(r.status_code, 404)
        r = self.client.post(f'/products/{pb_id}/edit', data={'product_name': 'Hacked'}, follow_redirects=True)
        self.assertEqual(r.status_code, 404)

        # Alice cannot delete Bob's product
        r = self.client.post(f'/products/{pb_id}/delete', follow_redirects=True)
        self.assertEqual(r.status_code, 404)

        # Alice cannot view Bob's service history
        r = self.client.get(f'/service/{pb_id}')
        self.assertEqual(r.status_code, 404)

        # Alice cannot add service record to Bob's product
        r = self.client.post(f'/service/{pb_id}/add', data={'service_date': '2026-01-01', 'issue': 'Hack'})
        self.assertEqual(r.status_code, 404)

        # Alice cannot delete Bob's service record
        r = self.client.post(f'/service/{pb_id}/delete/{sb_id}')
        self.assertEqual(r.status_code, 404)

        # Alice cannot mark read or delete Bob's notification
        r = self.client.post(f'/notifications/mark-read/{nb_id}')
        self.assertEqual(r.status_code, 404)
        r = self.client.post(f'/notifications/delete/{nb_id}')
        self.assertEqual(r.status_code, 404)

        # Bob's data remains untouched
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(Product, pb_id))
            self.assertIsNotNone(db.session.get(Notification, nb_id))
            self.assertIsNotNone(db.session.get(ServiceHistory, sb_id))

    # -------------------------------------------------------------
    # 12. ensure_db_columns() is Safe and Idempotent
    # -------------------------------------------------------------
    def test_ensure_db_columns_safe_and_idempotent(self):
        """Calling ensure_db_columns() repeatedly is safe, idempotent, and preserves data."""
        with self.app.app_context():
            p = self._create_product(self.user_a_id, name='Idempotence Test Product')
            p_id = p.id

            # Call ensure_db_columns repeatedly
            ensure_db_columns()
            ensure_db_columns()

            # Verify table still has the required columns
            inspector = inspect(db.engine)
            column_names = [c['name'] for c in inspector.get_columns('products')]
            self.assertIn('product_image', column_names)
            self.assertIn('invoice_document', column_names)

            # Verify existing product data is intact
            prod = db.session.get(Product, p_id)
            self.assertIsNotNone(prod)
            self.assertEqual(prod.product_name, 'Idempotence Test Product')


if __name__ == '__main__':
    unittest.main()

