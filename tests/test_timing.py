import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from api import runtime, source_audit, store, worker
from api.catalog import SERIES
from api.timing import CLOSED_STATES, clock, fresh


class MarketClockTests(unittest.TestCase):
    def market_time(self, value, timezone):
        return dt.datetime.fromisoformat(value).replace(tzinfo=ZoneInfo(timezone)).astimezone(store.UTC)

    def assert_market_state(self, market, local, timezone, codepoints):
        mark = clock(market, self.market_time(local, timezone))
        self.assertEqual(mark['state'], ''.join(map(chr, codepoints)))
        self.assertIn(mark['state'], CLOSED_STATES)

    def test_tokyo_lunch_night_and_weekend(self):
        self.assert_market_state('XTKS', '2026-12-02T12:00:00', 'Asia/Tokyo', (0x5348, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XTKS', '2026-12-02T16:00:00', 'Asia/Tokyo', (0x591c, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XTKS', '2026-12-05T12:00:00', 'Asia/Tokyo', (0x5468, 0x672b, 0x4f11, 0x5e02))

    def test_indonesia_lunch_night_and_weekend(self):
        self.assert_market_state('XIDX', '2026-12-02T12:30:00', 'Asia/Jakarta', (0x5348, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XIDX', '2026-12-02T17:00:00', 'Asia/Jakarta', (0x591c, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XIDX', '2026-12-05T12:00:00', 'Asia/Jakarta', (0x5468, 0x672b, 0x4f11, 0x5e02))

    def test_vietnam_lunch_night_and_weekend(self):
        self.assert_market_state('XVN', '2026-12-02T12:00:00', 'Asia/Ho_Chi_Minh', (0x5348, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XVN', '2026-12-02T16:00:00', 'Asia/Ho_Chi_Minh', (0x591c, 0x95f4, 0x4f11, 0x5e02))
        self.assert_market_state('XVN', '2026-12-05T12:00:00', 'Asia/Ho_Chi_Minh', (0x5468, 0x672b, 0x4f11, 0x5e02))


    def test_last_means_last_completed_session_not_current_session(self):
        cases = (
            ('XSHG', '2026-12-02T09:00:00', 'Asia/Shanghai', '2026-12-01'),
            ('XSHG', '2026-12-02T13:33:00', 'Asia/Shanghai', '2026-12-01'),
            ('XSHG', '2026-12-02T14:59:00', 'Asia/Shanghai', '2026-12-01'),
            ('XSHG', '2026-12-02T15:00:00', 'Asia/Shanghai', '2026-12-02'),
            ('XNYS', '2026-12-02T08:00:00', 'America/New_York', '2026-12-01'),
            ('XNYS', '2026-12-02T16:00:00', 'America/New_York', '2026-12-02'),
            ('XTKS', '2026-12-02T12:00:00', 'Asia/Tokyo', '2026-12-01'),
            ('XTKS', '2026-12-02T15:29:00', 'Asia/Tokyo', '2026-12-01'),
            ('XTKS', '2026-12-02T15:30:00', 'Asia/Tokyo', '2026-12-02'),
            ('XTKS', '2026-12-05T12:00:00', 'Asia/Tokyo', '2026-12-04'),
            ('XIDX', '2026-12-02T12:30:00', 'Asia/Jakarta', '2026-12-01'),
            ('XIDX', '2026-12-02T16:00:00', 'Asia/Jakarta', '2026-12-02'),
            ('XIDX', '2026-12-05T12:00:00', 'Asia/Jakarta', '2026-12-04'),
            ('XVN', '2026-12-02T12:33:00', 'Asia/Ho_Chi_Minh', '2026-12-01'),
            ('XVN', '2026-12-02T14:45:00', 'Asia/Ho_Chi_Minh', '2026-12-02'),
            ('XVN', '2026-12-05T12:00:00', 'Asia/Ho_Chi_Minh', '2026-12-04'),
            ('XETR', '2026-12-02T09:00:00', 'Europe/Berlin', '2026-12-01'),
        )
        for market, local, timezone, expected in cases:
            with self.subTest(market=market, local=local):
                mark = clock(market, self.market_time(local, timezone))
                self.assertEqual(mark['last'], expected)
                self.assertEqual(mark['last_close'][:10], expected)

    def test_report_ten_previous_close_observations_are_not_false_stale_alerts(self):
        # Audit #10 ran at 13:33 China time, while China was still trading,
        # Vietnam was at lunch, and US/EU/Brazil had not opened.
        now = dt.datetime.fromisoformat('2026-12-02T05:33:00+00:00')
        for key in ('csi300', 'chinext', 'vnindex', 'nqintel', 'nqrobo', 'sp500', 'nasdaq100', 'nasdaq',
                    'dow', 'sox', 'dax', 'stoxx50', 'bovespa'):
            with self.subTest(series=key):
                meta = SERIES[key]
                mark = clock(meta.market, now)
                self.assertEqual(mark['last'], '2026-12-01')
                self.assertTrue(fresh(meta, {'period': '2026-12-01'}, now))

    def test_current_session_becomes_expected_only_after_close(self):
        before_close = self.market_time('2026-12-02T14:59:00', 'Asia/Shanghai')
        after_close = self.market_time('2026-12-02T15:00:00', 'Asia/Shanghai')
        row = {'period': '2026-12-01'}
        self.assertTrue(fresh(SERIES['csi300'], row, before_close))
        self.assertFalse(fresh(SERIES['csi300'], row, after_close))

    def test_audit_checks_completed_close_even_with_forming_candle(self):
        now = dt.datetime.fromisoformat('2026-12-02T05:33:59+00:00')
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'FINBOARD_DB': f'{folder}/board.sqlite'}):
            store.init()
            with store.session() as db:
                for day in ('2026-11-30', '2026-12-02'):
                    store.put(db, 'vnindex', day, 1000, 'https://example.com')
                config = runtime.read(db)
                task = next(task for task in worker.tasks(config) if task.key == 'index_vnindex')
                with patch.object(worker, 'tasks', return_value=[task]):
                    def stale():
                        sources = source_audit.coverage(db, config, now)['sources']
                        source = next(row for row in sources if row['task'] == 'index_vnindex')
                        return [item for item in source['issues'] if item['issue'] == 'stale_observation']

                    self.assertEqual(stale(), [{'series': 'vnindex', 'issue': 'stale_observation', 'period': '2026-11-30'}])
                    store.put(db, 'vnindex', '2026-12-01', 1002, 'https://example.com')
                    self.assertEqual(stale(), [])

    def test_weekend_quote_is_not_reported_as_delayed(self):
        now = self.market_time('2026-12-05T12:00:00', 'Asia/Tokyo')
        quote = {'stamp': (now-dt.timedelta(days=1)).isoformat(), 'seen': (now-dt.timedelta(days=1)).isoformat(),
                 'session_date': '2026-12-04', 'value': 50000, 'previous_close': 49900}
        result = source_audit.quote_audit('nikkei225', quote, None, clock('XTKS', now), now)
        self.assertEqual(result['issue'], 'market_closed')


if __name__ == '__main__':
    unittest.main()
