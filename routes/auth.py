import math
from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app, session
from flask_login import login_user, logout_user, login_required, current_user
from urllib.parse import urlsplit, urljoin
import secrets
from datetime import datetime, timezone, timedelta
import click
from extensions import db, limiter
from models import User, Notification, EmailOTP, validate_password_policy
from utils.email import send_password_reset_email, send_email

auth_bp = Blueprint('auth', __name__)

from utils.security import is_safe_redirect_url, get_safe_redirect_target, safe_redirect, role_required, vendor_approved_required


def add_notification(user_id, title, message, ntype='info'):
    notification = Notification(
        user_id=user_id,
        title=title,
        message=message,
        notification_type=ntype,
    )
    db.session.add(notification)
    db.session.commit()


def get_post_login_redirect(user):
    """Determine post-login redirect destination based on user role and approval status."""
    if user.role == 'admin':
        return url_for('admin.dashboard')
    if user.role == 'vendor':
        if not user.is_vendor_approved:
            return url_for('auth.vendor_pending')
        return url_for('vendor.dashboard')
    return url_for('dashboard.index')


@auth_bp.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(get_post_login_redirect(current_user))
    return render_template('home.html')


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(get_post_login_redirect(current_user))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        email = request.form.get('email', '').strip().lower()
        phone = request.form.get('phone', '').strip()
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        if not all([name, email, password, confirm]):
            flash('Please fill in all required fields.', 'danger')
        else:
            is_valid, err_msg = validate_password_policy(password, confirm)
            if not is_valid:
                flash(err_msg, 'danger')
            elif User.query.filter_by(email=email).first():
                flash('This email is already registered.', 'danger')
            else:
                user = User(name=name, email=email, phone=phone, role='customer')
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                add_notification(user.id, 'Welcome to WarrantyVault', 'Your account is ready. Add your first product now!', 'success')
                flash('Account created. Please log in.', 'success')
                return redirect(url_for('auth.login'))

    return render_template('auth/register.html')


@auth_bp.route('/register/vendor', methods=['GET', 'POST'])
def register_vendor():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        business_name = request.form.get('business_name', '').strip()
        email = request.form.get('email', '').strip().lower()
        phone = request.form.get('phone', '').strip()
        address = request.form.get('address', '').strip()
        maps_url = request.form.get('maps_url', '').strip()
        raw_lat = request.form.get('latitude', '').strip()
        raw_lng = request.form.get('longitude', '').strip()
        raw_cats = request.form.getlist('service_categories')
        parsed_cats = []
        for entry in raw_cats:
            for item in str(entry).split(','):
                cleaned_item = item.strip()
                if cleaned_item and cleaned_item not in parsed_cats:
                    parsed_cats.append(cleaned_item)
        service_categories = ', '.join(parsed_cats)[:255] if parsed_cats else None
        offers_doorstep = request.form.get('offers_doorstep') in ('1', 'true', 'yes', 'on')
        accepts_out_of_warranty = request.form.get('accepts_out_of_warranty') in ('1', 'true', 'yes', 'on')
        password = request.form.get('password', '')
        confirm = request.form.get('confirm_password', '')

        maps_valid = True
        if maps_url:
            parsed_map = urlsplit(maps_url)
            if parsed_map.scheme not in ('http', 'https') or not parsed_map.netloc:
                maps_valid = False

        coords_valid = True
        lat_val = None
        lng_val = None
        if raw_lat or raw_lng:
            try:
                lat_val = float(raw_lat)
                lng_val = float(raw_lng)
                if not (math.isfinite(lat_val) and math.isfinite(lng_val) and -90.0 <= lat_val <= 90.0 and -180.0 <= lng_val <= 180.0):
                    coords_valid = False
            except (ValueError, TypeError):
                coords_valid = False

        if not all([name, business_name, email, address, password, confirm]):
            flash('Please fill in all required fields including Business Name and Shop Address.', 'danger')
        elif not maps_valid:
            flash('Please enter a valid http:// or https:// Google Maps link.', 'danger')
        elif not coords_valid:
            flash('Invalid map pin coordinates provided.', 'danger')
        else:
            is_valid, err_msg = validate_password_policy(password, confirm)
            if not is_valid:
                flash(err_msg, 'danger')
            elif User.query.filter_by(email=email).first():
                flash('This email is already registered.', 'danger')
            else:
                user = User(
                    name=name,
                    email=email,
                    phone=phone,
                    address=address,
                    maps_url=maps_url or None,
                    latitude=lat_val,
                    longitude=lng_val,
                    service_categories=service_categories,
                    offers_doorstep=offers_doorstep,
                    accepts_out_of_warranty=accepts_out_of_warranty,
                    role='vendor',
                    business_name=business_name,
                    is_vendor_approved=False
                )
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                flash('Vendor registration submitted! Your account is pending administrator approval.', 'success')
                return redirect(url_for('auth.login'))

    return render_template('auth/register_vendor.html')


