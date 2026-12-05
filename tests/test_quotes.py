import datetime as dt
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import engine, store
from api.catalog import SERIES
from api.quotes import completed_history, market_quotes, usable_quote
from api.web import app


class PriceFactsTests(unittest.TestCase):
    now = dt.datetime(2026, 12, 1, 19, tzinfo=store.UTC)
    url = 'https://example.com/market'

    def setUp(self):
        working = tempfile.TemporaryDirectory()
        self.addCleanup(working.cleanup)
        env = patch.dict(os.environ, {'FINBOARD_DB': working.name + '/board.sqlite',
                                     'FINBOARD_AI_BASE_URL': 'https://example.com/v1',
                                     'FINBOARD_AI_MODEL': 'test', 'FINBOARD_AI_API_KEY': 'mock'})
        env.start()
        self.addCleanup(env.stop)
        self.client = TestClient(app)
        self.client.__enter__()
        self.addCleanup(self.client.__exit__, None, None, None)

    @contextmanager
    def web_time(self, when):
        # Keep the real datetime module intact for pandas and the exchange calendar.
        local_datetime = SimpleNamespace(**vars(dt))
        local_datetime.datetime = Mock(wraps=dt.datetime)
        local_datetime.datetime.now.side_effect = when.astimezone
        with patch('api.web.dt', local_datetime):
            yield

    def quote(self, db, key, value, baseline, quote_age=5, collection_age=3, session_date='2026-12-01'):
        stamp = (self.now - dt.timedelta(minutes=quote_age)).isoformat()
        seen = (self.now - dt.timedelta(minutes=collection_age)).isoformat()
        with patch.object(store, 'now', return_value=seen):
            store.put_quote(db, key, value, baseline, stamp, session_date, 'Test quote provider', self.url)

    def sectors(self, db, lang='zh', when=None):
        return {s['id']: s for s in engine.snapshot(db, lang, include_news=False, when=when or self.now)['sectors']}

    def seed_silver(self, db):
        # A rising session below both moving averages after consecutive weak closes.
        for offset in range(70, 2, -1):
            day = self.now.date() - dt.timedelta(days=offset)
            store.put(db, 'xagusd', day.isoformat(), 60, self.url)
        store.put(db, 'xagusd', '2026-11-29', 43.715, self.url)
        store.put(db, 'xagusd', '2026-11-30', 42.962, self.url)
        self.quote(db, 'xagusd', 44.21, 42.962)

    def test_silver_quote_opposes_both_trends_and_keeps_bilingual_frozen_facts(self):
        response = Mock(ok=True, is_redirect=False)
        saved = {}
        with store.session() as db:
            self.seed_silver(db)
            for lang in ('zh', 'en'):
                silver = self.sectors(db, lang)['silver']
                fact = silver['market_prices']['xagusd']
                self.assertEqual((fact['kind'], fact['session_date'], fact['value'], fact['previous_close'], fact['direction']),
                                 ('quote', '2026-12-01', 44.21, 42.962, 1))
                self.assertAlmostEqual(fact['change_pct'], 2.90, places=2)
                self.assertEqual([frame['side'] for frame in silver['frames'].values()], [-1, -1])
                self.assertEqual(silver['trend_point']['value'], 44.21)
                history = silver['evidence']['xagusd']
                self.assertEqual(history['period'], '2026-11-30')
                self.assertAlmostEqual((history['value'] / history['previous'] - 1) * 100, -1.72, places=2)
                snap = {'sectors': [silver], 'events': [], 'version': engine.RULE_VERSION, 'lang': lang}
                answer = {'market_summary': 'Silver rose intraday; the trend remained weak.' if lang == 'en' else '白银盘中上涨，趋势仍偏弱。',
                          'sectors': [{'id': 'silver', 'thesis': 'Quote and trend differ.', 'counter': 'Check the close.',
                                       'action': 'Wait for confirmation.', 'refs': [history['id']]}]}
                response.json.return_value = {'choices': [{'message': {'content': json.dumps(answer)}}]}
                with patch.object(engine.requests, 'post', return_value=response) as post:
                    narrative = engine.model_call(snap)
                    sent = post.call_args.kwargs['json']['messages']
                    body = json.loads(sent[1]['content'])
                    market = body['sectors'][0]
                    self.assertIn('market_prices', sent[0]['content'])
                    self.assertEqual(body['prices_by_key'][market['market_prices']['xagusd']], fact)
                    self.assertEqual(body['evidence_by_id'][str(history['id'])]['period'], '2026-11-30')
                saved[lang] = db.execute('INSERT INTO reports(stamp,mode,snapshot,narrative,lang) VALUES(?,?,?,?,?)',
                                         (self.now.isoformat(), 'ai', store.dumps(snap), store.dumps(narrative), lang)).lastrowid
            self.quote(db, 'xagusd', 41, 42.962, quote_age=1)
        for lang, report_id in saved.items():
            result = self.client.get(f'/api/reports/{report_id}?lang={lang}&compact=true')
            self.assertEqual(result.status_code, 200)
            fact = result.json()['snapshot']['sectors'][0]['market_prices']['xagusd']
            self.assertEqual(fact['value'], 44.21)

    def test_overview_keeps_the_published_report_after_a_live_price_reversal(self):
        with store.session() as db:
            self.seed_silver(db)
            for lang, text in [('zh', '白银盘中上涨，波段仍偏弱。'), ('en', 'Silver rose while its swing trend stayed weak.')]:
                snap = {'sectors': [self.sectors(db, lang)['silver']], 'events': [], 'version': engine.RULE_VERSION}
                narrative = {'market_summary': text, 'silver': {'thesis': text, 'counter': text, 'action': text}}
                db.execute('INSERT INTO reports(stamp,mode,snapshot,narrative,lang) VALUES(?,?,?,?,?)',
                           (self.now.isoformat(), 'ai', store.dumps(snap), store.dumps(narrative), lang))
            self.quote(db, 'xagusd', 41, 42.962, quote_age=1)
        for lang in ('zh', 'en'):
            with self.web_time(self.now):
                home = self.client.get('/api/overview', params={'lang': lang}).json()
            latest_id = self.client.get('/api/reports', params={'lang': lang, 'list_only': True}).json()['history'][0]['id']
            report = self.client.get(f'/api/reports/{latest_id}', params={'lang': lang, 'compact': True}).json()
            self.assertEqual(home['latest']['id'], latest_id)
            self.assertEqual(home['snapshot']['sectors'], report['snapshot']['sectors'])
            self.assertEqual(home['latest']['narrative']['silver'], report['narrative']['silver'])
            self.assertEqual(home['snapshot']['sectors'][0]['market_prices']['xagusd']['direction'], 1)
            ticker = next(ticker for ticker in home['tickers'] if ticker['key'] == 'xagusd')
            self.assertEqual(ticker['quote']['value'], 41)
            self.assertEqual(ticker['quote']['direction'], -1)

    def test_index_oil_and_fx_facts_and_card_parity(self):
        with store.session() as db:
            for key, before, close, value, baseline in (
                ('sp500', 100, 99, 101, 99), ('nasdaq', 200, 198, 203, 198),
                ('wti_futures', 72, 70, 73, 70), ('brent_futures', 75, 74, 76, 74),
                ('usdcny', 7.2, 7.1, 7.02, 7.0), ('eurusd', 1.11, 1.10, 1.12, 1.08),
            ):
                store.put(db, key, '2026-11-27', before, self.url)
                store.put(db, key, '2026-11-30', close, self.url)
                self.quote(db, key, value, baseline)
            store.put(db, 'sp500', '2026-12-01', 102, self.url)
            sectors = self.sectors(db)
            self.assertEqual(sectors['us']['point']['period'], '2026-11-30')
            self.assertEqual(sectors['us']['trend_point']['value'], 101)
            self.assertEqual(sectors['us']['trend_point']['period'], '2026-12-01')
            facts = {k: f for key in ('us', 'oil', 'cny') for k, f in sectors[key]['market_prices'].items()}
        with self.web_time(self.now):
            cards = {s['key']: s for s in self.client.get('/api/market?compact=true').json()['series']}
            overview = self.client.get('/api/overview?lang=en').json()
        for key in ('sp500', 'nasdaq', 'wti_futures', 'brent_futures', 'usdcny', 'eurusd'):
            with self.subTest(key=key):
                self.assertEqual(cards[key]['quote']['change_pct'], facts[key]['change_pct'])
                self.assertEqual(facts[key]['direction'], 1)
        self.assertEqual(cards['usdcny']['quote']['previous_close'], 7.0)
        self.assertEqual(cards['sp500']['periods'][-1], '2026-11-30')
        us = next(s for s in overview['snapshot']['sectors'] if s['id'] == 'us')
        self.assertEqual(us['market_prices']['sp500'], facts['sp500'])

    def test_expired_quotes_use_completed_close_and_missing_close_keeps_price(self):
        with store.session() as db:
            for key in ('sp500', 'nasdaq', 'eurusd'):
                store.put(db, key, '2026-11-27', 105, self.url)
                store.put(db, key, '2026-11-30', 100, self.url)
            store.put(db, 'sp500', '2026-12-01', 103, self.url)
            self.quote(db, 'sp500', 104, 100, quote_age=35)  # Old upstream stamp, freshly re-collected.
            self.quote(db, 'nasdaq', 104, 100, collection_age=35)
            self.quote(db, 'eurusd', 102, None)
            sectors = self.sectors(db)
            for key in ('sp500', 'nasdaq'):
                fact = sectors['us']['market_prices'][key]
                self.assertEqual((fact['kind'], fact['session_date'], fact['direction']),
                                 ('daily_observation', '2026-11-30', -1))
            fx = sectors['eu']['market_prices']['eurusd']
            self.assertEqual((fx['kind'], fx['value'], fx['direction'], fx['change_pct']), ('quote', 102, None, None))
            completed = self.sectors(db, when=self.now + dt.timedelta(hours=3, days=4))['us']['market_prices']['sp500']
            self.assertEqual((completed['kind'], completed['session_date'], completed['value']),
                             ('daily_observation', '2026-12-01', 103))

    def test_csi300_post_close_quote_bridges_missing_daily_bar_in_both_languages(self):
        when = dt.datetime(2026, 12, 2, 9, 25, tzinfo=store.UTC)
        session = '2026-12-02'
        seen = '2026-12-02T09:20:12+00:00'
        args = ('csi300', 4076.0921, 4082.2679)
        with store.session() as db, patch.object(store, 'now', return_value=seen):
            for days in range(70, 0, -1):
                period = (when.date() - dt.timedelta(days=days)).isoformat()
                store.put(db, 'csi300', period, 4082.2679, self.url)
            store.put_quote(db, *args, '2026-12-02T06:55:00+00:00', session, 'Test quote', self.url)
            cn = self.sectors(db, when=when)['cn']
            self.assertIsNone(cn['frames']['swing']['side'])
            store.put_quote(db, *args, '2026-12-02T07:35:39+00:00', session, 'Test quote', self.url)
            for lang in ('zh', 'en'):
                with self.subTest(lang=lang):
                    cn = self.sectors(db, lang=lang, when=when)['cn']
                    self.assertEqual(cn['trend_point']['period'], session)
                    self.assertFalse(cn['trend_point']['live'])
                    self.assertTrue(cn['market_prices']['csi300']['session_closed'])
                    self.assertAlmostEqual(cn['market_prices']['csi300']['change_pct'], -0.15128, places=4)
                    self.assertTrue(all(frame['side'] is not None for frame in cn['frames'].values()))
            after_next_close = when + dt.timedelta(days=1)
            self.assertIsNone(self.sectors(db, when=after_next_close)['cn']['frames']['swing']['side'])
            store.put(db, 'csi300', session, 4076, self.url)
            cn = self.sectors(db, when=when)['cn']
            self.assertEqual(cn['market_prices']['csi300']['kind'], 'daily_observation')
            self.assertEqual(cn['trend_point']['value'], 4076)

    def test_market_card_keeps_latest_quote_until_a_newer_close_exists(self):
        with store.session() as db, patch.object(store, 'now', return_value='2026-12-02T04:20:00+00:00'):
            store.put(db, 'sse', '2026-12-01', 3653.22, self.url)
            store.put(db, 'sse', '2026-12-02', 3659, self.url)
            store.put_quote(db, 'sse', 3662.45, 3653.22, '2026-12-02T03:30:00+00:00', '2026-12-02', 'Sina', self.url)
        for hour, minute, retains_quote in [(4,25,True), (5,30,True), (7,5,False)]:
            now = dt.datetime(2026, 12, 2, hour, minute, tzinfo=store.UTC)
            with self.subTest(now=now), self.web_time(now):
                card = next(item for item in self.client.get('/api/market?compact=true').json()['series'] if item['key']=='sse')
                if retains_quote:
                    self.assertEqual(card['quote']['stamp'], '2026-12-02T03:30:00+00:00')
                    self.assertEqual(card['quote']['value'], 3662.45)
                    self.assertEqual(card['periods'][-1], '2026-12-01')
                else:
                    self.assertIsNone(card['quote'])
                    self.assertEqual(card['price']['session_date'], '2026-12-02')

    def test_key_market_moves_use_lower_threshold_but_ignore_small_absolute_moves(self):
        with store.session() as db, patch('api.engine.fresh', return_value=True):
            start = dt.date(2026, 11, 1)
            value = 100.0
            store.put(db, 'eurusd', start.isoformat(), value, self.url)
            for offset in range(1, 22):
                value *= 1.001 if offset % 2 else 1 / 1.001
                store.put(db, 'eurusd', (start + dt.timedelta(days=offset)).isoformat(), value, self.url)
            value *= 1.013
            store.put(db, 'eurusd', (start + dt.timedelta(days=22)).isoformat(), value, self.url)
            changes = engine.market_changes(db, ['eurusd'], self.now)
            self.assertEqual(len(changes), 1)
            self.assertGreaterEqual(changes[0]['multiple'], engine.MARKET_CHANGE_MIN_MULTIPLE)
            self.assertGreaterEqual(abs(changes[0]['change_pct']), engine.MARKET_CHANGE_MIN_ABS_PCT)

            value *= 1.0001
            store.put(db, 'eurusd', (start + dt.timedelta(days=23)).isoformat(), value, self.url)
            self.assertEqual(engine.market_changes(db, ['eurusd'], self.now), [])

    def test_missing_exchange_calendar_keeps_only_earlier_local_days(self):
        # The next Korean trading date arrives before the corresponding UTC date.
        when = dt.datetime(2026, 12, 1, 16, tzinfo=store.UTC)
        rows = [{'period': '2026-12-01'}, {'period': '2026-12-02'}]
        with patch('api.quotes.clock', return_value={'last': None}):
            self.assertEqual(completed_history(SERIES['kospi'], rows, when), rows[:1])

    def test_crypto_uses_previous_utc_session_including_midnight_bar(self):
        when = dt.datetime(2026, 12, 1, 0, 10, tzinfo=store.UTC)
        with store.session() as db, patch.object(store, 'now', return_value=when.isoformat()):
            store.put(db, 'btc', '2026-11-29', 100, self.url)
            store.put(db, 'btc', '2026-11-30', 110, self.url)
            store.put(db, 'btc_5m', '2026-12-01T00:00:00+00:00', 110, self.url)
            store.put(db, 'eth', '2026-11-29', 80, self.url)  # No Nov 30 close.
            store.put(db, 'eth_5m', '2026-12-01T00:05:00+00:00', 90, self.url)
            quotes = market_quotes(db)
            self.assertEqual((quotes['btc']['session_date'], quotes['btc']['previous_close']), ('2026-11-30', 100))
            self.assertIsNone(quotes['eth']['previous_close'])
            store.put(db, 'btc_5m', '2026-12-01T00:05:00+00:00', 105, self.url)
            crypto = self.sectors(db, when=when)['crypto']
            self.assertEqual(crypto['market_prices']['btc']['previous_close'], 110)
            self.assertEqual(crypto['market_prices']['btc']['direction'], -1)
            self.assertEqual(crypto['market_prices']['eth']['value'], 90)
            self.assertIsNone(crypto['market_prices']['eth']['change_pct'])
            self.assertEqual(crypto['trend_point']['period'], '2026-12-01')
            self.assertIsNone(usable_quote(quotes['btc'], None, when + dt.timedelta(minutes=25)))
