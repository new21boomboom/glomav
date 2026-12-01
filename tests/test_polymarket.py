import datetime as dt
import json
import os
import tempfile
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import engine, event_coverage, news, polymarket, store, worker
from api.web import app


class PolymarketTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {'FINBOARD_DB': folder.name+'/test.sqlite',
                                      'FINBOARD_AI_BASE_URL': 'https://example.com/v1',
                                      'FINBOARD_AI_MODEL': 'test', 'FINBOARD_AI_API_KEY': 'mock'})
        env.start()
        self.addCleanup(env.stop)
        store.init()
        self.when = dt.datetime.now(store.UTC).replace(microsecond=0)

    def market(self, **overrides):
        return {'id': '123', 'slug': 'fed-rate-cut', 'question': 'Will the Fed cut interest rates?',
                'active': True, 'closed': False, 'acceptingOrders': True,
                'updatedAt': self.when.isoformat(), 'endDate': (self.when+dt.timedelta(days=3)).isoformat(),
                'outcomes': '["Yes", "No"]', 'outcomePrices': '["0.617", "0.383"]',
                'oneDayPriceChange': -.035, 'volume24hr': 10_000, **overrides}

    def test_parse_probability_and_reject_unusable_markets(self):
        parse = lambda fields: polymarket.market_signal(self.market(**fields), self.when)
        signal = parse({})
        self.assertEqual((signal['probability_pct'], signal['change_24h_pp']), (61.7, -3.5))
        self.assertEqual(signal['url'], 'https://polymarket.com/event/fed-rate-cut')
        for changes in ({'closed': True}, {'acceptingOrders': False}, {'volume24hr': 10},
                        {'question': 'Will the Lakers win?'}, {'endDate': self.when.isoformat()},
                        {'updatedAt': (self.when-dt.timedelta(hours=3)).isoformat()},
                        {'outcomes': '["No", "Yes"]'}, {'outcomePrices': '["NaN", "0.4"]'}):
            self.assertIsNone(parse(changes), changes)

    def test_collector_persists_signals_without_turning_them_into_news(self):
        config = {}
        task = next(task for task in worker.tasks(config) if task.key == polymarket.MARKET_TASK)
        signal = polymarket.market_signal(self.market(), self.when)
        worker.run_task(replace(task, fetch=lambda: (self.when.isoformat(), [signal])), False, config)
        worker.run_task(replace(task, fetch=Mock(side_effect=ValueError('upstream failed'))), False, config)
        with store.session() as db:
            self.assertEqual(polymarket.current_markets(db, self.when, config), [signal])
            self.assertEqual(polymarket.current_markets(db, self.when+dt.timedelta(hours=3), config), [])
            self.assertEqual(news.window_events(db, self.when), [])
            self.assertEqual(db.execute('SELECT failures FROM jobs WHERE name=?', (task.key,)).fetchone()[0], 1)
            for lang in ('zh', 'en'):
                snap = engine.snapshot(db, lang, when=self.when, quotes={})
                self.assertEqual(snap['prediction_markets'], [signal])
                self.assertEqual(snap['news_window_event_ids'], [])
                self.assertNotEqual(engine.effective_signature(snap),
                                    engine.effective_signature({**snap, 'prediction_markets': []}))
                with patch.object(engine.requests, 'post', side_effect=RuntimeError('capture model input')) as post:
                    with self.assertRaisesRegex(RuntimeError, 'capture model input'):
                        engine.model_call(snap)
                messages = post.call_args.kwargs['json']['messages']
                body = json.loads(messages[1]['content'])
                self.assertEqual(body['prediction_markets'], [signal])
                self.assertEqual(body['events'], [])
                self.assertIn('prediction_markets', messages[0]['content'])

    def test_chinese_translation_reuses_news_job_for_contracts(self):
        signal = polymarket.market_signal(self.market(), self.when)
        headline = 'Fed rate expectations'
        chinese = {signal['question']: '美联储会降息吗？', headline: '美联储利率预期'}
        snapshot = store.dumps({'version': engine.RULE_VERSION, 'sectors': [], 'events': [], 'prediction_markets': [signal]})
        with store.session() as db:
            polymarket.save_cache(db, polymarket.MARKET_TASK, self.when.isoformat(), [signal])
            db.execute("INSERT INTO events(fingerprint,title,stamp,source,url,kind,seen,title_en) VALUES(?,?,?,?,?,'media',?,?)",
                       ('recent', headline, self.when.isoformat(), 'Reuters', 'https://example.com/fed', self.when.isoformat(), headline))
            db.execute("INSERT INTO events(fingerprint,title,stamp,source,url,kind,seen) VALUES(?,?,?,?,?,'media',?)",
                       ('retired', 'Old Oracle story', self.when.isoformat(), news.RETIRED_ORACLE,
                        'https://news.polymarket.com/p/fed', self.when.isoformat()))
            self.assertEqual([e['source'] for e in news.window_events(db, self.when)], ['Reuters'])
            self.assertEqual([e['source'] for e in event_coverage.event_records(db, self.when)], ['Reuters'])
            db.executemany("INSERT INTO reports(stamp,mode,signature,snapshot,narrative,lang) VALUES(?,'ai','sig',?,'{}',?)",
                           [(self.when.isoformat(), snapshot, lang) for lang in ('zh', 'en')])

        def reply(*args, **kwargs):
            payload = kwargs['json']['messages'][1]['content']
            rows = json.loads(payload)
            self.assertCountEqual([row['title'] for row in rows], chinese.keys())
            items = [{'id': row['id'], 'title_zh': chinese[row['title']]} for row in rows]
            return Mock(json=lambda: {'choices': [{'message': {'content': store.dumps({'items': items})}}]})

        self.assertNotIn('polymarket_oracle', {task.key for task in worker.tasks({})})
        with TestClient(app) as client:
            api = '/api/events?lang=zh&compact=true'
            self.assertNotIn('question_zh', client.get(api).json()['prediction_markets'][0])
            with patch.object(engine.requests, 'post', side_effect=reply) as post:
                self.assertEqual(worker.translate_events(force=True)['zh'], {'status': 'success', 'count': 2})
                self.assertEqual(worker.translate_events(force=True)['zh']['status'], 'no_work')
                post.assert_called_once()
            data = client.get(api).json()
            self.assertEqual(data['prediction_markets'][0]['question_zh'], chinese[signal['question']])
            self.assertNotIn('polymarket_articles', data)
            self.assertEqual([(e['source'], e['title_zh']) for e in data['page']], [('Reuters', chinese[headline])])
            english = client.get('/api/events?lang=en&compact=true').json()
            self.assertEqual(english['prediction_markets'], [signal])
            reports = [client.get(f'/api/reports/{ident}', params={'lang': lang, 'compact': 'true'}).json()
                       for ident, lang in ((1, 'zh'), (2, 'en'))]
            self.assertEqual(reports[0]['snapshot']['prediction_markets'][0]['question_zh'], chinese[signal['question']])
            self.assertEqual(reports[1]['snapshot']['prediction_markets'], [signal])
        with store.session() as db:
            self.assertEqual(db.execute('SELECT snapshot FROM reports WHERE id=1').fetchone()[0], snapshot)
