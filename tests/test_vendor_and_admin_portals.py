import io
import os
import tempfile
import shutil
import pytest
from datetime import date
from app import create_app
from extensions import db
from models import User, Product, ServiceHistory, Notification, VendorReview

@pytest.fixture
def client():
    upload_tmp = tempfile.mkdtemp()
    app = create_app({
        'TESTING': True,
        'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
        'WTF_CSRF_ENABLED': False,
        'SECRET_KEY': 'test-secret-key',
        'UPLOAD_FOLDER': upload_tmp,
    })

    with app.app_context():
        db.create_all()

        # Create test users
        admin = User(name='Admin User', email='admin@test.com', role='admin', is_vendor_approved=True, business_name='Admin HQ')
        admin.set_password('AdminPass123!')
        db.session.add(admin)

        vendor_approved = User(name='Approved Vendor', email='vendor.app@test.com', role='vendor', is_vendor_approved=True, business_name='Apex Vendor Ltd')
        vendor_approved.set_password('VendorPass123!')
        db.session.add(vendor_approved)

        vendor_pending = User(name='Pending Vendor', email='vendor.pen@test.com', role='vendor', is_vendor_approved=False, business_name='Nova Vendor Inc')
        vendor_pending.set_password('VendorPass123!')
        db.session.add(vendor_pending)

        customer = User(name='Customer User', email='cust@test.com', role='customer')
        customer.set_password('CustomerPass123!')
        db.session.add(customer)
        db.session.commit()

        # Create product registered by approved vendor
        prod = Product(
            user_id=customer.id,
            vendor_id=vendor_approved.id,
            product_name='Test Smartphone',
            brand='Apex',
            category='Electronics',
            serial_number='SN123456',
            purchase_date=date(2026, 1, 1),
            warranty_months=12
        )
        prod.compute_expiry()
        db.session.add(prod)
        db.session.commit()

        yield app.test_client()
        db.drop_all()
    shutil.rmtree(upload_tmp, ignore_errors=True)


def login_helper(client, email, password):
    return client.post('/login', data={'email': email, 'password': password}, follow_redirects=True)


def test_admin_dashboard_and_approval(client):
    # Test login as admin
    res = login_helper(client, 'admin@test.com', 'AdminPass123!')
    assert res.status_code == 200

    # Access admin dashboard
    res = client.get('/admin/dashboard')
    assert res.status_code == 200
    assert b'Platform Administration' in res.data
    assert b'Nova Vendor Inc' in res.data

    # Approve pending vendor
    pending_vendor = User.query.filter_by(email='vendor.pen@test.com').first()
    res = client.post(f'/admin/vendor/{pending_vendor.id}/approve', follow_redirects=True)
    assert res.status_code == 200
    assert pending_vendor.is_vendor_approved is True


def test_vendor_isolation_and_workflow(client):
    # Test pending vendor cannot access dashboard
    login_helper(client, 'vendor.pen@test.com', 'VendorPass123!')
    res = client.get('/vendor/dashboard', follow_redirects=True)
    assert res.status_code == 200
    assert b'Approval Pending' in res.data

    # Logout and login as approved vendor
    client.get('/logout')
    login_helper(client, 'vendor.app@test.com', 'VendorPass123!')

    res = client.get('/vendor/dashboard')
    assert res.status_code == 200
    assert b'Apex Vendor Ltd' in res.data
    assert b'Test Smartphone' in res.data

    # Test vendor data isolation: cannot view products belonging to other vendors if scoped or verify service logging
    prod = Product.query.first()
    res = client.post(f'/vendor/service/log', data={
        'product_id': prod.id,
        'service_date': '2026-06-01',
        'issue': 'Battery degradation',
        'complaint_category': 'Battery',
        'diagnosis': 'Cell worn out',
        'spare_parts': 'Li-ion battery pack',
        'repair_cost': '45.00',
        'status': 'Completed'
    }, follow_redirects=True)
    assert res.status_code == 200
    assert b'Service record logged successfully!' in res.data

    # Verify service history fields are correctly recorded
    service_rec = ServiceHistory.query.first()
    assert service_rec.complaint_category == 'Battery'
    assert service_rec.diagnosis == 'Cell worn out'
    assert service_rec.spare_parts == 'Li-ion battery pack'


