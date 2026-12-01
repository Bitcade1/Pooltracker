import os
import tempfile
import unittest
from datetime import date, datetime
from unittest.mock import patch

from flask import Flask

import flask_app as tracker
from api_routes import VALID_PARTS


class Cut36mmWoodTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = Flask(__name__, template_folder=os.path.join(tracker.basedir, 'templates'))
        cls.app.config.update(
            TESTING=True, SECRET_KEY='test-only',
            SQLALCHEMY_DATABASE_URI='sqlite:///:memory:',
            SQLALCHEMY_TRACK_MODIFICATIONS=False,
        )
        tracker.db.init_app(cls.app)
        cls.app.url_map = tracker.app.url_map
        cls.app.view_functions.update(tracker.app.view_functions)
        cls.app.jinja_env.filters.update(tracker.app.jinja_env.filters)
        cls.app.after_request(tracker.prevent_stale_count_pages)

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        tracker.db.create_all()
        tracker.db.session.add(tracker.MDFInventory(plain_mdf=0, black_mdf=0, plain_mdf_36=1000))
        tracker.db.session.commit()
        holidays = patch.object(tracker, 'fetch_uk_bank_holidays', return_value={})
        holidays.start()
        self.addCleanup(holidays.stop)
        self.client = self.app.test_client()
        with self.client.session_transaction() as login_session:
            login_session['worker'] = 'CNC Operator'

    def tearDown(self):
        tracker.db.session.remove()
        tracker.db.drop_all()
        self.context.pop()

    def post(self, **data):
        return self.client.post(
            '/counting_cut_36mm_wood', data=data,
            headers={'Accept': 'application/json'},
        )

    def mdf_token(self):
        self.assertEqual(200, self.client.get('/counting_cut_36mm_wood').status_code)
        with self.client.session_transaction() as login_session:
            return login_session['cut_36mm_mdf_csrf']

    def test_each_cnc_file_adds_its_confirmed_yield(self):
        expected = {'6_long': 0, '6_short': 0, '7_long': 0, '7_short': 0}
        for sheet_count, (key, delta) in enumerate([
            ('1', {'6_long': 8, '6_short': 3}),
            ('2', {'6_short': 16}),
            ('3', {'7_long': 8, '7_short': 2}),
            ('4', {'7_short': 16}),
        ], start=1):
            with self.subTest(key=key):
                for part, amount in delta.items():
                    expected[part] += amount
                response = self.post(key_code=key)
                self.assertEqual(200, response.status_code)
                self.assertEqual(expected, response.json['counts'])
                self.assertEqual(sheet_count, response.json['stats'][0]['sheets'])
                self.assertEqual(1000 - sheet_count, response.json['mdf']['sheets'])
        self.assertEqual(6, len(response.json['log']))

    def test_mdf_delivery_pace_and_projection_update_with_cuts(self):
        tracker.MDFInventory.query.one().plain_mdf_36 = 0
        tracker.db.session.commit()
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 1, 9)):
            token = self.mdf_token()
            added = self.post(action='add_mdf_sheets', sheets='15', csrf_token=token)
            self.assertEqual(200, added.status_code)
            plan = added.json['mdf']
            self.assertEqual((15, 14, 2, '2026-12-18'), (
                plan['sheets'], plan['working_days'], plan['sheets_per_day'], plan['deadline'],
            ))
            self.assertEqual(0, tracker.Cut36mmWoodSheet.query.count())
            next_key = added.json['cnc_queue']['cuts'][0]['key_code']
            cut = self.post(key_code=next_key)
            self.assertEqual((14, 1), (cut.json['mdf']['sheets'], cut.json['mdf']['sheets_per_day']))
            self.assertEqual(plan['total_rails'], cut.json['mdf']['total_rails'])
            self.post(action='adjust', part_key='6_long', amount='10')
            self.assertEqual(14, tracker.MDFInventory.query.one().plain_mdf_36)
            self.assertEqual(1, tracker.Cut36mmWoodSheet.query.count())
            inventory_page = self.client.get('/admin/mdf_inventory')
            self.assertIn(b'36mm Plain MDF: 14', inventory_page.data)

    def test_mdf_plan_stops_at_the_deadline_and_excludes_holidays(self):
        with patch.object(tracker, 'fetch_uk_bank_holidays', return_value={12: [date(2026, 12, 17)]}), \
                patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 16, 9)):
            result = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
            self.assertEqual(2, result.json['mdf']['working_days'])
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 18, 17)):
            result = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
            self.assertEqual(0, result.json['mdf']['working_days'])
            self.assertIsNone(result.json['mdf']['sheets_per_day'])

    def test_mdf_plan_shows_sets_from_cut_stock_and_additional_sets_from_uncut_sheets(self):
        tracker.MDFInventory.query.one().plain_mdf_36 = 22
        tracker.db.session.add_all(
            tracker.new_printed_parts_snapshot(tracker.CUT_36MM_WOOD_PARTS[part], count)
            for part, count in [('6_long', 42), ('6_short', 40), ('7_long', 98), ('7_short', 101)]
        )
        tracker.db.session.add_all(
            tracker.TopRailPieceCount(part_key=part, count=count)
            for part, count in [
                ('black_6_long', 8), ('black_6_short', 6), ('grey_oak_7_long', 19), ('grey_oak_7_short', 17),
                ('stone_7_short', 100), ('rustic_oak_7_long', 100),
            ]
        )
        tracker.db.session.commit()
        response = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        plan = response.json['mdf']
        self.assertEqual((69, 64, 11, 144), (
            plan['current_rails'], plan['additional_rails'], plan['top_rail_piece_sets'], plan['total_rails'],
        ))
        self.assertEqual((23, 57), (plan['in_stock_rails_6ft'], plan['in_stock_rails_7ft']))
        self.assertEqual((35, 109), (plan['rails_6ft'], plan['rails_7ft']))
        top_rail_page = self.client.get('/top_rail_pieces')
        self.assertIn(b'Count Top Rail Pieces - Max: <strong style="color: red;">11</strong>', top_rail_page.data)

        page = self.client.get('/counting_cut_36mm_wood')
        self.assertIn(b'data-mdf-field="current_rails">69</strong>', page.data)
        self.assertIn(b'data-mdf-field="additional_rails">64</strong>', page.data)
        self.assertIn(b'data-mdf-field="top_rail_piece_sets">11</strong>', page.data)
        self.assertIn(b'data-mdf-field="in_stock_rails_6ft">23</strong>', page.data)
        self.assertIn(b'data-mdf-field="in_stock_rails_7ft">57</strong>', page.data)

    def test_mdf_plan_counts_a_set_once_when_its_pieces_move_to_top_rail_stock(self):
        tracker.MDFInventory.query.one().plain_mdf_36 = 0
        tracker.db.session.commit()
        self.post(action='set', part_key='6_long', amount='2')
        before = self.post(action='set', part_key='6_short', amount='2').json['mdf']
        self.assertEqual((1, 0, 1), (before['current_rails'], before['top_rail_piece_sets'], before['total_rails']))
        self.assertEqual(1, before['in_stock_rails_6ft'])

        update = self.client.post('/top_rail_pieces', data={'piece_black_6_long': '2', 'piece_black_6_short': '2'})
        self.assertEqual(303, update.status_code)
        after = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'}).json['mdf']
        self.assertEqual((0, 1, 1), (after['current_rails'], after['top_rail_piece_sets'], after['total_rails']))
        self.assertEqual(1, after['in_stock_rails_6ft'])

    def test_mdf_count_can_be_set_directly_and_respects_a_concurrent_cut(self):
        token = self.mdf_token()
        self.assertEqual(200, self.post(key_code='1').status_code)
        form = {'action': 'set_mdf_sheets', 'sheets': '31', 'expected_sheets': '1000', 'csrf_token': token}
        conflict = self.post(**form)
        self.assertEqual(409, conflict.status_code)
        self.assertEqual(999, conflict.json['mdf']['sheets'])

        form['expected_sheets'] = '999'
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 1, 9)):
            saved = self.post(**form)
            self.assertEqual(200, saved.status_code)
            self.assertEqual((31, 3), (saved.json['mdf']['sheets'], saved.json['mdf']['sheets_per_day']))
        form.update(sheets='0', expected_sheets='31')
        saved = self.client.post('/counting_cut_36mm_wood', data=form, follow_redirects=True)
        self.assertIn(b'Uncut 36mm MDF count set to 0.', saved.data)
        self.assertEqual(0, tracker.MDFInventory.query.one().plain_mdf_36)
        self.assertEqual(1, tracker.Cut36mmWoodSheet.query.count())

    def test_mdf_stock_guards_leave_cut_and_delivery_records_unchanged(self):
        tracker.MDFInventory.query.one().plain_mdf_36 = 0
        tracker.db.session.commit()
        token = self.mdf_token()
        self.assertEqual(400, self.post(key_code='1').status_code)
        self.assertEqual(0, tracker.Cut36mmWoodSheet.query.count())
        self.assertEqual({'6_long': 0, '6_short': 0, '7_long': 0, '7_short': 0}, tracker.cut_36mm_wood_counts())
        for quantity in ('0', '-3', '1.5', '9223372036854775808'):
            self.assertEqual(400, self.post(action='add_mdf_sheets', sheets=quantity, csrf_token=token).status_code)
        self.assertEqual(400, self.post(action='add_mdf_sheets', sheets='3').status_code)
        self.assertEqual(400, self.post(action='set_mdf_sheets', sheets='3', expected_sheets='0').status_code)
        with self.client.session_transaction() as login_session:
            login_session.clear()
        self.assertEqual(403, self.post(action='add_mdf_sheets', sheets='3', csrf_token=token).status_code)
        self.assertEqual(403, self.post(action='set_mdf_sheets', sheets='3', expected_sheets='0', csrf_token=token).status_code)
        self.assertEqual(0, tracker.MDFInventory.query.one().plain_mdf_36)

    def test_remove_keys_remove_one_piece_and_never_reverse_whole_batches(self):
        for key in '1234':
            self.post(key_code=key)
        for key in '7890':
            self.assertEqual(200, self.post(key_code=key).status_code)
        self.assertEqual(
            {'6_long': 7, '6_short': 18, '7_long': 7, '7_short': 17},
            tracker.cut_36mm_wood_counts(),
        )

    def test_empty_stock_removal_is_rejected_without_a_log(self):
        for key in '7890':
            response = self.post(key_code=key)
            self.assertEqual(400, response.status_code)
            self.assertFalse(response.json['success'])
            self.assertEqual([], response.json['log'])
        self.assertEqual(0, tracker.PrintedPartsCount.query.count())

    def test_manual_add_remove_and_set_persist_across_page_visits(self):
        self.post(action='adjust', part_key='7_long', amount='25')
        self.post(action='adjust', part_key='7_long', amount='-3')
        response = self.post(action='set', part_key='6_short', amount='42')
        self.assertEqual(42, response.json['counts']['6_short'])
        self.assertEqual(22, response.json['counts']['7_long'])
        self.assertEqual(200, self.client.get('/counting_cut_36mm_wood').status_code)
        refreshed = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual(response.json['counts'], refreshed.json['counts'])
        self.assertEqual('no-store', refreshed.headers['Cache-Control'])

    def test_invalid_inputs_and_over_removal_leave_stock_unchanged(self):
        self.post(key_code='3')
        before = tracker.cut_36mm_wood_counts()
        row_count = tracker.PrintedPartsCount.query.count()
        for data in [
            {'key_code': '5'}, {'key_code': 'bad', 'action': 'adjust', 'part_key': '7_long', 'amount': '5'},
            {'action': 'adjust', 'part_key': 'unknown', 'amount': '1'},
            {'action': 'adjust', 'part_key': '7_long', 'amount': '-9'},
            {'action': 'adjust', 'part_key': '7_long', 'amount': '0'},
            {'action': 'set', 'part_key': '7_long', 'amount': '-1'},
            {'action': 'set', 'part_key': '7_long', 'amount': '1.5'},
            {'action': 'adjust', 'part_key': '7_long', 'amount': ''},
            {'action': 'delete'},
        ]:
            with self.subTest(data=data):
                self.assertEqual(400, self.post(**data).status_code)
                self.assertEqual(before, tracker.cut_36mm_wood_counts())
                self.assertEqual(row_count, tracker.PrintedPartsCount.query.count())

    def test_page_seeds_only_missing_parts_and_hides_log_by_default(self):
        tracker.db.session.add(tracker.new_printed_parts_snapshot(tracker.CUT_36MM_WOOD_PARTS['6_long'], 12))
        tracker.db.session.commit()
        for _ in range(2):
            response = self.client.get('/counting_cut_36mm_wood')
            self.assertEqual(200, response.status_code)
        self.assertEqual(4, tracker.PrintedPartsCount.query.count())
        self.assertEqual(12, tracker.cut_36mm_wood_counts()['6_long'])
        self.assertIn(b'<details class="panel wood-log">', response.data)
        self.assertNotIn(b'<details class="panel wood-log" open', response.data)

    def test_log_orders_equal_timestamps_by_id_and_ignores_no_change(self):
        recorded_at = datetime(2026, 10, 13, 10, 30)
        with patch.object(tracker, 'london_now', return_value=recorded_at):
            self.post(action='adjust', part_key='6_long', amount='5')
            self.post(action='adjust', part_key='6_long', amount='-2')
            response = self.post(action='set', part_key='6_long', amount='3')
        self.assertEqual(3, response.json['counts']['6_long'])
        self.assertEqual([-2, 5], [entry['delta'] for entry in response.json['log']])

    def test_shortcuts_and_manual_forms_work_without_javascript(self):
        response = self.client.post('/counting_cut_36mm_wood', data={'key_code': '1'})
        self.assertEqual(303, response.status_code)
        self.assertEqual(8, tracker.cut_36mm_wood_counts()['6_long'])
        response = self.client.post('/counting_cut_36mm_wood', data={
            'action': 'adjust', 'part_key': '6_long', 'amount': '10',
        }, follow_redirects=True)
        self.assertEqual(200, response.status_code)
        self.assertEqual(18, tracker.cut_36mm_wood_counts()['6_long'])

    def test_logged_out_page_polling_and_stock_updates_work(self):
        with self.client.session_transaction() as login_session:
            login_session.clear()
        page = self.client.get('/counting_cut_36mm_wood')
        self.assertEqual(200, page.status_code)
        self.assertNotIn(b'type="password"', page.data)
        response = self.post(key_code='1')
        self.assertEqual(200, response.status_code)
        self.assertEqual(8, response.json['counts']['6_long'])
        self.assertTrue(response.json['log'])
        refresh = self.client.get(
            '/counting_cut_36mm_wood', headers={'Accept': 'application/json'},
        )
        self.assertEqual(200, refresh.status_code)
        self.assertEqual(response.json['counts'], refresh.json['counts'])
        with self.client.session_transaction() as login_session:
            self.assertNotIn('worker', login_session)

    def test_logged_out_forms_and_queue_focus_work_without_unlocking_other_pages(self):
        with self.client.session_transaction() as login_session:
            login_session.clear()
        response = self.client.post('/counting_cut_36mm_wood', data={
            'action': 'set', 'part_key': '6_long', 'amount': '12',
        }, follow_redirects=True)
        self.assertEqual(200, response.status_code)
        self.assertEqual(12, tracker.cut_36mm_wood_counts()['6_long'])
        response = self.post(action='set_focus', focus='6ft')
        self.assertEqual(200, response.status_code)
        self.assertEqual('6ft', response.json['cnc_queue']['focus'])
        self.assertEqual('6ft', self.client.get_cookie('cut_36mm_queue_focus').value)
        self.assertEqual(302, self.client.get('/counting_wood').status_code)
        with self.client.session_transaction() as login_session:
            self.assertNotIn('worker', login_session)

    def test_inventory_and_api_expose_new_parts(self):
        self.post(key_code='1')
        inventory = self.client.get('/inventory')
        self.assertEqual(200, inventory.status_code)
        self.assertIn(b'Cut 36mm Wood - 6ft Long', inventory.data)
        summary = self.client.get('/api/inventory/summary', headers={'X-API-Token': 'bitcade_api_key_1'})
        self.assertEqual(200, summary.status_code)
        self.assertEqual(tracker.cut_36mm_wood_counts(), summary.json['cut_36mm_wood_current'])
        self.assertTrue(set(tracker.CUT_36MM_WOOD_PART_NAMES).issubset(VALID_PARTS))

    def test_queue_is_below_totals_and_updates_after_counts_change(self):
        page = self.client.get('/counting_cut_36mm_wood')
        self.assertLess(page.data.index(b'id="count-7_short"'), page.data.index(b'id="cnc-queue-body"'))
        initial = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual('3', initial.json['cnc_queue']['cuts'][0]['key_code'])
        cut = self.post(key_code='3')
        self.assertEqual('1', cut.json['cnc_queue']['cuts'][0]['key_code'])
        adjusted = self.post(action='adjust', part_key='6_long', amount='20')
        self.assertEqual('2', adjusted.json['cnc_queue']['cuts'][0]['key_code'])
        removed = self.post(key_code='9')
        self.assertEqual(7, removed.json['counts']['7_long'])
        self.assertEqual(5, len(removed.json['cnc_queue']['cuts']))
        refresh = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual(removed.json['cnc_queue'], refresh.json['cnc_queue'])
        self.assertEqual(0, tracker.CncQueueItem.query.count())

    def test_page_revision_changes_with_template_and_stylesheet_contents(self):
        with tempfile.TemporaryDirectory() as folder:
            os.makedirs(os.path.join(folder, 'templates'))
            os.makedirs(os.path.join(folder, 'static'))
            template = os.path.join(folder, 'templates', 'counting_cut_36mm_wood.html')
            stylesheet = os.path.join(folder, 'static', 'styles.css')
            with open(template, 'w') as source:
                source.write('original layout')
            with open(stylesheet, 'w') as source:
                source.write('original styles')
            with patch.object(tracker, 'basedir', folder):
                original = tracker.cut_36mm_wood_page_revision()
                self.assertEqual(original, tracker.cut_36mm_wood_page_revision())
                with open(template, 'w') as source:
                    source.write('updated layout')
                updated_template = tracker.cut_36mm_wood_page_revision()
                self.assertNotEqual(original, updated_template)
                with open(stylesheet, 'w') as source:
                    source.write('updated styles')
                self.assertNotEqual(updated_template, tracker.cut_36mm_wood_page_revision())

    def test_page_and_live_responses_share_revision_and_bypass_stale_cache(self):
        with patch.object(tracker, 'cut_36mm_wood_page_revision', return_value='test-revision'):
            page = self.client.get('/counting_cut_36mm_wood')
            self.assertIn(b'styles.css?v=test-revision', page.data)
            self.assertIn(b'const pageRevision = "test-revision";', page.data)
            self.assertIn('no-store', page.headers['Cache-Control'])
            for response in (
                self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'}),
                self.post(key_code='1'),
            ):
                self.assertEqual('test-revision', response.json['page_revision'])
                self.assertEqual('ready', response.headers['X-Pool-Tracker'])

    def test_stats_are_zero_without_movements_and_render_on_page(self):
        response = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual(['daily', 'weekly', 'monthly'], [period['key'] for period in response.json['stats']])
        for period in response.json['stats']:
            self.assertEqual(0, period['added'])
            self.assertEqual(0, period['removed'])
            self.assertEqual(0, period['sheets'])
            self.assertEqual(set(tracker.CUT_36MM_WOOD_PARTS), set(period['parts']))
        page = self.client.get('/counting_cut_36mm_wood')
        self.assertEqual(3, page.data.count(b'class="sheet-stat"'))
        for key in ('daily', 'weekly', 'monthly'):
            self.assertIn(f'id="stats-{key}-sheets">0'.encode(), page.data)

    def test_stats_track_cuts_corrections_and_removals_with_equal_timestamps(self):
        recorded_at = datetime(2026, 10, 26, 12, 30)
        with patch.object(tracker, 'london_now', return_value=recorded_at):
            self.post(key_code='1')
            self.post(key_code='1')
            self.post(key_code='7')
            self.post(action='adjust', part_key='7_short', amount='16')
            self.post(action='adjust', part_key='6_long', amount='5')
            response = self.post(action='set', part_key='6_long', amount='10')
            for period in response.json['stats']:
                self.assertEqual(2, period['sheets'])
                self.assertEqual(43, period['added'])
                self.assertEqual(11, period['removed'])
                self.assertEqual({'added': 21, 'removed': 11}, period['parts']['6_long'])
                self.assertEqual({'added': 6, 'removed': 0}, period['parts']['6_short'])
            rejected = self.post(action='adjust', part_key='6_long', amount='-100')
            self.assertEqual(400, rejected.status_code)
            self.assertEqual(response.json['stats'], rejected.json['stats'])

    def test_stats_use_calendar_periods_and_previous_period_baselines(self):
        for recorded_at, form in [
            (datetime(2026, 9, 27, 23, 59), {'action': 'set', 'part_key': '6_long', 'amount': '500'}),
            (datetime(2026, 9, 28, 0, 0), {'action': 'adjust', 'part_key': '6_long', 'amount': '1'}),
            (datetime(2026, 9, 30, 23, 59), {'action': 'adjust', 'part_key': '6_long', 'amount': '2'}),
            (datetime(2026, 10, 1, 0, 0), {'action': 'adjust', 'part_key': '6_long', 'amount': '3'}),
            (datetime(2026, 10, 2, 0, 0), {'action': 'adjust', 'part_key': '6_long', 'amount': '4'}),
        ]:
            with patch.object(tracker, 'london_now', return_value=recorded_at):
                self.assertEqual(200, self.post(**form).status_code)
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 10, 1, 12)):
            response = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        daily, weekly, monthly = response.json['stats']
        self.assertEqual([3, 6, 3], [period['added'] for period in (daily, weekly, monthly)])
        self.assertEqual('2026-09-28', weekly['start'])
        self.assertEqual('2026-10-01', monthly['start'])
        self.assertEqual('Today - 01 Oct 2026', daily['label'])

    def test_stats_include_movements_beyond_the_visible_log(self):
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 10, 26, 12)):
            for _ in range(51):
                response = self.post(key_code='2')
            self.assertEqual(50, len(response.json['log']))
            self.assertEqual(51 * 16, response.json['stats'][0]['added'])
            self.assertEqual(51, response.json['stats'][0]['sheets'])

    def test_sheet_stats_distinguish_daily_weekly_and_monthly_totals(self):
        for recorded_at in (
            datetime(2026, 11, 29, 23, 59), datetime(2026, 11, 30, 0, 0),
            datetime(2026, 11, 30, 12), datetime(2026, 12, 1, 0, 0), datetime(2026, 12, 2, 0, 0),
        ):
            with patch.object(tracker, 'london_now', return_value=recorded_at):
                self.assertEqual(200, self.post(key_code='4').status_code)
        with patch.object(tracker, 'london_now', return_value=datetime(2026, 12, 1, 12)):
            response = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual([1, 3, 1], [period['sheets'] for period in response.json['stats']])

    def test_sheet_log_recovers_legacy_long_cuts_once(self):
        tracker.Cut36mmWoodSheet.__table__.drop(tracker.db.engine)
        recorded_at = datetime(2026, 12, 1, 8)
        tracker.db.session.add_all(
            tracker.new_printed_parts_snapshot(tracker.CUT_36MM_WOOD_PARTS[part], count, recorded_at)
            for part, count in [('6_long', 8), ('6_short', 3), ('6_long', 16), ('6_short', 6), ('7_short', 16)]
        )
        tracker.db.session.commit()
        with patch.object(tracker, 'london_now', return_value=recorded_at):
            for _ in range(2):
                response = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
                self.assertEqual([2, 2, 2], [period['sheets'] for period in response.json['stats']])
            response = self.post(key_code='4')
            self.assertEqual([3, 3, 3], [period['sheets'] for period in response.json['stats']])
        self.assertEqual(3, tracker.Cut36mmWoodSheet.query.count())

    def test_top_rail_shortcuts_consume_correct_wood_for_every_colour(self):
        for part_key in tracker.CUT_36MM_WOOD_PARTS:
            self.post(action='set', part_key=part_key, amount='10')
        expected = {part_key: 10 for part_key in tracker.CUT_36MM_WOOD_PARTS}
        for index, shortcut in enumerate('abcdefghijklmnopqrst'):
            with self.subTest(shortcut=shortcut):
                wood_key = ('6' if index < 10 else '7') + ('_short' if index % 2 == 0 else '_long')
                response = self.client.post('/top_rail_pieces', data={'key_code': shortcut})
                self.assertEqual(200, response.status_code)
                self.assertEqual(wood_key, response.json['wood_part_key'])
                self.assertEqual(1, response.json['deducted_wood'])
                self.assertEqual(1, response.json['count'])
                expected[wood_key] -= 1
                self.assertEqual(expected, tracker.cut_36mm_wood_counts())
        self.assertEqual(20, tracker.TopRailPieceCount.query.count())
        self.assertEqual(20, tracker.TopRailPieceCountLog.query.filter_by(action_type='quick_add').count())

    def test_missing_wood_does_not_log_finished_piece_or_consume_laminate(self):
        tracker.db.session.add(tracker.LaminatePieceCount(part_key='grey_oak_7_long', count=5))
        tracker.db.session.commit()
        response = self.client.post('/top_rail_pieces', data={'key_code': 'p'})
        self.assertEqual(400, response.status_code)
        self.assertIn('Not enough 7ft Long', response.json['message'])
        self.assertEqual(0, tracker.TopRailPieceCount.query.count())
        self.assertEqual(0, tracker.TopRailPieceCountLog.query.count())
        self.assertEqual(5, tracker.LaminatePieceCount.query.first().count)

    def test_manual_top_rail_increases_deduct_combined_amount_once(self):
        self.post(action='set', part_key='7_long', amount='20')
        self.post(action='set', part_key='6_short', amount='15')
        tracker.db.session.add(tracker.TopRailPieceCount(part_key='grey_oak_7_long', count=4))
        tracker.db.session.commit()
        form = {'piece_grey_oak_7_long': '7', 'piece_rustic_black_7_long': '2', 'piece_stone_6_short': '4'}
        response = self.client.post('/top_rail_pieces', data=form)
        self.assertEqual(303, response.status_code)
        self.assertEqual({'6_long': 0, '6_short': 11, '7_long': 15, '7_short': 0}, tracker.cut_36mm_wood_counts())
        self.client.post('/top_rail_pieces', data=form)
        self.assertEqual(15, tracker.cut_36mm_wood_counts()['7_long'])
        self.client.post('/top_rail_pieces', data={'piece_grey_oak_7_long': '3'})
        self.assertEqual(15, tracker.cut_36mm_wood_counts()['7_long'])

    def test_manual_shortage_rejects_whole_submission(self):
        self.post(action='set', part_key='6_long', amount='20')
        self.post(action='set', part_key='7_long', amount='2')
        response = self.client.post('/top_rail_pieces', data={
            'piece_black_6_long': '5', 'piece_black_7_long': '2', 'piece_stone_7_long': '1',
        })
        self.assertEqual(303, response.status_code)
        self.assertEqual(20, tracker.cut_36mm_wood_counts()['6_long'])
        self.assertEqual(2, tracker.cut_36mm_wood_counts()['7_long'])
        self.assertEqual(0, tracker.TopRailPieceCount.query.count())
        self.assertEqual(0, tracker.TopRailPieceCountLog.query.count())

    def test_finished_piece_updates_wood_log_queue_and_existing_laminate_deduction(self):
        for part_key, amount in [('6_long', 2), ('6_short', 2), ('7_long', 6), ('7_short', 6)]:
            self.post(action='set', part_key=part_key, amount=str(amount))
        tracker.db.session.add(tracker.LaminatePieceCount(part_key='rustic_black_6_short', count=5))
        tracker.db.session.commit()
        before = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual('3', before.json['cnc_queue']['cuts'][0]['key_code'])
        response = self.client.post('/top_rail_pieces', data={'key_code': 'i'})
        self.assertEqual(200, response.status_code)
        self.assertEqual(1, response.json['deducted_laminate'])
        self.assertEqual(4, tracker.LaminatePieceCount.query.first().count)
        dashboard = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual(1, dashboard.json['counts']['6_short'])
        self.assertEqual('6ft Short', dashboard.json['log'][0]['part'])
        self.assertEqual(-1, dashboard.json['log'][0]['delta'])
        self.assertEqual('2', dashboard.json['cnc_queue']['cuts'][0]['key_code'])

    def test_invalid_top_rail_actions_do_not_consume_wood(self):
        self.post(key_code='3')
        for form in [{'key_code': 'z'}, {'piece_black_7_long': '-1'}, {'piece_black_7_long': '1.5'}]:
            with self.subTest(form=form):
                self.client.post('/top_rail_pieces', data=form)
                self.assertEqual(8, tracker.cut_36mm_wood_counts()['7_long'])
                self.assertEqual(0, tracker.TopRailPieceCount.query.count())

    def test_6ft_focus_persists_and_does_not_change_inventory(self):
        self.post(key_code='3')
        before = tracker.cut_36mm_wood_counts()
        history_count = tracker.PrintedPartsCount.query.count()
        response = self.post(action='set_focus', focus='6ft')
        self.assertEqual(200, response.status_code)
        self.assertEqual('6ft', response.json['cnc_queue']['focus'])
        self.assertTrue(all(cut['key_code'] in ('1', '2') for cut in response.json['cnc_queue']['cuts']))
        page = self.client.get('/counting_cut_36mm_wood')
        self.assertIn(b'role="switch" checked', page.data)
        refresh = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual('6ft', refresh.json['cnc_queue']['focus'])
        self.assertEqual(before, tracker.cut_36mm_wood_counts())
        self.assertEqual(history_count, tracker.PrintedPartsCount.query.count())
        cut = self.post(key_code='1')
        self.assertEqual('6ft', cut.json['cnc_queue']['focus'])
        restored = self.post(action='set_focus')
        self.assertEqual('default', restored.json['cnc_queue']['focus'])
        self.assertEqual(tracker.build_cut_36mm_wood_queue(restored.json['counts']), restored.json['cnc_queue'])

    def test_focus_invalid_values_rejected_and_no_javascript_form_works(self):
        self.assertEqual(400, self.post(action='set_focus', focus='other').status_code)
        response = self.client.post('/counting_cut_36mm_wood', data={'action': 'set_focus', 'focus': '6ft'}, follow_redirects=True)
        self.assertEqual(200, response.status_code)
        self.assertIn(b'role="switch" checked', response.data)
        self.assertEqual(4, tracker.PrintedPartsCount.query.count())
        self.assertEqual([], tracker.cut_36mm_wood_log())

    def test_focus_survives_a_new_login_session_with_only_preference_cookie(self):
        for focus in ('6ft', 'default'):
            with self.subTest(focus=focus):
                response = self.post(action='set_focus', focus=focus)
                self.assertEqual(200, response.status_code)
                preference = self.client.get_cookie('cut_36mm_queue_focus')
                self.assertEqual(focus, preference.value)
                self.assertEqual(365 * 24 * 60 * 60, preference.max_age)
                self.assertTrue(preference.http_only)
                fresh_client = self.app.test_client()
                fresh_client.set_cookie('cut_36mm_queue_focus', preference.value)
                with fresh_client.session_transaction() as login_session:
                    login_session['worker'] = 'CNC Operator'
                refresh = fresh_client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
                self.assertEqual(focus, refresh.json['cnc_queue']['focus'])
                self.assertEqual(0, tracker.PrintedPartsCount.query.count())
                with self.client.session_transaction() as login_session:
                    self.assertFalse(login_session.permanent)

    def test_invalid_focus_does_not_overwrite_saved_preference(self):
        self.post(action='set_focus', focus='6ft')
        response = self.post(action='set_focus', focus='bad')
        self.assertEqual(400, response.status_code)
        self.assertEqual('6ft', self.client.get_cookie('cut_36mm_queue_focus').value)
        self.assertEqual('6ft', response.json['cnc_queue']['focus'])
        self.client.set_cookie('cut_36mm_queue_focus', 'bad')
        refresh = self.client.get('/counting_cut_36mm_wood', headers={'Accept': 'application/json'})
        self.assertEqual('default', refresh.json['cnc_queue']['focus'])


