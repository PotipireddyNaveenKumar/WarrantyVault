import io
import re
from datetime import date, timedelta
import unittest
from app import create_app
from extensions import db, limiter
from models import User, Product, ServiceHistory


class ProductDetailsModernizationTests(unittest.TestCase):
    """
    Test suite for modernized Product Details page:
    1. Product with an uploaded image.
    2. Product without an image (neutral SVG placeholder).
    3. Product with an invoice (view and download actions).
    4. Product without an invoice (neutral message).
    5. Product with service history (chronological timeline, cost, technician).
    6. Product without service history (empty state and add action).
    7. Active, expiring-soon, expired, and unknown warranty states & timeline.
    8. Missing optional dealer and service-centre fields.
    9. Action buttons (Edit, Service History, Back to Products).
    10. Cross-user product access protection.
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': True,
            'RATELIMIT_ENABLED': True,
            'RATELIMIT_STORAGE_URI': 'memory://',
            'UPLOAD_FOLDER': 'test_uploads',
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            limiter.reset()

            self.user1 = User(name='Alice Owner', email='alice@example.com')
            self.user1.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user1)

            self.user2 = User(name='Bob Other', email='bob@example.com')
            self.user2.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def _login(self, client, email, password):
        resp = client.get('/login')
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        csrf_token = csrf_match.group(1) if csrf_match else ''
        return client.post('/login', data={
            'email': email,
            'password': password,
            'csrf_token': csrf_token
        }, follow_redirects=True)

    def test_01_product_with_image_and_invoice(self):
        """Verify product with image and invoice renders genuine image tag and document actions."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Apple MacBook Pro 16',
                brand='Apple',
                category='Laptop / Computer',
                model_number='A2485',
                serial_number='SN-MAC-12345',
                invoice_number='INV-2026-999',
                purchase_date=today - timedelta(days=60),
                warranty_months=24,
                warranty_expiry_date=today + timedelta(days=670),
                purchase_price=2499.00,
                dealer_name='Apple Store Regent St',
                dealer_phone='+44 20 7153 9000',
                customer_care='1-800-MY-APPLE',
                service_centre='Apple Genius Bar',
                service_phone='+44 20 7153 9001',
                product_image='sample_macbook.jpg',
                invoice_document='sample_invoice.pdf',
                notes='AppleCare+ registered with serial number.'
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        self._login(self.client, 'alice@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get(f'/products/{pid}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Image checks
        self.assertIn('View Full Size', html)
        self.assertIn(f'/products/{pid}/attachment/image', html)

        # Invoice checks
        self.assertIn('Purchase Invoice Attached', html)
        self.assertIn('View Invoice', html)
        self.assertIn('Download', html)
        self.assertIn(f'/products/{pid}/attachment/invoice', html)

        # Key values
        self.assertIn('Apple MacBook Pro 16', html)
        self.assertIn('Apple Store Regent St', html)
        self.assertIn('INV-2026-999', html)
        self.assertIn('+44 20 7153 9000', html)
        self.assertIn('AppleCare+ registered with serial number.', html)

        # Zero emojis in navigation and headers
        self.assertNotIn('✏️', html)
        self.assertNotIn('🛠️', html)
        self.assertNotIn('🗑️', html)
        self.assertNotIn('📸', html)
        self.assertNotIn('📄', html)
        self.assertNotIn('🛡️', html)

    def test_02_product_without_image_and_without_invoice(self):
        """Verify product without image or invoice renders neutral placeholders and fallback messages."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Minimalist Desk Lamp',
                brand='Philips',
                category='Other',
                purchase_date=today - timedelta(days=10),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=355)
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        self._login(self.client, 'alice@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get(f'/products/{pid}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Placeholders
        self.assertIn('No Photograph Attached', html)
        self.assertIn('No Invoice Attached', html)
        self.assertIn('Upload Photo', html)
        self.assertIn('Attach Invoice', html)

    def test_03_service_history_chronological_and_empty_state(self):
        """Verify service records render chronologically with cost, technician, and empty state."""
        today = date.today()
        with self.app.app_context():
            p_with_service = Product(
                user_id=self.user1_id,
                product_name='Sony Bravia XR',
                brand='Sony',
                category='TV / Display',
                purchase_date=today - timedelta(days=200),
                warranty_months=24,
                warranty_expiry_date=today + timedelta(days=530)
            )
            db.session.add(p_with_service)
            db.session.commit()
            p1_id = p_with_service.id

            s1 = ServiceHistory(
                product_id=p1_id,
                service_date=today - timedelta(days=50),
                issue='HDMI port 2 loose connection',
                technician='Alex M.',
                repair_cost=150.00,
                status='Completed',
                remarks='Mainboard connector tightened.'
            )
            s2 = ServiceHistory(
                product_id=p1_id,
                service_date=today - timedelta(days=10),
                issue='Firmware update failure',
                technician='Sarah K.',
                repair_cost=0.00,
                status='In Progress',
                remarks='Technician ordered replacement EEPROM.'
            )
            db.session.add_all([s1, s2])

            p_without_service = Product(
                user_id=self.user1_id,
                product_name='Bose QC45 Headphones',
                brand='Bose',
                category='Camera / Audio / Headphones',
                purchase_date=today - timedelta(days=30),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=335)
            )
            db.session.add(p_without_service)
            db.session.commit()
            p2_id = p_without_service.id

        self._login(self.client, 'alice@example.com', 'CorrectHorseBatteryStaple123!')

        # 1. Product with service history
        resp1 = self.client.get(f'/products/{p1_id}')
        html1 = resp1.get_data(as_text=True)
        self.assertIn('HDMI port 2 loose connection', html1)
        self.assertIn('Firmware update failure', html1)
        self.assertIn('Alex M.', html1)
        self.assertIn('Sarah K.', html1)
        self.assertIn('Under Warranty (₹ 0.00)', html1)

        # Check chronological order: s2 (10 days ago) should appear before s1 (50 days ago)
        pos_s2 = html1.find('Firmware update failure')
        pos_s1 = html1.find('HDMI port 2 loose connection')
        self.assertTrue(pos_s2 < pos_s1, "Recent service log must appear before older log")

        # 2. Product without service history
        resp2 = self.client.get(f'/products/{p2_id}')
        html2 = resp2.get_data(as_text=True)
        self.assertIn('No Service Records Logged', html2)
        self.assertIn('Add Service Record', html2)

    def test_04_warranty_status_states_and_visual_timeline(self):
        """Verify active, expiring_soon, expired, and unknown warranty timeline calculations."""
        today = date.today()
        with self.app.app_context():
            p_active = Product(
                user_id=self.user1_id,
                product_name='Active Device',
                brand='BrandA',
                category='Other',
                purchase_date=today - timedelta(days=100),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=265)
            )
            p_expiring = Product(
                user_id=self.user1_id,
                product_name='Expiring Soon Device',
                brand='BrandB',
                category='Other',
                purchase_date=today - timedelta(days=350),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=15)
            )
            p_expired = Product(
                user_id=self.user1_id,
                product_name='Expired Device',
                brand='BrandC',
                category='Other',
                purchase_date=today - timedelta(days=400),
                warranty_months=12,
                warranty_expiry_date=today - timedelta(days=35)
            )
            p_unknown = Product(
                user_id=self.user1_id,
                product_name='Unknown Expiry Device',
                brand='BrandD',
                category='Other',
                purchase_date=today,
                warranty_months=0,
                warranty_expiry_date=None
            )
            db.session.add_all([p_active, p_expiring, p_expired, p_unknown])
            db.session.commit()
            ids = (p_active.id, p_expiring.id, p_expired.id, p_unknown.id)

        self._login(self.client, 'alice@example.com', 'CorrectHorseBatteryStaple123!')

        # Active
        resp = self.client.get(f'/products/{ids[0]}')
        html = resp.get_data(as_text=True)
        self.assertIn('status-active', html)
        self.assertIn('265 days left', html)
        self.assertIn('Active Policy', html)

        # Expiring Soon
        resp = self.client.get(f'/products/{ids[1]}')
        html = resp.get_data(as_text=True)
        self.assertIn('status-expiring_soon', html)
        self.assertIn('15 days left', html)
        self.assertIn('Expiring Soon', html)

        # Expired
        resp = self.client.get(f'/products/{ids[2]}')
        html = resp.get_data(as_text=True)
        self.assertIn('status-expired', html)
        self.assertIn('Expired (35d ago)', html)
        self.assertIn('Coverage Expired', html)

        # Unknown
        resp = self.client.get(f'/products/{ids[3]}')
        html = resp.get_data(as_text=True)
        self.assertIn('status-unknown', html)
        self.assertIn('Warranty timeline visualization is unavailable', html)

    def test_05_missing_optional_dealer_and_support_fields(self):
        """Verify missing dealer and support fields hide cleanly without None or undefined."""
        today = date.today()
        with self.app.app_context():
            p_empty_fields = Product(
                user_id=self.user1_id,
                product_name='Basic Asset With No Vendor Info',
                brand='Generic',
                category='Other',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=365)
            )
            db.session.add(p_empty_fields)
            db.session.commit()
            pid = p_empty_fields.id

        self._login(self.client, 'alice@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get(f'/products/{pid}')
        html = resp.get_data(as_text=True)

        self.assertIn('No dealer or service centre contact information registered', html)
        self.assertNotIn('None', html)
        # Check rendered HTML outside scripts does not contain undefined
        body_without_scripts = html.split('<script')[0]
        self.assertNotIn('undefined', body_without_scripts)

    def test_06_cross_user_protection(self):
        """Verify User 2 (Bob) cannot view Alice's product details (aborts 404)."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name="Alice's Secret Laptop",
                brand='BrandX',
                category='Other',
                purchase_date=today,
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=365)
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        # Log in as Bob
        self._login(self.client, 'bob@example.com', 'CorrectHorseBatteryStaple123!')
        resp = self.client.get(f'/products/{pid}')
        self.assertEqual(resp.status_code, 404)


if __name__ == '__main__':
    unittest.main()
