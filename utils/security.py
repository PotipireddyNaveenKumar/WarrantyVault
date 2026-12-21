"""
Security and Safe Redirection Utilities for WarrantyVault
Provides centralized open redirect defense, Host-header validation, and safe URL sanitization.
"""

import unicodedata
import urllib.parse
from functools import wraps
import unicodedata
import urllib.parse
from flask import abort, current_app, flash, redirect, request, url_for
from flask_login import current_user


DANGEROUS_SCHEMES = (
    'javascript:',
    'data:',
    'vbscript:',
    'file:',
    'about:',
    'blob:',
)

DEFAULT_TRUSTED_HOSTS = (
    'localhost',
    '127.0.0.1',
    'testserver',
    '0.0.0.0',
)


def is_trusted_host(netloc: str) -> bool:
    """
    Verify whether a network location (host or host:port) belongs to a trusted application origin.
    Prevents Host-header injection and malicious referrer spoofing.
    """
    if not netloc or not isinstance(netloc, str):
        return False

    # Extract hostname part (without port or credentials)
    clean_netloc = netloc.strip().lower()
    if '@' in clean_netloc:
        # Userinfo (e.g. user:pass@host) is strictly rejected in redirect host comparisons
        return False

    host_only = clean_netloc.split(':')[0].strip()

    # 1. Localhost and loopback interfaces (always allowed for development and automated testing)
    if host_only in DEFAULT_TRUSTED_HOSTS:
        return True

    # 2. Application-configured TRUSTED_HOSTS or SERVER_NAME
    if current_app:
        trusted = current_app.config.get('TRUSTED_HOSTS')
        if trusted:
            if isinstance(trusted, str):
                trusted_set = {h.strip().lower() for h in trusted.split(',') if h.strip()}
            elif isinstance(trusted, (set, list, tuple)):
                trusted_set = {str(h).strip().lower() for h in trusted if h}
            else:
                trusted_set = set()

            if host_only in trusted_set or clean_netloc in trusted_set:
                return True

        server_name = current_app.config.get('SERVER_NAME')
        if server_name:
            sn_host = server_name.split(':')[0].strip().lower()
            if host_only == sn_host:
                return True

    return False


def is_safe_redirect_url(target: str) -> bool:
    r"""
    Validate redirect target to prevent Open Redirect attacks.
    Ensures the target is a relative local URL on the current host.

    Rejects:
    - None, non-strings, and whitespace-only targets
    - Absolute external URLs (e.g. https://evil.com)
    - Protocol-relative URLs (e.g. //evil.example, /\\evil.example)
    - Backslash escapes anywhere in target (e.g. \\evil.com, /\\evil.com, /evil\\..\evil)
    - Control characters (CR, LF, NULL, tabs, escape codes)
    - Dangerous URL schemes (javascript:, data:, vbscript:, file:)
    - Encoded dangerous characters (%0D, %0A, %2F, %5C, %00, double-encoded variants)
    - URLs containing scheme or netloc
    """
    if not target or not isinstance(target, str):
        return False
    target = target.strip()
    if not target:
        return False

    # Normalize unicode to catch fullwidth or compatibility characters
    try:
        normalized = unicodedata.normalize('NFKC', target)
    except Exception:
        return False

    # Reject control characters (0x00 - 0x1f and 0x7f)
    if any(ord(c) < 32 or ord(c) == 127 for c in normalized):
        return False

    # Reject backslash anywhere (prevents \evil.com and /\\evil.com browser interpretation)
    if '\\' in normalized:
        return False

    # Reject protocol-relative URLs
    if normalized.startswith('//') or normalized.startswith('/\\'):
        return False

    # Reject dangerous URI schemes
    norm_lower = normalized.lower()
    if any(norm_lower.startswith(scheme) for scheme in DANGEROUS_SCHEMES):
        return False

    # Must start with a single slash for relative path
    if not normalized.startswith('/'):
        return False

    # Inspect decoded versions (single and double decode) to catch encoded control chars, backslashes, or //
    try:
        unq = urllib.parse.unquote(normalized)
        unq2 = urllib.parse.unquote(unq)
    except Exception:
        return False

    for s in (unq, unq2):
        if any(ord(c) < 32 or ord(c) == 127 for c in s):
            return False
        if '\\' in s:
            return False
        if s.startswith('//') or s.startswith('/\\'):
            return False
        s_lower = s.lower()
        if any(s_lower.startswith(scheme) for scheme in DANGEROUS_SCHEMES):
            return False

    try:
        parsed = urllib.parse.urlsplit(normalized)
    except Exception:
        return False

    # Must not contain scheme or host
    if parsed.scheme or parsed.netloc:
        return False

    # Verify against request.host_url when in an active Flask request context
    if request:
        try:
            ref_url = urllib.parse.urlsplit(request.host_url)
            test_url = urllib.parse.urlsplit(urllib.parse.urljoin(request.host_url, normalized))
            if test_url.scheme not in ('http', 'https') or ref_url.netloc != test_url.netloc:
                return False
        except Exception:
            return False

    return True


