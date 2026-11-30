import unittest
from datetime import date, datetime
from unittest.mock import patch

from flask import Flask

import flask_app as tracker


class TopRailDashboardGoalTests(unittest.TestCase):
    def setUp(self):
        self.app = Flask(__name__)
        self.app.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI="sqlite:///:memory:")
        tracker.db.init_app(self.app)
        self.app.add_url_rule("/top_rail_dashboard", view_func=tracker.top_rail_dashboard_view)
        self.client = self.app.test_client()

        goals = [
            ("Mark T", 2026, 10, 2),
            ("Mark T", 2026, 11, 4),
            ("Mark T", 2026, 12, 4),
            ("Mark T", 2027, 1, 5),
            ("Another worker", 2026, 11, 2),
            ("Another worker", 2026, 12, 4),
        ]
        with self.app.app_context():
            tracker.db.create_all()
            tracker.db.session.add_all(
                tracker.BonusGoal(area="top_rails", worker_name=worker, year=year, month=month, target_count=target)
                for worker, year, month, target in goals
            )
            tracker.db.session.commit()
        self.record_rails("Mark T", date(2026, 10, 15), 4)
        self.record_rails("Mark T", date(2026, 11, 15), 3)
        self.record_rails("Another worker", date(2026, 11, 15), 5)

    def record_rails(self, worker, day, count):
        with self.app.app_context():
            serial_start = tracker.TopRail.query.count() + 1000
            tracker.db.session.add_all(
                tracker.TopRail(worker=worker, date=day, serial_number=str(serial_start + index),
                                start_time="09:00", finish_time="10:00", issue="None")
                for index in range(count)
            )
            tracker.db.session.commit()

    def dashboard_progress(self, now):
        with patch.object(tracker, "london_now", return_value=now), \
                patch.object(tracker, "fetch_uk_bank_holidays", return_value={}), \
                patch.object(tracker, "render_template", return_value="ok") as render:
            response = self.client.get("/top_rail_dashboard")
        self.assertEqual(200, response.status_code)
        return {row["worker"]: row for row in render.call_args.kwargs["bonus_progress"]}

    def test_mark_t_starts_december_preview_at_zero_after_finishing_november(self):
        goals = self.dashboard_progress(datetime(2026, 11, 30, 9))
        self.assertTrue(goals["Mark T"]["next_bonus"])
        self.assertEqual((0, 4), (goals["Mark T"]["current"], goals["Mark T"]["target"]))
        self.assertEqual(3, goals["Another worker"]["current"])

    def test_mark_t_counts_only_current_month_rails_from_december_on(self):
        december = datetime(2026, 12, 2, 9)
        goals = self.dashboard_progress(december)
        self.assertFalse(goals["Mark T"]["next_bonus"])
        self.assertEqual(0, goals["Mark T"]["current"])
        self.assertEqual(3, goals["Another worker"]["current"])

        self.record_rails("Mark T", date(2026, 12, 1), 1)
        self.assertEqual(1, self.dashboard_progress(december)["Mark T"]["current"])
        self.record_rails("Mark T", date(2026, 12, 1), 4)
        january_preview = self.dashboard_progress(december)["Mark T"]
        self.assertTrue(january_preview["next_bonus"])
        self.assertEqual((0, 5), (january_preview["current"], january_preview["target"]))
        self.assertEqual(0, self.dashboard_progress(datetime(2027, 1, 4, 9))["Mark T"]["current"])
