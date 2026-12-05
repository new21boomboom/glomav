import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from api import engine, runtime, source_audit, source_failover, store, worker
from api.web import app


class SourceAuditTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {
            'FINBOARD_DB': f'{folder}/board.sqlite',
            'FINBOARD_AI_BASE_URL': 'https://model.example/v1', 'FINBOARD_AI_MODEL': 'test',
            'FINBOARD_AI_API_KEY': 'test-credential',
        }))
        self.client = self.enterContext(TestClient(app))
        self.headers = {'Origin': 'http://testserver'}
        response = self.client.post('/api/admin/login', json={'username': 'admin', 'password': 'admin123'}, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.headers['X-CSRF-Token'] = response.json()['csrf']

    def test_event_coverage_limits_categories_independently(self):
        now = dt.datetime.now(store.UTC)
        with store.session() as db:
            for index in range(75):
                db.execute('INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?)',
                           (f'media-{index}', f'Media {index}', (now-dt.timedelta(hours=index)).isoformat(),
                            f'Publisher {index}', f'https://publisher{index}.example/news', 'media', 'Global', now.isoformat()))
            db.execute('INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?)',
                       ('official-1', 'Official release', (now-dt.timedelta(hours=2)).isoformat(),
                        'Central bank', 'https://centralbank.example/release', 'official', 'Policy', now.isoformat()))
            db.execute('INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?)',
                       ('calendar-1', 'Upcoming meeting', (now+dt.timedelta(days=2)).date().isoformat(),
                        'Central bank', 'https://centralbank.example/calendar', 'calendar', 'Policy', now.isoformat()))
            rows, totals = source_audit.collected_event_coverage(db, now, per_kind=10)
        self.assertEqual(totals, {'official': 1, 'media': 75, 'calendar': 1})
        self.assertEqual(len(rows), 12)
        self.assertIn('official', {row['kind'] for row in rows})
        self.assertIn('calendar', {row['kind'] for row in rows})

    def test_github_search_uses_html_when_api_quota_is_exhausted(self):
        payload = {'payload': {'blackbirdSearchRoute': {'results': [{
            'public': True, 'hl_trunc_description': 'Market <em>data</em> API',
            'repo': {'repository': {'owner_login': 'sample', 'name': 'market-data', 'updated_at': '2026-12-01T00:00:00Z'}}
        }]}}}
        html = ('<script data-target="react-app.embeddedData">' + json.dumps(payload) + '</script>').encode()
        with patch.object(source_audit, 'public_get', side_effect=[ValueError('HTTP 403'), html]) as get:
            rows = source_audit.search('github', 'market data API')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['name'], 'sample/market-data')
        self.assertEqual(rows[0]['description'], 'Market data API')
        self.assertEqual(get.call_count, 2)

    def test_public_catalog_yields_unverified_leads_without_credentials(self):
        payload = {'result': {'results': [{
            'id': 'policy-rates', 'title': {'en': 'Policy rates'},
            'description': {'en': 'Daily rates'}, 'resource': 'https://untrusted.example/not-fetched',
        }]}}
        with patch.object(source_audit, 'public_get', return_value=json.dumps(payload).encode()) as get:
            rows = source_audit.search('data.europa.eu', 'interest rates')
        get.assert_called_once_with(source_audit.EU_DATA_SEARCH, {
            'q': 'interest rates', 'filters': 'dataset', 'limit': 3, 'locale': 'en',
        })
        self.assertEqual(rows, [{'name': 'Policy rates', 'description': 'Daily rates',
                               'docs': 'https://data.europa.eu/data/datasets/policy-rates',
                               'status': 'unverified', 'channel': 'data.europa.eu', 'region': 'Europe'}])

    def test_audit_prompt_saves_without_search_key_and_discards_legacy_setting(self):
        with store.session() as db:
            config = runtime.read(db)
            config['secrets'] = {'source_search_key': 'unused-old-secret'}
            runtime.write(db, config)
            runtime.ensure_prompts(db)
            self.assertNotIn('source_search_key', runtime.read(db)['secrets'])
        response = self.client.put('/api/admin/config', headers=self.headers,
                                   json={'prompts': {'source_audit': 'Check original data providers.'}})
        self.assertEqual(response.status_code, 200, response.text)
        config = self.client.get('/api/admin/config').json()
        self.assertNotIn('source_search_configured', config)
        self.assertEqual(config['prompts']['source_audit'], 'Check original data providers.')

    def test_new_source_collected_and_serialized_to_both_models(self):
        source = {'name': 'Supplemental rates', 'url': 'https://quotes.example/history', 'records_path': 'data',
                  'date_path': 'date', 'value_path': 'close', 'group': '利率', 'unit': '%', 'freq': '日线',
                  'enabled': True, 'sectors': [], 'fresh_days': 2}
        route = '/api/admin/sources'
        self.assertEqual(self.client.post(route, json=source, headers=self.headers).status_code, 422)
        source['sectors'] = ['cn_rates']
        created = self.client.post(route, json=source, headers=self.headers)
        self.assertEqual(created.status_code, 200, created.text)
        key = created.json()['key']
        day = dt.datetime.now(store.UTC).date().isoformat()
        with patch('api.custom.download', return_value={'data': [{'date': day, 'close': 1.25}]}):
            worker.collect(force=True, only=[key])
        def response_for_request(*args, **kwargs):
            body = json.loads(kwargs['json']['messages'][1]['content'])
            sectors = [{'id': item['id'], 'thesis': 'Evidence is available.', 'counter': 'Await confirmation.',
                        'action': 'Monitor.', 'refs': item['allowed_refs'], 'event_refs': []} for item in body['sectors']]
            reply = Mock(ok=True, is_redirect=False)
            reply.json.return_value = {'choices': [{'message': {'content': json.dumps({
                'market_summary': 'Await further evidence.', 'sectors': sectors,
                'news_summary': 'No material verified news.', 'news_refs': [],
            })}}]}
            return reply
        with store.session() as db, patch.object(engine.requests, 'post', side_effect=response_for_request) as request:
            for lang, sector in [('zh', 'cn_rates'), ('en', 'cny')]:
                snapshot = engine.snapshot(db, lang)
                engine.model_call(snapshot)
                payload = request.call_args.kwargs['json']['messages'][1]['content']
                body = json.loads(payload)
                selected = next(item for item in body['sectors'] if item['id'] == sector)
                evidence = [body['evidence_by_id'][str(ref)] for ref in selected['allowed_refs']]
                self.assertIn('Supplemental rates', payload)
                self.assertTrue(any(item.get('series') == key and item['value'] == 1.25 for item in evidence))
                stale = engine.snapshot(db, lang, when=dt.datetime.now(store.UTC) + dt.timedelta(days=4))
                self.assertTrue(all(key not in item['evidence'] for item in stale['sectors']))
    def test_quote_failover_waits_for_two_failures_and_admin_switchback(self):
        key = 'sp500'
        target = 'quote_sp500:sp500'
        now = dt.datetime.now(store.UTC)
        day = now.date().isoformat()
        prior_day = (now.date() - dt.timedelta(days=1)).isoformat()
        definition = {'task': 'quote_sp500', 'series': key, 'kind': 'quote', 'adapter': 'custom',
                      'provider': 'Backup', 'url': 'https://backup.example/quote'}
        clock = {'state': '交易中', 'last': prior_day, 'next': None}
        primary = (key, 101, 100, (now - dt.timedelta(minutes=1)).isoformat(), day, 'Primary', 'https://primary.example/quote')
        backup = source_failover.quote_row((key, 102, 100, now.isoformat(), day, 'Backup', definition['url']), now)
        with store.session() as db:
            cfg = runtime.read(db)
            cfg['source_backups'] = {target: definition}
            runtime.write(db, cfg)
            store.put(db, key, prior_day, 100, 'https://primary.example/history')
        task = worker.Task('quote_sp500', 'Primary', 5, Mock(return_value=primary))
        with patch.object(source_failover, 'clock', return_value=clock) as mark, \
                patch.object(source_failover, 'quote_check', return_value=(True, '')), \
                patch.object(source_failover, 'fetch_backup', return_value=backup) as fetch:
            worker.run_task(task, False)
            task.fetch.side_effect = TimeoutError
            mark.return_value = {**clock, 'state': '休市'}
            worker.run_task(task, False)
            with store.session() as db:
                self.assertEqual(source_failover.state(db, target)['failures'], 0)
            mark.return_value = clock
            worker.run_task(task, False)
            fetch.assert_not_called()
            fetch.return_value = {**backup, 'previous_close': 75}
            worker.run_task(task, False)
            with store.session() as db:
                self.assertEqual(source_failover.state(db, target)['failures'], 2)
                self.assertEqual(db.execute('SELECT source FROM quotes').fetchone()[0], 'Primary')
            fetch.return_value = {**backup, 'stamp': (now - dt.timedelta(minutes=2)).isoformat()}
            worker.run_task(task, False)
            with store.session() as db:
                self.assertFalse(source_failover.state(db, target)['active'])
            fetch.return_value = backup
            worker.run_task(task, False)
            with store.session() as db:
                self.assertTrue(source_failover.state(db, target)['active'])
                self.assertEqual(db.execute('SELECT source FROM quotes').fetchone()[0], 'Backup')
                snapshot = engine.snapshot(db, 'en', when=now + dt.timedelta(seconds=2))
                equities = next(item for item in snapshot['sectors'] if item['id'] == 'us')
                self.assertEqual(equities['market_prices'][key]['source'], 'Backup')
            task.fetch.side_effect = None
            task.fetch.return_value = (*primary[:3], now.isoformat(), *primary[4:])
            route = f'/api/admin/source-backups/{target}/switch-back'
            worker.run_task(task, False)
            self.assertEqual(self.client.post(route, headers=self.headers).status_code, 409)
            worker.run_task(task, False)
            with store.session() as db:
                self.assertTrue(source_failover.state(db, target)['active'])
            self.assertEqual(self.client.post(route, headers=self.headers).status_code, 200)
            worker.run_task(task, False)
            with store.session() as db:
                self.assertEqual(db.execute('SELECT source FROM quotes').fetchone()[0], 'Primary')
                self.assertEqual([row[0] for row in db.execute('SELECT action FROM source_switches ORDER BY id')], ['failover', 'failback'])

    def test_audit_recovers_interrupted_run_and_keeps_partial_results(self):
        lock = source_audit.acquire()
        with lock:
            ident = source_audit.start('manual')
            response = self.client.get('/api/admin/source-audit-run')
            self.assertTrue(response.json()['busy'])
            self.assertEqual(self.client.post('/api/admin/source-audit-run', headers=self.headers).status_code, 409)
        self.assertEqual(source_audit.status()['runs'][0]['status'], 'interrupted')
        self.assertEqual(source_audit.status()['runs'][0]['id'], ident)
        with patch.object(source_audit, 'CATALOGS', ()), \
                patch.object(source_audit, 'search', side_effect=ValueError('HTTP 429')) as search, \
                patch.object(source_audit, 'model_review', side_effect=ValueError('test-credential')):
            source_audit.scheduled(force=True)
            self.assertEqual({call.args[0] for call in search.call_args_list}, {'github', 'data.europa.eu'})
            self.assertTrue(all(len(call.args) == 2 for call in search.call_args_list))
        run = source_audit.status()['runs'][0]
        self.assertEqual(run['status'], 'partial')
        self.assertGreater(run['result']['checked_sources'], 10)
        self.assertIn('github: HTTP 429', run['result']['errors'])
        self.assertNotIn('test-credential', store.dumps(run))
        for _ in range(30):
            ident = source_audit.start('manual')
            source_audit.save(ident, {}, 'success')
        self.assertEqual(len(source_audit.status()['runs']), 30)

    def test_source_addresses_redact_credentials(self):
        self.assertEqual(source_failover.mask_custom_url('https://example.com/history?token=private#signature'), 'https://example.com/history')
        self.assertEqual(source_failover.mask_custom_url('https://example.com/private/history', True), 'https://example.com/…')
