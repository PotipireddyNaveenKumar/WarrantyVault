from datetime import datetime, date, timezone
from dateutil.relativedelta import relativedelta
from flask_login import UserMixin
from werkzeug.security import generate_password_hash, check_password_hash
from extensions import db


MIN_PASSWORD_LENGTH = 8


def validate_password_policy(password, confirm_password=None):
    """
    Validate password against the centralized security policy.
    Requirements:
    - Minimum 8 characters.
    - If confirm_password is provided, passwords must match.
    - Preserves existing password hashing (never logs or stores plaintext).
    - Does not silently truncate passwords.
    Returns:
    - (True, None) if valid.
    - (False, error_message) if invalid.
    """
    if not password or not isinstance(password, str):
        return False, 'Password is required.'

    if not password.strip():
        return False, 'Password cannot consist only of whitespace.'

    if len(password) < MIN_PASSWORD_LENGTH:
        return False, f'Password must be at least {MIN_PASSWORD_LENGTH} characters long.'

    if confirm_password is not None and password != confirm_password:
        return False, 'Passwords do not match.'

    return True, None


class User(UserMixin, db.Model):
    __tablename__ = 'users'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    phone = db.Column(db.String(20))
    password_hash = db.Column(db.String(256), nullable=False)
    address = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    products = db.relationship('Product', backref='owner', lazy=True, cascade='all, delete-orphan')
    notifications = db.relationship('Notification', backref='user', lazy=True, cascade='all, delete-orphan')

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    @staticmethod
    def validate_password(password, confirm_password=None):
        return validate_password_policy(password, confirm_password)

    def set_password(self, password):
        is_valid, err_msg = validate_password_policy(password)
        if not is_valid:
            raise ValueError(err_msg)
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    @property
    def unread_count(self):
        return Notification.query.filter_by(user_id=self.id, is_read=False).count()

    def _get_password_fingerprint(self):
        import hashlib
        return hashlib.sha256((self.password_hash or '').encode('utf-8')).hexdigest()[:32]

    def get_reset_token(self):
        from flask import current_app
        from itsdangerous import URLSafeTimedSerializer
        salt = current_app.config.get('PASSWORD_RESET_SALT', 'wv-password-reset-salt-v1')
        s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=salt)
        return s.dumps({'user_id': self.id, 'pw_hash': self._get_password_fingerprint()})

    @staticmethod
    def verify_reset_token(token, max_age=None):
        from flask import current_app
        from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
        salt = current_app.config.get('PASSWORD_RESET_SALT', 'wv-password-reset-salt-v1')
        if max_age is None:
            max_age = current_app.config.get('PASSWORD_RESET_MAX_AGE', 1800)
        s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=salt)
        try:
            data = s.loads(token, max_age=max_age)
        except SignatureExpired:
            return None, 'expired'
        except BadSignature:
            return None, 'invalid'
        except Exception:
            return None, 'invalid'

        user_id = data.get('user_id')
        if not user_id:
            return None, 'invalid'

        user = db.session.get(User, user_id)
        if not user or user._get_password_fingerprint() != data.get('pw_hash'):
            return None, 'used_or_invalid'

        return user, None

    def get_email_change_token(self, new_email):
        from flask import current_app
        from itsdangerous import URLSafeTimedSerializer
        salt = current_app.config.get('EMAIL_VERIFICATION_SALT', 'wv-email-verify-salt-v1')
        s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=salt)
        return s.dumps({
            'user_id': self.id,
            'new_email': new_email.strip().lower(),
            'current_email': self.email.strip().lower(),
            'pw_hash': self._get_password_fingerprint()
        })

    @staticmethod
    def verify_email_change_token(token, max_age=None):
        from flask import current_app
        from itsdangerous import URLSafeTimedSerializer, SignatureExpired, BadSignature
        salt = current_app.config.get('EMAIL_VERIFICATION_SALT', 'wv-email-verify-salt-v1')
        if max_age is None:
            max_age = current_app.config.get('EMAIL_VERIFICATION_MAX_AGE', 1800)
        s = URLSafeTimedSerializer(current_app.config['SECRET_KEY'], salt=salt)
        try:
            data = s.loads(token, max_age=max_age)
        except SignatureExpired:
            return None, None, 'expired'
        except (BadSignature, Exception):
            return None, None, 'invalid'

        user_id = data.get('user_id')
        new_email = data.get('new_email')
        current_email = data.get('current_email')
        if not user_id or not new_email or not current_email:
            return None, None, 'invalid'

        user = db.session.get(User, user_id)
        if not user:
            return None, None, 'invalid'

        # Invalidate if current email or password has already changed
        if user.email.strip().lower() != current_email or user._get_password_fingerprint() != data.get('pw_hash'):
            return None, None, 'used_or_invalid'

        # Reject if another user now owns new_email
        existing = User.query.filter_by(email=new_email).first()
        if existing and existing.id != user.id:
            return None, None, 'duplicate'

        return user, new_email, None

    def __repr__(self):
        return f'<User {self.email}>'


