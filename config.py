import os
from dotenv import load_dotenv

basedir = os.path.abspath(os.path.dirname(__file__))


def load_environment(env_path=None):
    """
    Load environment variables from .env file into os.environ.
    Precedence rule: override=False ensures existing process environment
    variables (e.g., from deployment platform or shell) are NOT overwritten.
    """
    if env_path is None:
        env_path = os.path.join(basedir, '.env')
    if os.path.exists(env_path):
        load_dotenv(dotenv_path=env_path, override=False)


# Load environment variables once before evaluating module configuration
load_environment()


KNOWN_INSECURE_SECRETS = {
    'dev-fallback-secret-key-change-in-production',
    'replace-this-with-a-long-random-string',
    'change-me',
    'changeme',
    'secret',
    'secret-key',
    'your-secret-key',
    'default',
    'password',
}


def is_production_mode():
    """
    Determine whether the application is running in production mode.
    Inspects standard production environment indicators:
    - ENV=production / ENV=prod
    - APP_ENV=production / APP_ENV=prod
    - FLASK_ENV=production (deprecated, supported for backward compatibility)
    Unset or empty defaults to development. FLASK_DEBUG=0 alone is not considered proof of production.
    """
    env = os.environ.get('ENV', '').strip().lower()
    app_env = os.environ.get('APP_ENV', '').strip().lower()
    flask_env = os.environ.get('FLASK_ENV', '').strip().lower()
    return env in ('production', 'prod') or app_env in ('production', 'prod') or flask_env in ('production', 'prod')


def validate_and_get_secret_key(raw_secret=None, is_prod=None):
    """
    Validate and return SECRET_KEY.
    In production mode:
    - Rejects missing, empty, or whitespace-only SECRET_KEY.
    - Rejects known development fallbacks and documented placeholders.
    - Never prints or echoes the secret value in exception messages.
    In development mode:
    - Uses the provided secret or clearly marked development fallback.
    """
    if is_prod is None:
        is_prod = is_production_mode()

    if raw_secret is None:
        raw_secret = os.environ.get('SECRET_KEY')

    if is_prod:
        if raw_secret is None:
            raise RuntimeError("CRITICAL: SECRET_KEY environment variable is required in production.")
        if not isinstance(raw_secret, str) or not raw_secret.strip():
            raise RuntimeError("CRITICAL: SECRET_KEY cannot be empty or whitespace in production.")
        cleaned = raw_secret.strip()
        if cleaned.lower() in KNOWN_INSECURE_SECRETS:
            raise RuntimeError(
                "CRITICAL: Insecure or placeholder SECRET_KEY rejected in production. "
                "Please configure a strong, unique secret key."
            )
        return cleaned

    # Development fallback
    if raw_secret is not None and isinstance(raw_secret, str) and raw_secret.strip():
        return raw_secret.strip()
    return 'dev-fallback-secret-key-change-in-production'


def normalize_and_validate_database_url(raw_url):
    """
    Validate and normalize database URL.
    - If absent, empty, or whitespace, returns None.
    - If legacy postgres://, normalizes to postgresql://.
    - Validates URL structure using SQLAlchemy's make_url.
    - Rejects non-database or malformed URLs by raising ValueError.
    """
    if raw_url is None:
        return None
    cleaned = str(raw_url).strip()
    if not cleaned:
        return None

    if cleaned.startswith('postgres://'):
        cleaned = 'postgresql://' + cleaned[len('postgres://'):]

    try:
        from sqlalchemy.engine.url import make_url
        url_obj = make_url(cleaned)
    except Exception as e:
        raise ValueError(f"Malformed or unparseable DATABASE_URL: {e}") from e

    base_dialect = url_obj.drivername.split('+')[0].lower()
    VALID_DIALECTS = {'sqlite', 'postgresql', 'postgres', 'mysql', 'mariadb', 'oracle', 'mssql'}
    if base_dialect not in VALID_DIALECTS:
        raise ValueError(f"Unsupported database scheme/dialect '{base_dialect}' in DATABASE_URL")

    return cleaned


def get_default_database_uri():
    return 'sqlite:///' + os.path.join(basedir, 'warrantyvault.db')


def get_database_uri(raw_url=None):
    """
    Resolve database URI.
    - If raw_url or DATABASE_URL is set, validates and returns it.
    - If absent or empty, falls back to the default SQLite database path.
    """
    if raw_url is None:
        raw_url = os.environ.get('DATABASE_URL')
    validated = normalize_and_validate_database_url(raw_url)
    if validated:
        return validated
    return get_default_database_uri()


