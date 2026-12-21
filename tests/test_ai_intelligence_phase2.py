from datetime import date
import pytest
from app import create_app
from extensions import db
from models import User, Product, ServiceHistory
from services.ai import classify_complaint


def test_cooling_complaint_classification():
    res = classify_complaint('Refrigerator not cooling', product_category='Refrigerator', under_warranty=True, repeat_count=0)
    assert res['category'] == 'Cooling'
    assert res['priority'] in ('High', 'Normal')
    assert res['safety_flag'] is False
    assert res['safety_warning'] is None
    assert 'cooling' in res['keywords'] or 'not cooling' in res['keywords']
    assert res['suggested_team']


def test_safety_override_forces_critical_and_warning():
    res = classify_complaint('Electrical burning smell from AC', product_category='AC', under_warranty=False, repeat_count=0)
    assert res['safety_flag'] is True
    assert res['priority'] == 'Critical'
    assert 'unplug' in res['safety_warning'].lower()
    assert res['category'] == 'Power / Electrical'

    for hazard in ('smoke coming out', 'spark inside plug', 'gas leak detected', 'short circuit', 'overheating'):
        r = classify_complaint(hazard)
        assert r['safety_flag'] is True
        assert r['priority'] == 'Critical'
        assert r['safety_warning'] is not None


def test_minor_cosmetic_complaint_gets_low_priority():
    res = classify_complaint('Minor cosmetic scratch on outer body', product_category='Other', under_warranty=True, repeat_count=0)
    assert res['priority'] == 'Low'
    assert res['safety_flag'] is False
    assert res['safety_warning'] is None


def test_repeat_failures_escalate_priority():
    base_res = classify_complaint('Door handle feels loose', repeat_count=0)
    assert base_res['priority'] == 'Normal'

    escalated_res = classify_complaint('Door handle feels loose', repeat_count=2)
    assert escalated_res['priority'] == 'High'

    low_base = classify_complaint('Minor cosmetic scratch', repeat_count=0)
    assert low_base['priority'] == 'Low'
    low_escalated = classify_complaint('Minor cosmetic scratch', repeat_count=2)
    assert low_escalated['priority'] == 'Normal'


def test_phase2_badges_and_safety_warning_render_in_ui():
    app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test-phase2-ui-secret',
    })
    with app.app_context():
        db.create_all()
        cust = User(name='Customer P2', email='cust.p2@test.com', role='customer')
        cust.set_password('CustomerPass123!')
        vend = User(
            name='Vendor P2',
            email='vend.p2@test.com',
            role='vendor',
            is_vendor_approved=True,
            business_name='P2 Electronics',
        )
        vend.set_password('VendorPass123!')
        db.session.add_all([cust, vend])
        db.session.commit()

        prod = Product(
            user_id=cust.id,
            vendor_id=vend.id,
            product_name='Split AC Unit',
            brand='Voltas',
            category='AC',
            serial_number='VOL-P2-555',
            purchase_date=date(2026, 1, 10),
            warranty_months=24,
        )
        prod.compute_expiry()
        db.session.add(prod)
        db.session.commit()

        svc1 = ServiceHistory(
            product_id=prod.id,
            vendor_id=vend.id,
            service_date=date(2026, 4, 1),
            issue='Electrical burning smell from AC',
            service_type='doorstep',
            status='Pending',
        )
        svc2 = ServiceHistory(
            product_id=prod.id,
            vendor_id=vend.id,
            service_date=date(2026, 4, 2),
            issue='Minor cosmetic scratch on remote',
            service_type='in_shop',
            status='Pending',
        )
        db.session.add_all([svc1, svc2])
        db.session.commit()

        client = app.test_client()

        # Customer product detail & service history pages show badges & safety warning
        client.post('/login', data={'email': 'cust.p2@test.com', 'password': 'CustomerPass123!'}, follow_redirects=True)
        for path in (f'/products/{prod.id}', f'/service/{prod.id}'):
            resp = client.get(path)
            assert resp.status_code == 200
            html = resp.get_data(as_text=True)
            assert 'Power / Electrical' in html
            assert 'Priority: Critical' in html
            assert 'Priority: Low' in html
            assert 'Safety hazard detected.' in html

        # Vendor dashboard shows Category, Critical/Low priority badges, and safety warning
        client.post('/logout')
        client.post('/login', data={'email': 'vend.p2@test.com', 'password': 'VendorPass123!'}, follow_redirects=True)
        v_resp = client.get('/vendor/dashboard')
        assert v_resp.status_code == 200
        v_html = v_resp.get_data(as_text=True)
        assert 'Power / Electrical' in v_html
        assert 'Critical' in v_html
        assert 'Low' in v_html
        assert 'Safety hazard detected.' in v_html

        db.session.remove()
        db.drop_all()