class Cut36mmWoodQueueTests(unittest.TestCase):
    @staticmethod
    def counts(long6=0, short6=0, long7=0, short7=0):
        return {'6_long': long6, '6_short': short6, '7_long': long7, '7_short': short7}

    def test_empty_stock_starts_with_7ft_and_plans_five_cuts(self):
        counts = self.counts()
        plan = tracker.build_cut_36mm_wood_queue(counts)
        self.assertEqual(['3', '1', '4', '3', '2'], [cut['key_code'] for cut in plan['cuts']])
        self.assertEqual(4, plan['projected']['sets_6ft'])
        self.assertEqual(8, plan['projected']['sets_7ft'])
        self.assertEqual(self.counts(), counts)

    def test_complete_sets_require_two_of_both_pieces(self):
        summary = tracker.cut_36mm_wood_stock_summary(self.counts(21, 2, 6, 7))
        self.assertEqual({'sets_6ft': 1, 'sets_7ft': 3, 'percent_6ft': 25.0, 'percent_7ft': 75.0}, summary)

    def test_target_balance_prefers_7ft(self):
        plan = tracker.build_cut_36mm_wood_queue(self.counts(8, 8, 24, 24))
        self.assertEqual('3', plan['cuts'][0]['key_code'])

    def test_6ft_focus_only_replenishes_6ft_even_when_7ft_is_empty(self):
        plan = tracker.build_cut_36mm_wood_queue(self.counts(100, 100, 0, 0), focus='6ft')
        self.assertEqual('6ft', plan['focus'])
        self.assertEqual(5, len(plan['cuts']))
        self.assertTrue(all(cut['key_code'] in ('1', '2') for cut in plan['cuts']))
        self.assertEqual(0, plan['projected']['sets_7ft'])

    def test_6ft_focus_balances_long_and_short_stock(self):
        for counts, expected in [(self.counts(), '1'), (self.counts(40, 0), '2'), (self.counts(0, 40), '1')]:
            with self.subTest(counts=counts):
                plan = tracker.build_cut_36mm_wood_queue(counts, focus='6ft')
                self.assertEqual(expected, plan['cuts'][0]['key_code'])
                self.assertTrue(all('6ft focus is on' in cut['reason'] for cut in plan['cuts']))

    def test_size_below_target_is_replenished(self):
        for counts, expected in [
            (self.counts(80, 80, 8, 8), '3'),
            (self.counts(8, 8, 80, 80), '1'),
        ]:
            with self.subTest(counts=counts):
                self.assertEqual(expected, tracker.build_cut_36mm_wood_queue(counts)['cuts'][0]['key_code'])

    def test_unmatched_pieces_trigger_the_file_for_missing_pieces(self):
        for counts, expected in [
            (self.counts(80, 80, 80, 0), '4'),
            (self.counts(80, 80, 0, 80), '3'),
            (self.counts(80, 0, 80, 80), '2'),
            (self.counts(0, 80, 80, 80), '1'),
        ]:
            with self.subTest(counts=counts):
                self.assertEqual(expected, tracker.build_cut_36mm_wood_queue(counts)['cuts'][0]['key_code'])

    def test_following_queue_converges_to_target_and_balances_lengths(self):
        for initial in [self.counts(), self.counts(200, 200, 0, 0), self.counts(0, 0, 600, 600)]:
            counts = dict(initial)
            for _ in range(300):
                next_cut = tracker.build_cut_36mm_wood_queue(counts)['cuts'][0]
                for part, amount in tracker.CUT_36MM_WOOD_FILES[next_cut['key_code']]['yields'].items():
                    counts[part] += amount
            summary = tracker.cut_36mm_wood_stock_summary(counts)
            with self.subTest(initial=initial):
                self.assertLess(abs(summary['percent_6ft'] - 25), 1)
                self.assertLessEqual(abs(counts['6_long'] - counts['6_short']), 16)
                self.assertLessEqual(abs(counts['7_long'] - counts['7_short']), 16)

    def test_all_sheet_projection_matches_following_the_queue_in_both_modes(self):
        for stock in (self.counts(), self.counts(127, 13, 20, 33), self.counts(62, 187, 315, 701)):
            for focus in ('default', '6ft'):
                counts = stock.copy()
                for sheets in range(101):
                    if sheets in (0, 1, 5, 11, 31, 100):
                        with self.subTest(stock=stock, focus=focus, sheets=sheets):
                            self.assertEqual(tracker.cut_36mm_wood_stock_summary(counts),
                                             tracker.project_cut_36mm_wood_stock(stock, sheets, focus))
                    next_cut = tracker.build_cut_36mm_wood_queue(counts, focus)['cuts'][0]
                    for part, amount in tracker.CUT_36MM_WOOD_FILES[next_cut['key_code']]['yields'].items():
                        counts[part] += amount


if __name__ == '__main__':
    unittest.main()
