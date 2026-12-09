import copy
import unittest
from datetime import datetime
from unittest.mock import patch

import flask_app as tracker
import test_invoice_generator as invoice_tests


class ProductionSheetTests(unittest.TestCase):
    setUpClass = classmethod(invoice_tests.InvoiceGeneratorTests.setUpClass.__func__)
    setUp = invoice_tests.InvoiceGeneratorTests.setUp
    tearDown = invoice_tests.InvoiceGeneratorTests.tearDown

    def sync_january_deliveries(self):
        source = copy.deepcopy(tracker.invoice_order_seed_source())
        first = {'BIL/LEAG/7FT/BLA': 20, 'BIL/CHAM/6FT/GOAK': 2, 'BIL/CHAM/6FT/RBLACK': 2,
                 'BIL/CHAM/6FT/STONE': 1, 'BIL/CHAM/7FT/BLA': 15}
        second = {'BIL/LEAG/7FT/BLA': 20, 'BIL/CHAM/6FT/BLA': 5, 'BIL/CHAM/7FT/BLA': 15}
        for column, delivery, quantities in (('O', '23/01', first), ('P', '30/01', second)):
            source['invoices'].append({'source_column': column, 'month': 'January', 'collection_date': delivery,
                                       'reference': 'TBC', 'expected_quantity': 40, 'quantities': quantities})
        tracker.apply_invoice_sheet_source(source)

    def test_page_groups_january_deliveries_and_combines_cushion_sizes(self):
        self.sync_january_deliveries()
        with patch('flask_app.london_now', return_value=datetime(2027, 1, 1)):
            response = self.client.get('/production_sheets')
        self.assertEqual(200, response.status_code)
        html = response.get_data(as_text=True)
        production, cushions = html.split('<section class="sheet cushion-sheet"')
        for ready_date in ('22nd Jan', '29th Jan'):
            self.assertIn('Ready for 5pm ' + ready_date, production)
            self.assertIn('Ready for 5pm ' + ready_date, cushions)
        for label in ('Signature League', 'Signature Champion', '6FT Grey Oak', '6FT Rustic Black', '6FT Stone',
                      '6FT Black', '7FT Black', 'Total League', 'Total Champion'):
            self.assertIn(label, production)
            self.assertNotIn(label, cushions)
        self.assertEqual(2, production.count('Total &ndash; 40 tables'))
        self.assertEqual(2, cushions.count('<span>6FT</span><strong>5</strong>'))
        self.assertEqual(2, cushions.count('<span>7FT</span><strong>35</strong>'))

    def test_pdf_can_select_a_single_delivery(self):
        self.sync_january_deliveries()
        with patch('flask_app.render_pdf', return_value=b'%PDF-test') as render:
            response = self.client.get('/production_sheets/pdf', query_string={'period': 'date:2027-01-30'})
        self.assertEqual(200, response.status_code)
        self.assertEqual('application/pdf', response.mimetype)
        self.assertIn('production-sheets-2027-01-30.pdf', response.headers['Content-Disposition'])
        html = render.call_args.args[0]
        self.assertIn('Ready for 5pm 29th Jan', html)
        self.assertNotIn('Ready for 5pm 22nd Jan', html)
        self.assertIn('Total &ndash; 40 cushion sets', html)

    def test_deadline_rolls_back_to_previous_year(self):
        order = {'month': 'January', 'collection_date': '01/01', 'expected_quantity': 1,
                 'quantities': {'BIL/CHAM/7FT/BLA': 1}}
        delivery = tracker.production_delivery(order, tracker.invoice_order_seed_source())
        self.assertEqual('2027-01-01', delivery['date'].isoformat())
        self.assertEqual('Ready for 5pm 31st Dec', delivery['ready_label'])

    def test_production_orders_require_login(self):
        client = self.app.test_client()
        for url in ('/production_sheets', '/production_sheets/pdf'):
            self.assertEqual('/login', client.get(url).location)


if __name__ == '__main__':
    unittest.main()
