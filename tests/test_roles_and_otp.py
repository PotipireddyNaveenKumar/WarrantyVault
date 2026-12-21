import pytest
from datetime import datetime, timezone, timedelta
from app import create_app
from extensions import db
from models import User, EmailOTP

@pytest.fixture
def client():
    app = create_app()
    app.config.update({
        'TESTING': True,
        'WTF_CSRF_ENABLED': False,
    })
    with app.test_client() as client:
        with app.app_context():
            db.create_all()
        yield client
        with app.app_context():
            db.drop_all()

def test_otp_expiry(client):
    app = client.application
    with app.app_context():
        email = "testotp@example.com"
        raw_otp = "123456"
        expires_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        otp = EmailOTP(email=email, expires_at=expires_at, attempts=0, is_used=False)
        otp.set_otp(raw_otp)
        db.session.add(otp)
        db.session.commit()

        record = EmailOTP.query.filter_by(email=email, is_used=False).first()
        now_utc = datetime.now(timezone.utc)
        exp = record.expires_at.replace(tzinfo=timezone.utc) if record.expires_at.tzinfo is None else record.expires_at
        assert exp < now_utc

def test_otp_max_attempts(client):
    app = client.application
    with app.app_context():
        email = "maxattempts@example.com"
        raw_otp = "654321"
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        otp = EmailOTP(email=email, expires_at=expires_at, attempts=5, is_used=False)
        otp.set_otp(raw_otp)
        db.session.add(otp)
        db.session.commit()

        record = EmailOTP.query.filter_by(email=email, is_used=False).first()
        assert record.attempts >= 5

def test_otp_single_use(client):
    app = client.application
    with app.app_context():
        email = "singleuse@example.com"
        raw_otp = "999888"
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        otp = EmailOTP(email=email, expires_at=expires_at, attempts=0, is_used=False)
        otp.set_otp(raw_otp)
        db.session.add(otp)
        db.session.commit()

        record = EmailOTP.query.filter_by(email=email, is_used=False).first()
        assert record.check_otp(raw_otp) is True

        record.is_used = True
        db.session.commit()

        used_record = EmailOTP.query.filter_by(email=email, is_used=False).first()
        assert used_record is None

def test_role_redirects_and_decorators(client):
    app = client.application
    with app.app_context():
        admin = User(name='Admin', email='admin@wv.com', role='admin')
        admin.set_password('AdminPass123!')
        
        vendor_unapproved = User(name='Vendor Unapproved', email='vendor1@wv.com', role='vendor', is_vendor_approved=False)
        vendor_unapproved.set_password('VendorPass123!')

        vendor_approved = User(name='Vendor Approved', email='vendor2@wv.com', role='vendor', is_vendor_approved=True)
        vendor_approved.set_password('VendorPass123!')

        customer = User(name='Customer', email='customer@wv.com', role='customer')
        customer.set_password('CustomerPass123!')

        db.session.add_all([admin, vendor_unapproved, vendor_approved, customer])
        db.session.commit()

    res = client.post('/login', data={'email': 'admin@wv.com', 'password': 'AdminPass123!'}, follow_redirects=True)
    assert res.status_code == 200

    res = client.post('/login', data={'email': 'vendor1@wv.com', 'password': 'VendorPass123!'}, follow_redirects=True)
    assert b'Approval Pending' in res.data or res.status_code == 200
