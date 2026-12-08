import os
import shutil
import tempfile
import unittest
from pathlib import Path

from app import create_app
from config import (
    load_environment,
    normalize_and_validate_database_url,
    get_default_database_uri,
    get_database_uri,
    resolve_cookie_security,
    is_production_mode,
)
from extensions import db


class EnvironmentConfigTests(unittest.TestCase):
    def setUp(self):
        # Backup environment variables
        self._env_backup = {}
        for key in [
            'ENV', 'APP_ENV', 'FLASK_ENV', 'SECRET_KEY', 'DATABASE_URL',
            'SESSION_COOKIE_SECURE', 'REMEMBER_COOKIE_SECURE',
            'BEHIND_PROXY', 'PROXY_NUM_HOPS', 'FLASK_DEBUG'
        ]:
            self._env_backup[key] = os.environ.get(key)
            if key in os.environ:
                del os.environ[key]

        self.temp_dir = tempfile.mkdtemp()

    def tearDown(self):
        # Clean up temporary directory
        if os.path.exists(self.temp_dir):
            shutil.rmtree(self.temp_dir, ignore_errors=True)

        # Restore environment variables
        for key, val in self._env_backup.items():
            if val is not None:
                os.environ[key] = val
            elif key in os.environ:
                del os.environ[key]

        # Clean any db sessions
        with create_app({'TESTING': True, 'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:'}).app_context():
            db.session.remove()
            db.engine.dispose()

    # --------------------------------------------------------------------------
    # 1. .env loading behavior
    # --------------------------------------------------------------------------
    def test_dotenv_loading_behavior(self):
        """Verify load_environment loads key-value pairs from a .env file into os.environ."""
        test_env_file = os.path.join(self.temp_dir, '.env')
        with open(test_env_file, 'w', encoding='utf-8') as f:
            f.write("TEST_WV_DOTENV_KEY=wv_test_val_123\n")

        self.assertNotIn("TEST_WV_DOTENV_KEY", os.environ)
        load_environment(env_path=test_env_file)
        self.assertEqual(os.environ.get("TEST_WV_DOTENV_KEY"), "wv_test_val_123")
        del os.environ["TEST_WV_DOTENV_KEY"]

    # --------------------------------------------------------------------------
    # 2. Existing process environment variables taking precedence
    # --------------------------------------------------------------------------
    def test_process_env_takes_precedence_over_dotenv(self):
        """Existing process environment variables must not be overwritten by .env (override=False)."""
        os.environ["TEST_WV_PRECEDENCE_KEY"] = "original_platform_value"
        test_env_file = os.path.join(self.temp_dir, '.env')
        with open(test_env_file, 'w', encoding='utf-8') as f:
            f.write("TEST_WV_PRECEDENCE_KEY=dotenv_overwritten_value\n")

        load_environment(env_path=test_env_file)
        self.assertEqual(
            os.environ.get("TEST_WV_PRECEDENCE_KEY"),
            "original_platform_value",
            "Process environment variable must take precedence over .env file."
        )
        del os.environ["TEST_WV_PRECEDENCE_KEY"]

    # --------------------------------------------------------------------------
    # 3. Local development startup
    # --------------------------------------------------------------------------
    def test_local_development_startup(self):
        """In local development without production markers, app starts with dev secret fallback and non-secure cookies."""
        app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SECRET_KEY': None
        })
        self.assertFalse(is_production_mode())
        self.assertEqual(app.config['SECRET_KEY'], 'dev-fallback-secret-key-change-in-production')
        self.assertFalse(app.config['SESSION_COOKIE_SECURE'])
        self.assertFalse(app.config['REMEMBER_COOKIE_SECURE'])

    # --------------------------------------------------------------------------
    # 4. Production SECRET_KEY validation remains enforced
    # --------------------------------------------------------------------------
    def test_production_secret_key_validation_remains_enforced(self):
        """Production mode without a secret or with placeholder secrets must fail safely."""
        with self.assertRaises(RuntimeError) as ctx_missing:
            create_app({
                'TESTING': True,
                'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                'ENV': 'production',
                'SECRET_KEY': None
            })
        self.assertIn("SECRET_KEY environment variable is required in production", str(ctx_missing.exception))

        with self.assertRaises(RuntimeError) as ctx_placeholder:
            create_app({
                'TESTING': True,
                'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
                'ENV': 'production',
                'SECRET_KEY': 'replace-this-with-a-long-random-string'
            })
        self.assertIn("Insecure or placeholder SECRET_KEY rejected in production", str(ctx_placeholder.exception))

    # --------------------------------------------------------------------------
    # 5. Default SQLite configuration remains unchanged
    # --------------------------------------------------------------------------
    def test_default_sqlite_configuration_remains_unchanged(self):
        """When DATABASE_URL is unset, default database URI points to SQLite warrantyvault.db."""
        default_uri = get_default_database_uri()
        self.assertTrue(default_uri.startswith('sqlite:///'))
        self.assertTrue(default_uri.endswith('warrantyvault.db'))
        self.assertEqual(get_database_uri(None), default_uri)
        self.assertEqual(get_database_uri(''), default_uri)
        self.assertEqual(get_database_uri('   '), default_uri)

    # --------------------------------------------------------------------------
    # 6. DATABASE_URL overrides the default database URI
    # --------------------------------------------------------------------------
    def test_database_url_overrides_default_database_uri(self):
        """Supplying DATABASE_URL in config_override or os.environ overrides SQLALCHEMY_DATABASE_URI."""
        # Via config_override
        custom_sqlite = 'sqlite:///:memory:'
        app1 = create_app({
            'TESTING': True,
            'DATABASE_URL': custom_sqlite
        })
        self.assertEqual(app1.config['SQLALCHEMY_DATABASE_URI'], custom_sqlite)

        # Via environment variable
        os.environ['DATABASE_URL'] = 'sqlite:///:memory:'
        app2 = create_app({'TESTING': True})
        self.assertEqual(app2.config['SQLALCHEMY_DATABASE_URI'], custom_sqlite)

    # --------------------------------------------------------------------------
    # 7. Invalid database URLs are handled safely
    # --------------------------------------------------------------------------
    def test_invalid_database_url_handled_safely(self):
        """Malformed or unsupported database URLs raise ValueError and refuse to start."""
        invalid_urls = [
            'not-a-url',
            'http://example.com/not_a_database',
            'ftp://invalid.host/db',
            '://invalid',
        ]
        for bad_url in invalid_urls:
            with self.subTest(url=bad_url):
                with self.assertRaises(ValueError):
                    normalize_and_validate_database_url(bad_url)

                with self.assertRaises(ValueError):
                    create_app({
                        'TESTING': True,
                        'DATABASE_URL': bad_url
                    })

    # --------------------------------------------------------------------------
    # 8. PostgreSQL URL normalization
    # --------------------------------------------------------------------------
    def test_postgres_url_normalization(self):
        """Legacy postgres:// URLs must be normalized to postgresql:// dialect prefix."""
        legacy_pg = 'postgres://dbuser:dbpass@localhost:5432/wv_production'
        normalized = normalize_and_validate_database_url(legacy_pg)
        self.assertEqual(normalized, 'postgresql://dbuser:dbpass@localhost:5432/wv_production')

        # Modern postgresql:// remains unchanged
        standard_pg = 'postgresql://dbuser:dbpass@localhost:5432/wv_production'
        self.assertEqual(normalize_and_validate_database_url(standard_pg), standard_pg)

    # --------------------------------------------------------------------------
    # 9. Production session cookie security
    # --------------------------------------------------------------------------
    def test_production_session_cookie_security(self):
        """Production configurations must enable SESSION_COOKIE_SECURE and REMEMBER_COOKIE_SECURE by default."""
        valid_secret = 'c2VjdXJlLXByb2R1Y3Rpb24ta2V5LXZhbGlkLTIwMjYtZGVlcG1pbmQ='
        app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'ENV': 'production',
            'SECRET_KEY': valid_secret
        })
        self.assertTrue(app.config['SESSION_COOKIE_SECURE'], "Production session cookies must be secure by default.")
        self.assertTrue(app.config['REMEMBER_COOKIE_SECURE'], "Production remember cookies must be secure by default.")

    # --------------------------------------------------------------------------
    # 10. Local development cookie compatibility
    # --------------------------------------------------------------------------
    def test_local_development_cookie_compatibility(self):
        """Development configurations without HTTPS must not enforce Secure cookies by default."""
        app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'ENV': 'development'
        })
        self.assertFalse(app.config['SESSION_COOKIE_SECURE'])
        self.assertFalse(app.config['REMEMBER_COOKIE_SECURE'])

    # --------------------------------------------------------------------------
    # 11. Application factory configuration overrides
    # --------------------------------------------------------------------------
    def test_application_factory_cookie_overrides(self):
        """Explicit operator overrides in factory config_override must take precedence."""
        valid_secret = 'c2VjdXJlLXByb2R1Y3Rpb24ta2V5LXZhbGlkLTIwMjYtZGVlcG1pbmQ='

        # Explicitly opt out in production
        app_prod_optout = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'ENV': 'production',
            'SECRET_KEY': valid_secret,
            'SESSION_COOKIE_SECURE': False
        })
        self.assertFalse(app_prod_optout.config['SESSION_COOKIE_SECURE'])

        # Explicitly opt in in development
        app_dev_optin = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'ENV': 'development',
            'SESSION_COOKIE_SECURE': True
        })
        self.assertTrue(app_dev_optin.config['SESSION_COOKIE_SECURE'])

    # --------------------------------------------------------------------------
    # 12. Existing application functionality remains intact
    # --------------------------------------------------------------------------
    def test_existing_application_functionality_intact(self):
        """Basic web routes render normally with the updated configuration system."""
        app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        client = app.test_client()

        # Home page
        resp_home = client.get('/')
        self.assertEqual(resp_home.status_code, 200)
        self.assertIn(b'WarrantyVault', resp_home.data)

        # Login page
        resp_login = client.get('/login')
        self.assertEqual(resp_login.status_code, 200)
        self.assertIn(b'Member Login', resp_login.data)


if __name__ == '__main__':
    unittest.main()