@auth_bp.route('/vendor/pending')
@login_required
def vendor_pending():
    if current_user.role != 'vendor':
        return redirect(get_post_login_redirect(current_user))
    if current_user.is_vendor_approved:
        return redirect(url_for('vendor.dashboard'))
    return render_template('auth/vendor_pending.html')


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_LOGIN', '5/minute;20/hour'), methods=['POST'])
def login():
    if request.method == 'GET' and current_user.is_authenticated:
        return redirect(get_post_login_redirect(current_user))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        password = request.form.get('password', '')
        remember = 'remember' in request.form

        user = User.query.filter_by(email=email).first()
        if user and user.check_password(password):
            if current_user.is_authenticated:
                logout_user()
            session.clear()
            login_user(user, remember=remember)
            session['_pw_fingerprint'] = user._get_password_fingerprint()
            flash(f'Welcome back, {user.name}!', 'success')
            next_page = request.args.get('next') or request.form.get('next')
            fallback = get_post_login_redirect(user)
            return safe_redirect(fallback, next_page)
        flash('Invalid email or password.', 'danger')

    return render_template('auth/login.html')


@auth_bp.route('/login/otp', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_LOGIN', '5/minute;20/hour'), methods=['POST'])
def login_otp_request():
    if current_user.is_authenticated:
        return redirect(get_post_login_redirect(current_user))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if not email:
            flash('Please enter your email address.', 'danger')
        else:
            user = User.query.filter_by(email=email).first()
            if not user:
                flash('If an account exists with this email, an OTP has been dispatched.', 'info')
                return redirect(url_for('auth.login_otp_verify', email=email))

            # Generate 6-digit cryptographically random OTP via secrets.randbelow
            raw_otp = f"{secrets.randbelow(1000000):06d}"
            expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)

            # Invalidate previous unused OTPs for this email
            EmailOTP.query.filter_by(email=email, is_used=False).update({'is_used': True})

            otp_record = EmailOTP(
                email=email,
                expires_at=expires_at,
                attempts=0,
                is_used=False
            )
            otp_record.set_otp(raw_otp)
            db.session.add(otp_record)
            db.session.commit()

            # Dev expo fallback: Log OTP clearly to Flask terminal
            current_app.logger.info("==================================================")
            current_app.logger.info("EXPO DEMO EMAIL OTP for %s: %s", email, raw_otp)
            current_app.logger.info("==================================================")
            print(f"\n[EXPO OTP] Email: {email} | OTP: {raw_otp}\n", flush=True)

            # Attempt sending via SMTP if configured
            try:
                subject = "Your WarrantyVault Login OTP"
                body = f"Your one-time password (OTP) for WarrantyVault is: {raw_otp}\nIt expires in 5 minutes."
                send_email(email, subject, body)
            except Exception as e:
                current_app.logger.info("SMTP email delivery skipped/failed, using terminal log OTP: %s", e)

            flash('OTP has been generated. Check your email or Flask terminal console.', 'success')
            return redirect(url_for('auth.login_otp_verify', email=email))

    return render_template('auth/login_otp_request.html')


