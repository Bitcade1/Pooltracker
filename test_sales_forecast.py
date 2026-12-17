import json
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

from flask import Flask

import flask_app as tracker
from sales_forecast import project_units, sales_forecast


def sample_source():
    def order(month, label, count, heading=None):
        return dict(month=month, collection_date=label, quantities={"A": count, "B": 0},
                    expected_quantity=count if heading is None else heading)

    return dict(
        source_title="Stock Orders 26/27", source_url="https://example.org",
        products=[dict(sku="A", description="Signature Champion 6FT Rustic Black"),
                  dict(sku="B", description="Signature League 7FT Black")],
        invoices=[order("January", "02/01", 40), order("December", "31/12", 5),
                  order("December", "30/12", 50), order("January", "01/01", 3, 4)],
    )


class ForecastTests(unittest.TestCase):
    def test_london_day_boundary_and_season_rollover(self):
        report = sales_forecast(sample_source(), date(2027, 1, 1), 1, 1)
        self.assertEqual((5, 5, 3), (report["total"], report["projected"], report["booked"]))
        self.assertEqual(43, report["months"][date(2027, 1, 1)]["future"])
        self.assertIn("heading says 4", report["notices"][0])
        self.assertEqual(5, report["sizes"]["6ft"])

    def test_partial_history_and_missing_history(self):
        report = sales_forecast(sample_source(), date(2027, 1, 1), 90, 4)
        self.assertEqual(2, report["days"])
        self.assertEqual(110, report["projected"])
        self.assertEqual(43, report["booked"])
        empty = sales_forecast(sample_source(), date(2026, 12, 1), 30, 90)
        self.assertFalse(empty["has_history"])
        self.assertEqual(98, empty["booked"])

    def test_projection_preserves_rounded_total(self):
        self.assertEqual([1, 1, 0], project_units([1, 1, 1], 2, 1))
        self.assertEqual([0, 1, 2], project_units([1, 2, 4], 5, 2))


class ForecastPageTests(unittest.TestCase):
    def setUp(self):
        app = Flask(__name__, template_folder=tracker.app.template_folder)
        app.config.update(TESTING=True, SECRET_KEY="test", SQLALCHEMY_DATABASE_URI="sqlite:///:memory:")
        tracker.db.init_app(app)
        app.url_map = tracker.app.url_map
        app.view_functions.update(tracker.app.view_functions)
        app.jinja_env.filters.update(tracker.app.jinja_env.filters)
        context = app.app_context()
        context.push()
        self.addCleanup(context.pop)
        self.client = app.test_client()
        self.path = "/sales_extrapolation"
        with self.client.session_transaction() as login:
            login["worker"] = "Test"
        clock = patch.object(tracker, "london_now", return_value=datetime(2027, 1, 1))
        clock.start()
        self.addCleanup(clock.stop)

    def test_login_and_first_run_have_no_invoice_side_effects(self):
        response = self.client.get(self.path)
        self.assertIn(b"Saved import", response.data)
        self.assertEqual([], tracker.inspect(tracker.db.engine).get_table_names())
        with self.client.session_transaction() as login:
            login.clear()
        self.assertTrue(self.client.get(self.path).location.endswith("/login"))

    def test_sheet_and_manual_scenarios_are_read_only(self):
        tracker.InvoiceSheetSyncState.__table__.create(tracker.db.engine)
        source = sample_source()
        source["products"].append(dict(sku="C", description="PO only"))
        snapshot = json.dumps({"source": source})
        state = tracker.InvoiceSheetSyncState(id=1, data_json=snapshot,
                                              last_success_at=datetime.utcnow() - timedelta(hours=2))
        tracker.db.session.add(state)
        tracker.db.session.commit()
        page = self.client.get(self.path + "?current_period=1&target_period=2")
        self.assertIn(b"sync is overdue", page.data)
        self.assertIn(b"Champion 6FT Rustic Black", page.data)
        self.assertNotIn(b"PO only", page.data)
        self.assertIn(b"<strong>10</strong>", page.data)
        self.assertIn(b"<strong>43</strong>", page.data)
        data = dict(mode="manual", current_period=30, target_period=60, sales_A=5, sales_B=7)
        manual = self.client.post(self.path, data=data)
        self.assertIn(b"<strong>24</strong>", manual.data)
        self.assertIn(b"<strong>43</strong>", manual.data)
        for invalid in [dict(current_period=0), dict(target_period="x"), dict(sales_A=-1)]:
            self.assertEqual(302, self.client.post(self.path, data={**data, **invalid}).status_code)
        tracker.db.session.refresh(state)
        self.assertEqual(snapshot, state.data_json)