def test_register_pages_and_vendor_location_registration(client):
    # Customer register page links to vendor registration
    res_reg = client.get('/register')
    assert res_reg.status_code == 200
    assert b'Register as a Vendor' in res_reg.data
    assert b'/register/vendor' in res_reg.data

    # Vendor register page includes Shop Address, Google Maps Link, and Leaflet Map Picker fields
    res_vreg = client.get('/register/vendor')
    assert res_vreg.status_code == 200
    assert b'name="address"' in res_vreg.data
    assert b'name="maps_url"' in res_vreg.data
    assert b'id="vendorMapPicker"' in res_vreg.data
    assert b'name="latitude"' in res_vreg.data
    assert b'name="longitude"' in res_vreg.data

    # Reject missing shop address
    res_missing = client.post('/register/vendor', data={
        'name': 'Shop Owner',
        'business_name': 'Guntur Repair Hub',
        'email': 'shop@test.com',
        'phone': '+91 98480 11111',
        'address': '',
        'password': 'ValidPassword1!',
        'confirm_password': 'ValidPassword1!',
    })
    assert res_missing.status_code == 200
    assert User.query.filter_by(email='shop@test.com').first() is None

    # Reject dangerous javascript: maps_url
    res_bad_map = client.post('/register/vendor', data={
        'name': 'Shop Owner',
        'business_name': 'Guntur Repair Hub',
        'email': 'shop@test.com',
        'phone': '+91 98480 11111',
        'address': 'Main Road, Guntur, AP',
        'maps_url': 'javascript:alert(1)',
        'password': 'ValidPassword1!',
        'confirm_password': 'ValidPassword1!',
    })
    assert res_bad_map.status_code == 200
    assert User.query.filter_by(email='shop@test.com').first() is None

    # Reject out-of-range coordinates
    res_bad_coords = client.post('/register/vendor', data={
        'name': 'Shop Owner',
        'business_name': 'Guntur Repair Hub',
        'email': 'shop@test.com',
        'phone': '+91 98480 11111',
        'address': 'Main Road, Guntur, AP',
        'latitude': '999.0',
        'longitude': '80.4365',
        'password': 'ValidPassword1!',
        'confirm_password': 'ValidPassword1!',
    })
    assert res_bad_coords.status_code == 200
    assert User.query.filter_by(email='shop@test.com').first() is None

    # Valid vendor registration stores shop address, maps_url, latitude, and longitude
    res_ok = client.post('/register/vendor', data={
        'name': 'Shop Owner',
        'business_name': 'Guntur Repair Hub',
        'email': 'shop@test.com',
        'phone': '+91 98480 11111',
        'address': 'Main Road, Guntur, AP 522001',
        'maps_url': 'https://www.google.com/maps?q=16.306700,80.436500',
        'latitude': '16.3067',
        'longitude': '80.4365',
        'password': 'ValidPassword1!',
        'confirm_password': 'ValidPassword1!',
    }, follow_redirects=False)
    assert res_ok.status_code == 302
    created = User.query.filter_by(email='shop@test.com').first()
    assert created is not None
    assert created.role == 'vendor'
    assert created.is_vendor_approved is False
    assert created.address == 'Main Road, Guntur, AP 522001'
    assert created.maps_url == 'https://www.google.com/maps?q=16.306700,80.436500'
    assert created.latitude == 16.3067
    assert created.longitude == 80.4365


def test_vendors_search_endpoint_and_dashboard_ui(client):
    # Unauthenticated request redirects to login
    res_unauth = client.get('/vendors/search?q=Apex')
    assert res_unauth.status_code == 302

    # Populate approved vendor shop details
    approved_v = User.query.filter_by(email='vendor.app@test.com').first()
    approved_v.phone = '+91 98480 22334'
    approved_v.address = 'Peruripadu, Guntur District, AP'
    approved_v.maps_url = 'https://www.google.com/maps?q=16.3067,80.4365'
    approved_v.latitude = 16.3067
    approved_v.longitude = 80.4365
    db.session.commit()

    # Login as customer
    login_helper(client, 'cust@test.com', 'CustomerPass123!')

    # Dashboard renders Find Vendor / Repair Shop UI without inline onclick
    res_dash = client.get('/dashboard')
    assert res_dash.status_code == 200
    assert b'Find Vendor / Repair Shop' in res_dash.data
    assert b'vendorShopSearchInput' in res_dash.data
    assert b'Get Directions' in res_dash.data
    assert b'onclick=' not in res_dash.data

    # Case-insensitive match on approved vendor returns ONLY public fields
    res_match = client.get('/vendors/search?q=apex')
    assert res_match.status_code == 200
    payload = res_match.get_json()
    assert len(payload) == 1
    assert payload[0] == {
        'id': approved_v.id,
        'business_name': 'Apex Vendor Ltd',
        'name': 'Approved Vendor',
        'phone': '+91 98480 22334',
        'address': 'Peruripadu, Guntur District, AP',
        'maps_url': 'https://www.google.com/maps?q=16.3067,80.4365',
        'latitude': 16.3067,
        'longitude': 80.4365,
        'service_categories': '',
        'offers_doorstep': True,
        'accepts_out_of_warranty': True,
    }
    assert 'email' not in payload[0]
    assert 'password_hash' not in payload[0]

    # Pending vendors, customers, and admins must never appear in search results
    for hidden_q in ('Nova', 'Customer', 'Admin'):
        res_hidden = client.get(f'/vendors/search?q={hidden_q}')
        assert res_hidden.status_code == 200
        assert res_hidden.get_json() == []


