import os
import re
import uuid
import secrets
import logging
import click
from flask import (
    Flask,
    request,
    g,
    render_template,
    render_template_string,
    jsonify,
    has_request_context,
    abort,
    flash,
    redirect,
    url_for,
)
from extensions import db, login_manager, csrf, limiter, migrate
from config import Config
from flask_wtf.csrf import CSRFError
from utils.security import safe_redirect, get_safe_redirect_target, is_safe_redirect_url


class RequestIdFilter(logging.Filter):
    """
    Injects request_id into log records so every log line generated during an HTTP
    request carries [req:<id>] for distributed tracing and error diagnosis.
    Falls back to '-' for logs outside request contexts (e.g. startup or CLI).
    """
    def filter(self, record):
        if has_request_context():
            record.request_id = getattr(g, 'request_id', '-')
        else:
            record.request_id = '-'
        return True


def configure_logging(app):
    """
    Configure structured, production-friendly logging format.
    Includes timestamp, level, request ID, logger name, and message.
    Compatible with stdout/stderr log collectors (systemd journald, Docker, Kubernetes).
    """
    formatter = logging.Formatter(
        '[%(asctime)s] [%(levelname)s] [req:%(request_id)s] in %(name)s: %(message)s'
    )
    req_filter = RequestIdFilter()

    for handler in app.logger.handlers:
        handler.setFormatter(formatter)
        handler.addFilter(req_filter)

    if not app.logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(formatter)
        handler.addFilter(req_filter)
        app.logger.addHandler(handler)


