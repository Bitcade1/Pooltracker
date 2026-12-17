import json
import os
import re
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from flask import Flask

import flask_app as tracker


class ProductionDashboardTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=os.path.join(tracker.basedir, 'templates'))
        app.config.update(TESTING=True, SECRET_KEY='test', SQLALCHEMY_DATABASE_URI='sqlite:///:memory:')
        tracker.db.init_app(app)
        app.url_map = tracker.app.url_map
        app.view_functions.update(tracker.app.view_functions)
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        tracker.db.create_all()
        self.client = app.test_client()
        with self.client.session_transaction() as login:
            login['worker'] = 'Test'
        self.now = datetime(2026, 7, 1, 15)
        clock = patch.object(tracker, 'london_now', return_value=self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def cnc_job(self, name, quantity, machine, utc_time, status='completed'):
        job = tracker.CncJob(name=name, quantity=quantity)
        tracker.db.session.add(tracker.CncQueueItem(
            job=job, machine_number=machine, completed_at=utc_time, status=status,
        ))

    def page(self, query=''):
        response = self.client.get('/dashboard' + query)
        self.assertEqual(200, response.status_code)
        html = response.get_data(as_text=True)
        data = json.loads(re.search(r'id="trend-data">(.*?)</script>', html)[1])
        return html, data

    def test_wood_sheets_use_the_two_source_logs_once(self):
        # Midnight in London during BST is 23:00 on the previous UTC date.
        start = datetime(2026, 6, 30, 23)
        self.cnc_job('Egger Black', 3, 1, start)
        self.cnc_job('Colour off cut', 1, 2, start)
        self.cnc_job('Body', 2, 4, start)
        self.cnc_job('Body', 5, 1, start - timedelta(seconds=1))
        self.cnc_job('Body', 100, 3, start, 'queued')
        self.cnc_job('Body', 200, 3, start + timedelta(days=1))
        for key, days in [('1', 0), ('1', 0), ('4', 1), ('2', 4)]:
            tracker.db.session.add(tracker.Cut36mmWoodSheet(
                file_key=key, recorded_at=self.now - timedelta(days=days)))
        tracker.db.session.commit()
        html, data = self.page()
        self.assertEqual([5, 8.25], data['daily']['cnc'][-2:])
        self.assertEqual([5, 8.25], data['monthly']['cnc'][-2:])
        self.assertEqual([2, 2], data['monthly']['wood36'][-2:])
        self.assertEqual(tracker.cnc_completed_quantity_total(2026, 7, 1), data['daily']['cnc'][-1])
        self.assertEqual(tracker.cut_36mm_wood_stats()[0]['sheets'], data['daily']['wood36'][-1])
        self.assertIn('10.25 sheets', html)
        self.assertIn('0 items', html)
        self.assertIn('/counting_cut_36mm_wood', html)
        self.assertIn('/cnc_dashboard', html)
        week, _ = self.page('?period=week')
        self.assertIn('16.25 sheets', week)
        self.assertEqual(4, tracker.Cut36mmWoodSheet.query.count())
        self.assertEqual(6, tracker.CncQueueItem.query.count())

    def test_production_preserves_local_dates_and_month_ranges(self):
        tracker.db.session.add(tracker.CompletedTable(
            worker='Test', start_time='08:00', finish_time='09:00', date=self.now.date(), serial_number='1'))
        tracker.db.session.add(tracker.CushionCompletedSet(
            size_label='7ft', worker='Test', stock_type='test', stock_count_after=1,
            completed_at=datetime(2026, 6, 30, 23, 55)))
        tracker.db.session.commit()
        html, data = self.page('?period=week&start_month=2026-06&end_month=2026-07')
        self.assertIn('2 items', html)
        self.assertEqual([1, 0], data['monthly']['cushions'])
        self.assertEqual([0, 1], data['monthly']['bodies'])
        _, data = self.page('?months_back=0&months_forward=1')
        self.assertEqual(['2026-07-01', '2026-08-01'], data['months'])
        _, data = self.page('?start_month=1900-01&end_month=9999-12')
        self.assertEqual(60, len(data['months']))

    def test_missing_logs_and_login(self):
        tracker.Cut36mmWoodSheet.__table__.drop(tracker.db.engine)
        html, _ = self.page()
        self.assertIn('Logs unavailable for 36mm CNC', html)
        with self.client.session_transaction() as login:
            login.clear()
        self.assertTrue(self.client.get('/dashboard').location.endswith('/login'))