def test_product_detail_vendor_shop_location_card(client):
    # Ensure linked product renders Purchased From / Repair Shop Location card without private vendor data
    approved_v = User.query.filter_by(email='vendor.app@test.com').first()
    approved_v.phone = '+91 98480 22334'
    approved_v.address = 'Main Road, Peruripadu, Guntur, AP'
    approved_v.maps_url = 'https://www.google.com/maps?q=16.3067,80.4365'
    approved_v.latitude = 16.3067
    approved_v.longitude = 80.4365
    db.session.commit()

    linked_prod = Product.query.filter_by(vendor_id=approved_v.id).first()

    cust = User.query.filter_by(email='cust@test.com').first()
    unlinked_prod = Product(
        user_id=cust.id,
        product_name='Self Added Mixer',
        brand='Philips',
        category='Home Appliances',
        purchase_date=date(2026, 2, 1),
        warranty_months=12,
    )
    unlinked_prod.compute_expiry()
    db.session.add(unlinked_prod)
    db.session.commit()

    login_helper(client, 'cust@test.com', 'CustomerPass123!')

    # 1. Product linked to vendor shows shop card and Google Maps link, never vendor email
    res_linked = client.get(f'/products/{linked_prod.id}')
    assert res_linked.status_code == 200
    html_linked = res_linked.get_data(as_text=True)
    assert 'Purchased From / Repair Shop Location' in html_linked
    assert 'Apex Vendor Ltd' in html_linked
    assert 'Main Road, Peruripadu, Guntur, AP' in html_linked
    assert 'tel:+91 98480 22334' in html_linked
    assert 'Get Directions (Google Maps)' in html_linked
    assert 'https://www.google.com/maps?q=16.3067,80.4365' in html_linked
    assert 'vendor.app@test.com' not in html_linked

    # 2. Product without vendor_id omits shop card cleanly
    res_unlinked = client.get(f'/products/{unlinked_prod.id}')
    assert res_unlinked.status_code == 200
    html_unlinked = res_unlinked.get_data(as_text=True)
    assert 'Purchased From / Repair Shop Location' not in html_unlinked

    # 3. Fallback directions link using address when maps_url and lat/lng are unset
    approved_v.maps_url = None
    approved_v.latitude = None
    approved_v.longitude = None
    db.session.commit()
    res_fallback = client.get(f'/products/{linked_prod.id}')
    assert res_fallback.status_code == 200
    assert 'https://www.google.com/maps/search/?api=1&amp;query=Main%20Road%2C%20Peruripadu%2C%20Guntur%2C%20AP' in res_fallback.get_data(as_text=True)