def create_app(config_override=None):
    app = Flask(__name__)
    app.config.from_object(Config)

    # Configure structured logging with request ID tracing early
    configure_logging(app)

    # Process DATABASE_URL from config_override if supplied
    if config_override and 'DATABASE_URL' in config_override:
        from config import normalize_and_validate_database_url, get_default_database_uri
        db_url = normalize_and_validate_database_url(config_override.get('DATABASE_URL'))
        if db_url:
            app.config['SQLALCHEMY_DATABASE_URI'] = db_url
        elif 'SQLALCHEMY_DATABASE_URI' not in config_override:
            app.config['SQLALCHEMY_DATABASE_URI'] = get_default_database_uri()
    elif 'DATABASE_URL' in os.environ and (not config_override or 'SQLALCHEMY_DATABASE_URI' not in config_override):
        from config import get_database_uri
        app.config['SQLALCHEMY_DATABASE_URI'] = get_database_uri()

    if config_override:
        app.config.update(config_override)

    # Validate database driver if PostgreSQL is configured
    db_uri = str(app.config.get('SQLALCHEMY_DATABASE_URI') or '')
    if db_uri.startswith(('postgresql://', 'postgres://')):
        from config import check_postgresql_driver
        check_postgresql_driver()

    if config_override and ('DATABASE_URL' in config_override or 'SQLALCHEMY_DATABASE_URI' in config_override or 'DB_POOL_SIZE' in config_override):
        if 'SQLALCHEMY_ENGINE_OPTIONS' not in config_override:
            from config import build_engine_options
            app.config['SQLALCHEMY_ENGINE_OPTIONS'] = build_engine_options(
                app.config.get('SQLALCHEMY_DATABASE_URI'),
                env=app.config
            )

    # Validate secret key for the resolved environment configuration
    from config import validate_and_get_secret_key, resolve_cookie_security
    env_setting = (str(app.config.get('ENV') or os.environ.get('ENV') or '')).strip().lower()
    app_env_setting = (str(app.config.get('APP_ENV') or os.environ.get('APP_ENV') or '')).strip().lower()
    flask_env_setting = (str(app.config.get('FLASK_ENV') or os.environ.get('FLASK_ENV') or '')).strip().lower()
    is_prod = (
        env_setting in ('production', 'prod')
        or app_env_setting in ('production', 'prod')
        or flask_env_setting in ('production', 'prod')
    )
    app.config['SECRET_KEY'] = validate_and_get_secret_key(
        raw_secret=app.config.get('SECRET_KEY'),
        is_prod=is_prod
    )

    if is_prod:
        # Enforce debug mode disabled in production regardless of environment overrides
        app.config['DEBUG'] = False
        app.debug = False

    # Re-evaluate cookie security for the resolved environment mode and any factory overrides
    effective_cookie_cfg = {}
    if config_override and 'SESSION_COOKIE_SECURE' in config_override:
        effective_cookie_cfg['SESSION_COOKIE_SECURE'] = config_override['SESSION_COOKIE_SECURE']
    elif 'SESSION_COOKIE_SECURE' in os.environ:
        effective_cookie_cfg['SESSION_COOKIE_SECURE'] = os.environ['SESSION_COOKIE_SECURE']

    if config_override and 'REMEMBER_COOKIE_SECURE' in config_override:
        effective_cookie_cfg['REMEMBER_COOKIE_SECURE'] = config_override['REMEMBER_COOKIE_SECURE']
    elif 'REMEMBER_COOKIE_SECURE' in os.environ:
        effective_cookie_cfg['REMEMBER_COOKIE_SECURE'] = os.environ['REMEMBER_COOKIE_SECURE']

    s_sec, r_sec = resolve_cookie_security(effective_cookie_cfg, is_prod=is_prod)
    app.config['SESSION_COOKIE_SECURE'] = s_sec
    app.config['REMEMBER_COOKIE_SECURE'] = r_sec

    # Conditional reverse-proxy support (opt-in via BEHIND_PROXY=1)
    if app.config.get('BEHIND_PROXY'):
        from werkzeug.middleware.proxy_fix import ProxyFix
        num_hops = app.config.get('PROXY_NUM_HOPS', 1)
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=num_hops,
            x_proto=num_hops,
            x_host=num_hops,
            x_prefix=num_hops
        )

    # Enforce and validate rate-limiting storage policy
    from config import validate_ratelimit_storage_uri, parse_bool_env
    if app.config.get('RATELIMIT_ENABLED', True):
        allow_mem_prod = parse_bool_env(app.config.get('RATELIMIT_ALLOW_MEMORY_IN_PROD'), default=False)
        is_testing = parse_bool_env(app.config.get('TESTING'), default=False)
        if is_testing and 'RATELIMIT_STORAGE_URI' not in (config_override or {}) and not os.environ.get('RATELIMIT_STORAGE_URI'):
            allow_mem_prod = True

        effective_storage = validate_ratelimit_storage_uri(
            app.config.get('RATELIMIT_STORAGE_URI'),
            is_prod=is_prod,
            allow_memory_in_prod=allow_mem_prod
        )
        app.config['RATELIMIT_STORAGE_URI'] = effective_storage
        app.config['RATELIMIT_IN_MEMORY_FALLBACK_ENABLED'] = False

        if is_prod and effective_storage.startswith('memory://'):
            app.logger.warning(
                "PRODUCTION NOTICE: Rate limiting is using in-memory storage ('memory://') because "
                "RATELIMIT_ALLOW_MEMORY_IN_PROD is enabled. In multi-worker deployments, a shared Redis "
                "backend is strongly recommended to prevent rate-limit bypass across workers."
            )

    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    migrate.init_app(app, db, render_as_batch=True)

    if app.config.get('TESTING'):
        try:
            limiter.reset()
        except Exception:
            pass

    from models import User
    from flask import session

    @login_manager.user_loader
    def load_user(user_id):
        try:
            uid = int(user_id)
        except (ValueError, TypeError):
            return None
        user = db.session.get(User, uid)
        if not user:
            return None
        expected_fingerprint = session.get('_pw_fingerprint')
        if expected_fingerprint and expected_fingerprint != user._get_password_fingerprint():
            return None
        return user

    from routes.auth import auth_bp
    from routes.dashboard import dashboard_bp
    from routes.products import products_bp
    from routes.service import service_bp
    from routes.notifications import notifications_bp
    from routes.profile import profile_bp
    from routes.health import health_bp
    from routes.vendor import vendor_bp
    from routes.admin import admin_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(dashboard_bp)
    app.register_blueprint(products_bp)
    app.register_blueprint(service_bp)
    app.register_blueprint(notifications_bp)
    app.register_blueprint(profile_bp)
    app.register_blueprint(health_bp)
    app.register_blueprint(vendor_bp)
    app.register_blueprint(admin_bp)

    upload_folder = app.config.get('UPLOAD_FOLDER')
    if upload_folder:
        os.makedirs(upload_folder, exist_ok=True)

    # Safe startup diagnostics (never logs sensitive secrets or passwords)
    if not app.config.get('TESTING'):
        dialect = str(app.config.get('SQLALCHEMY_DATABASE_URI', '')).split('://')[0]
        storage_scheme = str(app.config.get('RATELIMIT_STORAGE_URI', '')).split('://')[0]
        app.logger.info(
            "WarrantyVault initialized: env=%s, db_dialect=%s, rate_limit_storage=%s, "
            "behind_proxy=%s, session_cookie_secure=%s, upload_folder=%s",
            'production' if is_prod else 'development',
            dialect or 'unknown',
            storage_scheme or 'none',
            bool(app.config.get('BEHIND_PROXY')),
            bool(app.config.get('SESSION_COOKIE_SECURE')),
            'configured' if upload_folder else 'missing'
        )

    # ---------------------------------------------------------
    # Error Handlers
    # ---------------------------------------------------------

    @app.errorhandler(400)
    def handle_bad_request(e):
        if request.path.startswith('/health') or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html):
            return jsonify({'error': 'Bad Request', 'status': 400}), 400
        msg = getattr(e, 'description', None)
        return render_template('errors/400.html', message=msg), 400

    @app.errorhandler(403)
    def handle_forbidden(e):
        if request.path.startswith('/health') or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html):
            return jsonify({'error': 'Forbidden', 'status': 403}), 403
        msg = getattr(e, 'description', None)
        return render_template('errors/403.html', message=msg), 403

    @app.errorhandler(404)
    def handle_not_found(e):
        if request.path.startswith('/health') or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html):
            return jsonify({'error': 'Not Found', 'status': 404}), 404
        msg = getattr(e, 'description', None)
        return render_template('errors/404.html', message=msg), 404

    @app.errorhandler(413)
    def request_entity_too_large(error):
        flash('File size exceeds the 16 MB maximum limit.', 'danger')
        return safe_redirect(url_for('products.list_products'), request.referrer, code=413)

    @app.errorhandler(CSRFError)
    def handle_csrf_error(e):
        error_html = """
        {% extends 'base.html' %}
        {% block title %}Security Verification Failed — WarrantyVault{% endblock %}
        {% block content %}
          <div style="max-width:540px; margin:3rem auto; text-align:center;">
            <div class="card">
              <div style="font-size:3rem; margin-bottom:1rem;">🛡️⚠️</div>
              <h1 class="page-title" style="font-size:1.6rem; margin-bottom:0.5rem;">Security Verification Failed</h1>
              <p style="color:var(--text-muted); font-size:0.95rem; line-height:1.6; margin-bottom:1.5rem;">
                {{ reason or 'Your session token has expired or is invalid. Please return to the previous page, refresh, and try submitting again.' }}
              </p>
              <div style="display:flex; justify-content:center; gap:0.75rem;">
                <a href="{{ safe_referrer(url_for('auth.home')) }}" class="button button-secondary">← Go Back</a>
                <a href="{{ url_for('auth.home') }}" class="button button-primary">Home</a>
              </div>
            </div>
          </div>
        {% endblock %}
        """
        return render_template_string(error_html, reason=e.description), 400

    @app.errorhandler(429)
    def handle_ratelimit_error(e):
        error_html = """
        {% extends 'base.html' %}
        {% block title %}Too Many Requests — WarrantyVault{% endblock %}
        {% block content %}
          <div style="max-width:540px; margin:3rem auto; text-align:center;">
            <div class="card">
              <div style="font-size:3rem; margin-bottom:1rem;">⏳⚠️</div>
              <h1 class="page-title" style="font-size:1.6rem; margin-bottom:0.5rem;">Too Many Requests</h1>
              <p style="color:var(--text-muted); font-size:0.95rem; line-height:1.6; margin-bottom:1.5rem;">
                Too many attempts ({{ reason }}). You have temporarily exceeded the request limit. Please wait a short while before trying again.
              </p>
              <div style="display:flex; justify-content:center; gap:0.75rem;">
                <a href="{{ safe_referrer(url_for('auth.home')) }}" class="button button-secondary">← Go Back</a>
                <a href="{{ url_for('auth.home') }}" class="button button-primary">Home</a>
              </div>
            </div>
          </div>
        {% endblock %}
        """
        reason = getattr(e, 'description', 'Too many requests. Please try again later.')
        return render_template_string(error_html, reason=reason), 429

    @app.errorhandler(500)
    def handle_internal_server_error(e):
        app.logger.error("Internal Server Error: %s", e, exc_info=True)
        if request.path.startswith('/health') or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html):
            return jsonify({'error': 'Internal Server Error', 'status': 500}), 500
        req_id = getattr(g, 'request_id', 'N/A')
        return render_template('errors/500.html', request_id=req_id), 500

    @app.errorhandler(503)
    def handle_service_unavailable(e):
        if request.path.startswith('/health') or (request.accept_mimetypes.accept_json and not request.accept_mimetypes.accept_html):
            return jsonify({'error': 'Service Unavailable', 'status': 503}), 503
        msg = getattr(e, 'description', None)
        return render_template('errors/503.html', message=msg), 503

    # ---------------------------------------------------------
    # Request Lifecycle Hooks
    # ---------------------------------------------------------

    @app.before_request
    def set_request_id():
        """
        Assign a unique, sanitized request identifier for end-to-end tracing.
        Respects valid client/proxy-provided X-Request-ID (alphanumeric/hyphen/underscore, max 64 chars)
        or generates a secure 16-hex-character unique ID.
        """
        incoming_id = request.headers.get('X-Request-ID', '').strip()
        if incoming_id and re.match(r'^[a-zA-Z0-9_\-]{1,64}$', incoming_id):
            g.request_id = incoming_id
        else:
            g.request_id = uuid.uuid4().hex[:16]

    @app.before_request
    def generate_csp_nonce():
        """Generate a cryptographically random nonce per request for CSP script execution."""
        g.csp_nonce = secrets.token_hex(16)

    @app.context_processor
    def inject_template_globals():
        """Make csp_nonce and safe navigation helpers available to all Jinja2 templates."""
        def safe_referrer(fallback=None):
            if fallback is None:
                is_auth = False
                try:
                    from flask_login import current_user
                    is_auth = current_user.is_authenticated
                except Exception:
                    pass
                fallback = url_for('dashboard.index') if is_auth else url_for('auth.home')
            return get_safe_redirect_target(request.referrer, fallback=fallback)

        return {
            'csp_nonce': getattr(g, 'csp_nonce', ''),
            'safe_referrer': safe_referrer,
            'is_safe_redirect_url': is_safe_redirect_url,
        }

    @app.before_request
    def block_static_uploads():
        if request.path.startswith('/static/uploads'):
            abort(404)

    @app.after_request
    def attach_request_id_header(response):
        """Reflect request ID in response headers for client diagnostics."""
        if hasattr(g, 'request_id'):
            response.headers['X-Request-ID'] = g.request_id
        return response

    @app.after_request
    def set_security_headers(response):
        # Prevent MIME type sniffing
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')

        # Prevent clickjacking / frame embedding
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')

        # Control referrer leakage on cross-origin requests
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')

        # Content Security Policy: uses per-request nonces and disallows unsafe-inline in scripts
        nonce = getattr(g, 'csp_nonce', '')
        nonce_str = f" 'nonce-{nonce}'" if nonce else ""
        csp_directives = [
            "default-src 'self'",
            f"script-src 'self'{nonce_str} https://unpkg.com https://cdn.jsdelivr.net https://cdnjs.cloudflare.com",
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com https://unpkg.com",
            "font-src 'self' https://fonts.gstatic.com",
            "img-src 'self' data: blob: https://tile.openstreetmap.org https://*.tile.openstreetmap.org https://unpkg.com",
            "media-src 'self' blob:",
            "connect-src 'self'",
            "frame-ancestors 'self'",
            "base-uri 'self'",
            "form-action 'self'",
        ]
        response.headers.setdefault('Content-Security-Policy', '; '.join(csp_directives))

        # Enforce strict anti-caching for non-static endpoints to prevent BFCache account bleeding
        if not request.path.startswith('/static'):
            response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate, private'
            response.headers['Pragma'] = 'no-cache'
            response.headers['Expires'] = '0'

        # Enforce HSTS only when request is verifiably served over HTTPS
        if request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')

        return response

    @app.cli.command('check-reminders')
    @click.option('--date', 'target_date_str', default=None, help='Simulate checking on date (YYYY-MM-DD).')
    @click.option('--dry-run', is_flag=True, default=False, help='Simulate checking reminders without writing notifications to database.')
    @click.option('--verbose', is_flag=True, default=False, help='Show detailed reminder activity.')
    def check_reminders_command(target_date_str, dry_run, verbose):
        """Check warranty expiration milestones and generate in-app notifications."""
        import time
        from datetime import date
        from utils.scheduler import check_warranty_reminders, get_current_reminder_date
        import re

        start_time = time.perf_counter()

        target_date = None
        if target_date_str:
            try:
                target_date = date.fromisoformat(target_date_str.strip())
            except ValueError:
                click.echo(f"Error: Invalid date format '{target_date_str}'. Expected YYYY-MM-DD.", err=True)
                raise click.Abort()

        eval_date = target_date or get_current_reminder_date()
        prefix = "[DRY RUN] " if dry_run else ""
        if verbose:
            click.echo(f"{prefix}Evaluating warranty reminders for date: {eval_date.isoformat()}")

        try:
            summary = check_warranty_reminders(target_date=eval_date, dry_run=dry_run)
            duration = summary.get('duration_seconds', round(time.perf_counter() - start_time, 3))
        except Exception as e:
            duration = round(time.perf_counter() - start_time, 3)
            # Mask potential secrets (passwords, tokens, URIs with credentials)
            err_msg = str(e)
            masked_msg = re.sub(r'://([^:]+):([^@]+)@', r'://\1:***@', err_msg)
            masked_msg = re.sub(r'(password|secret|token|key)=([^&\s]+)', r'\1=***', masked_msg, flags=re.IGNORECASE)
            app.logger.error(f"Warranty reminders failed after {duration:.2f}s: {masked_msg}")
            click.echo(f"Error checking warranty reminders: {masked_msg}", err=True)
            raise click.ClickException(f"Database error during reminder execution: {masked_msg}")

        app.logger.info(
            f"{prefix}Reminders check complete in {duration:.2f}s: "
            f"date={eval_date.isoformat()}, "
            f"created={summary['reminders_created']}, "
            f"duplicates_skipped={summary['duplicates_skipped']}, "
            f"ignored={summary['products_ignored']}, "
            f"checked={summary['products_checked']}."
        )

        click.echo(
            f"{prefix}Reminders check complete: {summary['reminders_created']} created, "
            f"{summary['duplicates_skipped']} duplicates skipped, "
            f"{summary['products_ignored']} ignored, "
            f"{summary['products_checked']} products checked (duration: {duration:.2f}s)."
        )
        if verbose and summary.get('details'):
            for d in summary['details']:
                action_tag = d['action'].upper()
                desc = d.get('reason') or f"milestone {d.get('milestone')}d ({d.get('notification_type', 'info')})"
                click.echo(f" - [{action_tag}] {d['product_name']}: {desc}")

    @app.cli.command('init-db')
    def init_db_command():
        """Explicitly initialize database tables (for local development/testing)."""
        db.create_all()
        click.echo("Initialized database tables.")

    return app


def __getattr__(name):
    """
    Lazy module attribute accessor (PEP 562).
    Allows WSGI servers (e.g., gunicorn app:app) or 'from app import app'
    to obtain the application instance on demand, while preventing import-time
    database initialization when importing factory functions like 'create_app'.
    """
    if name == 'app':
        global _app
        try:
            return _app
        except NameError:
            _app = create_app()
            return _app
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")


if __name__ == '__main__':
    app = create_app()
    from config import is_production_mode
    is_prod = is_production_mode()
    debug_mode = False if is_prod else (os.environ.get('FLASK_DEBUG', '0').lower() in ('1', 'true'))
    app.run(debug=debug_mode)
