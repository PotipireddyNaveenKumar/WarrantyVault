import re
from datetime import date, timedelta
import unittest
from app import create_app
from extensions import db
from models import User, Product, ServiceHistory


class ServiceHistoryUIMODERNIZATIONTests(unittest.TestCase):
    """
    Focused test suite for modernized Service History page:
    1. Product with multiple service records renders KPI summary, timeline, and actions.
    2. Product without service records renders clean empty state.
    3. Descending chronological ordering of service records.
    4. All supported service statuses (Completed, In Progress, Pending Parts, Cancelled) render properly.
    5. Missing optional fields (technician, remarks, free repair cost) handled gracefully.
    6. Service summary metrics (total, completed, pending, total cost) calculate and format accurately.
    7. Adding a new service record with validation (required fields, non-negative cost, purchase date boundary).
    8. Deleting a service record.
    9. Secure server-side editing of service records with validation and ownership enforcement.
    10. Cross-user isolation: User A cannot view, add, edit, or delete User B's product service records.
    11. Zero emojis in rendered HTML output.
    """

    def setUp(self):
        self.app = create_app({
            'TESTING': True,
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'WTF_CSRF_ENABLED': False
        })
        self.client = self.app.test_client()

        with self.app.app_context():
            db.create_all()

            # User 1 (Primary)
            self.user1 = User(name='Naveen Tester', email='naveen@example.com')
            self.user1.set_password('Password123!')
            db.session.add(self.user1)

            # User 2 (Isolation)
            self.user2 = User(name='Bob Other', email='bob@example.com')
            self.user2.set_password('Password123!')
            db.session.add(self.user2)

            db.session.commit()
            self.user1_id = self.user1.id
            self.user2_id = self.user2.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()
            db.engine.dispose()

    def _login(self, email, password='Password123!'):
        return self.client.post('/login', data={
            'email': email,
            'password': password
        }, follow_redirects=True)

    def _create_product(self, user_id, name='Test Laptop', brand='Dell', category='Laptop / Computer',
                        purchase_date=None, service_centre='Dell Authorized Care Center'):
        p_date = purchase_date or (date.today() - timedelta(days=200))
        prod = Product(
            user_id=user_id,
            product_name=name,
            brand=brand,
            category=category,
            model_number='XPS-15',
            serial_number='DL-XPS-9988',
            purchase_date=p_date,
            warranty_months=12,
            service_centre=service_centre
        )
        prod.compute_expiry()
        db.session.add(prod)
        db.session.commit()
        return prod

    def _create_service_record(self, product_id, service_date, issue, technician=None,
                               repair_cost=0.0, status='Completed', remarks=None):
        rec = ServiceHistory(
            product_id=product_id,
            service_date=service_date,
            issue=issue,
            technician=technician,
            repair_cost=repair_cost,
            status=status,
            remarks=remarks
        )
        db.session.add(rec)
        db.session.commit()
        return rec

    # -------------------------------------------------------------
    # 1. Product with multiple service records & KPI summary
    # -------------------------------------------------------------
    def test_product_with_multiple_service_records(self):
        """Page displays product header, 4 KPI stat cards, and timeline entries."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Dell XPS 15')
            pid = p.id
            self._create_service_record(pid, date.today() - timedelta(days=60), 'Battery replacement', 'Alex', 4500.0, 'Completed', 'New OEM battery')
            self._create_service_record(pid, date.today() - timedelta(days=20), 'Keyboard cleaning', 'Sarah', 500.0, 'Completed')
            self._create_service_record(pid, date.today() - timedelta(days=5), 'Screen flickering', 'Dave', 0.0, 'In Progress', 'Ordered display cable')

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        # Header info
        self.assertIn('Dell XPS 15', html)
        self.assertIn('Dell', html)
        self.assertIn('XPS-15', html)
        self.assertIn('DL-XPS-9988', html)

        # 4 KPI Stat values
        self.assertIn('<div class="stat-val">3</div>', html)  # Total
        self.assertIn('<div class="stat-val" style="color:var(--success)">2</div>', html)  # Completed
        self.assertIn('<div class="stat-val" style="color:var(--warning)">1</div>', html)  # Pending/In Progress
        self.assertIn('₹ 5,000.00', html)  # Total cost: 4500 + 500 + 0

        # Timeline entries
        self.assertIn('Battery replacement', html)
        self.assertIn('Keyboard cleaning', html)
        self.assertIn('Screen flickering', html)
        self.assertIn('New OEM battery', html)
        self.assertIn('Ordered display cable', html)
        self.assertIn('Free / Under Warranty', html)
        self.assertIn('Dell Authorized Care Center', html)

    # -------------------------------------------------------------
    # 2. Product without service records (Empty State)
    # -------------------------------------------------------------
    def test_product_without_service_records_empty_state(self):
        """Page displays clean empty state when no service records exist."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Pristine TV')
            pid = p.id

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('No Service History Recorded', html)
        self.assertIn('Log First Service Record', html)
        self.assertIn('<div class="stat-val">0</div>', html)
        self.assertIn('₹ 0.00', html)

    # -------------------------------------------------------------
    # 3. Descending Chronological Ordering
    # -------------------------------------------------------------
    def test_chronological_ordering_descending(self):
        """Most recent service log must appear before older log in timeline."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Test Sorter')
            pid = p.id
            self._create_service_record(pid, date.today() - timedelta(days=100), 'Old Issue 100 Days Ago')
            self._create_service_record(pid, date.today() - timedelta(days=10), 'New Issue 10 Days Ago')
            self._create_service_record(pid, date.today() - timedelta(days=50), 'Middle Issue 50 Days Ago')

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        html = resp.get_data(as_text=True)

        pos_new = html.find('New Issue 10 Days Ago')
        pos_mid = html.find('Middle Issue 50 Days Ago')
        pos_old = html.find('Old Issue 100 Days Ago')

        self.assertTrue(pos_new < pos_mid < pos_old, "Records must be sorted descending by service_date")

    # -------------------------------------------------------------
    # 4. All Supported Service Statuses
    # -------------------------------------------------------------
    def test_all_supported_service_statuses(self):
        """Verify badges for Completed, In Progress, Pending Parts, and Cancelled."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Status Device')
            pid = p.id
            self._create_service_record(pid, date.today() - timedelta(days=4), 'Log 1', status='Completed')
            self._create_service_record(pid, date.today() - timedelta(days=3), 'Log 2', status='In Progress')
            self._create_service_record(pid, date.today() - timedelta(days=2), 'Log 3', status='Pending Parts')
            self._create_service_record(pid, date.today() - timedelta(days=1), 'Log 4', status='Cancelled')

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        html = resp.get_data(as_text=True)

        self.assertIn('<span class="badge success">\n                        Completed\n                      </span>', html)
        self.assertIn('In Progress', html)
        self.assertIn('Pending Parts', html)
        self.assertIn('Cancelled', html)

    # -------------------------------------------------------------
    # 5. Missing Optional Fields Handled Gracefully
    # -------------------------------------------------------------
    def test_missing_optional_fields_handled_gracefully(self):
        """Records without technician, remarks, or cost render without errors."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Barebone Product')
            pid = p.id
            self._create_service_record(pid, date.today() - timedelta(days=5), 'Routine Diagnostic', technician=None, repair_cost=0.0, remarks=None)

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)

        self.assertIn('Routine Diagnostic', html)
        self.assertIn('Free / Under Warranty', html)
        self.assertNotIn('None', html)

    # -------------------------------------------------------------
    # 6. Adding a New Service Record & Validations
    # -------------------------------------------------------------
    def test_add_service_record_and_validations(self):
        """Adding a service record validates required fields, dates, and negative costs."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Add Target', purchase_date=date(2026, 1, 1))
            pid = p.id

        self._login('naveen@example.com')

        # 1. Missing required issue
        r1 = self.client.post(f'/service/{pid}/add', data={
            'service_date': '2026-03-01',
            'issue': ''
        }, follow_redirects=True)
        self.assertIn('Service date and issue are required.', r1.get_data(as_text=True))

        # 2. Date before purchase date
        r2 = self.client.post(f'/service/{pid}/add', data={
            'service_date': '2025-12-01',
            'issue': 'Pre-purchase repair'
        }, follow_redirects=True)
        self.assertIn('Service date cannot be earlier than the product purchase date', r2.get_data(as_text=True))

        # 3. Negative repair cost
        r3 = self.client.post(f'/service/{pid}/add', data={
            'service_date': '2026-03-01',
            'issue': 'Negative cost bug',
            'repair_cost': '-100.00'
        }, follow_redirects=True)
        self.assertIn('Repair cost cannot be negative.', r3.get_data(as_text=True))

        # 4. Valid record creation
        r4 = self.client.post(f'/service/{pid}/add', data={
            'service_date': '2026-03-01',
            'issue': 'Replaced cooling fan',
            'technician': 'Tech Master',
            'repair_cost': '1250.50',
            'status': 'Completed',
            'remarks': 'Runs cool and quiet now'
        }, follow_redirects=True)
        self.assertIn('Service record saved.', r4.get_data(as_text=True))

        with self.app.app_context():
            created = ServiceHistory.query.filter_by(product_id=pid).first()
            self.assertIsNotNone(created)
            self.assertEqual(created.issue, 'Replaced cooling fan')
            self.assertEqual(created.repair_cost, 1250.50)
            self.assertEqual(created.technician, 'Tech Master')

    # -------------------------------------------------------------
    # 7. Editing a Service Record
    # -------------------------------------------------------------
    def test_edit_service_record(self):
        """Editing an existing service record updates values and validates fields."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Editable Device', purchase_date=date(2026, 1, 1))
            pid = p.id
            rec = self._create_service_record(pid, date(2026, 2, 1), 'Initial Diagnosis', technician='Old Tech', repair_cost=500.0)
            rec_id = rec.id

        self._login('naveen@example.com')

        # 1. Edit with invalid negative cost
        r_neg = self.client.post(f'/service/{pid}/edit/{rec_id}', data={
            'service_date': '2026-02-05',
            'issue': 'Updated Issue',
            'repair_cost': '-25.00'
        }, follow_redirects=True)
        self.assertIn('Repair cost cannot be negative.', r_neg.get_data(as_text=True))

        # 2. Edit with invalid date before purchase
        r_date = self.client.post(f'/service/{pid}/edit/{rec_id}', data={
            'service_date': '2025-11-01',
            'issue': 'Updated Issue'
        }, follow_redirects=True)
        self.assertIn('Service date cannot be earlier than the product purchase date', r_date.get_data(as_text=True))

        # 3. Successful edit
        r_ok = self.client.post(f'/service/{pid}/edit/{rec_id}', data={
            'service_date': '2026-02-15',
            'issue': 'Motherboard component replaced',
            'technician': 'Senior Tech Jenny',
            'repair_cost': '3400.00',
            'status': 'Completed',
            'remarks': 'Replaced capacitor C42 and tested for 24h'
        }, follow_redirects=True)
        self.assertIn('Service record updated successfully.', r_ok.get_data(as_text=True))

        with self.app.app_context():
            updated = db.session.get(ServiceHistory, rec_id)
            self.assertEqual(updated.service_date, date(2026, 2, 15))
            self.assertEqual(updated.issue, 'Motherboard component replaced')
            self.assertEqual(updated.technician, 'Senior Tech Jenny')
            self.assertEqual(updated.repair_cost, 3400.00)
            self.assertEqual(updated.remarks, 'Replaced capacitor C42 and tested for 24h')

    # -------------------------------------------------------------
    # 8. Deleting a Service Record
    # -------------------------------------------------------------
    def test_delete_service_record(self):
        """Deleting a service record removes it permanently."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Delete Target')
            pid = p.id
            rec = self._create_service_record(pid, date.today(), 'Delete Me')
            rec_id = rec.id

        self._login('naveen@example.com')
        resp = self.client.post(f'/service/{pid}/delete/{rec_id}', follow_redirects=True)
        self.assertIn('Service record deleted.', resp.get_data(as_text=True))

        with self.app.app_context():
            self.assertIsNone(db.session.get(ServiceHistory, rec_id))

    # -------------------------------------------------------------
    # 9. Cross-User Access Isolation
    # -------------------------------------------------------------
    def test_cross_user_service_isolation(self):
        """User 1 cannot view, add, edit, or delete User 2's service records."""
        with self.app.app_context():
            p2 = self._create_product(self.user2_id, name='Bob Confidential Laptop')
            p2_id = p2.id
            rec2 = self._create_service_record(p2_id, date.today(), 'Bob Private Repair')
            rec2_id = rec2.id

        # Log in as User 1
        self._login('naveen@example.com')

        # 1. Cannot view Bob's service history
        r_view = self.client.get(f'/service/{p2_id}')
        self.assertEqual(r_view.status_code, 404)

        # 2. Cannot add to Bob's product
        r_add = self.client.post(f'/service/{p2_id}/add', data={
            'service_date': '2026-03-01',
            'issue': 'Intruder log'
        })
        self.assertEqual(r_add.status_code, 404)

        # 3. Cannot edit Bob's service record
        r_edit = self.client.post(f'/service/{p2_id}/edit/{rec2_id}', data={
            'service_date': '2026-03-01',
            'issue': 'Intruder edit'
        })
        self.assertEqual(r_edit.status_code, 404)

        # 4. Cannot delete Bob's service record
        r_del = self.client.post(f'/service/{p2_id}/delete/{rec2_id}')
        self.assertEqual(r_del.status_code, 404)

        # Verify Bob's record remains intact
        with self.app.app_context():
            self.assertIsNotNone(db.session.get(ServiceHistory, rec2_id))

    # -------------------------------------------------------------
    # 10. Zero Emojis in Rendered Output
    # -------------------------------------------------------------
    def test_zero_emojis_in_service_history(self):
        """Rendered Service History page must have zero emojis."""
        with self.app.app_context():
            p = self._create_product(self.user1_id, name='Emoji Check Product')
            pid = p.id
            self._create_service_record(pid, date.today(), 'Screen maintenance')

        self._login('naveen@example.com')
        resp = self.client.get(f'/service/{pid}')
        html = resp.get_data(as_text=True)

        # Standard Unicode emoji pictorial ranges
        emoji_pattern = re.compile(
            r'[\U0001F600-\U0001F64F]'  # emoticons
            r'|[\U0001F300-\U0001F5FF]'  # symbols & pictographs
            r'|[\U0001F680-\U0001F6FF]'  # transport & map symbols
            r'|[\U0001F1E0-\U0001F1FF]'  # flags
            r'|[\U00002702-\U000027B0]'  # dingbats
            r'|[\U0001F900-\U0001F9FF]'  # supplemental symbols & pictographs
            r'|[\U0001FA70-\U0001FAFF]'  # extended-A pictographs
        )
        emojis_found = emoji_pattern.findall(html)
        self.assertEqual(emojis_found, [], f"Found emojis in rendered service history: {emojis_found}")

        # Common legacy emojis previously in service history
        for legacy_emoji in ['👁️', '←', '➕', '💾', '📋', '📅', '👨‍🔧', '📝', '🗑️', '🛠️']:
            if legacy_emoji == '←':
                continue  # plain unicode arrow
            self.assertNotIn(legacy_emoji, html, f"Found legacy emoji {legacy_emoji} in service history")


if __name__ == '__main__':
    unittest.main()

