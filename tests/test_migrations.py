import os
import shutil
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import sqlalchemy
from sqlalchemy.exc import IntegrityError
import flask_migrate
from app import create_app
from extensions import db, migrate
from models import User, Product, ServiceHistory, Notification


class DatabaseMigrationTests(unittest.TestCase):
    """
    Test suite for Task 18: Separating schema management from application startup
    and introducing version-controlled database migrations with Flask-Migrate / Alembic.
    """

    def setUp(self):
        base_path = Path(__file__).resolve().parent.parent
        self.test_upload_dir = base_path / 'tests_migration_upload_tmp'
        self.test_upload_dir.mkdir(parents=True, exist_ok=True)

        self.temp_dir = tempfile.mkdtemp()
        self.temp_db_path = os.path.join(self.temp_dir, 'isolated_test.db')
        self.db_uri = f"sqlite:///{self.temp_db_path}"

        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': self.db_uri,
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'test-secret-key-for-migrations-checks!!',
            'UPLOAD_FOLDER': str(self.test_upload_dir)
        })
        self.client = self.app.test_client()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()

        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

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
    # 1. Application factory does NOT execute db.create_all() automatically
    # -------------------------------------------------------------
    def test_factory_does_not_execute_create_all_automatically(self):
        """Verify that create_app() does NOT create tables on startup."""
        fresh_temp_dir = tempfile.mkdtemp()
        fresh_db_path = os.path.join(fresh_temp_dir, 'no_create_all.db')
        fresh_uri = f"sqlite:///{fresh_db_path}"

        test_app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': fresh_uri,
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'fresh-test-secret-key-32-chars-long!!'
        })

        with test_app.app_context():
            inspector = sqlalchemy.inspect(db.engine)
            tables = inspector.get_table_names()
            self.assertEqual(tables, [], "create_app() must NOT create database tables on startup.")
            db.engine.dispose()

        shutil.rmtree(fresh_temp_dir, ignore_errors=True)

    # -------------------------------------------------------------
    # 2. Application factory does NOT execute ALTER TABLE automatically
    # -------------------------------------------------------------
    def test_factory_does_not_execute_alter_table_automatically(self):
        """Verify that create_app() does NOT execute ensure_db_columns or raw DDL on startup."""
        with patch('routes.products.ensure_db_columns') as mock_ensure:
            test_app = create_app({
                'TESTING': True,
                'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                'WTF_CSRF_ENABLED': False,
                'SECRET_KEY': 'alter-test-secret-key-32-chars-long!!'
            })
            self.assertEqual(
                mock_ensure.call_count, 0,
                "ensure_db_columns() must NOT be called during create_app() startup."
            )

    # -------------------------------------------------------------
    # 3. Migration extension initializes correctly
    # -------------------------------------------------------------
    def test_migration_extension_initializes_correctly(self):
        """Verify that Flask-Migrate is registered with the application and SQLAlchemy."""
        self.assertIn('migrate', self.app.extensions)
        migrate_ext = self.app.extensions['migrate']
        self.assertIs(migrate_ext.db, db)
        self.assertEqual(migrate_ext.directory, 'migrations')

    # -------------------------------------------------------------
    # 4. Migration CLI commands are registered
    # -------------------------------------------------------------
    def test_migration_cli_commands_registered(self):
        """Verify that Flask CLI registers 'db' and 'init-db' commands."""
        runner = self.app.test_cli_runner()

        # Check top-level flask help
        result_top = runner.invoke(args=['--help'])
        self.assertEqual(result_top.exit_code, 0)
        self.assertIn('db', result_top.output)
        self.assertIn('init-db', result_top.output)

        # Check flask db subcommands
        result_db = runner.invoke(args=['db', '--help'])
        self.assertEqual(result_db.exit_code, 0)
        self.assertIn('upgrade', result_db.output)
        self.assertIn('downgrade', result_db.output)
        self.assertIn('migrate', result_db.output)
        self.assertIn('history', result_db.output)
        self.assertIn('stamp', result_db.output)

    # -------------------------------------------------------------
    # 5. Migration upgrade and downgrade on temporary database
    # -------------------------------------------------------------
    def test_migration_upgrade_and_downgrade_on_temp_db(self):
        """Verify that the initial migration can upgrade and downgrade an isolated database."""
        with self.app.app_context():
            # Initial state: no tables
            inspector_before = sqlalchemy.inspect(db.engine)
            self.assertEqual(inspector_before.get_table_names(), [])

            # Run upgrade to head
            flask_migrate.upgrade()

            inspector_after = sqlalchemy.inspect(db.engine)
            created_tables = set(inspector_after.get_table_names())
            expected_tables = {'users', 'products', 'service_history', 'notifications', 'alembic_version'}
            self.assertTrue(expected_tables.issubset(created_tables))

            # Run downgrade to base
            flask_migrate.downgrade(revision='base')

            inspector_down = sqlalchemy.inspect(db.engine)
            downgraded_tables = set(inspector_down.get_table_names())
            self.assertNotIn('users', downgraded_tables)
            self.assertNotIn('products', downgraded_tables)
            self.assertNotIn('service_history', downgraded_tables)
            self.assertNotIn('notifications', downgraded_tables)

    # -------------------------------------------------------------
    # 6. Existing routes continue to function with a prepared test schema
    # -------------------------------------------------------------
    def test_existing_routes_function_with_prepared_schema(self):
        """Verify that application routes function normally once the schema is prepared."""
        with self.app.app_context():
            db.create_all()

        # Public routes
        resp_home = self.client.get('/')
        self.assertEqual(resp_home.status_code, 200)

        resp_login = self.client.get('/login')
        self.assertEqual(resp_login.status_code, 200)

        resp_register = self.client.get('/register')
        self.assertEqual(resp_register.status_code, 200)

        # User registration
        post_reg = self.client.post('/register', data={
            'name': 'Migrate User',
            'email': 'miguser@example.com',
            'phone': '1234567890',
            'password': 'Password123!',
            'confirm_password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(post_reg.status_code, 200)
        self.assertIn(b'Account created. Please log in.', post_reg.data)

        # Login
        post_login = self.client.post('/login', data={
            'email': 'miguser@example.com',
            'password': 'Password123!'
        }, follow_redirects=True)
        self.assertEqual(post_login.status_code, 200)
        self.assertIn(b'Welcome back', post_login.data)

        # Dashboard
        resp_dash = self.client.get('/dashboard')
        self.assertEqual(resp_dash.status_code, 200)

    # -------------------------------------------------------------
    # 7. Existing models and relationships remain functional
    # -------------------------------------------------------------
    def test_existing_models_and_relationships(self):
        """Verify that models, relationships, and cascades operate correctly."""
        from datetime import date
        with self.app.app_context():
            db.create_all()

            user = User(name='Bob Owner', email='bob@example.com')
            user.set_password('SecretPass123')
            db.session.add(user)
            db.session.commit()

            product = Product(
                user_id=user.id,
                product_name='Microwave Oven',
                brand='Samsung',
                category='Microwave / Oven',
                purchase_date=date(2025, 1, 1),
                warranty_months=24
            )
            product.compute_expiry()
            db.session.add(product)
            db.session.commit()

            service = ServiceHistory(
                product_id=product.id,
                service_date=date(2025, 6, 1),
                issue='Door magnet loose'
            )
            db.session.add(service)

            notif = Notification(
                user_id=user.id,
                product_id=product.id,
                title='Warranty Alert',
                message='Test notice'
            )
            db.session.add(notif)
            db.session.commit()

            # Verify relationships
            self.assertEqual(len(user.products), 1)
            self.assertEqual(product.owner.email, 'bob@example.com')
            self.assertEqual(len(product.service_history), 1)
            self.assertEqual(product.service_history[0].issue, 'Door magnet loose')
            self.assertEqual(len(user.notifications), 1)

            # Verify cascade deletion
            db.session.delete(product)
            db.session.commit()
            self.assertEqual(ServiceHistory.query.count(), 0)
            self.assertEqual(Notification.query.filter_by(product_id=product.id).count(), 0)

    # -------------------------------------------------------------
    # 8. Existing SQLite foreign-key enforcement remains enabled
    # -------------------------------------------------------------
    def test_sqlite_foreign_key_enforcement_remains_enabled(self):
        """Verify that foreign-key pragma remains active and rejects orphan records."""
        from datetime import date
        with self.app.app_context():
            db.create_all()

            # Attempt to create product with non-existent user_id (99999)
            orphan_prod = Product(
                user_id=99999,
                product_name='Orphan Device',
                brand='BrandX',
                category='Other',
                purchase_date=date(2025, 1, 1),
                warranty_months=12
            )
            db.session.add(orphan_prod)
            with self.assertRaises(IntegrityError):
                db.session.commit()
            db.session.rollback()

    # -------------------------------------------------------------
    # 9. Test execution does not modify persistent database or uploads
    # -------------------------------------------------------------
    def test_test_execution_preserves_persistent_storage(self):
        """Verify that warrantyvault.db and uploads/ remain completely untouched."""
        base_dir = Path(__file__).resolve().parent.parent
        real_db = base_dir / 'warrantyvault.db'
        real_uploads = base_dir / 'uploads'

        if real_db.exists():
            stat_before = real_db.stat()
            # Perform operations on test app
            self.client.get('/')
            stat_after = real_db.stat()
            self.assertEqual(stat_before.st_size, stat_after.st_size)
            self.assertEqual(stat_before.st_mtime, stat_after.st_mtime)

        if real_uploads.exists():
            count_before = len(list(real_uploads.iterdir()))
            self.client.get('/')
            count_after = len(list(real_uploads.iterdir()))
            self.assertEqual(count_before, count_after)


if __name__ == '__main__':
    unittest.main()