def get_safe_redirect_target(target=None, fallback='/') -> str:
    """
    Sanitizes target URL or referrer and returns a safe local relative path.
    If target is invalid, external, or malicious, returns the safe fallback.

    Accepts:
    1. Safe relative paths (e.g., '/products/1', '/dashboard?tab=all')
    2. Absolute internal URLs on the trusted application host (e.g., 'http://localhost:5000/products/1')
       extracting and validating only the local path and query component.

    Guarantees:
    - Never returns an external URL or domain.
    - Always returns a relative path starting with a single '/' on the current application.
    """
    if not fallback or not isinstance(fallback, str) or not is_safe_redirect_url(fallback):
        fallback = '/'

    if not target or not isinstance(target, str):
        return fallback

    target = target.strip()
    if not target:
        return fallback

    # If it is already a safe relative URL
    if is_safe_redirect_url(target):
        return target

    # Quick rejection of obvious dangerous patterns in absolute targets
    if '\\' in target or any(ord(c) < 32 or ord(c) == 127 for c in target):
        return fallback

    # Check for encoded dangerous characters
    try:
        unq = urllib.parse.unquote(target)
        if '\\' in unq or any(ord(c) < 32 or ord(c) == 127 for c in unq):
            return fallback
        parsed = urllib.parse.urlsplit(target)
    except Exception:
        return fallback

    # Must be valid http/https scheme if absolute
    if parsed.scheme not in ('http', 'https'):
        return fallback

    if not parsed.netloc:
        return fallback

    netloc = parsed.netloc.lower()

    # Host validation: Must be an authorized trusted application host
    if not is_trusted_host(netloc):
        return fallback

    # When request context is present, enforce that target netloc matches request.host
    if request:
        try:
            req_host = request.host.lower()
            if netloc != req_host:
                return fallback
        except Exception:
            return fallback

    # Extract ONLY the local path and query component (never the scheme or host)
    safe_path = parsed.path
    if not safe_path:
        safe_path = '/'
    if parsed.query:
        safe_path += '?' + parsed.query

    if is_safe_redirect_url(safe_path):
        return safe_path

    return fallback


def safe_redirect(fallback: str, target=None, code=302):
    """
    Perform a safe HTTP redirect.
    Validates target URL; falls back to fallback if target is untrusted or missing.
    """
    destination = get_safe_redirect_target(target, fallback=fallback)
    return redirect(destination, code=code)


def role_required(*roles):
    """
    Decorator that ensures current_user is authenticated and has one of the required roles.
    Aborts with 403 Forbidden otherwise.
    """
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated or current_user.role not in roles:
                abort(403)
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def vendor_approved_required(f):
    """
    Decorator that ensures current_user is a vendor and is approved (is_vendor_approved == True).
    If not authenticated or not a vendor, aborts 403.
    If authenticated vendor but not approved, flashes warning and redirects to pending-approval page.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != 'vendor':
            abort(403)
        if not getattr(current_user, 'is_vendor_approved', False):
            flash('Your vendor account is pending administrator approval.', 'warning')
            return redirect(url_for('auth.vendor_pending'))
        return f(*args, **kwargs)
    return decorated_function