class Product(db.Model):
    __tablename__ = 'products'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    product_name = db.Column(db.String(100), nullable=False)
    brand = db.Column(db.String(50), nullable=False)
    category = db.Column(db.String(50), nullable=False)
    model_number = db.Column(db.String(50))
    serial_number = db.Column(db.String(50))
    invoice_number = db.Column(db.String(50))
    purchase_date = db.Column(db.Date, nullable=False)
    warranty_months = db.Column(db.Integer, nullable=False)
    warranty_expiry_date = db.Column(db.Date)
    dealer_name = db.Column(db.String(100))
    dealer_phone = db.Column(db.String(20))
    customer_care = db.Column(db.String(20))
    service_centre = db.Column(db.String(200))
    service_phone = db.Column(db.String(20))
    purchase_price = db.Column(db.Float)
    notes = db.Column(db.Text)
    product_image = db.Column(db.String(255))
    invoice_document = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    service_history = db.relationship('ServiceHistory', backref='product', lazy=True, cascade='all, delete-orphan')
    notifications = db.relationship('Notification', foreign_keys='Notification.product_id', backref='product', lazy=True, cascade='all, delete-orphan')

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def compute_expiry(self):
        if self.purchase_date and self.warranty_months is not None:
            self.warranty_expiry_date = self.purchase_date + relativedelta(months=int(self.warranty_months))

    @property
    def days_remaining(self):
        if self.warranty_expiry_date:
            return (self.warranty_expiry_date - date.today()).days
        return None

    @property
    def service_count(self):
        return len(self.service_history)

    @property
    def warranty_status(self):
        days = self.days_remaining
        if days is None:
            return 'unknown'
        if days < 0:
            return 'expired'
        if days <= 30:
            return 'expiring_soon'
        return 'active'

    @property
    def status_badge(self):
        mapping = {
            'active': ('Active', 'success'),
            'expiring_soon': ('Expiring Soon', 'warning'),
            'expired': ('Expired', 'danger'),
            'unknown': ('Unknown', 'secondary'),
        }
        return mapping.get(self.warranty_status, ('Unknown', 'secondary'))

    def __repr__(self):
        return f'<Product {self.product_name}>'


class ServiceHistory(db.Model):
    __tablename__ = 'service_history'
    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=False)
    service_date = db.Column(db.Date, nullable=False)
    issue = db.Column(db.Text, nullable=False)
    technician = db.Column(db.String(100))
    repair_cost = db.Column(db.Float, default=0.0)
    status = db.Column(db.String(50), default='Completed')
    remarks = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def __repr__(self):
        return f'<ServiceHistory {self.id}>'


class Notification(db.Model):
    __tablename__ = 'notifications'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('products.id'), nullable=True)
    title = db.Column(db.String(200), nullable=False)
    message = db.Column(db.Text, nullable=False)
    notification_type = db.Column(db.String(30), default='info')
    is_read = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    reminder_key = db.Column(db.String(128), unique=True, nullable=True, index=True)

    def __init__(self, **kwargs):
        super().__init__(**kwargs)

    def __repr__(self):
        return f'<Notification {self.title}>'
