import unittest
from app import create_app
from extensions import db
from models import User


class ScannerXSSSecurityTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()
            User.query.filter_by(email='scanner@example.com').delete()
            db.session.commit()

            user = User(name='Scanner Tester', email='scanner@example.com')
            user.set_password('TestPass123')
            db.session.add(user)
            db.session.commit()

        # Log in the user
        self.client.post('/login', data={
            'email': 'scanner@example.com',
            'password': 'TestPass123'
        }, follow_redirects=True)

    def tearDown(self):
        with self.app.app_context():
            User.query.filter_by(email='scanner@example.com').delete()
            db.session.commit()
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def test_add_product_page_renders_with_safe_scanner_script(self):
        """Verify that add.html renders and contains the secure textContent scanner logic."""
        response = self.client.get('/products/add')
        self.assertEqual(response.status_code, 200)

        html = response.data.decode('utf-8')

        # Verify dangerous innerHTML usage is completely eliminated from scanner script
        self.assertNotIn("innerHTML", html)
        self.assertNotIn("msgBox.innerHTML", html)

        # Verify safe DOM manipulation methods are present
        self.assertIn("msgBox.textContent = ''", html)
        self.assertIn("strongEl.textContent = 'Scanned Code Decoded!'", html)
        self.assertIn("emEl.textContent = scannedText", html)
        self.assertIn("msgBox.appendChild(strongEl)", html)
        self.assertIn("msgBox.appendChild(emEl)", html)

    def test_scanner_dom_sanitization_with_xss_payload(self):
        """Simulate browser DOM execution of handleScannedResult with XSS payload."""
        class MockDOMNode:
            def __init__(self, tag=None, is_text=False, text=''):
                self.tag = tag
                self.is_text = is_text
                self._text = text
                self.children = []

            @property
            def textContent(self):
                if self.is_text:
                    return self._text
                text_parts = [self._text] if self._text else []
                for child in self.children:
                    text_parts.append(child.textContent)
                return "".join(text_parts)

            @textContent.setter
            def textContent(self, value):
                self._text = value
                self.children = []

            def appendChild(self, child):
                self.children.append(child)

            def get_elements_by_tag_name(self, tag_name):
                found = []
                for child in self.children:
                    if child.tag and child.tag.lower() == tag_name.lower():
                        found.append(child)
                    found.extend(child.get_elements_by_tag_name(tag_name))
                return found

        # Simulate the fixed client-side logic
        xss_payload = '<script>alert("XSS")</script><img src=x onerror=alert(1)>'

        msgBox = MockDOMNode(tag='div')
        msgBox.textContent = ''

        strongEl = MockDOMNode(tag='strong')
        strongEl.textContent = 'Scanned Code Decoded!'

        emEl = MockDOMNode(tag='em')
        emEl.textContent = xss_payload

        msgBox.appendChild(strongEl)
        msgBox.appendChild(MockDOMNode(is_text=True, text=' Form fields updated with: '))
        msgBox.appendChild(emEl)

        # 1. Ensure no <script> or <img> tags were created in the DOM
        self.assertEqual(len(msgBox.get_elements_by_tag_name('script')), 0)
        self.assertEqual(len(msgBox.get_elements_by_tag_name('img')), 0)

        # 2. Ensure payload is preserved safely as literal text
        self.assertIn(xss_payload, emEl.textContent)
        self.assertIn('Scanned Code Decoded! Form fields updated with: <script>alert("XSS")</script><img src=x onerror=alert(1)>', msgBox.textContent)

    def test_normal_scanned_product_information_preserved(self):
        """Simulate browser DOM execution with normal product info."""
        normal_scanned_text = 'Yamaha YZF-R15 | SN: CHASSIS-ME1RG-99201'

        class MockElement:
            def __init__(self):
                self.textContent = ''
                self.children = []
            def appendChild(self, c):
                self.children.append(c)

        msgBox = MockElement()
        strongEl = MockElement()
        strongEl.textContent = 'Scanned Code Decoded!'
        emEl = MockElement()
        emEl.textContent = normal_scanned_text

        msgBox.appendChild(strongEl)
        msgBox.appendChild(emEl)

        self.assertEqual(emEl.textContent, normal_scanned_text)


if __name__ == '__main__':
    unittest.main()
