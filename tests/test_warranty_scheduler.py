from datetime import date, datetime, timedelta
import unittest
from app import create_app
from extensions import db
from models import User, Product, Notification
from utils.scheduler import check_warranty_reminders, REMINDER_MILESTONES


class WarrantySchedulerTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # Create User 1
            user1 = User(name='User One', email='user1@example.com')
            user1.set_password('Password123')
            db.session.add(user1)

            # Create User 2
            user2 = User(name='User Two', email='user2@example.com')
            user2.set_password('Password123')
            db.session.add(user2)
            db.session.commit()

            self.user1_id = user1.id
            self.user2_id = user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -------------------------------------------------------------
    # 1. Milestone Notification Tests
    # -------------------------------------------------------------
    def test_all_five_reminder_milestones_generated(self):
        """Verify that products at milestones 30, 15, 7, 1, and 0 days generate reminders."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            milestones = [30, 15, 7, 1, 0]
            for m in milestones:
                p = Product(
                    user_id=self.user1_id,
                    product_name=f'Product_{m}_Days',
                    brand='BrandX',
                    category='Other',
                    purchase_date=eval_date - timedelta(days=300),
                    warranty_months=12,
                    warranty_expiry_date=eval_date + timedelta(days=m)
                )
                db.session.add(p)
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)

            self.assertEqual(summary['products_checked'], 5)
            self.assertEqual(summary['reminders_created'], 5)
            self.assertEqual(summary['duplicates_skipped'], 0)

            # Inspect notifications in database
            notifs = Notification.query.filter_by(user_id=self.user1_id).all()
            self.assertEqual(len(notifs), 5)

            # Verify milestone 0 has danger notification type
            day_0_notif = Notification.query.filter(Notification.title.like('%Product_0_Days%')).first()
            self.assertIsNotNone(day_0_notif)
            self.assertEqual(day_0_notif.notification_type, 'danger')
            self.assertIn('expired today', day_0_notif.message)

            # Verify milestone 1 has warning notification type and 'TOMORROW'
            day_1_notif = Notification.query.filter(Notification.title.like('%Product_1_Days%')).first()
            self.assertIsNotNone(day_1_notif)
            self.assertEqual(day_1_notif.notification_type, 'warning')
            self.assertIn('TOMORROW', day_1_notif.message)

            # Verify milestones 30, 15, 7 have warning notification type
            for m in (30, 15, 7):
                notif = Notification.query.filter(Notification.title.like(f'%Product_{m}_Days%')).first()
                self.assertIsNotNone(notif)
                self.assertEqual(notif.notification_type, 'warning')
                self.assertIn(f'expires in {m} days', notif.message)

    # -------------------------------------------------------------
    # 2. Duplicate Prevention & Idempotency
    # -------------------------------------------------------------
    def test_repeated_execution_does_not_create_duplicates(self):
        """Verify that repeated executions on the same date do not create duplicate notifications."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Duplicate_Check_Product',
                brand='BrandX',
                category='Other',
                purchase_date=eval_date - timedelta(days=100),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add(p)
            db.session.commit()

            # First execution creates reminder
            summary1 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary1['reminders_created'], 1)
            self.assertEqual(summary1['duplicates_skipped'], 0)

            # Second execution skips duplicate
            summary2 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary2['reminders_created'], 0)
            self.assertEqual(summary2['duplicates_skipped'], 1)

            # Third execution still skips
            summary3 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary3['reminders_created'], 0)
            self.assertEqual(summary3['duplicates_skipped'], 1)

            # Total notification count in DB must remain exactly 1
            total_notifs = Notification.query.filter_by(product_id=p.id).count()
            self.assertEqual(total_notifs, 1)

    # -------------------------------------------------------------
    # 3. Multiple Milestones on One Product
    # -------------------------------------------------------------
    def test_different_milestones_for_same_product_create_separate_notifications(self):
        """Verify that advancing dates for the same product creates distinct milestone notifications."""
        expiry_date = date(2026, 7, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Multi_Milestone_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 7, 1),
                warranty_months=12,
                warranty_expiry_date=expiry_date
            )
            db.session.add(p)
            db.session.commit()

            # Day 30 before expiry
            s_30 = check_warranty_reminders(target_date=expiry_date - timedelta(days=30))
            self.assertEqual(s_30['reminders_created'], 1)

            # Day 15 before expiry (must NOT be blocked by 30-day warning)
            s_15 = check_warranty_reminders(target_date=expiry_date - timedelta(days=15))
            self.assertEqual(s_15['reminders_created'], 1)

            # Day 7 before expiry (must NOT be blocked by 15-day warning)
            s_7 = check_warranty_reminders(target_date=expiry_date - timedelta(days=7))
            self.assertEqual(s_7['reminders_created'], 1)

            # Day 1 before expiry (must NOT be blocked by 7-day warning)
            s_1 = check_warranty_reminders(target_date=expiry_date - timedelta(days=1))
            self.assertEqual(s_1['reminders_created'], 1)

            # Expiration date (day 0) (must NOT be blocked by warnings)
            s_0 = check_warranty_reminders(target_date=expiry_date)
            self.assertEqual(s_0['reminders_created'], 1)

            # Total notifications for this product should be 5 distinct reminders
            notifs = Notification.query.filter_by(product_id=p.id).all()
            self.assertEqual(len(notifs), 5)

            # Verify that re-running at day 0 creates NO duplicates
            s_0_repeat = check_warranty_reminders(target_date=expiry_date)
            self.assertEqual(s_0_repeat['reminders_created'], 0)
            self.assertEqual(s_0_repeat['duplicates_skipped'], 1)
            self.assertEqual(Notification.query.filter_by(product_id=p.id).count(), 5)

    # -------------------------------------------------------------
    # 4. Warnings Created on Same Date Do Not Block Different Milestones
    # -------------------------------------------------------------
    def test_warning_created_on_evaluated_date_does_not_block_different_milestone(self):
        """
        Verify that an existing warning notification created on the evaluated date
        does not block a different milestone reminder from being generated.
        """
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Same_Day_Warning_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)  # 15 days left today
            )
            db.session.add(p)
            db.session.commit()

            # Create an unrelated warning notification for this product with created_at matching eval_date
            unrelated_warning = Notification(
                user_id=self.user1_id,
                product_id=p.id,
                notification_type='warning',
                title='Battery Degradation Warning',
                message='Battery capacity dropped below 70%. Replace soon.',
                created_at=datetime.combine(eval_date, datetime.min.time())
            )
            db.session.add(unrelated_warning)
            db.session.commit()

            # Run scheduler for 15-day milestone on eval_date
            summary = check_warranty_reminders(target_date=eval_date)

            # Must successfully create the 15-day reminder despite existing same-day warning
            self.assertEqual(summary['reminders_created'], 1)
            self.assertEqual(summary['duplicates_skipped'], 0)

            # Check that both notifications exist
            all_warnings = Notification.query.filter_by(product_id=p.id, notification_type='warning').all()
            self.assertEqual(len(all_warnings), 2)
            titles = [n.title for n in all_warnings]
            self.assertIn('Battery Degradation Warning', titles)
            self.assertIn('Warranty Reminder – Same_Day_Warning_Product', titles)

    # -------------------------------------------------------------
    # 5. Unrelated Notifications Remain Unaffected
    # -------------------------------------------------------------
    def test_unrelated_notifications_remain_unaffected(self):
        """Verify that pre-existing user notices, alerts, and other types are not touched or confused."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Laptop_Pro',
                brand='TechCorp',
                category='Laptop / Computer',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=30)  # 30-day milestone
            )
            db.session.add(p)
            db.session.commit()

            # User-level notification (no product_id)
            n_welcome = Notification(
                user_id=self.user1_id,
                product_id=None,
                notification_type='info',
                title='Welcome to WarrantyVault',
                message='Account initialized successfully.'
            )
            # Service record notification
            n_service = Notification(
                user_id=self.user1_id,
                product_id=p.id,
                notification_type='success',
                title='Service Completed',
                message='Fan replacement was logged.'
            )
            # General notice
            n_recall = Notification(
                user_id=self.user1_id,
                product_id=p.id,
                notification_type='warning',
                title='Power Cord Safety Advisory',
                message='Check your power adapter batch number.'
            )
            db.session.add_all([n_welcome, n_service, n_recall])
            db.session.commit()

            self.assertEqual(Notification.query.count(), 3)

            # Run scheduler
            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['reminders_created'], 1)

            # Total notifications should now be 4 (3 pre-existing + 1 warranty reminder)
            self.assertEqual(Notification.query.count(), 4)

            # Ensure all 3 pre-existing notifications are preserved exactly
            self.assertIsNotNone(Notification.query.filter_by(title='Welcome to WarrantyVault').first())
            self.assertIsNotNone(Notification.query.filter_by(title='Service Completed').first())
            self.assertIsNotNone(Notification.query.filter_by(title='Power Cord Safety Advisory').first())

            # Ensure the warranty reminder was added
            reminder = Notification.query.filter_by(title='Warranty Reminder – Laptop_Pro').first()
            self.assertIsNotNone(reminder)
            self.assertEqual(reminder.notification_type, 'warning')
            self.assertIn('expires in 30 days', reminder.message)

    # -------------------------------------------------------------
    # 6. Past-Expired Products Ignored
    # -------------------------------------------------------------
    def test_past_expired_products_ignored(self):
        """Verify that products that expired prior to the evaluated date are ignored."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Old_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2024, 1, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date - timedelta(days=10)  # Expired 10 days ago
            )
            db.session.add(p)
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['reminders_created'], 0)
            self.assertEqual(summary['products_ignored'], 1)
            self.assertEqual(Notification.query.filter_by(product_id=p.id).count(), 0)

    # -------------------------------------------------------------
    # 7. Products Without Expiry Dates Ignored
    # -------------------------------------------------------------
    def test_products_without_expiry_date_ignored(self):
        """Verify that products lacking warranty_expiry_date are skipped gracefully."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='No_Expiry_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2026, 1, 1),
                warranty_months=12,
                warranty_expiry_date=None
            )
            db.session.add(p)
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['reminders_created'], 0)
            self.assertEqual(summary['products_ignored'], 1)
            self.assertEqual(Notification.query.filter_by(product_id=p.id).count(), 0)

    # -------------------------------------------------------------
    # 8. CLI Command Tests (test_cli_runner)
    # -------------------------------------------------------------
    def test_cli_command_valid_date_and_summary(self):
        """Verify that 'flask check-reminders --date YYYY-MM-DD --verbose' runs and returns summary."""
        eval_date = date(2026, 8, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='CLI_Test_TV',
                brand='Samsung',
                category='TV / Display',
                purchase_date=date(2025, 8, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=7)  # Milestone 7
            )
            db.session.add(p)
            db.session.commit()

        runner = self.app.test_cli_runner()
        result = runner.invoke(args=['check-reminders', '--date', eval_date.isoformat(), '--verbose'])

        self.assertEqual(result.exit_code, 0)
        self.assertIn('Evaluating warranty reminders for date: 2026-08-01', result.output)
        self.assertIn('Reminders check complete: 1 created', result.output)
        self.assertIn('[CREATED] CLI_Test_TV', result.output)

    def test_cli_command_invalid_date_format_fails(self):
        """Verify that an invalid date format returns a clear error and non-zero exit code."""
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=['check-reminders', '--date', 'invalid-date-format'])

        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("Invalid date format 'invalid-date-format'", result.output)

    # -------------------------------------------------------------
    # 9. Product Cascade Deletion & Notification Preservation
    # -------------------------------------------------------------
    def test_product_deletion_cascades_only_own_notifications(self):
        """Verify that deleting a product removes only its own notifications, preserving others."""
        with self.app.app_context():
            p1 = Product(
                user_id=self.user1_id,
                product_name='Product_1',
                brand='BrandA',
                category='Other',
                purchase_date=date(2026, 1, 1),
                warranty_months=12
            )
            p2 = Product(
                user_id=self.user2_id,
                product_name='Product_2',
                brand='BrandB',
                category='Other',
                purchase_date=date(2026, 1, 1),
                warranty_months=12
            )
            db.session.add_all([p1, p2])
            db.session.commit()

            n_user = Notification(user_id=self.user1_id, product_id=None, title='Welcome', message='Welcome User 1')
            n_p1 = Notification(user_id=self.user1_id, product_id=p1.id, title='P1 Alert', message='Alert for P1')
            n_p2 = Notification(user_id=self.user2_id, product_id=p2.id, title='P2 Alert', message='Alert for P2')

            db.session.add_all([n_user, n_p1, n_p2])
            db.session.commit()

            self.assertEqual(Notification.query.count(), 3)

            # Delete Product 1
            db.session.delete(p1)
            db.session.commit()

            # Product 1's notification should be removed
            self.assertIsNone(Notification.query.filter_by(title='P1 Alert').first())

            # User 1's general notification and Product 2's notification must be preserved
            self.assertIsNotNone(Notification.query.filter_by(title='Welcome').first())
            self.assertIsNotNone(Notification.query.filter_by(title='P2 Alert').first())
            self.assertEqual(Notification.query.count(), 2)

    # -------------------------------------------------------------
    # 10. Security Regression Check
    # -------------------------------------------------------------
    def test_existing_csrf_and_security_behavior_remains_intact(self):
        """Verify that CSRF and security controls remain active in standard app instances."""
        secure_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True
        })
        client = secure_app.test_client()

        # Unauthenticated POST without CSRF token must still be blocked with 400
        resp = client.post('/login', data={'email': 'test@example.com', 'password': 'pass'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn(b'Security Verification Failed', resp.data)

        # GET /logout must remain blocked with 405 Method Not Allowed
        resp_logout = client.get('/logout')
        self.assertEqual(resp_logout.status_code, 405)


if __name__ == '__main__':
    unittest.main()
