from datetime import date
import pytest
from app import create_app
from extensions import db
from models import User, Product, ServiceHistory, VendorReview
from services.ai import compute_vendor_performance


@pytest.fixture
def bi_env():
    app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test-phase3-bi-secret',
    })
    with app.app_context():
        db.create_all()
        admin = User(name='Admin BI', email='admin.bi@test.com', role='admin', is_vendor_approved=True)
        admin.set_password('AdminPass123!')
        cust = User(name='Cust BI', email='cust.bi@test.com', role='customer')
        cust.set_password('CustomerPass123!')
        vend_a = User(
            name='Vendor A',
            email='vend_a@test.com',
            role='vendor',
            is_vendor_approved=True,
            business_name='Alpha Care Center',
        )
        vend_a.set_password('VendorPass123!')
        vend_b = User(
            name='Vendor B',
            email='vend_b@test.com',
            role='vendor',
            is_vendor_approved=True,
            business_name='Beta Repairs',
        )
        vend_b.set_password('VendorPass123!')
        db.session.add_all([admin, cust, vend_a, vend_b])
        db.session.commit()
        yield app, admin, cust, vend_a, vend_b
        db.session.remove()
        db.drop_all()


def test_zero_record_vendor_returns_insufficient_data(bi_env):
    _, _, _, vend_a, _ = bi_env
    perf = compute_vendor_performance(vend_a.id)
    assert perf['score'] is None
    assert perf['sample_size'] == 0
    assert perf['review_count'] == 0
    assert perf['avg_rating'] is None
    assert perf['label'] == 'Insufficient Data'


def test_completed_services_and_high_ratings_yield_excellent_score(bi_env):
    app, _, cust, vend_a, vend_b = bi_env
    p1 = Product(
        user_id=cust.id,
        vendor_id=vend_a.id,
        product_name='Samsung Refrigerator',
        brand='Samsung',
        category='Refrigerator',
        serial_number='SAM-BI-01',
        purchase_date=date(2026, 1, 10),
        warranty_months=24,
    )
    p1.compute_expiry()
    # Unrelated Vendor B product with bad service should not affect Vendor A
    p_other = Product(
        user_id=cust.id,
        vendor_id=vend_b.id,
        product_name='Beta Washer',
        brand='LG',
        category='Washing Machine',
        serial_number='LG-BI-99',
        purchase_date=date(2026, 1, 10),
        warranty_months=12,
    )
    p_other.compute_expiry()
    db.session.add_all([p1, p_other])
    db.session.commit()

    s1 = ServiceHistory(
        product_id=p1.id,
        vendor_id=vend_a.id,
        service_date=date(2026, 3, 1),
        complaint_category='Cooling',
        issue='Routine inspection',
        status='Completed',
    )
    r1 = VendorReview(vendor_id=vend_a.id, customer_id=cust.id, service_id=None, rating=5, comment='Excellent service')

    # Vendor B bad service
    sb1 = ServiceHistory(
        product_id=p_other.id,
        vendor_id=vend_b.id,
        service_date=date(2026, 3, 5),
        complaint_category='Leak',
        issue='Water leak',
        status='Pending',
    )
    db.session.add_all([s1, r1, sb1])
    db.session.commit()

    perf_a = compute_vendor_performance(vend_a.id)
    assert perf_a['score'] == 100.0
    assert perf_a['sample_size'] == 1
    assert perf_a['review_count'] == 1
    assert perf_a['avg_rating'] == 5.0
    assert perf_a['completion_rate'] == 100.0
    assert perf_a['repeat_complaint_rate'] == 0.0
    assert perf_a['label'] == 'Excellent'

    # Check UI wiring on Vendor Dashboard and Admin Dashboard
    client = app.test_client()
    client.post('/login', data={'email': 'vend_a@test.com', 'password': 'VendorPass123!'}, follow_redirects=True)
    v_html = client.get('/vendor/dashboard').get_data(as_text=True)
    assert 'Performance Score' in v_html
    assert '100.0/100' in v_html
    assert 'Excellent' in v_html
    assert 'Based on 1 service record' in v_html

    client.post('/logout')
    client.post('/login', data={'email': 'admin.bi@test.com', 'password': 'AdminPass123!'}, follow_redirects=True)
    a_html = client.get('/admin/dashboard').get_data(as_text=True)
    assert 'Performance Score' in a_html
    assert '100.0/100' in a_html
    assert '1 record' in a_html


def test_repeat_failures_and_unreviewed_weight_redistribution_reduce_score(bi_env):
    _, _, cust, vend_a, _ = bi_env
    p1 = Product(
        user_id=cust.id,
        vendor_id=vend_a.id,
        product_name='Split AC',
        brand='Daikin',
        category='AC',
        serial_number='DAI-BI-01',
        purchase_date=date(2026, 1, 10),
        warranty_months=24,
    )
    p1.compute_expiry()
    db.session.add(p1)
    db.session.commit()

    # 1 completed, 1 pending, both same complaint_category -> 50% completion, 100% repeat complaint rate, 0 reviews
    s1 = ServiceHistory(
        product_id=p1.id,
        vendor_id=vend_a.id,
        service_date=date(2026, 2, 1),
        complaint_category='Cooling',
        issue='Low cooling',
        status='Completed',
    )
    s2 = ServiceHistory(
        product_id=p1.id,
        vendor_id=vend_a.id,
        service_date=date(2026, 3, 1),
        complaint_category='Cooling',
        issue='Low cooling again',
        status='Pending',
    )
    db.session.add_all([s1, s2])
    db.session.commit()

    perf = compute_vendor_performance(vend_a.id)
    assert perf['sample_size'] == 2
    assert perf['review_count'] == 0
    assert perf['completion_rate'] == 50.0
    assert perf['repeat_complaint_rate'] == 100.0
    # Redistributed score: (35/60)*50 + (25/60)*0 = 29.2
    assert perf['score'] == 29.2
    assert perf['label'] == 'Needs Attention'
