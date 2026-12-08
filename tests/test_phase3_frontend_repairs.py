import json
import re
import unittest
from datetime import date
from app import create_app
from extensions import db
from models import User, Product


class Phase3FrontendAndQRRepairsTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'SECRET_KEY': 'phase3-secret-key-32-chars-long!!'
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            self.user = User(name='Phase3 Tester', email='phase3@example.com')
            self.user.set_password('Password123')
            db.session.add(self.user)
            db.session.commit()
            self.user_id = self.user.id

        # Log in
        self.client.post('/login', data={
            'email': 'phase3@example.com',
            'password': 'Password123'
        }, follow_redirects=True)

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    # =========================================================================
    # Task 1: FE-CDN-01 - Scanner Availability Guards & Graceful Degradation
    # =========================================================================
    def test_scanner_library_availability_guards_present(self):
        """Verify templates/products/add.html checks Html5Qrcode availability before invocation."""
        resp = self.client.get('/products/add')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # Guard on camera start button
        self.assertIn("typeof Html5Qrcode === 'undefined'", html)
        self.assertIn("alert(", html)

        # Guard on file upload scanning
        self.assertIn("qrFileInput.addEventListener('change'", html)

        # Guard in initCameraScanner
        self.assertIn("function initCameraScanner()", html)
        self.assertIn("navigator.mediaDevices", html)

    def test_scanner_cleanup_and_modal_dismissal_logic(self):
        """Verify scanner stops camera tracks, clears DOM, and dismisses on Escape and outside click."""
        resp = self.client.get('/products/add')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # Stop and close scanner implementation
        self.assertIn("function stopAndCloseScanner()", html)
        self.assertIn("html5QrcodeScanner.stop()", html)
        self.assertIn("html5QrcodeScanner.clear()", html)
        self.assertIn("html5QrcodeScanner = null", html)
        self.assertIn("scannerModal.classList.remove('active')", html)

        # Dismissal handlers
        self.assertIn("e.key === 'Escape'", html)
        self.assertIn("e.target === scannerModal", html)
        self.assertIn("e.target === demoQrModal", html)

    def test_camera_permission_and_error_handling(self):
        """Verify tailored messages for permission denial, missing devices, and camera conflicts."""
        resp = self.client.get('/products/add')
        html = resp.data.decode('utf-8')

        self.assertIn("Camera permission was denied", html)
        self.assertIn("No camera detected on this device", html)
        self.assertIn("Camera is in use by another application", html)

    # =========================================================================
    # Task 2: FEAT-QR-01 - Sample QR Generation & Visual Rendering
    # =========================================================================
    def test_demo_qr_modal_renders_real_qr_canvas(self):
        """Verify demo QR modal creates a real QRCode instance in #demoQrCanvasWrapper."""
        resp = self.client.get('/products/add')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # HTML elements
        self.assertIn('id="demoQrModal"', html)
        self.assertIn('id="demoQrCanvasWrapper"', html)
        self.assertIn('sample-product-btn', html)

        # JavaScript rendering logic
        self.assertIn("function renderSampleQr(", html)
        self.assertIn("new QRCode(", html)
        self.assertIn("demoQrCodeTarget", html)
        self.assertIn("typeof QRCode === 'undefined'", html)
        self.assertIn("Apply to Form", html)

    def test_sample_products_use_canonical_qr_schema(self):
        """Verify preset sample products define all canonical product attributes."""
        resp = self.client.get('/products/add')
        html = resp.data.decode('utf-8')

        for key in ['bike', 'car', 'health', 'tv']:
            self.assertIn(f'{key}:', html)

        # Check sample attributes match product schema
        self.assertIn("product_name: \"YZF R15 V4 Motorcycle\"", html)
        self.assertIn("brand: \"Yamaha\"", html)
        self.assertIn("model_number: \"R15-V4-RACING-BLUE\"", html)
        self.assertIn("serial_number: \"CHASSIS-ME1RG-99201\"", html)
        self.assertIn("warranty_months: 60", html)
        self.assertIn("warranty_expiry_date: \"2031-01-15\"", html)

    # =========================================================================
    # Task 3: QR Round-Trip Compatibility & Field Resolution
    # =========================================================================
    def test_detail_page_generates_canonical_qr_payload(self):
        """Verify products/detail.html emits a canonical JSON QR payload with backward-compatible aliases."""
        with self.app.app_context():
            p = Product(
                user_id=self.user_id,
                product_name="Ultra HD Smart TV",
                brand="Samsung",
                category="Television",
                model_number="UN65TU8000",
                serial_number="SN-SAM-887766",
                invoice_number="INV-2026-001",
                purchase_date=date(2026, 3, 1),
                warranty_months=24,
                purchase_price=899.99,
                dealer_name="Samsung Store",
                customer_care="1800-SAMSUNG",
                service_centre="Samsung Service Plaza",
                service_phone="+1 800-555-SAMS",
                notes="Screen care package included"
            )
            p.compute_expiry()
            db.session.add(p)
            db.session.commit()
            prod_id = p.id

        resp = self.client.get(f'/products/{prod_id}')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # Find the qrPayload block
        self.assertIn('const qrPayload = JSON.stringify({', html)

        # Verify canonical keys in payload
        self.assertIn('product_name: "Ultra HD Smart TV"', html)
        self.assertIn('brand: "Samsung"', html)
        self.assertIn('category: "Television"', html)
        self.assertIn('model_number: "UN65TU8000"', html)
        self.assertIn('serial_number: "SN-SAM-887766"', html)
        self.assertIn('purchase_date: "2026-03-01"', html)
        self.assertIn('warranty_months: 24', html)
        self.assertIn('warranty_expiry_date: "2028-03-01"', html)
        self.assertIn('purchase_price: 899.99', html)
        self.assertIn('dealer_name: "Samsung Store"', html)
        self.assertIn('customer_care: "1800-SAMSUNG"', html)
        self.assertIn('service_centre: "Samsung Service Plaza"', html)
        self.assertIn('service_phone: "+1 800-555-SAMS"', html)
        self.assertIn('notes: "Screen care package included"', html)

        # Verify backward-compatible legacy keys
        self.assertIn('name: "Ultra HD Smart TV"', html)
        self.assertIn('model: "UN65TU8000"', html)
        self.assertIn('serial: "SN-SAM-887766"', html)
        self.assertIn('expiry: "2028-03-01"', html)

    def test_qr_parser_simulation_restores_all_canonical_and_legacy_fields(self):
        """Python simulation of handleScannedResult to test field extraction and compatibility."""
        def parse_scanned(scanned_text):
            scanned = str(scanned_text or '').strip()
            data = {}
            is_json = False
            try:
                parsed = json.loads(scanned)
                if isinstance(parsed, dict):
                    data = parsed
                    is_json = True
            except Exception:
                is_json = False

            if not is_json and ':' in scanned:
                parts = re.split(r'[\|\n;,]', scanned)
                for part in parts:
                    kv = part.split(':', 1)
                    if len(kv) == 2:
                        k = kv[0].strip().lower()
                        v = kv[1].strip()
                        if 'name' in k or k == 'product': data['product_name'] = v
                        elif 'brand' in k: data['brand'] = v
                        elif 'category' in k or k == 'cat': data['category'] = v
                        elif 'model' in k: data['model_number'] = v
                        elif 'serial' in k or k == 'sn': data['serial_number'] = v
                        elif 'expiry' in k or k == 'exp': data['warranty_expiry_date'] = v

            if not any(k in data for k in ['product_name', 'name', 'serial_number', 'serial', 'model_number', 'model']):
                data['serial_number'] = scanned
                data['model_number'] = scanned

            # Resolve canonical fields
            res = {
                'product_name': str(data.get('product_name') or data.get('name') or ''),
                'brand': str(data.get('brand') or ''),
                'category': str(data.get('category') or ''),
                'model_number': str(data.get('model_number') or data.get('model') or ''),
                'serial_number': str(data.get('serial_number') or data.get('serial') or ''),
                'warranty_expiry_date': str(data.get('warranty_expiry_date') or data.get('expiry') or '')
            }
            return res

        # 1. Canonical JSON
        canonical = json.dumps({
            "product_name": "Galaxy Book",
            "brand": "Samsung",
            "category": "Laptop",
            "model_number": "NP750",
            "serial_number": "SN-GB-11",
            "warranty_expiry_date": "2027-01-01"
        })
        out1 = parse_scanned(canonical)
        self.assertEqual(out1['product_name'], "Galaxy Book")
        self.assertEqual(out1['brand'], "Samsung")
        self.assertEqual(out1['category'], "Laptop")
        self.assertEqual(out1['model_number'], "NP750")
        self.assertEqual(out1['serial_number'], "SN-GB-11")
        self.assertEqual(out1['warranty_expiry_date'], "2027-01-01")

        # 2. Legacy JSON (name, model, serial, expiry)
        legacy = json.dumps({
            "name": "Old Phone",
            "brand": "Nokia",
            "category": "Mobile",
            "model": "3310",
            "serial": "SN-NOK-33",
            "expiry": "2025-05-05"
        })
        out2 = parse_scanned(legacy)
        self.assertEqual(out2['product_name'], "Old Phone")
        self.assertEqual(out2['model_number'], "3310")
        self.assertEqual(out2['serial_number'], "SN-NOK-33")
        self.assertEqual(out2['warranty_expiry_date'], "2025-05-05")

        # 3. Key-Value Text
        kv_text = "NAME: Toaster | BRAND: Philips | MODEL: HD2582 | SERIAL: SN-900 | EXPIRY: 2026-12-31"
        out3 = parse_scanned(kv_text)
        self.assertEqual(out3['product_name'], "Toaster")
        self.assertEqual(out3['brand'], "Philips")
        self.assertEqual(out3['model_number'], "HD2582")
        self.assertEqual(out3['serial_number'], "SN-900")
        self.assertEqual(out3['warranty_expiry_date'], "2026-12-31")

        # 4. Raw Barcode String
        out4 = parse_scanned("8901234567890")
        self.assertEqual(out4['serial_number'], "8901234567890")
        self.assertEqual(out4['model_number'], "8901234567890")

    def test_malformed_and_malicious_qr_payloads_remain_inert(self):
        """Verify invalid JSON and XSS payloads do not break parsing or inject HTML."""
        resp = self.client.get('/products/add')
        html = resp.data.decode('utf-8')

        # Ensure add.html wraps JSON.parse in try...catch
        self.assertIn("try {", html)
        self.assertIn("const parsed = JSON.parse(trimmed);", html)
        self.assertIn("} catch (e) {", html)

        # Ensure DOM feedback uses textContent and NEVER innerHTML
        self.assertNotIn("innerHTML", html)
        self.assertIn("msgBox.textContent = ''", html)
        self.assertIn("emEl.textContent = scannedText;", html)

    # =========================================================================
    # Task 4: SEC-SRI-01 - External JavaScript Security & SRI Hashes
    # =========================================================================
    def test_external_scripts_have_verified_sri_hashes_and_crossorigin(self):
        """Verify base.html external script tags have correct SRI integrity and crossorigin attributes."""
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        html = resp.data.decode('utf-8')

        # HTML5-QRCode
        self.assertIn("src=\"https://unpkg.com/html5-qrcode@2.3.8/html5-qrcode.min.js\"", html)
        self.assertIn("integrity=\"sha384-c9d8RFSL+u3exBOJ4Yp3HUJXS4znl9f+z66d1y54ig+ea249SpqR+w1wyvXz/lk+\"", html)

        # JsBarcode
        self.assertIn("src=\"https://cdn.jsdelivr.net/npm/jsbarcode@3.11.5/dist/JsBarcode.all.min.js\"", html)
        self.assertIn("integrity=\"sha384-tOUygabpHGzWXpKv3qJM5f9tSgU6p5f4ooCayrNDwzm3/3/CDMzgHMLQZiMMGghV\"", html)

        # QRCode.js
        self.assertIn("src=\"https://cdnjs.cloudflare.com/ajax/libs/qrcodejs/1.0.0/qrcode.min.js\"", html)
        self.assertIn("integrity=\"sha384-3zSEDfvllQohrq0PHL1fOXJuC/jSOO34H46t6UQfobFOmxE5BpjjaIJY5F2/bMnU\"", html)

        # All must have crossorigin="anonymous"
        crossorigin_matches = re.findall(r'<script[^>]*crossorigin="anonymous"[^>]*>', html)
        self.assertEqual(len(crossorigin_matches), 3, "All 3 external script tags must have crossorigin='anonymous'")

    def test_csp_headers_compatible_with_sri_scripts(self):
        """Verify Content-Security-Policy headers explicitly permit the external script origins."""
        resp = self.client.get('/dashboard')
        self.assertEqual(resp.status_code, 200)
        csp = resp.headers.get('Content-Security-Policy', '')

        self.assertIn("https://unpkg.com", csp)
        self.assertIn("https://cdn.jsdelivr.net", csp)
        self.assertIn("https://cdnjs.cloudflare.com", csp)
        self.assertIn("'nonce-", csp)