def check_postgresql_driver():
    """
    Verify that a PostgreSQL DBAPI driver (psycopg2 or psycopg) is available.
    Raises a clear, actionable RuntimeError if neither driver is installed.
    """
    try:
        __import__('psycopg2')
    except ImportError:
        try:
            __import__('psycopg')
        except ImportError:
            raise RuntimeError(
                "PostgreSQL driver is not installed. To connect to PostgreSQL, "
                "please install 'psycopg2-binary' (e.g., pip install psycopg2-binary==2.9.13)."
            )


def build_engine_options(database_uri=None, env=None):
    """
    Construct SQLAlchemy engine options appropriate for the database dialect.
    - Preserves pool_pre_ping=True and pool_recycle=1800 for all engines.
    - Configures connection pool sizing (pool_size, max_overflow, pool_timeout)
      and connect_timeout for PostgreSQL / QueuePool engines.
    - Keeps SQLite engine options minimal to prevent invalid argument errors
      on StaticPool or NullPool.
    """
    if env is None:
        env = os.environ
    uri = database_uri or get_database_uri()

    options = {
        'pool_pre_ping': True,
        'pool_recycle': 1800,
    }

    if uri and (str(uri).startswith('postgresql://') or str(uri).startswith('postgres://')):
        try:
            pool_size = int(env.get('DB_POOL_SIZE', 10))
        except (ValueError, TypeError):
            pool_size = 10

        try:
            max_overflow = int(env.get('DB_MAX_OVERFLOW', 10))
        except (ValueError, TypeError):
            max_overflow = 10

        try:
            pool_timeout = int(env.get('DB_POOL_TIMEOUT', 30))
        except (ValueError, TypeError):
            pool_timeout = 30

        try:
            connect_timeout = int(env.get('DB_CONNECT_TIMEOUT', 10))
        except (ValueError, TypeError):
            connect_timeout = 10

        options.update({
            'pool_size': pool_size,
            'max_overflow': max_overflow,
            'pool_timeout': pool_timeout,
            'connect_args': {'connect_timeout': connect_timeout},
        })

    return options


def mask_credentials_in_url(raw_url):
    """
    Mask credentials in a URL string for safe error messages and logging.
    e.g. 'redis://:mypassword@localhost:6379/0' -> 'redis://:***@localhost:6379/0'
    """
    if not raw_url or not isinstance(raw_url, str):
        return ""
    try:
        from urllib.parse import urlsplit, urlunsplit
        parsed = urlsplit(raw_url.strip())
        if parsed.password or parsed.username:
            netloc = parsed.hostname or ''
            if parsed.port:
                netloc = f"{netloc}:{parsed.port}"
            if parsed.username:
                userinfo = f"{parsed.username}:***@"
            else:
                userinfo = ":***@"
            masked_netloc = f"{userinfo}{netloc}"
            return urlunsplit((parsed.scheme, masked_netloc, parsed.path, parsed.query, parsed.fragment))
    except Exception:
        pass
    return raw_url


def validate_ratelimit_storage_uri(storage_uri=None, is_prod=None, allow_memory_in_prod=None):
    """
    Validate and return the rate limit storage URI according to environment policy.
    - Development (is_prod=False): memory:// is the default; redis:// and rediss:// are also supported.
    - Production (is_prod=True): Requires a shared Redis storage URI (redis:// or rediss://).
      Rejects empty, missing, or memory:// storage by default with a clear RuntimeError.
      Deliberate exception allowed only if allow_memory_in_prod is True.
    - Rejects unsupported schemes and malformed URLs with ValueError without exposing credentials.
    """
    if is_prod is None:
        is_prod = is_production_mode()

    if allow_memory_in_prod is None:
        allow_memory_in_prod = parse_bool_env(os.environ.get('RATELIMIT_ALLOW_MEMORY_IN_PROD'), default=False)

    cleaned = str(storage_uri).strip() if storage_uri is not None else ""

    # Production Storage Policy Enforcement
    if is_prod:
        if not cleaned:
            raise RuntimeError(
                "CRITICAL: A shared Redis storage URI ('redis://...' or 'rediss://...') is "
                "required for RATELIMIT_STORAGE_URI in production mode. "
                "Multi-worker deployments require a shared backend to coordinate rate limits."
            )

        if cleaned.lower().startswith('memory://'):
            if allow_memory_in_prod:
                return 'memory://'
            raise RuntimeError(
                "CRITICAL: In-memory rate-limit storage ('memory://') is rejected in production by default. "
                "Multi-worker deployments require a shared backend to prevent rate limit bypass across worker processes. "
                "Configure RATELIMIT_STORAGE_URI='redis://...' (or 'rediss://...') or explicitly set "
                "RATELIMIT_ALLOW_MEMORY_IN_PROD=1 to override."
            )

    # In development/test mode, empty/None or 'memory://' defaults to 'memory://'
    if not cleaned or cleaned.lower() == 'memory://':
        return 'memory://'

    # Validate Redis schemes and structure
    try:
        from urllib.parse import urlsplit
        parsed = urlsplit(cleaned)
    except Exception as e:
        raise ValueError("Malformed RATELIMIT_STORAGE_URI: unable to parse URI.") from e

    scheme = (parsed.scheme or '').lower()
    if scheme not in ('redis', 'rediss'):
        raise ValueError(
            f"Unsupported scheme '{scheme}' in RATELIMIT_STORAGE_URI. "
            "Supported schemes are 'redis://', 'rediss://' (TLS), and 'memory://' (development only)."
        )

    if not parsed.netloc or not parsed.hostname:
        raise ValueError(
            f"Malformed {scheme}:// storage URI: valid hostname or network address is required."
        )

    try:
        _ = parsed.port
    except ValueError as e:
        raise ValueError(f"Malformed {scheme}:// storage URI: invalid port specification.") from e

    return cleaned


