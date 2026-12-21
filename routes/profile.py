from urllib.parse import urlsplit
from flask import Blueprint, render_template, redirect, url_for, flash, request, session, current_app
from flask_login import login_required, current_user
from extensions import db
from models import User, validate_password_policy
from utils.email import send_verification_email

profile_bp = Blueprint('profile', __name__, url_prefix='/profile')


@profile_bp.route('/', methods=['GET', 'POST'])
@login_required
def index():
    if request.method == 'POST':
        action = request.form.get('action')
        if action == 'update_profile':
            name = request.form.get('name', '').strip()
            phone = request.form.get('phone', '').strip()
            address = request.form.get('address', '').strip()
            email = request.form.get('email', '').strip().lower()

            if not name or not email:
                flash('Name and email are required.', 'danger')
            elif '@' not in email or '.' not in email or len(email) > 120:
                flash('Please enter a valid email address.', 'danger')
            else:
                existing = User.query.filter_by(email=email).first()
                if existing and existing.id != current_user.id:
                    flash('This email is already used by another account.', 'danger')
                else:
                    # Always save valid name, phone, and address changes independently
                    current_user.name = name
                    current_user.phone = phone
                    current_user.address = address

                    if current_user.role == 'vendor':
                        biz_name = request.form.get('business_name', '').strip()
                        if biz_name:
                            current_user.business_name = biz_name
                        maps_url = request.form.get('maps_url', '').strip()
                        if maps_url:
                            parsed_map = urlsplit(maps_url)
                            if parsed_map.scheme in ('http', 'https') and parsed_map.netloc:
                                current_user.maps_url = maps_url
                            else:
                                flash('Invalid Google Maps link skipped; please use http:// or https://.', 'warning')
                        else:
                            current_user.maps_url = None

                        raw_cats = request.form.getlist('service_categories')
                        parsed_cats = []
                        for entry in raw_cats:
                            for item in str(entry).split(','):
                                cleaned_item = item.strip()
                                if cleaned_item and cleaned_item not in parsed_cats:
                                    parsed_cats.append(cleaned_item)
                        current_user.service_categories = ', '.join(parsed_cats)[:255] if parsed_cats else None
                        current_user.offers_doorstep = request.form.get('offers_doorstep') in ('1', 'true', 'yes', 'on')
                        current_user.accepts_out_of_warranty = request.form.get('accepts_out_of_warranty') in ('1', 'true', 'yes', 'on')

                    db.session.commit()

                    if email != current_user.email:
                        # Email change requested: requires verification token sent to proposed email
                        token = current_user.get_email_change_token(email)
                        verify_url = url_for('profile.verify_email', token=token, _external=True)
                        sent, err = send_verification_email(email, verify_url)
                        if sent:
                            flash(
                                f'Profile details updated. A verification link has been sent to {email}. '
                                'Your email address will not change until you click the verification link.',
                                'info'
                            )
                        else:
                            current_app.logger.warning("Verification email delivery failed for %s: %s", email, err)
                            flash(
                                f'Profile details updated, but email change could not be initiated: unable to dispatch verification email ({err}). '
                                'Your email address was not changed.',
                                'warning'
                            )
                    else:
                        flash('Profile updated.', 'success')

        elif action == 'change_password':
            current_password = request.form.get('current_password', '')
            new_password = request.form.get('new_password', '')
            confirm_password = request.form.get('confirm_password', '')

            if not current_user.check_password(current_password):
                flash('Current password is incorrect.', 'danger')
            else:
                is_valid, err_msg = validate_password_policy(new_password, confirm_password)
                if not is_valid:
                    flash(err_msg, 'danger')
                else:
                    current_user.set_password(new_password)
                    db.session.commit()
                    session['_pw_fingerprint'] = current_user._get_password_fingerprint()
                    flash('Password changed successfully.', 'success')

        return redirect(url_for('profile.index'))

    return render_template('profile/index.html')


@profile_bp.route('/verify-email/<token>')
def verify_email(token):
    """
    Validates email change token and updates account email address upon verification.
    """
    user, new_email, error = User.verify_email_change_token(token)
    if not user:
        if error == 'expired':
            flash('The email verification link has expired. Please submit a new request.', 'warning')
        elif error == 'duplicate':
            flash('This email address is already claimed by another account.', 'danger')
        else:
            flash('The email verification link is invalid or has already been used.', 'danger')
        return redirect(url_for('profile.index') if current_user.is_authenticated else url_for('auth.login'))

    user.email = new_email
    db.session.commit()
    flash(f'Email address successfully verified and updated to {new_email}.', 'success')

    if current_user.is_authenticated and current_user.id == user.id:
        return redirect(url_for('profile.index'))
    return redirect(url_for('auth.login'))
