import io
import os
from pathlib import Path
import unittest
from datetime import date
from app import create_app
from extensions import db
from models import User, Product
from routes.products import validate_file_content, resolve_secure_path


class DocumentSecurityTests(unittest.TestCase):
    def setUp(self):
        base_path = Path(__file__).resolve().parent.parent
        self.test_upload_dir = base_path / 'tests_upload_tmp'
        self.test_upload_dir.mkdir(parents=True, exist_ok=True)
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False,
            'UPLOAD_FOLDER': str(self.test_upload_dir),
            'SECRET_KEY': 'doc-security-test-secret-key-32-chars!'
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # User 1 (Owner)
            u1 = User(name='Alice Owner', email='alice@example.com')
            u1.set_password('AlicePassword123')
            db.session.add(u1)

            # User 2 (Attacker / Other user)
            u2 = User(name='Bob Attacker', email='bob@example.com')
            u2.set_password('BobPassword123')
            db.session.add(u2)
            db.session.commit()

            # Create test files on disk in private upload folder
            self.png_bytes = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4'
            self.pdf_bytes = b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF'

            self.image_filename = 'test_owner_photo.png'
            self.invoice_filename = 'test_owner_bill.pdf'

            (self.test_upload_dir / self.image_filename).write_bytes(self.png_bytes)
            (self.test_upload_dir / self.invoice_filename).write_bytes(self.pdf_bytes)

            # Assign product to User 1
            prod = Product(
                user_id=u1.id,
                product_name='Secure Laptop',
                brand='ThinkPad',
                category='Laptop / Computer',
                purchase_date=date(2026, 1, 1),
                warranty_months=12,
                product_image=self.image_filename,
                invoice_document=self.invoice_filename
            )
            prod.compute_expiry()
            db.session.add(prod)
            db.session.commit()
            self.prod_id = prod.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

        # Clean up temporary test upload directory
        if self.test_upload_dir.exists():
            for f in self.test_upload_dir.iterdir():
                try:
                    f.unlink()
                except OSError:
                    pass
            try:
                self.test_upload_dir.rmdir()
            except OSError:
                pass

    def login_user(self, email, password):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def test_authenticated_owner_can_access_attachment(self):
        """Verify that product owner can access their own photo and invoice."""
        self.login_user('alice@example.com', 'AlicePassword123')

        # 1. Access image
        resp_img = self.client.get(f'/products/{self.prod_id}/attachment/image')
        self.assertEqual(resp_img.status_code, 200)
        self.assertEqual(resp_img.data, self.png_bytes)
        self.assertEqual(resp_img.headers.get('X-Content-Type-Options'), 'nosniff')
        resp_img.close()

        # 2. Access invoice
        resp_doc = self.client.get(f'/products/{self.prod_id}/attachment/invoice')
        self.assertEqual(resp_doc.status_code, 200)
        self.assertEqual(resp_doc.data, self.pdf_bytes)
        self.assertEqual(resp_doc.headers.get('X-Content-Type-Options'), 'nosniff')
        resp_doc.close()

        # 3. Access invoice with download flag
        resp_dl = self.client.get(f'/products/{self.prod_id}/attachment/invoice?download=1')
        self.assertEqual(resp_dl.status_code, 200)
        self.assertIn('attachment', resp_dl.headers.get('Content-Disposition', ''))
        resp_dl.close()

    def test_unauthenticated_access_is_blocked(self):
        """Verify that anonymous visitors cannot access private attachments."""
        # Unauthenticated request redirects to login
        resp_img = self.client.get(f'/products/{self.prod_id}/attachment/image')
        self.assertEqual(resp_img.status_code, 302)
        self.assertIn('/login', resp_img.headers.get('Location', ''))

        resp_doc = self.client.get(f'/products/{self.prod_id}/attachment/invoice')
        self.assertEqual(resp_doc.status_code, 302)
        self.assertIn('/login', resp_doc.headers.get('Location', ''))

    def test_cross_user_access_is_blocked(self):
        """Verify that User 2 (Bob) cannot access User 1's (Alice's) documents."""
        self.login_user('bob@example.com', 'BobPassword123')

        # User 2 requesting User 1's product attachment must receive 404
        resp_img = self.client.get(f'/products/{self.prod_id}/attachment/image')
        self.assertEqual(resp_img.status_code, 404)

        resp_doc = self.client.get(f'/products/{self.prod_id}/attachment/invoice')
        self.assertEqual(resp_doc.status_code, 404)

    def test_invalid_file_content_and_spoofed_extensions_rejected(self):
        """Verify that executables or scripts disguised with valid extensions are rejected."""
        class MockFile:
            def __init__(self, filename, data):
                self.filename = filename
                self._stream = io.BytesIO(data)

            def read(self, n=-1):
                return self._stream.read(n)

            def seek(self, offset):
                return self._stream.seek(offset)

        # 1. PHP script disguised as a PNG
        fake_png = MockFile('malicious.png', b'<?php phpinfo(); ?>')
        is_valid, ext = validate_file_content(fake_png)
        self.assertFalse(is_valid)

        # 2. HTML script disguised as a PDF
        fake_pdf = MockFile('xss.pdf', b'<script>alert("evil")</script>')
        is_valid, ext = validate_file_content(fake_pdf)
        self.assertFalse(is_valid)

        # 3. Disallowed extension
        exe_file = MockFile('virus.exe', b'MZ\x90\x00\x03\x00\x00\x00')
        is_valid, ext = validate_file_content(exe_file)
        self.assertFalse(is_valid)

        # 4. Valid PNG file passes
        real_png = MockFile('valid.png', self.png_bytes)
        is_valid, ext = validate_file_content(real_png)
        self.assertTrue(is_valid)
        self.assertEqual(ext, 'png')

        # 5. Valid PDF file passes
        real_pdf = MockFile('valid.pdf', self.pdf_bytes)
        is_valid, ext = validate_file_content(real_pdf)
        self.assertTrue(is_valid)
        self.assertEqual(ext, 'pdf')

    def test_oversized_upload_limit_enforced(self):
        """Verify that requests exceeding MAX_CONTENT_LENGTH trigger HTTP 413."""
        # Temporarily configure a small upload limit (500 bytes)
        self.app.config['MAX_CONTENT_LENGTH'] = 500
        self.login_user('alice@example.com', 'AlicePassword123')

        oversized_data = b'A' * 1024  # 1 KB > 500 bytes
        resp = self.client.post('/products/add', data={
            'product_name': 'Big File Test',
            'brand': 'Test',
            'category': 'Other',
            'purchase_date': '2026-01-01',
            'warranty_months': '12',
            'product_image': (io.BytesIO(oversized_data), 'photo.png')
        }, content_type='multipart/form-data')

        self.assertEqual(resp.status_code, 413)

    def test_path_traversal_is_blocked(self):
        """Verify that path traversal attempts are detected and rejected."""
        base_dir = self.test_upload_dir

        # Attempting traversal
        with self.assertRaises((ValueError, PermissionError)):
            resolve_secure_path(base_dir, '../../../../etc/passwd')

        with self.assertRaises((ValueError, PermissionError)):
            resolve_secure_path(base_dir, '..\\..\\config.py')

        # Clean filename inside base resolves safely
        safe_path = resolve_secure_path(base_dir, 'normal_file.png')
        self.assertEqual(safe_path.parent.resolve(), base_dir.resolve())

    def test_old_public_static_urls_are_blocked(self):
        """Verify that direct access via legacy public /static/uploads/... is blocked with 404."""
        resp = self.client.get('/static/uploads/072284aa73204d84abe5da46cfd0391c_tv_photo.png')
        self.assertEqual(resp.status_code, 404)

        resp2 = self.client.get('/static/uploads/any_invoice.pdf')
        self.assertEqual(resp2.status_code, 404)

    def test_legacy_file_access_via_authenticated_route(self):
        """Verify that migrated/legacy files in static/uploads are safely resolvable via the authenticated route."""
        # Put a legacy file in static/uploads
        static_uploads = Path(self.app.root_path) / 'static' / 'uploads'
        static_uploads.mkdir(parents=True, exist_ok=True)
        legacy_name = 'legacy_bill_99999.pdf'
        legacy_file = static_uploads / legacy_name
        legacy_file.write_bytes(self.pdf_bytes)

        try:
            with self.app.app_context():
                u = User.query.filter_by(email='alice@example.com').first()
                p = Product(
                    user_id=u.id,
                    product_name='Legacy Product',
                    brand='Vintage',
                    category='Other',
                    purchase_date=date(2025, 1, 1),
                    warranty_months=12,
                    invoice_document=legacy_name
                )
                db.session.add(p)
                db.session.commit()
                legacy_pid = p.id

            self.login_user('alice@example.com', 'AlicePassword123')
            resp = self.client.get(f'/products/{legacy_pid}/attachment/invoice')
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.data, self.pdf_bytes)
            resp.close()
        finally:
            if 'resp' in locals() and hasattr(resp, 'close'):
                resp.close()
            import gc
            gc.collect()
            if legacy_file.exists():
                try:
                    legacy_file.unlink()
                except OSError:
                    pass
            try:
                static_uploads.rmdir()
            except OSError:
                pass


if __name__ == '__main__':
    unittest.main()