def parse_bool_env(val, default=False):
    """Parse boolean values from environment strings or native booleans."""
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    return str(val).strip().lower() in ('1', 'true', 'yes', 'on')


def resolve_cookie_security(config_or_env, is_prod):
    """
    Determine (session_cookie_secure, remember_cookie_secure).
    - If explicit operator override is provided in config_or_env, respect it.
    - Otherwise, default to is_prod (True in production HTTPS, False in development HTTP).
    - remember_cookie_secure follows session_cookie_secure unless explicitly overridden.
    """
    raw_session = config_or_env.get('SESSION_COOKIE_SECURE')
    if raw_session is not None:
        session_secure = parse_bool_env(raw_session, default=is_prod)
    else:
        session_secure = is_prod

    raw_remember = config_or_env.get('REMEMBER_COOKIE_SECURE')
    if raw_remember is not None:
        remember_secure = parse_bool_env(raw_remember, default=session_secure)
    else:
        remember_secure = session_secure

    return session_secure, remember_secure


class Config:
    # Dedicated salt and settings for password-reset and email-verification tokens
    PASSWORD_RESET_SALT = os.environ.get('PASSWORD_RESET_SALT', 'wv-password-reset-salt-v1')
    PASSWORD_RESET_MAX_AGE = int(os.environ.get('PASSWORD_RESET_MAX_AGE', '1800'))
    EMAIL_VERIFICATION_SALT = os.environ.get('EMAIL_VERIFICATION_SALT', 'wv-email-verify-salt-v1')
    EMAIL_VERIFICATION_MAX_AGE = int(os.environ.get('EMAIL_VERIFICATION_MAX_AGE', '1800'))
    ALLOW_DEV_RESET_LOG = os.environ.get('ALLOW_DEV_RESET_LOG', '0').lower() in ('1', 'true')

    # SMTP Mail Server Configuration
    MAIL_SERVER = os.environ.get('MAIL_SERVER')
    try:
        MAIL_PORT = int(os.environ.get('MAIL_PORT', 587))
    except (ValueError, TypeError):
        MAIL_PORT = 587
    MAIL_USE_TLS = parse_bool_env(os.environ.get('MAIL_USE_TLS', 'true'), default=True)
    MAIL_USE_SSL = parse_bool_env(os.environ.get('MAIL_USE_SSL', 'false'), default=False)
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER', 'no-reply@warrantyvault.local')
    MAIL_SENDER_NAME = os.environ.get('MAIL_SENDER_NAME')
    try:
        MAIL_TIMEOUT = float(os.environ.get('MAIL_TIMEOUT', 10.0))
    except (ValueError, TypeError):
        MAIL_TIMEOUT = 10.0

    _is_prod = is_production_mode()
    SECRET_KEY = validate_and_get_secret_key(is_prod=_is_prod)

    # --------------------------------------------------------------------------
    # Private Media & Document Upload Storage (OPS-003)
    # --------------------------------------------------------------------------
    # Active upload root: 'uploads/' at repository root (holds 47 active media files).
    # The legacy 'static/uploads/' directory has been deprecated and completely removed.
    # Security Policy: Uploaded invoices and product photos are private assets and
    # must NEVER be served directly via public static web URLs.
    # Authenticated Routes: All attachments are served strictly via access-controlled routes:
    #   - GET /products/<product_id>/attachment/image
    #   - GET /products/<product_id>/attachment/invoice
    # Production Deployment: In containerized or multi-worker deployments, operators MUST
    # mount a persistent storage volume (e.g. AWS EFS, Kubernetes PVC, or Docker volume)
    # to this directory path.
    # Backup Policy: Schedule daily automated snapshots or rsync of UPLOAD_FOLDER to
    # immutable offsite storage (e.g., S3 Glacier, GCS Nearline).
    UPLOAD_FOLDER = os.environ.get('UPLOAD_FOLDER', os.path.join(basedir, 'uploads'))
    MAX_CONTENT_LENGTH = int(os.environ.get('MAX_CONTENT_LENGTH', 16 * 1024 * 1024))  # 16 MB max upload

    # Session & Cookie Security Hardening
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'

    # Secure cookies in HTTPS production, disabled for local development by default
    _session_secure, _remember_secure = resolve_cookie_security(os.environ, is_prod=_is_prod)
    SESSION_COOKIE_SECURE = _session_secure
    REMEMBER_COOKIE_SECURE = _remember_secure

    # CSRF Token Lifetime (seconds)
    try:
        WTF_CSRF_TIME_LIMIT = int(os.environ.get('WTF_CSRF_TIME_LIMIT', '3600'))
    except (ValueError, TypeError):
        WTF_CSRF_TIME_LIMIT = 3600

    # Reverse-Proxy Support (Opt-in; disabled by default for local development)
    _behind_proxy_env = os.environ.get('BEHIND_PROXY', '0').strip().lower()
    BEHIND_PROXY = _behind_proxy_env in ('1', 'true', 'yes', 'on')
    try:
        PROXY_NUM_HOPS = int(os.environ.get('PROXY_NUM_HOPS', '1'))
    except (ValueError, TypeError):
        PROXY_NUM_HOPS = 1

    # Trusted Hosts for open-redirect and Host header validation
    _trusted_hosts_env = os.environ.get('TRUSTED_HOSTS', '')
    TRUSTED_HOSTS = {h.strip().lower() for h in _trusted_hosts_env.split(',') if h.strip()}
    _render_hostname = os.environ.get('RENDER_EXTERNAL_HOSTNAME', '').strip().lower()
    if _render_hostname:
        TRUSTED_HOSTS.add(_render_hostname)

    # Automatic Warranty Reminder Orchestration Timezone Policy
    REMINDER_TIMEZONE = os.environ.get('REMINDER_TIMEZONE', 'Asia/Kolkata')

    # Database URI (defaults to SQLite, or DATABASE_URL if configured)
    SQLALCHEMY_DATABASE_URI = get_database_uri()
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Database Connection Pool Settings
    # pool_pre_ping=True checks connection health before use, recovering from dropped/stale connections.
    # pool_recycle=1800 recycles connections every 30 minutes, preventing server-side timeout disconnections.
    # Configures pool_size, max_overflow, pool_timeout, and connect_timeout for PostgreSQL / QueuePool engines.
    SQLALCHEMY_ENGINE_OPTIONS = build_engine_options(SQLALCHEMY_DATABASE_URI)

    # Rate Limiting Configuration
    _ratelimit_enabled_env = os.environ.get('RATELIMIT_ENABLED')
    if _ratelimit_enabled_env is not None:
        RATELIMIT_ENABLED = _ratelimit_enabled_env.strip().lower() in ('1', 'true', 'yes', 'on')
    else:
        RATELIMIT_ENABLED = True

    # Rate limiting storage backend (defaults to memory:// for local dev/testing; redis:// in production)
    _allow_memory_in_prod = parse_bool_env(os.environ.get('RATELIMIT_ALLOW_MEMORY_IN_PROD'), default=False)
    RATELIMIT_ALLOW_MEMORY_IN_PROD = _allow_memory_in_prod

    _raw_ratelimit_storage = os.environ.get(
        'RATELIMIT_STORAGE_URI',
        os.environ.get('RATELIMIT_STORAGE_URL')
    )
    if RATELIMIT_ENABLED:
        RATELIMIT_STORAGE_URI = validate_ratelimit_storage_uri(
            _raw_ratelimit_storage,
            is_prod=_is_prod,
            allow_memory_in_prod=_allow_memory_in_prod
        )
    else:
        RATELIMIT_STORAGE_URI = _raw_ratelimit_storage or 'memory://'

    RATELIMIT_STRATEGY = 'fixed-window'
    RATELIMIT_HEADERS_ENABLED = parse_bool_env(os.environ.get('RATELIMIT_HEADERS_ENABLED', 'true'), default=True)
    RATELIMIT_IN_MEMORY_FALLBACK_ENABLED = False

    # Endpoint-specific rate limits
    RATELIMIT_LOGIN = os.environ.get('RATELIMIT_LOGIN', '5/minute;20/hour')
    RATELIMIT_FORGOT_PASSWORD = os.environ.get('RATELIMIT_FORGOT_PASSWORD', '3/minute;10/hour')
    RATELIMIT_RESET_PASSWORD = os.environ.get('RATELIMIT_RESET_PASSWORD', '5/minute;20/hour')