def test_doorstep_service_booking_proof_upload_and_access_control(client):
    approved_v = User.query.filter_by(email='vendor.app@test.com').first()
    cust = User.query.filter_by(email='cust@test.com').first()
    linked_prod = Product.query.filter_by(vendor_id=approved_v.id).first()

    # Create an unrelated second customer for unauthorized access verification
    other_cust = User(name='Other Customer', email='other@test.com', role='customer')
    other_cust.set_password('OtherPass123!')
    db.session.add(other_cust)
    db.session.commit()

    # 1. Customer books a Doorstep Service with a fixed time slot
    login_helper(client, 'cust@test.com', 'CustomerPass123!')
    res_book = client.post(f'/service/{linked_prod.id}/add', data={
        'service_date': '2026-12-22',
        'time_slot': '09:00 AM - 11:00 AM',
        'service_type': 'doorstep',
        'customer_address': '12-4, Peruripadu, Guntur, AP',
        'issue': 'Charging port intermittent',
    }, follow_redirects=True)
    assert res_book.status_code == 200

    booking = ServiceHistory.query.filter_by(product_id=linked_prod.id).order_by(ServiceHistory.id.desc()).first()
    assert booking is not None
    assert booking.status == 'Pending'
    assert booking.service_type == 'doorstep'
    assert booking.scheduled_slot == '2026-12-22 09:00 AM - 11:00 AM'
    assert booking.customer_address == '12-4, Peruripadu, Guntur, AP'

    # Linked vendor receives notification
    vendor_notif = Notification.query.filter_by(user_id=approved_v.id, product_id=linked_prod.id).order_by(Notification.id.desc()).first()
    assert vendor_notif is not None
    assert 'New doorstep service booked for Test Smartphone on 2026-12-22 09:00 AM - 11:00 AM.' == vendor_notif.message

    # 2. Vendor rejects spoofed proof file and accepts valid PDF proof + signed checkbox
    client.post('/logout')
    login_helper(client, 'vendor.app@test.com', 'VendorPass123!')

    res_bad_proof = client.post('/vendor/service/log', data={
        'existing_service_id': str(booking.id),
        'service_date': '2026-12-22',
        'status': 'Completed',
        'issue': 'Charging port intermittent',
        'proof_document': (io.BytesIO(b'NOT_A_REAL_PDF_CONTENT'), 'fake.pdf'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert res_bad_proof.status_code == 200
    assert b'Invalid proof document' in res_bad_proof.data

    valid_pdf = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'
    res_good_proof = client.post('/vendor/service/log', data={
        'existing_service_id': str(booking.id),
        'service_date': '2026-12-22',
        'status': 'Completed',
        'issue': 'Charging port intermittent',
        'remarks': 'Replaced USB-C subboard and verified fast charging.',
        'signed_by_customer': '1',
        'proof_document': (io.BytesIO(valid_pdf), 'signed_service_letter.pdf'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert res_good_proof.status_code == 200
    assert b'Service record logged successfully!' in res_good_proof.data

    db.session.refresh(booking)
    assert booking.status == 'Completed'
    assert booking.signed_by_customer is True
    assert booking.proof_document_path is not None
    assert booking.proof_document_path.endswith('signed_service_letter.pdf')

    # Vendor dashboard renders badges and View Signed Proof link
    res_v_dash = client.get('/vendor/dashboard')
    assert res_v_dash.status_code == 200
    assert b'Doorstep' in res_v_dash.data
    assert b'2026-12-22 09:00 AM - 11:00 AM' in res_v_dash.data
    assert b'Signed by Customer' in res_v_dash.data
    assert f'/service/{booking.id}/proof'.encode() in res_v_dash.data

    # Linked vendor can view proof
    res_v_proof = client.get(f'/service/{booking.id}/proof')
    assert res_v_proof.status_code == 200
    assert res_v_proof.data == valid_pdf
    assert res_v_proof.headers.get('X-Content-Type-Options') == 'nosniff'

    # 3. Owner customer can view proof and sees badges on Service History UI
    client.post('/logout')
    login_helper(client, 'cust@test.com', 'CustomerPass123!')
    res_hist = client.get(f'/service/{linked_prod.id}')
    assert res_hist.status_code == 200
    assert b'Doorstep' in res_hist.data
    assert b'2026-12-22 09:00 AM - 11:00 AM' in res_hist.data
    assert b'Signed by Customer' in res_hist.data
    assert b'View Signed Proof' in res_hist.data
    assert f'/service/{booking.id}/proof'.encode() in res_hist.data

    res_c_proof = client.get(f'/service/{booking.id}/proof')
    assert res_c_proof.status_code == 200
    assert res_c_proof.data == valid_pdf

    # 4. Admin can view proof
    client.post('/logout')
    login_helper(client, 'admin@test.com', 'AdminPass123!')
    res_a_proof = client.get(f'/service/{booking.id}/proof')
    assert res_a_proof.status_code == 200

    # 5. Unauthorized user gets 403 and unauthenticated user redirects 302
    client.post('/logout')
    res_anon_proof = client.get(f'/service/{booking.id}/proof')
    assert res_anon_proof.status_code == 302

    login_helper(client, 'other@test.com', 'OtherPass123!')
    res_other_proof = client.get(f'/service/{booking.id}/proof')
    assert res_other_proof.status_code == 403


def test_shops_marketplace_search_filtering_and_privacy(client):
    # Unauthenticated request redirects to login
    assert client.get('/shops').status_code == 302

    # Register a new vendor with explicit service categories and capability flags
    res_reg = client.post('/register/vendor', data={
        'name': 'Sri Repair Master',
        'business_name': 'Guntur Quick Fix',
        'email': 'quickfix@test.com',
        'phone': '+91 90000 12345',
        'address': 'Brodipet, Guntur, AP',
        'service_categories': ['AC', 'Refrigerator'],
        'offers_doorstep': '1',
        'password': 'ValidPassword1!',
        'confirm_password': 'ValidPassword1!',
    }, follow_redirects=False)
    assert res_reg.status_code == 302
    new_v = User.query.filter_by(email='quickfix@test.com').first()
    assert new_v is not None
    assert new_v.service_categories == 'AC, Refrigerator'
    assert new_v.offers_doorstep is True
    assert new_v.accepts_out_of_warranty is False

    # Configure approved vendor #1 (offers doorstep + out-of-warranty, AC + Laptop)
    approved_v1 = User.query.filter_by(email='vendor.app@test.com').first()
    approved_v1.phone = '+91 98480 22334'
    approved_v1.address = 'Peruripadu, Guntur District, AP'
    approved_v1.service_categories = 'Refrigerator, Washing Machine, AC, Laptop'
    approved_v1.offers_doorstep = True
    approved_v1.accepts_out_of_warranty = True

    # Add approved vendor #2 (in-shop only, Mobile only)
    approved_v2 = User(
        name='Ravi Mobile Care',
        email='mobilecare@test.com',
        phone='+91 98888 77777',
        address='Arundelpet, Guntur, AP',
        role='vendor',
        is_vendor_approved=True,
        business_name='Arundel Mobile Clinic',
        service_categories='Mobile',
        offers_doorstep=False,
        accepts_out_of_warranty=False,
    )
    approved_v2.set_password('VendorPass123!')
    db.session.add(approved_v2)
    db.session.commit()

    # Pending vendor (Nova Vendor Inc) and unapproved quickfix must NOT appear
    login_helper(client, 'cust@test.com', 'CustomerPass123!')

    # 1. All approved shops render, pending vendors and private emails never leak
    res_all = client.get('/shops')
    assert res_all.status_code == 200
    html_all = res_all.get_data(as_text=True)
    assert 'Find Repair Shops' in html_all
    assert 'Apex Vendor Ltd' in html_all
    assert 'Arundel Mobile Clinic' in html_all
    assert 'Nova Vendor Inc' not in html_all
    assert 'Guntur Quick Fix' not in html_all
    assert 'vendor.app@test.com' not in html_all
    assert 'mobilecare@test.com' not in html_all
    assert 'password_hash' not in html_all
    assert 'Get Directions' in html_all
    assert 'Book Service' in html_all

    # 2. Filter by doorstep=1 excludes in-shop-only Arundel Mobile Clinic
    res_door = client.get('/shops?doorstep=1')
    assert res_door.status_code == 200
    html_door = res_door.get_data(as_text=True)
    assert 'Apex Vendor Ltd' in html_door
    assert 'Arundel Mobile Clinic' not in html_door

    # 3. Filter by out_of_warranty=1
    res_oow = client.get('/shops?out_of_warranty=1')
    assert res_oow.status_code == 200
    html_oow = res_oow.get_data(as_text=True)
    assert 'Apex Vendor Ltd' in html_oow
    assert 'Arundel Mobile Clinic' not in html_oow

    # 4. Filter by q=Mobile shows only Arundel Mobile Clinic
    res_cat = client.get('/shops?q=Mobile')
    assert res_cat.status_code == 200
    html_cat = res_cat.get_data(as_text=True)
    assert 'Arundel Mobile Clinic' in html_cat
    assert 'Apex Vendor Ltd' not in html_cat


def test_shop_reviews_photo_upload_avg_rating_and_vendor_reply_isolation(client):
    approved_v1 = User.query.filter_by(email='vendor.app@test.com').first()

    # Create a second approved vendor (Vendor B) to verify cross-vendor reply isolation
    approved_v2 = User(
        name='Second Vendor',
        email='vendor2@test.com',
        phone='+91 91111 22222',
        address='Tenali, Guntur, AP',
        role='vendor',
        is_vendor_approved=True,
        business_name='Tenali Service Hub',
    )
    approved_v2.set_password('VendorPass123!')
    db.session.add(approved_v2)

    pending_v = User.query.filter_by(email='vendor.pen@test.com').first()
    db.session.commit()

    # 1. Customer submits reviews for Vendor A (rating 5 with PNG photo, plus rating 4 -> avg 4.5 / 5)
    login_helper(client, 'cust@test.com', 'CustomerPass123!')

    # Pending vendor cannot be reviewed
    assert client.get(f'/shops/{pending_v.id}/reviews').status_code == 404

    # Spoofed image is rejected cleanly
    res_bad_img = client.post(f'/shops/{approved_v1.id}/reviews', data={
        'rating': '5',
        'comment': 'Bad upload check',
        'image': (io.BytesIO(b'not-an-image'), 'fake.png'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert res_bad_img.status_code == 200
    assert b'Invalid review photo' in res_bad_img.data
    assert VendorReview.query.count() == 0

    png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde'
    res_rev1 = client.post(f'/shops/{approved_v1.id}/reviews', data={
        'rating': '5',
        'comment': 'Prompt doorstep AC repair and polite technician.',
        'image': (io.BytesIO(png_bytes), 'repair_done.png'),
    }, content_type='multipart/form-data', follow_redirects=True)
    assert res_rev1.status_code == 200
    assert b'Prompt doorstep AC repair and polite technician.' in res_rev1.data

    res_rev2 = client.post(f'/shops/{approved_v1.id}/reviews', data={
        'rating': '4',
        'comment': 'Fair pricing and clean work.',
    }, follow_redirects=True)
    assert res_rev2.status_code == 200

    reviews = VendorReview.query.filter_by(vendor_id=approved_v1.id).order_by(VendorReview.id.asc()).all()
    assert len(reviews) == 2
    rev1 = reviews[0]
    assert rev1.image_path is not None

    # Protected review image endpoint serves the uploaded PNG safely
    res_img = client.get(f'/reviews/{rev1.id}/image')
    assert res_img.status_code == 200
    assert res_img.data == png_bytes
    assert res_img.headers.get('X-Content-Type-Options') == 'nosniff'

    # 2. Average rating & View Reviews button appear on /shops
    res_shops = client.get('/shops')
    assert res_shops.status_code == 200
    shops_html = res_shops.get_data(as_text=True)
    assert '4.5 / 5 (2 reviews)' in shops_html
    assert 'No reviews yet' in shops_html  # Vendor B has 0 reviews
    assert f'/shops/{approved_v1.id}/reviews' in shops_html
    assert 'View Reviews' in shops_html

    # 3. Vendor B must NOT be allowed to reply to Vendor A's review
    client.post('/logout')
    login_helper(client, 'vendor2@test.com', 'VendorPass123!')
    res_hijack = client.post(f'/vendor/reviews/{rev1.id}/reply', data={
        'vendor_reply': 'Unauthorized reply from Vendor B'
    })
    assert res_hijack.status_code == 403
    db.session.refresh(rev1)
    assert rev1.vendor_reply is None

    # 4. Vendor A can view Customer Reviews on Vendor Dashboard and reply cleanly
    client.post('/logout')
    login_helper(client, 'vendor.app@test.com', 'VendorPass123!')
    res_vdash = client.get('/vendor/dashboard')
    assert res_vdash.status_code == 200
    assert b'Customer Reviews' in res_vdash.data
    assert b'Prompt doorstep AC repair and polite technician.' in res_vdash.data
    assert f'/reviews/{rev1.id}/image'.encode() in res_vdash.data

    res_reply = client.post(f'/vendor/reviews/{rev1.id}/reply', data={
        'vendor_reply': 'Thank you for trusting Apex Vendor Ltd!'
    }, follow_redirects=True)
    assert res_reply.status_code == 200
    assert b'Reply posted successfully.' in res_reply.data

    db.session.refresh(rev1)
    assert rev1.vendor_reply == 'Thank you for trusting Apex Vendor Ltd!'
    assert rev1.replied_at is not None

    # Reply is visible on public shop reviews page too
    res_pub_reviews = client.get(f'/shops/{approved_v1.id}/reviews')
    assert res_pub_reviews.status_code == 200
    assert b'Thank you for trusting Apex Vendor Ltd!' in res_pub_reviews.data


def test_role_redirects_simplified_forms_and_product_detail_service_card(client):
    approved_v = User.query.filter_by(email='vendor.app@test.com').first()
    linked_prod = Product.query.filter_by(vendor_id=approved_v.id).first()

    # 1. Password login redirects vendor directly to /vendor/dashboard (never Customer Dashboard)
    res_v_login = client.post('/login', data={
        'email': 'vendor.app@test.com',
        'password': 'VendorPass123!',
    }, follow_redirects=False)
    assert res_v_login.status_code == 302
    assert res_v_login.headers['Location'].endswith('/vendor/dashboard')

    # Hitting /dashboard as vendor immediately redirects to /vendor/dashboard
    res_v_dash_guard = client.get('/dashboard', follow_redirects=False)
    assert res_v_dash_guard.status_code == 302
    assert res_v_dash_guard.headers['Location'].endswith('/vendor/dashboard')

    # 2. Password login redirects admin directly to /admin/dashboard and /dashboard redirects to /admin/dashboard
    client.post('/logout')
    res_a_login = client.post('/login', data={
        'email': 'admin@test.com',
        'password': 'AdminPass123!',
    }, follow_redirects=False)
    assert res_a_login.status_code == 302
    assert res_a_login.headers['Location'].endswith('/admin/dashboard')

    res_a_dash_guard = client.get('/dashboard', follow_redirects=False)
    assert res_a_dash_guard.status_code == 302
    assert res_a_dash_guard.headers['Location'].endswith('/admin/dashboard')

    # 3. Customer booking form hides vendor-only fields; booking appears on Product Detail page
    client.post('/logout')
    login_helper(client, 'cust@test.com', 'CustomerPass123!')

    res_hist_page = client.get(f'/service/{linked_prod.id}')
    assert res_hist_page.status_code == 200
    hist_html = res_hist_page.get_data(as_text=True)
    add_form_html = hist_html.split('id="addServiceCard"')[1].split('id="editRecordModal"')[0]
    assert 'name="repair_cost"' not in add_form_html
    assert 'name="complaint_category"' not in add_form_html
    assert 'name="diagnosis"' not in add_form_html
    assert 'name="spare_parts"' not in add_form_html
    assert 'name="service_type"' in add_form_html
    assert 'name="time_slot"' in add_form_html
    assert 'name="customer_address"' in add_form_html

    # Book a doorstep service
    client.post(f'/service/{linked_prod.id}/add', data={
        'service_date': '2026-12-23',
        'time_slot': '11:00 AM - 01:00 PM',
        'service_type': 'doorstep',
        'customer_address': '45-1, Main Road, Guntur',
        'issue': 'Speaker distortion on high volume',
    }, follow_redirects=True)
    booking = ServiceHistory.query.filter_by(product_id=linked_prod.id).order_by(ServiceHistory.id.desc()).first()

    # Product detail shows Service Bookings & History card with booking details and Book / Request Service button
    res_detail = client.get(f'/products/{linked_prod.id}')
    assert res_detail.status_code == 200
    detail_html = res_detail.get_data(as_text=True)
    assert 'Service Bookings &amp; History' in detail_html
    assert 'Book / Request Service' in detail_html
    assert 'Doorstep' in detail_html
    assert 'Pending' in detail_html
    assert '2026-12-23 11:00 AM - 01:00 PM' in detail_html
    assert '45-1, Main Road, Guntur' in detail_html
    assert 'Speaker distortion on high volume' in detail_html

    # 4. Vendor log form hides booking selector and shows info banner when service_id is passed; keeps dropdown otherwise
    client.post('/logout')
    login_helper(client, 'vendor.app@test.com', 'VendorPass123!')

    res_log_no_id = client.get('/vendor/service/log')
    assert res_log_no_id.status_code == 200
    no_id_html = res_log_no_id.get_data(as_text=True)
    assert 'id="existing_service_id"' in no_id_html
    assert 'name="repair_cost"' in no_id_html
    assert 'name="complaint_category"' in no_id_html
    assert 'name="diagnosis"' in no_id_html
    assert 'name="spare_parts"' in no_id_html

    res_log_with_id = client.get(f'/vendor/service/log?service_id={booking.id}')
    assert res_log_with_id.status_code == 200
    with_id_html = res_log_with_id.get_data(as_text=True)
    assert 'id="existing_service_id"' not in with_id_html
    assert f'Updating Booking #{booking.id}' in with_id_html
    assert 'name="existing_service_id"' in with_id_html


def test_ui_navigation_analytics_logout_modal_and_vendor_drilldown(client):
    approved_v = User.query.filter_by(email='vendor.app@test.com').first()
    pending_v = User.query.filter_by(email='vendor.pen@test.com').first()
    cust = User.query.filter_by(email='cust@test.com').first()
    linked_prod = Product.query.filter_by(vendor_id=approved_v.id).first()

    # Add an unrelated second vendor and a customer-owned product NOT linked to approved_v
    other_vendor = User(
        name='Other Vendor', email='other.vendor@test.com', role='vendor',
        is_vendor_approved=True, business_name='Other Electronics'
    )
    other_vendor.set_password('VendorPass123!')
    db.session.add(other_vendor)
    db.session.flush()
    unlinked_prod = Product(
        user_id=cust.id, vendor_id=other_vendor.id,
        product_name='Unlinked Blender', brand='BrandZ', category='Kitchen',
        purchase_date=date(2026, 2, 1), warranty_months=12
    )
    unlinked_prod.compute_expiry()
    db.session.add(unlinked_prod)
    db.session.commit()

    # 1. Customer: product detail removes Asset Barcode but keeps QR Tag and logout modal
    login_helper(client, 'cust@test.com', 'CustomerPass123!')
    res_detail = client.get(f'/products/{linked_prod.id}')
    assert res_detail.status_code == 200
    detail_html = res_detail.get_data(as_text=True)
    assert 'Asset Barcode' not in detail_html
    assert 'productBarcodeSvg' not in detail_html
    assert 'productQrCanvas' in detail_html
    assert 'id="logoutConfirmModal"' in detail_html
    assert 'Are you sure you want to leave this page and log out?' in detail_html
    assert 'id="navLogoutForm"' in detail_html

    # 2. Vendor: navbar hides Vendor Dashboard & Register Sale; KPIs clickable; /service/<id> authorized only for linked products
    client.post('/logout')
    login_helper(client, 'vendor.app@test.com', 'VendorPass123!')
    res_v = client.get('/vendor/dashboard')
    assert res_v.status_code == 200
    v_html = res_v.get_data(as_text=True)
    nav_section = v_html.split('<nav id="navMenu">')[1].split('</nav>')[0]
    assert 'Vendor Dashboard' not in nav_section
    assert 'Register Sale' not in nav_section
    assert 'Profile' in nav_section
    assert 'Logout' in nav_section
    assert 'href="#registeredProductsSection"' in v_html
    assert 'href="/vendor/dashboard?status=active#registeredProductsSection"' in v_html
    assert 'href="#serviceBookingsSection"' in v_html
    assert 'id="logoutConfirmModal"' in v_html

    # Linked vendor can view service history of linked product
    res_svc_ok = client.get(f'/service/{linked_prod.id}')
    assert res_svc_ok.status_code == 200
    svc_html = res_svc_ok.get_data(as_text=True)
    assert 'Vendor Service Actions' in svc_html

    # Linked vendor CANNOT view service history of another vendor's product
    res_svc_denied = client.get(f'/service/{unlinked_prod.id}')
    assert res_svc_denied.status_code == 404

    # Non-admin CANNOT access Admin vendor drill-down
    res_non_admin = client.get(f'/admin/vendors/{approved_v.id}')
    assert res_non_admin.status_code == 403

    # 3. Admin: navbar hides Admin Dashboard; main dashboard removes raw Platform Products/Total Service dumps and shows charts + drill-down
    client.post('/logout')
    login_helper(client, 'admin@test.com', 'AdminPass123!')
    res_a = client.get('/admin/dashboard')
    assert res_a.status_code == 200
    a_html = res_a.get_data(as_text=True)
    a_nav = a_html.split('<nav id="navMenu">')[1].split('</nav>')[0]
    assert 'Admin Dashboard' not in a_nav
    assert 'Profile' in a_nav
    assert 'Logout' in a_nav
    assert 'Platform Products' not in a_html
    assert 'Total Service Records' not in a_html
    assert 'id="userRoleChart"' in a_html
    assert 'id="categoryBarChart"' in a_html
    assert 'chart.umd.min.js' in a_html
    assert f'/admin/vendors/{approved_v.id}' in a_html
    assert 'id="logoutConfirmModal"' in a_html

    # Admin vendor drill-down shows ONLY that vendor's details
    res_drill = client.get(f'/admin/vendors/{approved_v.id}')
    assert res_drill.status_code == 200
    drill_html = res_drill.get_data(as_text=True)
    assert 'Apex Vendor Ltd' in drill_html
    assert 'Test Smartphone' in drill_html
    assert 'Unlinked Blender' not in drill_html
    assert 'Linked Customers' in drill_html

    # Admin drill-down returns 404 for non-vendor user ID
    res_drill_404 = client.get(f'/admin/vendors/{cust.id}')
    assert res_drill_404.status_code == 404
    assert pending_v is not None

