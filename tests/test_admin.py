import datetime as dt
import json, os, tempfile, unittest
import requests
from unittest.mock import patch, Mock
from fastapi.testclient import TestClient
from api import store, runtime, custom, engine, analysis_run, translation_run, worker
from api.web import app

class AdminTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FINBOARD_DB':self.temp.name+'/board.sqlite','FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'example-model','FINBOARD_AI_API_KEY':'private-original-key','APCA_API_KEY_ID':'','APCA_API_SECRET_KEY':''})
        self.env.start();self.client=TestClient(app);self.client.__enter__()
        self.headers={'Origin':'http://testserver'}
    def tearDown(self):
        self.client.__exit__(None,None,None);self.env.stop();self.temp.cleanup()
    def login(self):
        result=self.client.post('/api/admin/login',json={'username':'admin','password':'admin123'},headers=self.headers)
        self.assertEqual(result.status_code,200,result.text)
        self.headers['X-CSRF-Token']=result.json()['csrf']
        return result
    def save(self,data):return self.client.put('/api/admin/config',json=data,headers=self.headers)

    def test_manual_analysis_requires_auth_and_csrf(self):
        path='/api/admin/analysis-run'
        self.assertEqual(self.client.get(path).status_code,401)
        self.assertEqual(self.client.post(path).status_code,401)
        self.login()
        self.assertEqual(self.client.post(path,headers={'Origin':'http://testserver'}).status_code,403)
        with patch.object(engine,'model_enabled',return_value=False):
            self.assertEqual(self.client.post(path,headers=self.headers).status_code,422)
        self.assertFalse(self.client.get(path).json()['busy'])

    def test_manual_analysis_blocks_overlap_and_reports_partial_failure(self):
        path='/api/admin/analysis-run'
        self.login()
        with analysis_run.acquire():
            self.assertTrue(self.client.get(path).json()['busy'])
            self.assertEqual(self.client.post(path,headers=self.headers).status_code,409)

        def mock_run(force):
            self.assertTrue(force)
            self.assertIsNone(analysis_run.acquire())
            analysis_run.scheduled()
            with store.session() as db:
                db.executemany('INSERT INTO checks(stamp,status,detail,lang) VALUES(?,?,?,?)',[
                    (store.now(),'ai',None,'zh'),(store.now(),'ai_error','Test provider error','en')])

        with patch.object(engine,'model_enabled',return_value=True),patch.object(engine,'analyse_both',side_effect=mock_run) as run:
            result=self.client.post(path,headers=self.headers)
        self.assertEqual(result.status_code,202)
        self.assertEqual(result.json()['run']['status'],'running')
        run.assert_called_once_with(force=True)
        state=self.client.get(path).json()
        self.assertFalse(state['busy'])
        self.assertEqual(state['run']['status'],'partial')
        self.assertEqual(state['run']['results']['zh']['status'],'ai')
        self.assertEqual(state['checks']['en']['detail'],'Test provider error')

    def test_manual_analysis_recovers_interrupted_run(self):
        self.login()
        analysis_run.save({'status':'running','started':store.now()})
        state=self.client.get('/api/admin/analysis-run').json()
        self.assertFalse(state['busy'])
        self.assertEqual(state['run']['status'],'interrupted')

    def test_translation_interval_is_saved_and_validated(self):
        self.login()
        self.assertEqual(self.client.get('/api/admin/config').json()['translation_interval'],5)
        self.assertEqual(self.save({'translation_interval':25}).status_code,200)
        self.assertEqual(self.client.get('/api/admin/config').json()['translation_interval'],25)
        self.assertEqual(self.save({'translation_interval':7}).status_code,422)
        self.assertEqual(self.save({'translation_interval':10085}).status_code,422)

    def test_manual_translation_requires_auth_csrf_and_exclusive_lock(self):
        path='/api/admin/translation-run'
        self.assertEqual(self.client.get(path).status_code,401)
        self.assertEqual(self.client.post(path).status_code,401)
        self.login()
        self.assertEqual(self.client.post(path,headers={'Origin':'http://testserver'}).status_code,403)
        with patch.object(engine,'model_enabled',return_value=False):
            self.assertEqual(self.client.post(path,headers=self.headers).status_code,422)
        with translation_run.acquire():
            self.assertTrue(self.client.get(path).json()['busy'])
            with patch.object(engine,'model_enabled',return_value=True):
                self.assertEqual(self.client.post(path,headers=self.headers).status_code,409)

    def test_manual_translation_runs_both_languages_and_reports_results(self):
        self.login()
        results={'zh':{'status':'success','count':4},'en':{'status':'no_work','count':0}}
        def mock_run(force=False):
            self.assertTrue(force)
            self.assertIsNone(translation_run.acquire())
            translation_run.scheduled()
            return results
        with patch.object(engine,'model_enabled',return_value=True),patch.object(worker,'translate_events',side_effect=mock_run) as run:
            response=self.client.post('/api/admin/translation-run',headers=self.headers)
        self.assertEqual(response.status_code,202)
        self.assertEqual(response.json()['run']['status'],'running')
        run.assert_called_once_with(force=True)
        state=self.client.get('/api/admin/translation-run').json()
        self.assertFalse(state['busy'])
        self.assertEqual(state['run']['status'],'succeeded')
        self.assertEqual(state['run']['results']['zh']['count'],4)
        self.assertEqual(state['run']['results']['en']['status'],'no_work')

    def test_manual_translation_recovers_interrupted_run(self):
        self.login()
        translation_run.save({'status':'running','started':store.now()})
        state=self.client.get('/api/admin/translation-run').json()
        self.assertFalse(state['busy'])
        self.assertEqual(state['run']['status'],'interrupted')
    def source(self,**kwargs):
        return {'name':'自定义测试指标','url':'https://quotes.example/history','records_path':'data','date_path':'date','value_path':'close','group':'美国股市','unit':'点','freq':'日线','interval':60,'date_format':'iso','params':{},'auth_type':'none','auth_name':'','enabled':True,'sectors':['us'],'fresh_days':6,**kwargs}

    def test_new_official_and_calendar_sources_enter_bilingual_translation_queue(self):
        now=dt.datetime.now(store.UTC)
        with store.session() as db:
            for fingerprint,title,source,kind in (
                ('bok-official','Bank of Korea monetary policy release','韩国央行','official'),
                ('bok-calendar','Bank of Korea release schedule','韩国央行','calendar'),
            ):
                stamp=(now+dt.timedelta(days=1)).isoformat()
                db.execute('INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?)',
                           (fingerprint,title,stamp,source,'https://example.com/'+fingerprint,kind,'韩国政策与经济',now.isoformat()))

        seen=[]
        def translate(rows,lang,issues=None,usage=None):
            seen.append((lang,{row['title'] for row in rows}))
            field='title_en' if lang=='en' else 'title_zh'
            return {row['id']:('Bank of Korea release' if lang=='en' else '韩国央行发布') for row in rows}

        with patch.object(engine,'model_enabled',return_value=True),patch.object(engine,'translate_event_titles',side_effect=translate):
            result=worker.translate_events(force=True)
        expected={'Bank of Korea monetary policy release','Bank of Korea release schedule'}
        self.assertEqual(result['zh']['status'],'success')
        self.assertEqual(result['en']['status'],'success')
        self.assertEqual(seen,[('zh',expected),('en',expected)])
        with store.session() as db:
            rows=db.execute("SELECT kind,title_zh,title_en FROM events WHERE fingerprint LIKE 'bok-%' ORDER BY kind").fetchall()
        self.assertEqual([(row['kind'],row['title_zh'],row['title_en']) for row in rows],
                         [('calendar','韩国央行发布','Bank of Korea release'),('official','韩国央行发布','Bank of Korea release')])

    def test_quote_placeholder_is_hidden_and_not_sent_for_translation(self):
        title = 'META_TITLE_QUOTE - Yahoo Finance'
        stamp = store.now()
        event = (title, stamp, 'Yahoo Finance', 'https://example.com/quote', 'media', 'US')
        with patch.object(worker.feeds, 'google_news', return_value=([], [event])):
            worker.collect(force=True, only=['google_news'])
        with store.session() as db:
            self.assertIsNone(db.execute('SELECT id FROM events WHERE title=?', (title,)).fetchone())
            db.execute("INSERT INTO events(fingerprint,title,stamp,source,url,kind,seen) VALUES(?,?,?,?,?,'media',?)",
                       ('old-placeholder',title,stamp,event[2],event[3],stamp))
        with patch.object(engine, 'model_enabled', return_value=True), patch.object(engine.requests, 'post') as post:
            result = worker.translate_events(force=True)
        self.assertEqual([result[lang]['status'] for lang in ('zh','en')], ['no_work','no_work'])
        post.assert_not_called()
        for lang in ('zh','en'):
            response = self.client.get('/api/events', params={'lang':lang,'compact':True})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn(title, response.text)

    def test_translation_reuses_exact_titles_and_records_local_and_model_usage(self):
        now=store.now()
        english='Stocks rise as traders await the report'
        traditional='美聯儲表示通脹仍高於目標'
        japanese='日本の市場を振り返る'
        with store.session() as db:
            for ix,title,zh,en in ((1,english,'股市上涨',None),(2,english,None,None),
                                    (3,traditional,None,'The Fed says inflation remains above target'),
                                    (4,japanese,'回顾日本市场',None),(5,japanese,'回顾日本市场',None)):
                db.execute("INSERT INTO events(fingerprint,title,stamp,kind,seen,title_zh,title_en) VALUES(?,?,?,'media',?,?,?)",
                           (f'usage-{ix}',title,now,now,zh,en))

        def reply(*args,**kwargs):
            rows=json.loads(kwargs['json']['messages'][1]['content'])
            self.assertEqual([row['title'] for row in rows],[japanese])
            result={'items':[{'id':rows[0]['id'],'title_en':'A look back at Japan’s market'}]}
            return Mock(json=lambda:{'choices':[{'message':{'content':store.dumps(result)}}],
                                      'usage':{'prompt_tokens':64,'completion_tokens':22,
                                               'prompt_tokens_details':{'cached_tokens':0}}})

        with patch.object(engine,'model_enabled',return_value=True),patch.object(engine.requests,'post',side_effect=reply) as post:
            run=worker.translate_events(force=True)
        post.assert_called_once()
        self.assertEqual((run['zh']['count'],run['en']['count']),(2,4))
        self.login()
        jobs=self.client.get('/api/admin/translation-run').json()['jobs']
        self.assertEqual(jobs['zh']['model_usage']['requests'],0)
        self.assertEqual(jobs['zh']['model_usage']['reused_titles'],1)
        self.assertEqual(jobs['en']['model_usage'],{'requests':1,'responses_with_usage':1,
            'local_titles':2,'reused_titles':1,'input_tokens':64,'output_tokens':22,'cached_input_tokens':0})
        with store.session() as db:
            self.assertEqual(db.execute("SELECT title_zh FROM events WHERE fingerprint='usage-3'").fetchone()[0],
                             '美联储表示通胀仍高于目标')

    def test_overview_includes_upcoming_calendar_within_seven_days(self):
        from api.timing import CN
        today=dt.datetime.now(CN).date()
        inside=(today+dt.timedelta(days=7)).isoformat()+'T09:30:00+08:00'
        outside=(today+dt.timedelta(days=8)).isoformat()+'T09:30:00+08:00'
        with store.session() as db:
            for fingerprint, stamp in [('calendar-inside',inside),('calendar-outside',outside)]:
                db.execute("INSERT INTO events(fingerprint,title,title_zh,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?,?)",(fingerprint,'重要数据','重要数据',stamp,'测试来源','https://example.com','calendar','美国数据','2026-11-28T00:00:00+00:00'))
        response=self.client.get('/api/overview?tz=Asia/Shanghai')
        self.assertEqual(response.status_code,200)
        calendar=response.json()['calendar']
        self.assertTrue(any(event['fingerprint']=='calendar-inside' for event in calendar))
        self.assertFalse(any(event['fingerprint']=='calendar-outside' for event in calendar))
        with patch('api.web.recent_events', side_effect=AssertionError('calendar must not scan news')):
            compact = self.client.get('/api/overview?tz=Asia/Shanghai&compact=true').json()
        self.assertEqual([event['stamp'] for event in compact['calendar']], [inside])
        self.assertEqual(compact['calendar'][0]['title_zh'], '重要数据')

    def test_compact_events_paginates_and_filters_beyond_first_page(self):
        now=dt.datetime.now(store.UTC)
        with store.session() as db:
            for i in range(25):
                stamp=(now-dt.timedelta(minutes=i)).isoformat(timespec='seconds')
                db.execute('INSERT INTO events(fingerprint,title,title_zh,title_en,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?,?,?)',
                           (f'event-{i}',f'Title {i}',f'标题 {i}',f'Translation {i}',stamp,'Reuters',
                            f'https://example.com/{i}','official' if i==24 else 'media','美国',stamp))
        first=self.client.get('/api/events?compact=true').json()
        self.assertEqual(first['total'],25)
        self.assertEqual(len(first['page']),20)
        self.assertIn('daily_summary',first)
        with patch('api.web.news.summary_view', side_effect=AssertionError('first page must skip the summary')):
            fast=self.client.get('/api/events?compact=true&include_summary=false').json()
        self.assertEqual(fast, {key:value for key,value in first.items() if key!='daily_summary'})
        summary=self.client.get('/api/events/summary').json()
        for key in ('date','status','pending_count','events'):
            self.assertEqual(summary[key],first['daily_summary'][key])
        self.assertNotIn('fingerprint',first['page'][0])
        second=self.client.get('/api/events?compact=true&list_only=true&offset=20').json()
        self.assertEqual(set(second),{'page','total'})
        self.assertEqual(len(second['page']),5)
        self.assertFalse({e['url'] for e in first['page']} & {e['url'] for e in second['page']})
        result=self.client.get('/api/events?compact=true&list_only=true&lang=en&kind=official&q=TRANSLATION').json()
        self.assertEqual(result['total'],1)
        self.assertEqual(result['page'][0]['title_en'],'Translation 24')

    def test_overview_shows_outlook_and_advice_from_latest_ai_by_language(self):
        examples = {
            'zh': ('现状：行情分化。预测：美元可能回升。建议：等待确认。', '美元可能回升',
                   ['预测：美元可能回升。', '建议：等待确认。']),
            'en': ('Now: Markets are mixed. Outlook: USD may rebound. Action: Wait for confirmation.',
                   'USD may rebound', ['Outlook: USD may rebound.', 'Action: Wait for confirmation.']),
        }
        with store.session() as db:
            for lang, (summary, quote, _) in examples.items():
                for mode, text in [('ai', summary), ('rules', 'Rules only')]:
                    narrative = {'market_summary': text, 'market_summary_directions': [{'quote': quote, 'direction': 'up'}]}
                    db.execute('INSERT INTO reports(stamp,mode,snapshot,narrative,lang) VALUES(?,?,?,?,?)',
                               (store.now(),mode,'{"sectors":[]}',json.dumps(narrative),lang))
        for lang, (_, quote, expected) in examples.items():
            result = self.client.get('/api/overview', params={'lang': lang}).json()
            sections = result['last_ai']['summary_sections']
            self.assertEqual([section['text'] for section in sections], expected)
            self.assertEqual(sections[0]['directions'], [{'quote': quote, 'direction': 'up'}])
            self.assertEqual(sections[1]['directions'], [])

    def test_overview_is_compact_without_changing_report_detail(self):
        seen=store.now()
        sector={'id':'us','primary':'sp500','point':{'id':42,'value':5000},
                'frames':{'short':{'side':1,'upper':5010},'swing':{'side':0}},'evidence':{'sp500':{'id':42}},
                'market_prices':{'sp500':{'value':5000}}}
        full={'sectors':[sector],'events':[{'title':'Archived headline'}],'version':engine.RULE_VERSION}
        narrative={'us':{'thesis':'Keep the thesis','refs':[42],'event_refs':[1]},'market_summary':'Full summary'}
        with store.session() as db:
            for lang in ('zh','en'):
                for mode in ('ai','rules'):
                    db.execute('INSERT INTO reports(stamp,mode,snapshot,narrative,lang) VALUES(?,?,?,?,?)',
                               (seen,mode,json.dumps(full),json.dumps(narrative),lang))
        for lang in ('zh','en'):
            with patch('api.engine.news.window_events',side_effect=AssertionError('overview needs no news window')):
                result=self.client.get('/api/overview',params={'lang':lang}).json()
            self.assertNotIn('events',result)
            self.assertEqual(set(result['snapshot']),{'sectors','version'})
            self.assertEqual(result['latest']['snapshot']['sectors'][0]['point'],{'id':42})
            self.assertEqual(result['previous']['snapshot']['sectors'][0]['frames']['short'],{'side':1})
            self.assertEqual(result['latest']['narrative'],{'us':{'thesis':'Keep the thesis','refs':[42]}})
            self.assertEqual(set(result['last_ai']),{'stamp','ai_forecasts','summary_sections'})
            self.assertEqual(result['last_ai']['summary_sections'],[])
            overview = self.client.get('/api/overview', params={'lang':lang, 'compact':True}).json()
            self.assertEqual(overview['latest']['narrative'], {'us':{'thesis':'Keep the thesis'}})
            self.assertNotIn('snapshot', overview['latest'])
            self.assertEqual(overview['snapshot']['sectors'], [
                {**{key: value for key, value in sector.items() if key not in ('evidence', 'market_prices')},
                 'has_primary_price':True}])
            self.assertEqual(overview['previous'], result['previous'])
            report_id=2 if lang=='zh' else 4
            detail=self.client.get(f'/api/reports/{report_id}',params={'lang':lang}).json()
            self.assertEqual(detail['snapshot'],full)
            self.assertEqual(detail['narrative'],narrative)
            listing=self.client.get('/api/reports',params={'lang':lang,'compact':True}).json()
            self.assertEqual(listing['latest_ai']['narrative']['market_summary'],'Full summary')
            self.assertNotIn('events',listing['latest_ai']['snapshot'])
            only=self.client.get('/api/reports',params={'lang':lang,'list_only':True,'limit':1}).json()
            self.assertEqual(only['next_before_id'],report_id)
            self.assertNotIn('latest_ai',only)
            compact=self.client.get(f'/api/reports/{report_id}',params={'lang':lang,'compact':True}).json()
            self.assertEqual(compact['snapshot']['sectors'],full['sectors'])
            self.assertEqual(compact['snapshot']['events'][0]['title'],'Archived headline')
            self.assertEqual(compact['narrative']['us']['event_refs'],[1])
            self.assertNotIn('outcomes',compact)

    def test_authentication_csrf_and_public_settings_removed(self):
        self.assertEqual(self.client.get('/api/admin/config').status_code,401)
        self.assertEqual(self.client.post('/api/settings',json={'interval':60},headers=self.headers).status_code,404)
        self.login()
        self.assertEqual(self.client.put('/api/admin/config',json={'interval':60},headers={'Origin':'http://testserver'}).status_code,403)
        self.assertEqual(self.client.put('/api/admin/config',json={'interval':60},headers={'Origin':'https://other.example','X-CSRF-Token':self.headers['X-CSRF-Token']}).status_code,403)
        self.assertEqual(self.save({'interval':60}).status_code,200)
        self.assertEqual(self.client.get('/api/admin/config').json()['interval'],60)

    def test_cookie_password_hash_and_logout(self):
        result=self.login();cookie=result.headers['set-cookie']
        self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=strict',cookie)
        with store.session() as db:
            row=db.execute('SELECT * FROM admin_account').fetchone()
            self.assertNotIn('admin123',row['password'])
        self.assertEqual(self.client.post('/api/admin/logout',json={},headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/admin/config').status_code,401)

    def test_login_rate_limit(self):
        for _ in range(5):self.assertEqual(self.client.post('/api/admin/login',json={'username':'admin','password':'wrong'},headers=self.headers).status_code,401)
        self.assertEqual(self.client.post('/api/admin/login',json={'username':'admin','password':'admin123'},headers=self.headers).status_code,429)

    def test_account_change_invalidates_sessions_and_survives_initialization(self):
        self.login()
        data={'username':'管理员','current_password':'bad','password':'new-password123'}
        self.assertEqual(self.client.post('/api/admin/account',json=data,headers=self.headers).status_code,403)
        data['current_password']='admin123'
        self.assertEqual(self.client.post('/api/admin/account',json=data,headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/admin/config').status_code,401)
        from api.admin import init
        init()
        self.assertEqual(self.client.post('/api/admin/login',json={'username':'管理员','password':'new-password123'},headers=self.headers).status_code,200)
        self.assertEqual(self.client.post('/api/admin/login',json={'username':'admin','password':'admin123'},headers=self.headers).status_code,401)

    def test_secrets_are_encrypted_and_not_returned(self):
        self.login()
        response=self.save({'ai':{'api_key':'new-private-key'},'alpaca':{'key':'alpaca-private-id','secret':'alpaca-private-secret'}})
        self.assertEqual(response.status_code,200,response.text)
        payload=self.client.get('/api/admin/config').text
        for value in ('new-private-key','private-original-key','alpaca-private-id','alpaca-private-secret'):self.assertNotIn(value,payload)
        with store.session() as db:
            raw=store.setting(db,'admin_config','');self.assertNotIn('new-private-key',raw)
        self.assertEqual(runtime.model()['api_key'],'new-private-key')
        self.assertEqual(runtime.secret('alpaca_key'),'alpaca-private-id')
        self.assertEqual(self.save({'ai':{'base_url':'https://other.example/v1'}}).status_code,422)
        self.assertEqual(self.save({'ai':{'api_key':'','name':'renamed'}}).status_code,200)
        self.assertEqual(runtime.model()['api_key'],'new-private-key')
        self.assertEqual(self.save({'ai':{'clear_key':True}}).status_code,200)
        self.assertFalse(runtime.model()['api_key'])

    def test_research_translation_profiles_and_interval_are_independent(self):
        self.login()
        defaults=self.client.get('/api/admin/config').json()
        self.assertTrue(defaults['ai']['enabled'])
        self.assertTrue(defaults['translation_ai']['enabled'])
        response=self.save({'interval':45,'ai':{'name':'research','model':'research-model','api_key':'research-secret','enabled':False},
            'translation_ai':{'name':'translation','model':'translation-model','api_key':'translation-secret','enabled':True}})
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(self.client.get('/api/admin/config').json()['interval'],45)
        self.assertFalse(runtime.model()['enabled'])
        self.assertTrue(runtime.model(purpose='translation')['enabled'])
        self.assertEqual(runtime.model()['model'],'research-model')
        self.assertEqual(runtime.model()['api_key'],'research-secret')
        self.assertEqual(runtime.model(purpose='translation')['model'],'translation-model')
        self.assertEqual(runtime.model(purpose='translation')['api_key'],'translation-secret')
        payload=self.client.get('/api/admin/config').text
        self.assertNotIn('research-secret',payload)
        self.assertNotIn('translation-secret',payload)
        self.assertEqual(self.save({'ai':{'enabled':True},'translation_ai':{'enabled':False}}).status_code,200)
        self.assertTrue(runtime.model()['enabled'])
        self.assertFalse(runtime.model(purpose='translation')['enabled'])
        self.assertEqual(self.save({'interval':47}).status_code,422)

    def test_translation_requests_use_independent_model_and_keep_legacy_fallback(self):
        self.login()
        self.assertEqual(runtime.model(purpose='translation')['model'],'example-model')
        response=self.save({'translation_ai':{'name':'translator','base_url':'https://translate.example/v1','model':'translation-model','api_key':'translation-secret'}})
        self.assertEqual(response.status_code,200,response.text)
        reply=Mock();reply.raise_for_status.return_value=None
        reply.json.return_value={'choices':[{'message':{'content':json.dumps({'items':[{'id':7,'title_zh':'\u4e2d\u6587\u6807\u9898'}]})}}]}
        with patch('api.engine.requests.post',return_value=reply) as post:
            self.assertEqual(engine.translate_event_titles([{'id':7,'title':'English headline'}]),{7:'\u4e2d\u6587\u6807\u9898'})
        self.assertEqual(post.call_args.args[0],'https://translate.example/v1/chat/completions')
        self.assertEqual(post.call_args.kwargs['json']['model'],'translation-model')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'],'Bearer translation-secret')

    def test_model_list_and_test_endpoints_use_configured_profile_without_exposing_key(self):
        self.login()
        body={'profile':'research','base_url':'https://model.example/v1','model':'','api_key':''}
        listing=Mock();listing.status_code=200;listing.json.return_value={'data':[{'id':'alpha'},{'id':'beta'}]}
        with patch('api.admin.requests.get',return_value=listing) as get:
            response=self.client.post('/api/admin/models',json=body,headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['models'],['alpha','beta'])
        self.assertEqual(get.call_args.args[0],'https://model.example/v1/models')
        reply=Mock();reply.json.return_value={'choices':[{'message':{'content':'OK'}}]}
        with patch('api.admin.requests.post',return_value=reply) as post:
            response=self.client.post('/api/admin/model-test',json={**body,'model':'example-model'},headers=self.headers)
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()['ok'])
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'],'Bearer private-original-key')
        self.assertNotIn('private-original-key',response.text)
        missing_model=self.client.post('/api/admin/model-test',json=body,headers=self.headers)
        self.assertEqual(missing_model.status_code,422)

    def test_analysis_failure_detail_is_saved_for_management_page(self):
        self.login()
        with store.session() as db:
            db.execute("INSERT INTO reports(stamp,mode,signature,snapshot,narrative) VALUES(?,?,?,?,?)",(store.now(),'ai','old','{"sectors":[]}','{}'))
        def timeout(*args,**kwargs):
            kwargs['_attempts']['count']+=1
            raise requests.ReadTimeout()
        with patch('api.engine.research.collect',return_value=([],[])), patch('api.engine.model_call',side_effect=timeout) as model, patch('api.engine.time.sleep') as sleep, patch('api.engine.review'):
            engine.analyse(force=True)
        self.assertEqual(model.call_count,4)
        self.assertEqual([call.args[0] for call in sleep.call_args_list],[1,2,4])
        with store.session() as db:
            check=db.execute('SELECT status,detail FROM checks ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(check['status'],'ai_error')
        self.assertIn('ReadTimeout',check['detail'])
        self.assertIn('95',check['detail'])
        self.assertIn('已重试3次',check['detail'])
        self.assertIn('共发起4次模型请求',check['detail'])
        self.assertIn('ReadTimeout',self.client.get('/api/admin/config').json()['ai_status']['detail'])

    def test_analysis_preserves_last_error_when_reference_retry_uses_request_budget(self):
        self.login()
        calls={'count':0}
        def invalid_references_then_timeout(*args,**kwargs):
            calls['count']+=1
            attempts=kwargs['_attempts']
            attempts['count']+=2 if calls['count']==1 else 1
            if calls['count']==1:
                raise ValueError('model references invalid for us')
            raise requests.ReadTimeout()
        with patch('api.engine.research.collect',return_value=([],[])), patch('api.engine.model_call',side_effect=invalid_references_then_timeout) as model, patch('api.engine.time.sleep'), patch('api.engine.review'):
            engine.analyse(force=True)
        self.assertEqual(model.call_count,3)
        with store.session() as db:
            check=db.execute('SELECT status,detail FROM checks ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(check['status'],'ai_error')
        self.assertIn('ReadTimeout',check['detail'])
        self.assertNotIn('retry limit reached',check['detail'])
        self.assertIn('共发起4次模型请求',check['detail'])

    def test_analysis_does_not_replace_last_request_error_with_budget_guard(self):
        self.login()
        calls={'count':0}
        def request_errors(*args,**kwargs):
            calls['count']+=1
            attempts=kwargs['_attempts']
            if calls['count']==1:
                attempts['count']+=2
                raise ValueError('model references invalid for us')
            if calls['count']==2:
                attempts['count']+=1
                raise requests.ReadTimeout()
            raise ValueError('AI request retry limit reached')
        with patch('api.engine.research.collect',return_value=([],[])), patch('api.engine.model_call',side_effect=request_errors) as model, patch('api.engine.time.sleep'), patch('api.engine.review'):
            engine.analyse(force=True)
        self.assertEqual(model.call_count,3)
        with store.session() as db:
            check=db.execute('SELECT status,detail FROM checks ORDER BY id DESC LIMIT 1').fetchone()
        self.assertEqual(check['status'],'ai_error')
        self.assertIn('ReadTimeout',check['detail'])
        self.assertNotIn('retry limit reached',check['detail'])

    def test_analysis_interval_is_elapsed_time_not_utc_hour_bucket(self):
        fixed_now=dt.datetime(2026,11,30,2,1,tzinfo=dt.timezone.utc)
        class FrozenDateTime(dt.datetime):
            @classmethod
            def now(cls,tz=None):
                return fixed_now if tz else fixed_now.replace(tzinfo=None)
        with store.session() as db:
            store.set_setting(db,'interval',60)
            db.execute('INSERT INTO checks(stamp,status,lang) VALUES(?,?,?)',((fixed_now-dt.timedelta(minutes=2)).isoformat(),'ai','en'))
        with patch.object(engine.dt,'datetime',FrozenDateTime), patch('api.engine.snapshot',side_effect=AssertionError('must wait for the full interval')):
            engine.analyse(lang='en')

    def test_compact_market_preserves_chart_history_and_quote(self):
        today=dt.datetime.now(store.UTC).date()
        url='https://example.com/prices'
        with store.session() as db:
            for i in range(65):
                store.put(db,'btc',(today-dt.timedelta(days=65-i)).isoformat(),100+i,url)
            store.put(db,'btc_5m',store.now(),165,url)
        for lang in ('zh','en'):
            full={s['key']:s for s in self.client.get('/api/market',params={'lang':lang}).json()['series']}
            compact={s['key']:s for s in self.client.get('/api/market',params={'lang':lang,'compact':True}).json()['series']}
            self.assertEqual(list(compact),[k for k in full if k not in ('btc_5m','eth_5m')])
            points=full['btc']['points']
            card=compact['btc']
            self.assertEqual(len(card['values']),60)
            self.assertEqual(card['values'],[p['value'] for p in points])
            self.assertEqual(card['periods'],[p['period'] for p in points[-12:]])
            self.assertEqual(card['last'],{k:points[-1][k] for k in ('url','seen','published')})
            self.assertEqual(card['quote'],full['btc']['quote'])
            self.assertEqual(card['quote']['value'],165)
            self.assertNotIn('points',card)
            self.assertEqual(compact['eth']['values'],[])
            self.assertIsNone(compact['eth']['last'])

    def test_ticker_selection_order_and_no_public_job_status(self):
        self.login();self.assertEqual(self.save({'tickers':['vix','real10','csi300']}).status_code,200)
        result=self.client.get('/api/overview').json()
        self.assertEqual([x['key'] for x in result['tickers']],['vix','real10','csi300'])
        self.assertNotIn('interval',result['settings'])
        self.assertNotIn('jobs',self.client.get('/api/market').json())
        self.assertEqual(self.save({'tickers':['missing']}).status_code,422)
        self.assertEqual(self.save({'tickers':['vix','vix']}).status_code,422)

    def test_market_card_layout_is_saved_per_group(self):
        self.assertEqual(self.save({'market_cards':{'利率':[]}}).status_code,401)
        self.login()
        config=self.client.get('/api/admin/config').json()
        self.assertEqual(config['market_cards'],{})
        defaults=config['defaults']['market_cards']
        self.assertEqual(defaults['利率'][:3],['us2','us10','real10'])
        self.assertNotIn('btc_5m',defaults['加密货币'])
        def keys(group,lang='zh'):
            result=self.client.get('/api/market',params={'compact':True,'lang':lang}).json()
            return [s['key'] for s in result['series'] if s['group']==group]
        self.assertEqual(keys('利率'),defaults['利率'])
        for invalid in ([],{'missing':[]},{'利率':['btc']},{'利率':['us2','us2']},{'利率':[{}]},{'加密货币':['btc_5m']}):
            self.assertEqual(self.save({'market_cards':invalid}).status_code,422)
        self.assertEqual(self.save({'market_cards':{'利率':['us10','us2']}}).status_code,200)
        self.assertEqual(self.save({'market_cards':{'能源':[]}}).status_code,200)
        for lang in ('zh','en'):
            self.assertEqual(keys('利率',lang),['us10','us2'])
            self.assertEqual(keys('能源',lang),[])
        config=self.client.get('/api/admin/config').json()
        self.assertEqual(config['market_cards'],{'利率':['us10','us2'],'能源':[]})
        self.assertEqual(config['tickers'],runtime.DEFAULT_TICKERS)
        self.assertEqual(config['cross_market'],runtime.DEFAULT_CROSS_MARKET)
        self.assertEqual(self.save({'market_cards':{'利率':None}}).status_code,200)
        self.assertEqual(keys('利率'),defaults['利率'])
        self.assertEqual(keys('能源'),[])

    def test_cross_market_layout_is_independent_and_can_be_empty(self):
        self.login()
        config=self.client.get('/api/admin/config').json()
        self.assertEqual(config['cross_market'],runtime.DEFAULT_CROSS_MARKET)
        self.assertEqual(config['defaults']['cross_market'],runtime.DEFAULT_CROSS_MARKET)
        keys=['hy_oas','nqintel','vix']
        self.assertEqual(self.save({'cross_market':keys}).status_code,200)
        for invalid in (['missing'],['vix','vix'],[{}],'vix'):
            self.assertEqual(self.save({'cross_market':invalid}).status_code,422)
        self.assertEqual(self.client.get('/api/admin/config').json()['cross_market'],keys)
        for lang in ('zh','en'):
            result=self.client.get('/api/overview',params={'lang':lang}).json()
            self.assertEqual(list(result['cross_market']),keys)
            self.assertEqual([x['key'] for x in result['tickers']],runtime.DEFAULT_TICKERS)
        self.assertEqual(self.save({'cross_market':[]}).status_code,200)
        self.assertEqual(self.client.get('/api/overview').json()['cross_market'],{})

    def test_prompt_and_ai_revision_reach_worker(self):
        self.login()
        stored=self.client.get('/api/admin/config').json()['prompts']['research']
        with store.session() as db:
            saved=json.loads(store.setting(db,'admin_config','{}'))['prompts']['research']
        self.assertEqual(stored,saved)
        self.assertIn('证据引用格式',stored)
        with store.session() as db:before=engine.effective_signature(engine.snapshot(db))
        response=self.save({'prompts':{'research':'只使用数据，返回原有结构。'},'ai':{'name':'finboard','model':'new-model'}})
        self.assertEqual(response.status_code,200,response.text)
        with store.session() as db:after=engine.effective_signature(engine.snapshot(db))
        self.assertNotEqual(before,after)
        self.assertTrue(runtime.prompt('research').startswith('只使用数据，返回原有结构。'))
        self.assertIn('证据引用格式',runtime.prompt('research'))
        self.assertEqual(runtime.model()['model'],'new-model')
        self.assertEqual(self.save({'interval':47}).status_code,422)

    def test_default_english_prompt_migrates_but_custom_prompt_is_preserved(self):
        with store.session() as db:
            for old_prompt in (runtime.LEGACY_DEFAULT_RESEARCH_EN,runtime.PREVIOUS_DEFAULT_RESEARCH_EN):
                config=runtime.read(db)
                config.setdefault('prompts',{})['research_en']=old_prompt
                runtime.write(db,config)
                runtime.ensure_prompts(db)
                self.assertEqual(runtime.read(db)['prompts']['research_en'],runtime.DEFAULT_RESEARCH_EN)
            config=runtime.read(db)
            config['prompts']['research_en']='Keep my custom English instructions.'
            runtime.write(db,config)
            runtime.ensure_prompts(db)
            self.assertEqual(runtime.read(db)['prompts']['research_en'],'Keep my custom English instructions.')

    def test_research_prompt_summary_limit_is_migrated(self):
        with store.session() as db:
            config=runtime.read(db)
            config.setdefault('prompts',{})['research_zh']='市场总结不超过1000个字符。自定义规则。'
            config['prompts']['research_en']='Summary limit: 499 characters. Keep my other instructions.'
            old_revision=config.get('analysis_revision')
            runtime.write(db,config)
            runtime.ensure_prompts(db)
            upgraded=runtime.read(db)
        self.assertEqual(upgraded['prompts']['research_zh'],'市场总结不超过499个字符。自定义规则。')
        self.assertEqual(upgraded['prompts']['research_en'],'Final displayed summary limit: 1000 characters including the rates context. Keep my other instructions.')
        self.assertNotEqual(upgraded.get('analysis_revision'),old_revision)

    def test_root_model_url_and_dynamic_prompt_are_used(self):
        self.assertEqual(runtime.model_url('https://provider.example'),'https://provider.example/v1/chat/completions')
        self.assertEqual(runtime.model_url('https://provider.example/v1/'),'https://provider.example/v1/chat/completions')
        self.assertEqual(runtime.model_url('https://provider.example/v1/chat/completions'),'https://provider.example/v1/chat/completions')
        self.login();self.assertEqual(self.save({'prompts':{'research':'custom-market-prompt'}}).status_code,200)
        response=Mock();response.ok=True;response.is_redirect=False
        response.json.return_value={'choices':[{'message':{'content':json.dumps({'market_summary':'市场等待数据。','sectors':[]},ensure_ascii=False)}}]}
        with patch('api.engine.requests.post',return_value=response) as post:
            engine.model_call({'version':'test','sectors':[],'events':[]})
            system_prompt=post.call_args.kwargs['json']['messages'][0]['content']
            self.assertTrue(system_prompt.startswith('custom-market-prompt\n'))
            self.assertIn('证据引用格式',system_prompt)

    def test_source_settings_control_collection(self):
        from api.worker import tasks,collect
        self.login();self.assertEqual(self.save({'sources':[{'key':'fred','enabled':False,'interval':120}]}).status_code,200)
        task=next(x for x in tasks() if x.key=='fred')
        self.assertFalse(task.enabled);self.assertEqual(task.every,120)
        with patch('api.worker.run_task') as run:
            collect(True,only=['fred']);run.assert_not_called()

    def test_custom_preview_collect_market_and_ai_evidence(self):
        from api.worker import tasks,run_task
        self.login();source=self.source();document={'data':[{'date':dt.datetime.now(store.UTC).date().isoformat(),'close':123.4}]}
        with patch('api.custom.download',return_value=document):
            preview=self.client.post('/api/admin/sources/preview',json=source,headers=self.headers)
            self.assertEqual(preview.status_code,200,preview.text);self.assertEqual(preview.json()['count'],1)
            with store.session() as db:self.assertEqual(db.execute('SELECT count(*) FROM obs').fetchone()[0],0)
            created=self.client.post('/api/admin/sources',json=source,headers=self.headers)
            self.assertEqual(created.status_code,200,created.text);key=created.json()['key']
            run_task(next(t for t in tasks() if t.key==key),False)
        with store.session() as db:
            snapshot=engine.snapshot(db)
            evidence=next(s for s in snapshot['sectors'] if s['id']=='us')['evidence']
            self.assertEqual(evidence[key]['value'],123.4)
        market=self.client.get('/api/market').json()
        self.assertTrue(any(s['key']==key and s['points'] for s in market['series']))
        self.assertEqual(self.save({'tickers':[key]}).status_code,200)
        self.assertEqual(self.client.get('/api/overview').json()['tickers'][0]['key'],key)

    def test_custom_auth_cannot_be_reused_for_new_domain(self):
        self.login();data=self.source(auth_type='query',auth_name='token',api_key='secret-query-token')
        result=self.client.post('/api/admin/sources',json=data,headers=self.headers);self.assertEqual(result.status_code,200,result.text)
        key=result.json()['key'];self.assertNotIn('secret-query-token',self.client.get('/api/admin/config').text)
        data.pop('api_key');data['url']='https://different.example/history'
        self.assertEqual(self.client.put('/api/admin/sources/'+key,json=data,headers=self.headers).status_code,422)
        with store.session() as db:self.assertNotIn('secret-query-token',store.setting(db,'admin_config',''))

    def test_invalid_custom_mapping_and_non_finite_values(self):
        with self.assertRaises(ValueError):custom.validate(self.source(url='http://quotes.example/data'))
        with self.assertRaises(ValueError):custom.validate(self.source(interval=7))
        config=custom.validate(self.source(),key='custom_test')
        with self.assertRaises(ValueError):custom.parse(config,{'data':[{'date':'bad','close':1}]})
        with self.assertRaises(ValueError):custom.parse(config,{'data':[{'date':'2026-11-28','close':'NaN'}]})
        config['date_format']='unix_ms'
        self.assertEqual(custom.parse(config,{'data':[{'date':0,'close':10}]})[0][1],'1970-01-01T00:00:00+00:00')

    def test_ssrf_dns_rebinding_and_redirect_block(self):
        config=custom.validate(self.source(),key='custom_test')
        with patch('api.custom.socket.getaddrinfo',return_value=[(2,1,6,'',('127.0.0.1',443))]):
            with self.assertRaises(ValueError):custom.download(config)
        response=Mock(status=302)
        with patch('api.custom.socket.getaddrinfo',return_value=[(2,1,6,'',('8.8.8.8',443))]),patch('api.custom.urllib3.HTTPSConnectionPool') as pool:
            pool.return_value.request.return_value=response
            with self.assertRaises(ValueError):custom.download(config)
            self.assertEqual(pool.call_args.args[0],'8.8.8.8')
            self.assertEqual(pool.call_args.kwargs['assert_hostname'],'quotes.example')
            self.assertFalse(pool.return_value.request.call_args.kwargs['redirect'])

if __name__=='__main__':unittest.main()