@auth_bp.route('/login/otp/verify', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_LOGIN', '5/minute;20/hour'), methods=['POST'])
def login_otp_verify():
    if current_user.is_authenticated:
        return redirect(get_post_login_redirect(current_user))

    email = request.args.get('email', '') or request.form.get('email', '')
    email = email.strip().lower()

    if request.method == 'POST':
        otp_code = request.form.get('otp', '').strip()
        if not email or not otp_code:
            flash('Email and OTP code are required.', 'danger')
            return render_template('auth/login_otp_verify.html', email=email)

        otp_record = EmailOTP.query.filter_by(email=email, is_used=False).order_by(EmailOTP.created_at.desc()).first()

        now_utc = datetime.now(timezone.utc)
        # Ensure timezone-aware comparison
        exp = otp_record.expires_at if otp_record else None
        if exp and exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)

        if not otp_record or exp < now_utc:
            flash('OTP has expired or is invalid. Please request a new one.', 'danger')
            return redirect(url_for('auth.login_otp_request'))

        # Check max attempts (5)
        if otp_record.attempts >= 5:
            otp_record.is_used = True
            db.session.commit()
            flash('Maximum verification attempts exceeded. Please request a new OTP.', 'danger')
            return redirect(url_for('auth.login_otp_request'))

        # Increment attempts
        otp_record.attempts += 1
        db.session.commit()

        # Constant-time hash check
        if otp_record.check_otp(otp_code):
            # Mark single-use as used
            otp_record.is_used = True
            db.session.commit()

            user = User.query.filter_by(email=email).first()
            if not user:
                flash('User account not found.', 'danger')
                return redirect(url_for('auth.login'))

            if current_user.is_authenticated:
                logout_user()
            session.clear()
            login_user(user)
            session['_pw_fingerprint'] = user._get_password_fingerprint()
            flash(f'Successfully logged in via Email OTP, {user.name}!', 'success')
            fallback = get_post_login_redirect(user)
            return redirect(fallback)
        else:
            remaining = 5 - otp_record.attempts
            flash(f'Invalid OTP code. {remaining} attempt(s) remaining.', 'danger')

    return render_template('auth/login_otp_verify.html', email=email)


@auth_bp.route('/logout', methods=['POST'])
@login_required
def logout():
    logout_user()
    session.clear()
    flash('You have been logged out.', 'info')
    return redirect(url_for('auth.login'))


@auth_bp.route('/forgot-password', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_FORGOT_PASSWORD', '3/minute;10/hour'), methods=['POST'])
def forgot_password():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

    if request.method == 'POST':
        email = request.form.get('email', '').strip().lower()
        if email:
            user = User.query.filter_by(email=email).first()
            if user:
                token = user.get_reset_token()
                reset_url = url_for('auth.reset_password', token=token, _external=True)
                success, err = send_password_reset_email(user.email, reset_url)
                if not success:
                    current_app.logger.warning("Password reset email delivery failed for %s: %s", user.email, err)

        # Generic response to prevent account enumeration
        flash('If an account with that email exists and password recovery services are enabled, instructions will be processed.', 'info')
        return redirect(url_for('auth.login'))

    return render_template('auth/forgot_password.html')


@auth_bp.route('/reset-password/<token>', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_RESET_PASSWORD', '5/minute;20/hour'))
def reset_password(token):
    if current_user.is_authenticated:
        logout_user()
        session.clear()

    user, error = User.verify_reset_token(token)
    if not user:
        if error == 'expired':
            flash('The password reset link has expired. Please request a new one.', 'warning')
        else:
            flash('The password reset link is invalid or has already been used.', 'danger')
        return redirect(url_for('auth.forgot_password'))

    if request.method == 'POST':
        new_password = request.form.get('new_password', '')
        confirm = request.form.get('confirm_password', '')

        if not new_password or not confirm:
            flash('Please fill in both password fields.', 'danger')
        else:
            is_valid, err_msg = validate_password_policy(new_password, confirm)
            if not is_valid:
                flash(err_msg, 'danger')
            else:
                user.set_password(new_password)
                db.session.commit()
                session.clear()
                flash('Your password has been reset successfully. Please log in.', 'success')
                return redirect(url_for('auth.login'))

    return render_template('auth/reset_password.html', token=token)


@auth_bp.cli.command('generate-reset-link')
@click.argument('email')
def generate_reset_link_command(email):
    """Generate a password reset link for local development/testing."""
    email = email.strip().lower()
    user = User.query.filter_by(email=email).first()
    if not user:
        click.echo(f"Error: User with email '{email}' not found.")
        return
    token = user.get_reset_token()
    click.echo(f"Password reset token for {email}: {token}")
    click.echo(f"Reset URL path: /reset-password/{token}")
