import os
import unittest
from datetime import date, datetime
from unittest.mock import patch

from flask import Flask

import flask_app as tracker


class BodyDashboardGoalTests(unittest.TestCase):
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

    def setUp(self):
        self.context = self.app.app_context()
        self.context.push()
        tracker.db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        tracker.db.session.remove()
        tracker.db.drop_all()
        self.context.pop()

    def goal(self, worker, target=60, month=10, active=True):
        tracker.db.session.add(tracker.BonusGoal(
            area='bodies', worker_name=worker, target_count=target,
            year=2026, month=month, active=active,
        ))

    def bodies(self, worker, count, month=10):
        serial_start = tracker.CompletedTable.query.count() + 1000
        tracker.db.session.add_all([
            tracker.CompletedTable(
                worker=worker, serial_number=str(serial_start + index),
                start_time='09:00', finish_time='10:00', date=date(2026, month, 15),
            )
            for index in range(count)
        ])
        tracker.db.session.flush()

    def dashboard(self, now=datetime(2026, 10, 29, 12)):
        tracker.db.session.commit()
        with patch.object(tracker, 'london_now', return_value=now), \
                patch.object(tracker, 'fetch_uk_bank_holidays', return_value={}):
            response = self.client.get('/body_dashboard')
        self.assertEqual(200, response.status_code)
        return response.get_data(as_text=True)

    def test_team_goal_hit_when_one_worker_is_three_short(self):
        self.goal('Jack B')
        self.goal('James')
        self.bodies('Jack B', 63)
        self.bodies('James', 57)
        html = self.dashboard()
        self.assertIn('Combined goal of 120 hit', html)
        self.assertIn('Combined pace needed: 0.00 tables/day', html)
        self.assertIn('3 to go', html)
        self.assertNotIn('3 needed for combined goal', html)

    def test_remaining_uses_month_total_including_other_workers(self):
        self.goal('Jack B')
        self.goal('James')
        self.bodies('Jack B', 63)
        self.bodies('James', 50)
        self.bodies('Other worker', 4)
        self.bodies('Jack B', 20, month=9)
        html = self.dashboard()
        self.assertIn('3 needed for combined goal of 120', html)
        self.assertNotIn('Combined pace needed: 0.00', html)

    def test_next_month_worker_bonus_does_not_change_monthly_team_goal(self):
        self.goal('Jack B')
        self.goal('James')
        self.goal('Jack B', target=80, month=11)
        self.bodies('Jack B', 63)
        self.bodies('James', 57)
        html = self.dashboard()
        self.assertIn('Combined goal of 120 hit', html)
        self.assertIn('Next bonus (November 2026): 77 to go', html)
        self.assertIn('October 2026; UK bank holidays excluded', html)

    def test_carryover_stays_on_individual_bonus(self):
        self.goal('Jack B', month=9)
        self.goal('Jack B')
        self.goal('James')
        self.bodies('Jack B', 70, month=9)
        self.bodies('Jack B', 50)
        self.bodies('James', 60)
        html = self.dashboard()
        self.assertIn('10 needed for combined goal of 120', html)
        self.assertIn('60 / 60', html)

    def test_combined_target_uses_only_james_and_jack_b_in_november(self):
        self.goal('Jack B', target=90, month=11)
        self.goal('James', target=30, month=11)
        self.goal('Jack E', target=50, month=11)
        self.goal('Tom F', target=50, month=11)
        self.bodies('Jack B', 125, month=11)
        html = self.dashboard(datetime(2026, 11, 30, 9))
        self.assertIn('Combined goal of 120 hit', html)
        self.assertNotIn('needed for combined goal', html)
        self.assertIn('aria-label="James bonus progress"', html)
        self.assertIn('aria-label="Jack E bonus progress"', html)
        self.assertNotIn('aria-label="Tom F bonus progress"', html)

    def test_december_body_pace_uses_the_short_month_for_worker_and_team_targets(self):
        self.goal('Jack B', target=42, month=12)
        self.goal('James', target=42, month=12)
        html = self.dashboard(datetime(2026, 12, 1, 9))
        self.assertIn('84 needed for combined goal of 84', html)
        self.assertIn('Combined pace needed: 6.00 tables/day', html)
        self.assertIn('aria-label="James bonus progress"', html)
        self.assertIn('Needed/day: 3.00', html)
        self.assertIn('<span class="stat-value">14</span>', html)

    def test_december_last_working_day_applies_to_month_and_shift_calculations(self):
        saturday = date(2026, 12, 19)
        shutdown_weekday = date(2026, 12, 21)
        last_workday = date(2026, 12, 18)
        bank_holidays = {date(2026, 12, 25), date(2026, 12, 28)}
        self.assertEqual(14, tracker.weekdays_in_month(2026, 12, bank_holidays))
        self.assertEqual(1, tracker.remaining_weekdays_in_month(last_workday, bank_holidays))
        self.assertEqual(0, tracker.remaining_weekdays_in_month(saturday, bank_holidays))
        self.assertEqual(14, tracker.elapsed_weekdays_in_month(shutdown_weekday, bank_holidays))
        self.assertEqual(100, tracker.working_month_elapsed_percentage(2026, 12, shutdown_weekday, bank_holidays))
        self.assertEqual(4, tracker.remaining_shift_work_hours(datetime(2026, 12, 18, 12, 30), bank_holidays))
        self.assertEqual(0, tracker.remaining_shift_work_hours(datetime(2026, 12, 21, 9), bank_holidays))
        self.assertEqual(14, tracker.cnc_elapsed_workdays(datetime(2026, 12, 21, 12)))
        self.assertEqual(last_workday, tracker.recent_production_workdays(shutdown_weekday, 1)[0])
        self.assertTrue(tracker.is_production_workday(date(2027, 12, 20)))

    def test_combined_target_uses_the_configured_goal_when_one_worker_has_no_goal(self):
        self.goal('Jack B', target=62, month=11)
        html = self.dashboard(datetime(2026, 11, 30, 9))
        self.assertIn('62 needed for combined goal of 62', html)

    def test_missing_or_inactive_team_goals_hide_combined_message(self):
        self.goal('James', active=False)
        self.goal('Other worker')
        self.bodies('Jack B', 120)
        html = self.dashboard()
        self.assertNotIn('Combined goal', html)
        self.assertNotIn('Combined pace needed', html)


if __name__ == '__main__':
    unittest.main()
