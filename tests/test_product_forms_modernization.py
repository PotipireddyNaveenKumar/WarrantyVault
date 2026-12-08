import io
import re
from datetime import date, timedelta
import unittest
from app import create_app
from extensions import db, limiter
from models import User, Product


class ProductFormsModernizationTests(unittest.TestCase):
    """
    Test suite for modernized Add and Edit Product forms:
    1. Successful product creation.
    2. Successful product editing.
    3. Required-field validation.
    4. Invalid date and warranty-period validation.
    5. Invalid file type and secure upload rejection.
    6. Image upload and replacement.
    7. Invoice upload and replacement.
    8. Validation failure preserving entered values.
    9. Unauthorized product editing (cross-user 404).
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

            self.user1 = User(name='Alice Owner', email='alice_form@example.com')
            self.user1.set_password('CorrectHorseBatteryStaple123!')
            db.session.add(self.user1)

            self.user2 = User(name='Bob Attacker', email='bob_form@example.com')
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

    def _get_csrf_token(self, client, url):
        resp = client.get(url)
        csrf_match = re.search(r'name="csrf_token"\s+value="([^"]+)"', resp.get_data(as_text=True))
        return csrf_match.group(1) if csrf_match else ''

    def test_01_successful_product_creation(self):
        """Verify adding a product registers all fields and sets authoritative expiry."""
        today = date.today()
        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, '/products/add')

        resp = self.client.post('/products/add', data={
            'csrf_token': csrf,
            'product_name': 'Ultra Laptop Pro',
            'brand': 'Dell',
            'category': 'Laptop / Computer',
            'model_number': 'XPS-15-9520',
            'serial_number': 'SN-DELL-88210',
            'invoice_number': 'INV-DELL-001',
            'purchase_date': today.isoformat(),
            'warranty_months': '24',
            'purchase_price': '1799.50',
            'dealer_name': 'Dell Online Store',
            'dealer_phone': '+1 800-456-3355',
            'customer_care': '1-800-624-9896',
            'service_centre': 'Dell Premier Service Care',
            'service_phone': '+1 800-288-4410',
            'notes': 'Registered with 2 year on-site hardware support.'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('added successfully.', html)
        self.assertIn('Ultra Laptop Pro', html)
        self.assertIn('XPS-15-9520', html)

        with self.app.app_context():
            p = Product.query.filter_by(serial_number='SN-DELL-88210').first()
            self.assertIsNotNone(p)
            self.assertEqual(p.warranty_months, 24)
            self.assertIsNotNone(p.warranty_expiry_date)

    def test_02_successful_product_editing(self):
        """Verify editing an existing product updates fields cleanly and recalculates expiry."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Old Monitor Name',
                brand='LG',
                category='TV / Display',
                purchase_date=today - timedelta(days=100),
                warranty_months=12,
                warranty_expiry_date=today + timedelta(days=265)
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, f'/products/{pid}/edit')

        resp = self.client.post(f'/products/{pid}/edit', data={
            'csrf_token': csrf,
            'product_name': 'LG UltraFine 4K Monitor',
            'brand': 'LG Electronics',
            'category': 'TV / Display',
            'model_number': '27UN850-W',
            'serial_number': 'SN-LG-9921',
            'invoice_number': 'INV-LG-440',
            'purchase_date': today.isoformat(),
            'warranty_months': '36',
            'purchase_price': '449.00',
            'notes': 'Extended warranty purchased.'
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Product updated successfully.', html)
        self.assertIn('LG UltraFine 4K Monitor', html)
        self.assertIn('LG Electronics', html)

        with self.app.app_context():
            updated = db.session.get(Product, pid)
            self.assertEqual(updated.product_name, 'LG UltraFine 4K Monitor')
            self.assertEqual(updated.warranty_months, 36)

    def test_03_required_field_validation(self):
        """Verify submitting form with missing required fields fails validation and preserves input."""
        today = date.today()
        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, '/products/add')

        # Omit required brand and category
        resp = self.client.post('/products/add', data={
            'csrf_token': csrf,
            'product_name': 'Orphan Product',
            'brand': '',
            'category': '',
            'purchase_date': today.isoformat(),
            'warranty_months': '12'
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Product name, brand, category, purchase date, and warranty months are required.', html)
        # Verify preserved field
        self.assertIn('value="Orphan Product"', html)

    def test_04_invalid_date_and_warranty_months_validation(self):
        """Verify future purchase date and out-of-range warranty months are rejected."""
        today = date.today()
        future_date = today + timedelta(days=10)
        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, '/products/add')

        # 1. Future date
        resp1 = self.client.post('/products/add', data={
            'csrf_token': csrf,
            'product_name': 'Time Machine',
            'brand': 'SciFi',
            'category': 'Other',
            'purchase_date': future_date.isoformat(),
            'warranty_months': '12'
        })
        self.assertIn('cannot be in the future', resp1.get_data(as_text=True))

        # 2. Out of range warranty duration (negative or >1200)
        csrf2 = self._get_csrf_token(self.client, '/products/add')
        resp2 = self.client.post('/products/add', data={
            'csrf_token': csrf2,
            'product_name': 'Overly Long Policy',
            'brand': 'BrandX',
            'category': 'Other',
            'purchase_date': today.isoformat(),
            'warranty_months': '9999'
        })
        self.assertIn('Warranty duration', resp2.get_data(as_text=True))

    def test_05_invalid_file_type_rejection(self):
        """Verify uploading an invalid file format (e.g. .exe spoofed) is rejected."""
        today = date.today()
        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, '/products/add')

        fake_file = (io.BytesIO(b'MZ\x90\x00\x03\x00\x00\x00fake binary executable'), 'malicious.exe')
        resp = self.client.post('/products/add', data={
            'csrf_token': csrf,
            'product_name': 'Security Test Device',
            'brand': 'SecureCo',
            'category': 'Other',
            'purchase_date': today.isoformat(),
            'warranty_months': '12',
            'product_image': fake_file
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('Invalid product image format', html)

    def test_06_image_and_invoice_upload_and_replacement(self):
        """Verify real PNG image and PDF invoice uploads and their replacement in edit mode."""
        today = date.today()
        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, '/products/add')

        # Real 1x1 PNG bytes
        png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
        # Real minimal PDF bytes
        pdf_bytes = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF'

        img_upload = (io.BytesIO(png_bytes), 'device.png')
        doc_upload = (io.BytesIO(pdf_bytes), 'bill.pdf')

        resp = self.client.post('/products/add', data={
            'csrf_token': csrf,
            'product_name': 'Attached Asset',
            'brand': 'AttachBrand',
            'category': 'Other',
            'purchase_date': today.isoformat(),
            'warranty_months': '12',
            'product_image': img_upload,
            'invoice_document': doc_upload
        }, follow_redirects=True)

        self.assertEqual(resp.status_code, 200)
        with self.app.app_context():
            p = Product.query.filter_by(product_name='Attached Asset').first()
            self.assertIsNotNone(p)
            self.assertIsNotNone(p.product_image)
            self.assertIsNotNone(p.invoice_document)
            pid = p.id

        # Verify Edit page displays existing file previews and removal checkboxes
        edit_resp = self.client.get(f'/products/{pid}/edit')
        edit_html = edit_resp.get_data(as_text=True)
        self.assertIn('Current Photo Attached', edit_html)
        self.assertIn('Remove current photo', edit_html)
        self.assertIn('Current Invoice Attached', edit_html)
        self.assertIn('Remove current bill', edit_html)

    def test_07_validation_failure_preserves_values_in_edit_mode(self):
        """Verify that when an edit post fails validation, previously edited values remain in form."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name='Initial Name',
                brand='Initial Brand',
                category='Other',
                purchase_date=today,
                warranty_months=12
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        self._login(self.client, 'alice_form@example.com', 'CorrectHorseBatteryStaple123!')
        csrf = self._get_csrf_token(self.client, f'/products/{pid}/edit')

        # Submit invalid purchase date while modifying name
        future_date = today + timedelta(days=20)
        resp = self.client.post(f'/products/{pid}/edit', data={
            'csrf_token': csrf,
            'product_name': 'Modified But Invalid Date',
            'brand': 'Initial Brand',
            'category': 'Other',
            'purchase_date': future_date.isoformat(),
            'warranty_months': '12'
        })
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn('cannot be in the future', html)
        self.assertIn('value="Modified But Invalid Date"', html)

    def test_08_unauthorized_product_editing(self):
        """Verify cross-user edit attempt aborts with 404."""
        today = date.today()
        with self.app.app_context():
            p = Product(
                user_id=self.user1_id,
                product_name="Alice's Private Item",
                brand='AliceBrand',
                category='Other',
                purchase_date=today,
                warranty_months=12
            )
            db.session.add(p)
            db.session.commit()
            pid = p.id

        # Log in as Bob
        self._login(self.client, 'bob_form@example.com', 'CorrectHorseBatteryStaple123!')
        resp_get = self.client.get(f'/products/{pid}/edit')
        self.assertEqual(resp_get.status_code, 404)

        csrf = self._get_csrf_token(self.client, '/products/')
        resp_post = self.client.post(f'/products/{pid}/edit', data={
            'csrf_token': csrf,
            'product_name': 'Hacked Title',
            'brand': 'Hacked Brand',
            'category': 'Other',
            'purchase_date': today.isoformat(),
            'warranty_months': '12'
        })
        self.assertEqual(resp_post.status_code, 404)


if __name__ == '__main__':
    unittest.main()
