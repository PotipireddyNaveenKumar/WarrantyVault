"""
Phase 4: Warranty Reminder Automation and Reliability Tests.
Validates milestone calculation, expired warranty handling, missing expiry handling,
idempotency, multi-user isolation, empty database handling, dry-run simulation,
database failure rollback, and concurrent execution duplicate prevention.
"""
from datetime import date, datetime, timedelta
import unittest
from unittest.mock import patch
from app import create_app
from extensions import db
from models import User, Product, Notification
from utils.scheduler import check_warranty_reminders, REMINDER_MILESTONES


class Phase4ReminderAutomationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            user_a = User(name='Alice User', email='alice@example.com')
            user_a.set_password('Password123!')
            db.session.add(user_a)

            user_b = User(name='Bob User', email='bob@example.com')
            user_b.set_password('Password123!')
            db.session.add(user_b)

            db.session.commit()

            self.user_a_id = user_a.id
            self.user_b_id = user_b.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    # -------------------------------------------------------------
    # 1. Every Reminder Milestone (30, 15, 7, 1, 0)
    # -------------------------------------------------------------
    def test_every_reminder_milestone_generates_exact_payload(self):
        """Verify that every reminder milestone (30, 15, 7, 1, 0) produces correct notification payload."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            for m in REMINDER_MILESTONES:
                p = Product(
                    user_id=self.user_a_id,
                    product_name=f'Item_{m}d',
                    brand='Acme',
                    category='Electronics',
                    purchase_date=date(2025, 6, 1),
                    warranty_months=12,
                    warranty_expiry_date=eval_date + timedelta(days=m)
                )
                db.session.add(p)
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['products_checked'], 5)
            self.assertEqual(summary['reminders_created'], 5)
            self.assertEqual(summary['duplicates_skipped'], 0)

            # Check Day 0 (Danger / Expired today)
            n0 = Notification.query.filter(Notification.title.like('%Item_0d%')).first()
            self.assertIsNotNone(n0)
            self.assertEqual(n0.notification_type, 'danger')
            self.assertIn('expired today', n0.message)
            self.assertEqual(n0.reminder_key, f"{self.user_a_id}:{n0.product_id}:2026-06-01:0")

            # Check Day 1 (Warning / Tomorrow)
            n1 = Notification.query.filter(Notification.title.like('%Item_1d%')).first()
            self.assertIsNotNone(n1)
            self.assertEqual(n1.notification_type, 'warning')
            self.assertIn('TOMORROW', n1.message)
            self.assertEqual(n1.reminder_key, f"{self.user_a_id}:{n1.product_id}:2026-06-02:1")

            # Check Days 7, 15, 30
            for days in (7, 15, 30):
                nd = Notification.query.filter(Notification.title.like(f'%Item_{days}d%')).first()
                self.assertIsNotNone(nd)
                self.assertEqual(nd.notification_type, 'warning')
                self.assertIn(f'expires in {days} days', nd.message)
                exp_iso = (eval_date + timedelta(days=days)).isoformat()
                self.assertEqual(nd.reminder_key, f"{self.user_a_id}:{nd.product_id}:{exp_iso}:{days}")

    # -------------------------------------------------------------
    # 2. Expired Warranties Handling
    # -------------------------------------------------------------
    def test_expired_warranties_safely_ignored(self):
        """Verify that products whose warranty already expired are ignored without creating reminders."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p_past1 = Product(
                user_id=self.user_a_id,
                product_name='Expired_Yesterday',
                brand='BrandX',
                category='Other',
                purchase_date=date(2024, 1, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date - timedelta(days=1)
            )
            p_past100 = Product(
                user_id=self.user_a_id,
                product_name='Expired_Months_Ago',
                brand='BrandY',
                category='Other',
                purchase_date=date(2023, 1, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date - timedelta(days=100)
            )
            db.session.add_all([p_past1, p_past100])
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['products_checked'], 2)
            self.assertEqual(summary['reminders_created'], 0)
            self.assertEqual(summary['products_ignored'], 2)
            self.assertEqual(Notification.query.count(), 0)

            # Details must explain the expiration reason
            reasons = [d['reason'] for d in summary['details']]
            self.assertTrue(any('already expired (1 days ago)' in r for r in reasons))
            self.assertTrue(any('already expired (100 days ago)' in r for r in reasons))

    # -------------------------------------------------------------
    # 3. Missing or Non-Date Expiry Handling
    # -------------------------------------------------------------
    def test_missing_or_malformed_expiry_dates_handled_safely(self):
        """Verify that products without warranty_expiry_date or invalid formats do not crash the scheduler."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p_none = Product(
                user_id=self.user_a_id,
                product_name='No_Expiry',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 1, 1),
                warranty_months=12,
                warranty_expiry_date=None
            )
            # Test defensive date coercion when datetime object is used
            p_datetime = Product(
                user_id=self.user_a_id,
                product_name='Datetime_Expiry',
                brand='BrandY',
                category='Other',
                purchase_date=date(2025, 1, 1),
                warranty_months=12,
                warranty_expiry_date=datetime(2026, 6, 16, 14, 30, 0)  # 15 days left
            )
            db.session.add_all([p_none, p_datetime])
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['products_checked'], 2)
            self.assertEqual(summary['reminders_created'], 1)
            self.assertEqual(summary['products_ignored'], 1)

            created_notif = Notification.query.first()
            self.assertIn('Datetime_Expiry', created_notif.title)

    # -------------------------------------------------------------
    # 4. Duplicate Execution on Same Day (Idempotency)
    # -------------------------------------------------------------
    def test_same_day_duplicate_execution_is_strictly_idempotent(self):
        """Verify that running check_warranty_reminders multiple times on the same date creates 0 duplicates."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user_a_id,
                product_name='Idempotent_Item',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add(p)
            db.session.commit()

            # Pass 1: Creates 1 reminder
            s1 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(s1['reminders_created'], 1)
            self.assertEqual(s1['duplicates_skipped'], 0)

            # Pass 2: Same day rerun skips
            s2 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(s2['reminders_created'], 0)
            self.assertEqual(s2['duplicates_skipped'], 1)

            # Pass 3: Further rerun skips
            s3 = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(s3['reminders_created'], 0)
            self.assertEqual(s3['duplicates_skipped'], 1)

            # Database has exactly 1 notification
            self.assertEqual(Notification.query.filter_by(product_id=p.id).count(), 1)

    # -------------------------------------------------------------
    # 5. Repeated Execution Across Different Days
    # -------------------------------------------------------------
    def test_execution_across_different_days_advances_milestones_without_duplicates(self):
        """Verify that evaluating consecutive dates creates only milestone notifications and never duplicates."""
        expiry = date(2026, 8, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user_a_id,
                product_name='Lifecycle_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 8, 1),
                warranty_months=12,
                warranty_expiry_date=expiry
            )
            db.session.add(p)
            db.session.commit()

            # Day 31: before milestone (ignored)
            s_31 = check_warranty_reminders(target_date=expiry - timedelta(days=31))
            self.assertEqual(s_31['reminders_created'], 0)
            self.assertEqual(s_31['products_ignored'], 1)

            # Day 30: milestone 30 (created)
            s_30 = check_warranty_reminders(target_date=expiry - timedelta(days=30))
            self.assertEqual(s_30['reminders_created'], 1)

            # Day 29: non-milestone (ignored)
            s_29 = check_warranty_reminders(target_date=expiry - timedelta(days=29))
            self.assertEqual(s_29['reminders_created'], 0)

            # Day 15: milestone 15 (created)
            s_15 = check_warranty_reminders(target_date=expiry - timedelta(days=15))
            self.assertEqual(s_15['reminders_created'], 1)

            # Day 7: milestone 7 (created)
            s_7 = check_warranty_reminders(target_date=expiry - timedelta(days=7))
            self.assertEqual(s_7['reminders_created'], 1)

            # Day 1: milestone 1 (created)
            s_1 = check_warranty_reminders(target_date=expiry - timedelta(days=1))
            self.assertEqual(s_1['reminders_created'], 1)

            # Day 0: milestone 0 (created)
            s_0 = check_warranty_reminders(target_date=expiry)
            self.assertEqual(s_0['reminders_created'], 1)

            # Day -1: expired (ignored)
            s_past = check_warranty_reminders(target_date=expiry + timedelta(days=1))
            self.assertEqual(s_past['reminders_created'], 0)
            self.assertEqual(s_past['products_ignored'], 1)

            # Exactly 5 total notifications for this product
            notifs = Notification.query.filter_by(product_id=p.id).all()
            self.assertEqual(len(notifs), 5)

    # -------------------------------------------------------------
    # 6. Multiple Users and Product Ownership Isolation
    # -------------------------------------------------------------
    def test_multi_user_ownership_isolation(self):
        """Verify that reminders are assigned strictly to the owning user of each product."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p_alice = Product(
                user_id=self.user_a_id,
                product_name='Alices_Camera',
                brand='Canon',
                category='Camera',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=7)
            )
            p_bob = Product(
                user_id=self.user_b_id,
                product_name='Bobs_Laptop',
                brand='Dell',
                category='Laptop',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=7)
            )
            db.session.add_all([p_alice, p_bob])
            db.session.commit()

            summary = check_warranty_reminders(target_date=eval_date)
            self.assertEqual(summary['reminders_created'], 2)

            # Alice has exactly 1 notification for her camera
            alice_notifs = Notification.query.filter_by(user_id=self.user_a_id).all()
            self.assertEqual(len(alice_notifs), 1)
            self.assertIn("Alices_Camera", alice_notifs[0].title)

            # Bob has exactly 1 notification for his laptop
            bob_notifs = Notification.query.filter_by(user_id=self.user_b_id).all()
            self.assertEqual(len(bob_notifs), 1)
            self.assertIn("Bobs_Laptop", bob_notifs[0].title)

    # -------------------------------------------------------------
    # 7. Empty Product Database
    # -------------------------------------------------------------
    def test_empty_product_database_handled_cleanly(self):
        """Verify that running reminder check with 0 products executes without error."""
        with self.app.app_context():
            summary = check_warranty_reminders()
            self.assertEqual(summary['products_checked'], 0)
            self.assertEqual(summary['reminders_created'], 0)
            self.assertEqual(summary['duplicates_skipped'], 0)
            self.assertEqual(summary['products_ignored'], 0)

        # CLI runner test on empty database
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=['check-reminders'])
        self.assertEqual(result.exit_code, 0)
        self.assertIn('0 created', result.output)
        self.assertIn('0 products checked', result.output)

    # -------------------------------------------------------------
    # 8. Dry-Run Option (API and CLI)
    # -------------------------------------------------------------
    def test_dry_run_option_simulates_without_writing_to_database(self):
        """Verify that dry_run mode computes reminders but writes zero records to the database."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user_a_id,
                product_name='DryRun_Item',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add(p)
            db.session.commit()

            # Execute with dry_run=True
            summary = check_warranty_reminders(target_date=eval_date, dry_run=True)
            self.assertTrue(summary['dry_run'])
            self.assertEqual(summary['reminders_created'], 1)

            # Nothing committed in Notification table
            self.assertEqual(Notification.query.count(), 0)

        # Test CLI invocation with --dry-run
        runner = self.app.test_cli_runner()
        result = runner.invoke(args=['check-reminders', '--date', eval_date.isoformat(), '--dry-run', '--verbose'])
        self.assertEqual(result.exit_code, 0)
        self.assertIn('[DRY RUN]', result.output)
        self.assertIn('[DRY_RUN_CREATE] DryRun_Item', result.output)

        with self.app.app_context():
            # Still 0 in DB after CLI dry-run
            self.assertEqual(Notification.query.count(), 0)

    # -------------------------------------------------------------
    # 9. Database Failure Handling & Transaction Rollback
    # -------------------------------------------------------------
    def test_database_failure_rolls_back_cleanly(self):
        """Verify that a database error during execution rolls back the transaction with zero partial commits."""
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p1 = Product(
                user_id=self.user_a_id,
                product_name='FailTest_Item1',
                brand='BrandA',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add(p1)
            db.session.commit()

            # Patch db.session.commit to simulate database connection loss or disk failure
            with patch.object(db.session, 'commit', side_effect=Exception("Simulated SQLite Disk I/O Error")):
                with self.assertRaises(Exception) as ctx:
                    check_warranty_reminders(target_date=eval_date)
                self.assertIn("Simulated SQLite Disk I/O Error", str(ctx.exception))

            # Verify zero notifications persisted due to clean rollback
            self.assertEqual(Notification.query.count(), 0)

    # -------------------------------------------------------------
    # 10. CLI Error Handling & Secret Masking
    # -------------------------------------------------------------
    def test_cli_handles_db_failure_with_secret_masking(self):
        """Verify CLI exits with non-zero code on DB failure and masks passwords in connection strings."""
        eval_date = date(2026, 6, 1)
        fake_secret_err = "OperationalError: could not connect to postgresql://vaultuser:SuperSecretPassword123@db.host:5432/vaultdb"

        with patch('utils.scheduler.check_warranty_reminders', side_effect=Exception(fake_secret_err)):
            runner = self.app.test_cli_runner()
            result = runner.invoke(args=['check-reminders', '--date', eval_date.isoformat()])

            self.assertNotEqual(result.exit_code, 0)
            self.assertNotIn("SuperSecretPassword123", result.output)
            self.assertIn("vaultuser:***@db.host:5432/vaultdb", result.output)

    # -------------------------------------------------------------
    # 11. Concurrent Execution Race Condition Idempotency
    # -------------------------------------------------------------
    def test_concurrent_execution_uniqueness_constraint_handles_race_condition(self):
        """
        Verify that if a concurrent worker commits the same reminder_key between query and insert,
        the IntegrityError is caught in begin_nested() and recorded as duplicates_skipped.
        """
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p = Product(
                user_id=self.user_a_id,
                product_name='Concurrent_Product',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add(p)
            db.session.commit()

            # Pre-insert notification with the exact reminder_key that will collide
            rem_key = f"{p.user_id}:{p.id}:{p.warranty_expiry_date.isoformat()}:15"
            existing = Notification(
                user_id=p.user_id,
                product_id=p.id,
                title="Existing Reminder",
                message="Pre-existing notification",
                notification_type="warning",
                reminder_key=rem_key
            )
            db.session.add(existing)
            db.session.commit()

            # Now run check_warranty_reminders
            summary = check_warranty_reminders(target_date=eval_date)

            # Must safely detect duplicate and skip without crashing
            self.assertEqual(summary['reminders_created'], 0)
            self.assertEqual(summary['duplicates_skipped'], 1)
            self.assertEqual(Notification.query.filter_by(product_id=p.id).count(), 1)

    # -------------------------------------------------------------
    # 12. Batch Collision Granular Recovery (Unrelated Not Lost)
    # -------------------------------------------------------------
    def test_concurrent_collision_preserves_unrelated_valid_notifications(self):
        """
        Verify that if one notification in a batch collides with a concurrent worker's commit,
        the colliding record is skipped, but all unrelated valid notifications in the batch
        are preserved and successfully committed.
        """
        eval_date = date(2026, 6, 1)

        with self.app.app_context():
            p_colliding = Product(
                user_id=self.user_a_id,
                product_name='Colliding_Item',
                brand='BrandA',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            p_valid = Product(
                user_id=self.user_b_id,
                product_name='Valid_Unrelated_Item',
                brand='BrandB',
                category='Other',
                purchase_date=date(2025, 6, 1),
                warranty_months=12,
                warranty_expiry_date=eval_date + timedelta(days=15)
            )
            db.session.add_all([p_colliding, p_valid])
            db.session.commit()

            # Pre-insert p_colliding's exact milestone notification to simulate a race condition
            # where another worker already committed p_colliding
            colliding_rem_key = f"{p_colliding.user_id}:{p_colliding.id}:{p_colliding.warranty_expiry_date.isoformat()}:15"
            concurrent_notif = Notification(
                user_id=p_colliding.user_id,
                product_id=p_colliding.id,
                title="Concurrent Pre-existing Reminder",
                message="Already committed by worker 1",
                notification_type="warning",
                reminder_key=colliding_rem_key
            )
            db.session.add(concurrent_notif)
            db.session.commit()

            # Run scheduler
            summary = check_warranty_reminders(target_date=eval_date)

            # Verification:
            # 1. p_colliding was skipped as a duplicate
            self.assertEqual(summary['duplicates_skipped'], 1)
            # 2. p_valid was created and NOT lost!
            self.assertEqual(summary['reminders_created'], 1)

            # In database, both notifications must exist:
            # - The pre-existing notification for p_colliding
            self.assertEqual(Notification.query.filter_by(product_id=p_colliding.id).count(), 1)
            # - The newly created notification for p_valid
            valid_notif = Notification.query.filter_by(product_id=p_valid.id).first()
            self.assertIsNotNone(valid_notif)
            self.assertIn("Valid_Unrelated_Item", valid_notif.title)
            self.assertEqual(valid_notif.user_id, self.user_b_id)

    # -------------------------------------------------------------
    # 13. Threaded Simultaneous Concurrent Execution
    # -------------------------------------------------------------
    def test_threaded_simultaneous_concurrent_execution(self):
        """
        Verify that multiple concurrent threads executing check_warranty_reminders
        simultaneously on the same database create zero duplicates.
        """
        import os
        import threading
        eval_date = date(2026, 6, 1)

        temp_db_path = os.path.abspath(os.path.join(os.path.dirname(__file__), 'temp_concurrent_thread_test.db'))
        if os.path.exists(temp_db_path):
            os.remove(temp_db_path)

        thread_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': f'sqlite:///{temp_db_path}',
            'SQLALCHEMY_ENGINE_OPTIONS': {'connect_args': {'timeout': 30, 'check_same_thread': False}},
            'WTF_CSRF_ENABLED': False
        })

        try:
            with thread_app.app_context():
                db.create_all()
                u = User(name='Thread User', email='thread_user@example.com')
                u.set_password('Password123!')
                db.session.add(u)
                db.session.commit()

                # Create 3 products eligible for 7-day milestone
                for i in range(3):
                    p = Product(
                        user_id=u.id,
                        product_name=f'Threaded_Item_{i}',
                        brand='BrandT',
                        category='Other',
                        purchase_date=date(2025, 6, 1),
                        warranty_months=12,
                        warranty_expiry_date=eval_date + timedelta(days=7)
                    )
                    db.session.add(p)
                db.session.commit()

            results = []
            exceptions = []

            def worker():
                try:
                    with thread_app.app_context():
                        s = check_warranty_reminders(target_date=eval_date)
                        results.append(s)
                except Exception:
                    import traceback
                    exceptions.append(traceback.format_exc())

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(len(exceptions), 0, f"Concurrent threads encountered errors: {exceptions}")
            self.assertEqual(len(results), 2)

            # Combined created across both threads should equal 3, and duplicates skipped should equal 3
            total_created = sum(r['reminders_created'] for r in results)
            total_skipped = sum(r['duplicates_skipped'] for r in results)
            self.assertEqual(total_created, 3, "Exactly 3 distinct notifications must be created across threads")
            self.assertEqual(total_skipped, 3, "Colliding thread must skip exactly 3 duplicates")

            with thread_app.app_context():
                # In database, exactly 3 notifications exist
                self.assertEqual(Notification.query.count(), 3)
                db.session.remove()
                db.engine.dispose()
        finally:
            if os.path.exists(temp_db_path):
                try:
                    os.remove(temp_db_path)
                except Exception:
                    pass

    # -------------------------------------------------------------
    # 14. Windows Task Runner Scripts Verification
    # -------------------------------------------------------------
    def test_windows_reminder_task_runner_scripts(self):
        """Verify that Windows batch and PowerShell task runner scripts exist and execute cleanly."""
        import os
        import subprocess

        project_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
        bat_script = os.path.join(project_dir, 'scripts', 'run_reminders.bat')
        ps1_script = os.path.join(project_dir, 'scripts', 'run_reminders.ps1')

        self.assertTrue(os.path.isfile(bat_script), "run_reminders.bat must exist in scripts/")
        self.assertTrue(os.path.isfile(ps1_script), "run_reminders.ps1 must exist in scripts/")

        # Execute run_reminders.bat with --dry-run
        res_bat = subprocess.run(
            ['cmd.exe', '/c', bat_script, '--dry-run'],
            cwd=project_dir,
            capture_output=True,
            text=True
        )
        self.assertEqual(res_bat.returncode, 0, f"run_reminders.bat failed: {res_bat.stderr}")

        # Check that log file exists and contains the dry-run execution record
        log_file = os.path.join(project_dir, 'logs', 'reminders.log')
        self.assertTrue(os.path.isfile(log_file), "logs/reminders.log must be created")
        with open(log_file, 'r', encoding='utf-8') as f:
            log_content = f.read()
            self.assertIn("Starting scheduled warranty reminder check", log_content)
            self.assertIn("[DRY RUN]", log_content)


if __name__ == '__main__':
    unittest.main()
