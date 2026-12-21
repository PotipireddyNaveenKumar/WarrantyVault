from datetime import date, timedelta
import pytest
from app import create_app
from extensions import db
from models import User, Product, ServiceHistory
from services.ai import check_warranty_anomalies, detect_repeat_failures


@pytest.fixture
def app_ctx():
    app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test-ai-intel-secret-key',
    })
    with app.app_context():
        db.create_all()
        cust = User(name='Customer AI', email='cust.ai@test.com', role='customer')
        cust.set_password('CustomerPass123!')
        vend = User(
            name='Vendor AI',
            email='vend.ai@test.com',
            role='vendor',
            is_vendor_approved=True,
            business_name='AI Care Shop',
        )
        vend.set_password('VendorPass123!')
        db.session.add_all([cust, vend])
        db.session.commit()
        yield app, cust, vend
        db.session.remove()
        db.drop_all()


def test_clean_product_returns_zero_anomalies(app_ctx):
    _, cust, vend = app_ctx
    p = Product(
        user_id=cust.id,
        vendor_id=vend.id,
        product_name='LG Inverter AC',
        brand='LG',
        category='AC',
        serial_number='LG-AC-CLEAN-01',
        purchase_date=date(2026, 1, 10),
        warranty_months=24,
    )
    p.compute_expiry()
    db.session.add(p)
    db.session.commit()

    anomalies = check_warranty_anomalies(p)
    assert anomalies == []
    assert detect_repeat_failures(p.id) == []


def test_expiry_before_purchase_triggers_high_anomaly(app_ctx):
    _, cust, _ = app_ctx
    p = Product(
        user_id=cust.id,
        product_name='Inverted Date Fridge',
        brand='Samsung',
        category='Refrigerator',
        serial_number='SAM-FR-999',
        purchase_date=date(2026, 6, 15),
        warranty_months=12,
        warranty_expiry_date=date(2026, 1, 15),
    )
    db.session.add(p)
    db.session.commit()

    anomalies = check_warranty_anomalies(p)
    codes = {a['code']: a for a in anomalies}
    assert 'EXPIRY_BEFORE_PURCHASE' in codes
    assert codes['EXPIRY_BEFORE_PURCHASE']['severity'] == 'high'
    # Read-only guarantee: dates must not be altered
    db.session.refresh(p)
    assert p.warranty_expiry_date == date(2026, 1, 15)


def test_duplicate_serial_long_duration_and_missing_info(app_ctx):
    _, cust, _ = app_ctx
    p1 = Product(
        user_id=cust.id,
        product_name='Washer One',
        brand='Bosch',
        category='Washing Machine',
        serial_number='BOSCH-DUP-77',
        purchase_date=date(2026, 2, 1),
        warranty_months=24,
    )
    p1.compute_expiry()
    p2 = Product(
        user_id=cust.id,
        product_name='Washer Two',
        brand='Bosch',
        category='Washing Machine',
        serial_number='  bosch-dup-77 ',
        purchase_date=date(2026, 3, 1),
        warranty_months=180,
    )
    p2.compute_expiry()
    p3 = Product(
        user_id=cust.id,
        product_name='No Serial Fan',
        brand='Usha',
        category='Other',
        serial_number='',
        purchase_date=date(2026, 4, 1),
        warranty_months=12,
    )
    p3.compute_expiry()
    db.session.add_all([p1, p2, p3])
    db.session.commit()

    anomalies_p2 = {a['code']: a for a in check_warranty_anomalies(p2)}
    assert 'DUPLICATE_SERIAL' in anomalies_p2
    assert anomalies_p2['DUPLICATE_SERIAL']['severity'] == 'high'
    assert 'LONG_WARRANTY_DURATION' in anomalies_p2
    assert anomalies_p2['LONG_WARRANTY_DURATION']['severity'] == 'medium'

    anomalies_p3 = {a['code']: a for a in check_warranty_anomalies(p3, all_products=[p1, p2, p3])}
    assert 'MISSING_CORE_INFO' in anomalies_p3
    assert anomalies_p3['MISSING_CORE_INFO']['severity'] == 'low'


def test_repeat_failure_detection_and_ui_wiring(app_ctx):
    app, cust, vend = app_ctx
    p_clean = Product(
        user_id=cust.id,
        vendor_id=vend.id,
        product_name='Clean Monitor',
        brand='Dell',
        category='Laptop',
        serial_number='DELL-CLEAN-100',
        purchase_date=date(2026, 1, 5),
        warranty_months=24,
    )
    p_clean.compute_expiry()

    p_faulty = Product(
        user_id=cust.id,
        vendor_id=vend.id,
        product_name='Faulty Split AC',
        brand='Daikin',
        category='AC',
        serial_number='DAIKIN-FLT-200',
        purchase_date=date(2026, 1, 5),
        warranty_months=24,
        warranty_expiry_date=date(2025, 12, 1),  # Also triggers EXPIRY_BEFORE_PURCHASE
    )
    db.session.add_all([p_clean, p_faulty])
    db.session.commit()

    # Add 2 matching complaint_category records ("Cooling") and 2 matching empty-category issues
    s1 = ServiceHistory(
        product_id=p_faulty.id,
        vendor_id=vend.id,
        service_date=date(2026, 3, 1),
        complaint_category='Cooling',
        issue='Low cooling in living room',
        status='Completed',
    )
    s2 = ServiceHistory(
        product_id=p_faulty.id,
        vendor_id=vend.id,
        service_date=date(2026, 5, 10),
        complaint_category=' cooling ',
        issue='Compressor not cooling again',
        status='Completed',
    )
    s3 = ServiceHistory(
        product_id=p_faulty.id,
        vendor_id=vend.id,
        service_date=date(2026, 6, 1),
        complaint_category=None,
        issue='Water leakage from indoor unit',
        status='Completed',
    )
    s4 = ServiceHistory(
        product_id=p_faulty.id,
        vendor_id=vend.id,
        service_date=date(2026, 7, 1),
        complaint_category='',
        issue='water leakage from indoor unit',
        status='Pending',
    )
    db.session.add_all([s1, s2, s3, s4])
    db.session.commit()

    repeats = detect_repeat_failures(p_faulty.id)
    assert len(repeats) == 2
    assert any(r['count'] == 2 and 'Cooling' in r['message'] for r in repeats)

    client = app.test_client()

    # 1. Customer view: clean product has NO alert cards; faulty product shows both cards
    client.post('/login', data={'email': 'cust.ai@test.com', 'password': 'CustomerPass123!'}, follow_redirects=True)
    res_clean = client.get(f'/products/{p_clean.id}')
    assert res_clean.status_code == 200
    clean_html = res_clean.get_data(as_text=True)
    assert 'Warranty Anomaly Detected' not in clean_html
    assert 'Repeat Failure Alert' not in clean_html

    res_faulty = client.get(f'/products/{p_faulty.id}')
    assert res_faulty.status_code == 200
    faulty_html = res_faulty.get_data(as_text=True)
    assert 'Warranty Anomaly Detected' in faulty_html
    assert 'Repeat Failure Alert' in faulty_html
    assert 'Repeated issue detected: Cooling (2 occurrences)' in faulty_html

    # 2. Vendor dashboard shows compact badges only on faulty product
    client.post('/logout')
    client.post('/login', data={'email': 'vend.ai@test.com', 'password': 'VendorPass123!'}, follow_redirects=True)
    res_vd = client.get('/vendor/dashboard')
    assert res_vd.status_code == 200
    vd_html = res_vd.get_data(as_text=True)
    assert '1 Anomaly' in vd_html
    assert '2 Repeat Failure' in vd_html
