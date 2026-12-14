import os
import unittest
from datetime import datetime
from unittest.mock import patch

from flask import Flask

import flask_app as tracker


class CushionMaintenanceTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=os.path.join(tracker.basedir, 'templates'))
        app.config.update(TESTING=True, SECRET_KEY='test-only', SQLALCHEMY_DATABASE_URI='sqlite:///:memory:')
        tracker.db.init_app(app)
        app.url_map = tracker.app.url_map
        app.view_functions.update(tracker.app.view_functions)
        app.jinja_env.filters.update(tracker.app.jinja_env.filters)
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.addCleanup(tracker.db.session.remove)
        self.enterContext(patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 14, 12)))
        self.enterContext(patch.object(tracker, 'fetch_uk_bank_holidays', return_value={}))
        tracker.db.create_all()
        tracker.ensure_cushion_workflow_tables()
        self.client = app.test_client()
        with self.client.session_transaction() as login:
            login['worker'] = 'Tester'

    def add_log(self, quantity, hour, stage='shape_cushions', size='7ft', shape=1, action='add'):
        tracker.db.session.add(tracker.CushionWorkflowLog(
            stage_key=stage, stage_label=stage, action_type=action, worker='Operator',
            size_label=size, shape_no=shape, delta=quantity, count_after=quantity,
            created_at=datetime(2026, 12, 14, hour),
        ))

    def test_all_items_use_matching_stage_and_jig_variants(self):
        for size, multiplier in [('6ft', 1), ('7ft', 10)]:
            for shape in range(1, 7):
                self.add_log(shape ** 2 * multiplier, 9, size=size, shape=shape)
        self.add_log(12, 9, 'spindle_mould', '', 0)
        self.add_log(23, 9, 'router_slot', '', 0)
        self.add_log(13, 9, 'cut_1m', '', 0)
        self.add_log(100, 9, action='correction')
        self.add_log(-2, 9, action='move_out')
        tracker.record_cushion_maintenance_changes(
            tracker.CUSHION_MAINTENANCE_ITEMS.keys(), '2026-12-13', '', 'Tester'
        )
        latest, history = tracker.cushion_maintenance_summary()
        self.assertEqual(17, len(history))
        self.assertEqual(datetime(2026, 12, 13), history[0]['changed_at'])
        for tool in ('saw_blade', 'shaping_router', 'router_bearing', 'router_brush'):
            for side in ('left', 'right'):
                self.assertEqual(1001, latest[f'{tool}_{side}']['count'])
        self.assertEqual(12, latest['spindle_moulder']['count'])
        self.assertEqual(23, latest['slot_router_1']['count'])
        self.assertEqual(23, latest['slot_router_2']['count'])
        for pair, count in [('1_6', 37), ('2_3', 13), ('4_5', 41)]:
            self.assertEqual(count, latest[f'jig_6ft_{pair}']['count'])
            self.assertEqual(count * 10, latest[f'jig_7ft_{pair}']['count'])

    def test_backdating_splits_history_without_resetting_latest_change(self):
        self.add_log(30, 8)
        self.add_log(5, 9)
        self.add_log(6, 11)
        for when in ('10:30', '09:00'):
            tracker.record_cushion_maintenance_changes(['saw_blade_left'], '2026-12-14', when, 'Tester')
        latest, history = tracker.cushion_maintenance_summary()
        self.assertEqual([6, 5], [row['count'] for row in history])
        self.assertEqual(6, latest['saw_blade_left']['count'])
        self.assertNotIn('saw_blade_right', latest)

    def test_bearing_change_restarts_only_its_own_reminder(self):
        self.add_log(1995, 10)
        tracker.record_cushion_maintenance_changes(['router_bearing_left'], '2026-12-14', '', 'Tester')
        self.add_log(10, 13)
        self.assertEqual({'Left router bearing': 10, 'Right router bearing': 2005},
                         tracker.cushion_router_bearing_counts())
        latest, _ = tracker.cushion_maintenance_summary()
        self.assertEqual(tracker.cushion_router_bearing_countdown(latest),
                         tracker.cushion_router_bearing_countdown())
        self.assertIn('right router bearing', tracker.cushion_router_bearing_reminder_message(10))

    def test_reject_invalid_changes(self):
        for keys, day, when in [
            ([], '2026-12-14', ''), (['unknown', 'saw_blade_left'], '2026-12-14', ''),
            (['saw_blade_left'], '2026-12-15', ''), (['saw_blade_left'], '2026-12-14', '12:01'),
            (['saw_blade_left'], 'invalid', ''), (['saw_blade_left'], '2026-12-14', '25:00'),
        ]:
            with self.subTest(keys=keys, day=day, when=when), self.assertRaises(ValueError):
                tracker.record_cushion_maintenance_changes(keys, day, when, 'Tester')
        self.assertEqual(0, tracker.CushionMaintenanceChange.query.count())

    def test_change_form_saves_worker_and_rolls_back_duplicate_group(self):
        url = '/counting_cushions'
        self.add_log(9, 8)
        tracker.db.session.commit()
        self.assertIn(b'Maintenance consumables', self.client.get(url).data)

        def submit(keys):
            with self.client.session_transaction() as login:
                token = login['cushion_maintenance_token']
            return self.client.post(url, data={
                'action': 'maintenance_change', 'maintenance_token': token,
                'item_key': keys, 'change_date': '2026-12-14',
            }, follow_redirects=True)

        self.assertIn(b'Recorded 2 maintenance changes', submit(['slot_router_1', 'slot_router_2']).data)
        self.assertIn(b'No changes saved', submit(['saw_blade_left', 'slot_router_1']).data)
        self.assertEqual(['Tester', 'Tester'], [row.worker for row in tracker.CushionMaintenanceChange.query])
        self.assertEqual(1, tracker.CushionWorkflowLog.query.count())
        self.assertEqual(0, tracker.CushionWorkflowCount.query.count())

    def test_admin_panels_start_closed_and_share_changes_with_counting(self):
        url = '/cushion_production_admin?batch=all'
        self.add_log(9, 8)
        tracker.db.session.commit()
        page = self.client.get(url)
        self.assertEqual(200, page.status_code)
        self.assertEqual(10, page.data.count(b'<details class="admin-panel'))
        self.assertEqual(len(tracker.CUSHION_WORKFLOW_STAGES), page.data.count(b'<details class="stage-panel"'))
        self.assertNotRegex(page.data, rb'<details\b[^>]*\bopen\b')
        self.assertEqual(17, page.data.count(b'name="item_key"'))
        with self.client.session_transaction() as login:
            token = login['cushion_maintenance_token']
        saved = self.client.post(url, data={
            'action': 'maintenance_change', 'maintenance_token': token,
            'item_key': 'jig_7ft_1_6', 'change_date': '2026-12-13',
        }, follow_redirects=True)
        self.assertEqual(url, saved.history[0].location)
        self.assertIn(b'Recorded 1 maintenance change', saved.data)
        self.assertNotRegex(saved.data, rb'<details\b[^>]*\bopen\b')
        for page in (saved, self.client.get('/counting_cushions')):
            self.assertIn(b'data-item="jig_7ft_1_6"', page.data)
            self.assertIn(b'9 so far', page.data)
        self.assertEqual(1, tracker.CushionMaintenanceChange.query.count())
