from flask import Blueprint, render_template, redirect, url_for, flash, request, current_app, session
from flask_login import login_user, logout_user, login_required, current_user
from urllib.parse import urlsplit, urljoin
import click
from extensions import db, limiter
from models import User, Notification, validate_password_policy
from utils.email import send_password_reset_email

auth_bp = Blueprint('auth', __name__)


from utils.security import is_safe_redirect_url, get_safe_redirect_target, safe_redirect


def add_notification(user_id, title, message, ntype='info'):
    notification = Notification(
        user_id=user_id,
        title=title,
        message=message,
        notification_type=ntype,
    )
    db.session.add(notification)
    db.session.commit()


@auth_bp.route('/')
def home():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))
    return render_template('home.html')


@auth_bp.route('/register', methods=['GET', 'POST'])
def register():
    if current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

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
                user = User(name=name, email=email, phone=phone)
                user.set_password(password)
                db.session.add(user)
                db.session.commit()
                add_notification(user.id, 'Welcome to WarrantyVault', 'Your account is ready. Add your first product now!', 'success')
                flash('Account created. Please log in.', 'success')
                return redirect(url_for('auth.login'))

    return render_template('auth/register.html')


@auth_bp.route('/login', methods=['GET', 'POST'])
@limiter.limit(lambda: current_app.config.get('RATELIMIT_LOGIN', '5/minute;20/hour'), methods=['POST'])
def login():
    if request.method == 'GET' and current_user.is_authenticated:
        return redirect(url_for('dashboard.index'))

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
            return safe_redirect(url_for('dashboard.index'), next_page)
        flash('Invalid email or password.', 'danger')

    return render_template('auth/login.html')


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
