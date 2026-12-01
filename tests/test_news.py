import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from api import engine, news, store
from api.web import app


BOILERPLATE='窗口为2026-11-28T21:16:43+00:00至2026-11-29T21:16:43+00:00。以下五项均来自媒体标题，暂无官方原文摘录。'


class NewsTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FINBOARD_DB':self.folder.name+'/board.sqlite','FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test-model','FINBOARD_AI_API_KEY':'test-only-key'})
        self.env.start();store.init()
        self.when=dt.datetime(2026,11,28,8,tzinfo=store.UTC)
    def tearDown(self):
        self.env.stop();self.folder.cleanup()
    def event(self,title,stamp,kind='media',source='Reuters',topic='美国与全球市场',seen=None,url='https://example.com/news'):
        with store.session() as db:
            return db.execute('INSERT INTO events(fingerprint,title,title_zh,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?,?)',(store.digest([title,stamp,source,kind]),title,title,stamp,source,url,kind,topic,seen or stamp)).lastrowid
    def snap(self,events):
        cutoff=self.when-dt.timedelta(hours=24)
        ids=[e['id'] for e in events]
        return {'version':engine.RULE_VERSION,'sectors':[],'events':events,'news_date':'2026-11-28','news_as_of':self.when.isoformat(),'news_window_start':cutoff.isoformat(),'news_window_end':self.when.isoformat(),'news_window_event_ids':ids,'today_event_ids':ids}
    def save_report(self,snap,narrative,stamp=None):
        with store.session() as db:
            return db.execute('INSERT INTO reports(stamp,mode,signature,snapshot,narrative) VALUES(?,?,?,?,?)',(stamp or self.when.isoformat(),'ai','test',store.dumps(snap),store.dumps(narrative))).lastrowid
    def test_rolling_24_hour_window_includes_boundary_and_excludes_older_future_unseen_and_calendar(self):
        exact=self.event('恰好24小时前','2026-11-27T08:00:00+00:00')
        good=self.event('窗口内新闻','2026-11-27T16:05:00+00:00')
        self.event('超过24小时的新闻','2026-11-27T07:59:59+00:00')
        self.event('尚未发布','2026-11-28T08:01:00+00:00')
        self.event('尚未采集','2026-11-28T07:00:00+00:00',seen='2026-11-28T08:01:00+00:00')
        self.event('今天日历','2026-11-28',kind='calendar')
        with store.session() as db:
            rows=news.window_events(db,self.when)
        self.assertEqual({e['id'] for e in rows},{good,exact})
    def test_selection_balances_topics_and_limits_each_publisher(self):
        for i in range(20):self.event('中国新闻'+str(i),'2026-11-28T07:00:00+00:00',source='新浪',topic='中国市场')
        global_id=self.event('全球市场消息','2026-11-28T06:00:00+00:00')
        official_id=self.event('央行公告','2026-11-28',kind='official',source='央行',topic='政策')
        with store.session() as db:rows=news.today_events(db,self.when)
        self.assertIn(global_id,[e['id'] for e in rows]);self.assertIn(official_id,[e['id'] for e in rows])
        self.assertLessEqual(sum(e['source']=='新浪' for e in rows),4)
    def test_news_groups_releases_and_keeps_other_periods_and_opposite_reporting(self):
        stamp='2026-11-28T07:00:00+00:00'
        official=self.event('Consumer Price Index - October 2026',stamp,'official','Bureau of Labor Statistics',
                            '美国数据',url='https://www.bls.gov/news.release/cpi.htm')
        duplicate=self.event('U.S. inflation report: October CPI rises to 3.1%, beating forecasts vs. 3.0% - Reuters',stamp,
                             url='https://example.com/october-cpi')
        preview=self.event('October U.S. CPI preview: what to expect',stamp,url='https://example.com/preview')
        other_period=self.event('U.S. September CPI rose to 3.0%',stamp,source='AP')
        other_region=self.event('Canada October CPI rises to 3.1%',stamp,source='AP')
        up=self.event('Oil prices rise after U.S. supply report',stamp,source='AP')
        down=self.event('Oil prices fall after U.S. supply report',stamp,source='Bloomberg')
        with store.session() as db:
            for lang in ('zh','en'):
                rows=news.window_events(db,self.when,lang=lang)
                self.assertEqual(rows[0]['id'],official)
                self.assertEqual(rows[0]['related_sources'],[
                    {'id':duplicate,'source':'Reuters','url':'https://example.com/october-cpi'}])
                self.assertEqual({item['id'] for item in rows},{official,preview,other_period,other_region,up,down})
                snap=engine.snapshot(db,lang=lang,when=self.when)
                self.assertEqual(snap['news_window_event_ids'],[item['id'] for item in rows])
                self.assertNotIn(duplicate,{item['id'] for item in snap['events']})

    def test_news_preserves_market_coverage_and_expands_for_distinct_material_events(self):
        stamp='2026-11-28T07:00:00+00:00'
        regional=self.event('Japan stock market summary', '2026-11-27T09:00:00+00:00',source='Japanese exchange')
        for i in range(75):
            self.event(f'Nasdaq earnings update {i}',stamp,source=f'Outlet {i}',topic='AI 与科技产业')
        for i in range(18):
            self.event('U.S. October CPI rises to 3.1%',stamp,source=f'Publisher {i}')
        with store.session() as db:
            ordinary=news.window_events(db,self.when)
        self.assertEqual(len(ordinary),48)
        self.assertIn(regional,{row['id'] for row in ordinary})
        self.assertEqual(sum('October CPI' in row['title'] for row in ordinary),1)
        for i in range(15):
            self.event(f'Gross domestic product grew by {i}.1% after release',stamp,source=f'Outlet {i}')
        with store.session() as db:
            self.assertEqual(len(news.window_events(db,self.when)),64)
            self.assertEqual(len(news.window_events(db,self.when,limit=48)),48)
        for i in range(15,27):
            self.event(f'Gross domestic product grew by {i}.1% after release',stamp,source=f'Outlet {i}')
        with store.session() as db:
            self.assertEqual(len(news.window_events(db,self.when)),80)

    def test_english_news_excludes_chinese_publishers_but_keeps_official_notices(self):
        for i in range(20):self.event('China media headline '+str(i),'2026-11-28T07:00:00+00:00',source='新浪',topic='中国市场')
        foreign=self.event('Global market headline','2026-11-28T06:00:00+00:00',source='Reuters')
        official=self.event('Official release','2026-11-28T05:00:00+00:00',kind='official',source='中国人民银行')
        with store.session() as db:rows=news.today_events(db,self.when,lang='en')
        media=[row for row in rows if row['kind']=='media']
        chinese=sum(row['source']=='新浪' for row in media)
        self.assertIn(foreign,[row['id'] for row in rows])
        self.assertIn(official,[row['id'] for row in rows])
        self.assertLessEqual(chinese/len(media) if media else 0,.15)

    def test_english_event_page_applies_chinese_media_cap(self):
        for i in range(16):self.event('CN story '+str(i),'2026-11-28T07:00:00+00:00',source='新浪')
        for i in range(16):self.event('Global story '+str(i),'2026-11-28T06:00:00+00:00',source='Reuters')
        self.event('Official release','2026-11-28T05:00:00+00:00',kind='official',source='中国人民银行')
        with TestClient(app) as client:
            rows=client.get('/api/events?lang=en').json()['items']
        media=[row for row in rows if row['kind']=='media']
        chinese=sum('新浪' in row['source'] for row in media)
        self.assertLessEqual(chinese/len(media) if media else 0,.15)

    def test_english_prompt_is_native_and_snapshot_omits_china_rates_sector(self):
        with store.session() as db:
            snap=engine.snapshot(db,'en')
        self.assertEqual(snap['lang'],'en')
        self.assertNotIn('cn_rates',[sector['id'] for sector in snap['sectors']])
        snap.update({'sectors':[],'events':[],'today_event_ids':[],'news_window_event_ids':[],'news_date':'2026-11-28','news_as_of':self.when.isoformat()})
        answer={'market_summary':'Global markets await confirmation.','market_summary_directions':[],'news_summary':'No material headlines were available.','news_refs':[],'sectors':[]}
        response=Mock(ok=True,is_redirect=False)
        response.json.return_value={'choices':[{'message':{'content':json.dumps(answer)}}]}
        with patch('api.engine.requests.post',return_value=response) as post:
            engine.model_call(snap)
        system=post.call_args.kwargs['json']['messages'][0]['content']
        self.assertIn('global markets',system.lower())
        self.assertNotIn('中国',system)
    def test_recent_event_limit_keeps_official_releases_when_media_dominates(self):
        for i in range(8):self.event('Media headline '+str(i),'2026-11-29T11:5'+str(i)+':00+00:00',source='Media '+str(i))
        official_id=self.event('Official policy release','2026-11-27T10:00:00+00:00',kind='official',source='Central Bank')
        with store.session() as db:rows=engine.recent_events(db,limit=3)
        self.assertEqual(len(rows),3)
        self.assertIn(official_id,[row['id'] for row in rows])

    def test_model_receives_media_and_rejects_unknown_news_evidence(self):
        self.event('美国市场消息','2026-11-28T07:00:00+00:00')
        duplicate=self.event('美国市场消息','2026-11-28T06:50:00+00:00',source='AP',url='https://example.com/ap')
        with store.session() as db:rows=news.window_events(db,self.when)
        snap=self.snap(rows)
        old_id=self.event('窗口外背景新闻','2026-11-27T07:59:59+00:00')
        with store.session() as db:snap['events'].append(dict(db.execute('SELECT * FROM events WHERE id=?',(old_id,)).fetchone()))
        snap['sectors']=[{'id':'us','name':'美国股市','frames':{},'focus':'观察消息与行情','evidence':{}}]
        answer={'market_summary':'市场等待确认。','news_summary':BOILERPLATE+'媒体报道美国市场消息，影响仍需行情验证。','news_refs':[rows[0]['id']],'sectors':[{'id':'us','thesis':'市场消息待验证。','counter':'行情尚未确认。','action':'等待市场验证。','refs':[],'event_refs':[rows[0]['id']]}]}
        response=Mock(ok=True,is_redirect=False)
        response.json.side_effect=lambda:{'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]}
        with patch('api.engine.requests.post',return_value=response) as post:
            result=engine.model_call(snap)
            sent=json.loads(post.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['events'][0]['kind'],'media');self.assertTrue(sent['events'][0]['in_news_window'])
            self.assertEqual(sent['events'][0]['related_outlets'],['AP'])
            self.assertNotIn(duplicate,sent['news_window_event_ids'])
            system=post.call_args.kwargs['json']['messages'][0]['content']
            self.assertIn('不要在 news_summary 中复述窗口起止时间',system)
            self.assertIn('暂无官方原文摘录”等采集过程',system)
            self.assertEqual(result['news_summary'],'媒体报道美国市场消息，影响仍需行情验证。')
            self.assertEqual(result['news_refs'],[rows[0]['id']])
            self.assertEqual(result['us']['event_refs'],[rows[0]['id']])
            answer['sectors'][0]['event_refs']=[duplicate]
            with self.assertRaisesRegex(ValueError,'event references invalid'):engine.model_call(snap)
            answer['sectors'][0]['event_refs']=[old_id]
            with self.assertRaises(ValueError):engine.model_call(snap)
            answer['sectors'][0]['event_refs']=[rows[0]['id']]
            answer['news_refs']=[old_id]
            with self.assertRaises(ValueError):engine.model_call(snap)
            answer['news_refs']=[]
            with self.assertRaises(ValueError):engine.model_call(snap)
    def test_empty_window_has_explicit_message_and_signature_changes_with_news_ids(self):
        snap=self.snap([])
        answer={'market_summary':'市场等待确认。','sectors':[]}
        response=Mock(ok=True,is_redirect=False)
        response.json.return_value={'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]}
        with patch('api.engine.requests.post',return_value=response):result=engine.model_call(snap)
        self.assertIn('过去24小时',result['news_summary'])
        other={**snap,'news_window_event_ids':[999]}
        self.assertNotEqual(engine.effective_signature(snap),engine.effective_signature(other))
    def test_summary_uses_rolling_window_snapshot_and_new_news_waits_for_next_run(self):
        first=self.event('央行公告','2026-11-28T06:00:00+00:00',kind='official',source='央行')
        with store.session() as db:rows=news.window_events(db,self.when)
        headline='央行发布公告，政策影响待确认。'
        marks=[{'quote':'央行发布公告','direction':'up','start':0,'end':6}]
        narrative={'news_summary':BOILERPLATE+headline,'news_summary_directions':[{**m,'start':m['start']+len(BOILERPLATE),'end':m['end']+len(BOILERPLATE)} for m in marks],'news_refs':[first],'market_summary':'观察政策。'}
        self.assertEqual(news.remove_window_intro('窗口：2026-11-28T17:31:43+00:00 至 2026-11-29T17:31:43+00:00。'+headline),headline)
        self.assertEqual(news.remove_window_intro('暂无官方原文摘录。'+headline),headline)
        self.assertEqual(news.remove_window_intro('媒体报道油价回升，官方尚未确认。'),'媒体报道油价回升，官方尚未确认。')
        snap=self.snap(rows);rid=self.save_report(snap,narrative)
        self.event('后续市场新闻','2026-11-28T07:30:00+00:00')
        with store.session() as db:result=news.summary_view(db,self.when)
        self.assertEqual(result['report_id'],rid);self.assertEqual(result['pending_count'],1)
        self.assertEqual(result['summary'],headline)
        self.assertEqual(result['summary_directions'],marks)
        self.assertEqual(result['window_start'],snap['news_window_start'])
        self.assertEqual([e['id'] for e in result['events']],[first])
        with store.session() as db:tomorrow=news.summary_view(db,self.when+dt.timedelta(days=1))
        self.assertIsNone(tomorrow['summary']);self.assertEqual(tomorrow['status'],'no_news')
        with TestClient(app) as client,patch('api.engine.model_call',side_effect=AssertionError('GET must not call AI')):
            response=client.get('/api/reports/'+str(rid))
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['narrative']['news_summary'],headline)
            self.assertEqual(response.json()['narrative']['news_summary_directions'],marks)
            self.assertEqual(response.json()['snapshot']['today_event_ids'],[first])
            self.assertEqual(response.json()['snapshot']['news_window_event_ids'],[first])
            latest=client.get('/api/reports').json()['latest_ai']
            self.assertEqual(latest['snapshot']['news_date'],'2026-11-28')
            self.assertIn('daily_summary',client.get('/api/events').json())
    def test_summary_date_uses_viewer_timezone(self):
        from zoneinfo import ZoneInfo
        instant=dt.datetime(2026,11,28,5,tzinfo=store.UTC)
        with store.session() as db:
            result=news.summary_view(db,instant,timezone=ZoneInfo('America/Los_Angeles'))
        self.assertEqual(result['date'],'2026-11-27')

    def test_report_date_filter_uses_viewer_local_midnight_and_rejects_invalid_timezone(self):
        payload={'version':engine.RULE_VERSION,'sectors':[],'events':[],'today_event_ids':[],'lang':'zh'}
        with store.session() as db:
            before=db.execute("INSERT INTO reports(stamp,mode,signature,snapshot,narrative,lang) VALUES('2026-11-29T07:59:59+00:00','ai','before',?,'{}','zh')",(store.dumps(payload),)).lastrowid
            included=db.execute("INSERT INTO reports(stamp,mode,signature,snapshot,narrative,lang) VALUES('2026-11-29T08:00:00+00:00','ai','included',?,'{}','zh')",(store.dumps(payload),)).lastrowid
        with TestClient(app) as client:
            response=client.get('/api/reports?date=2026-11-29&tz=America/Los_Angeles')
            self.assertEqual(response.status_code,200)
            self.assertEqual([row['id'] for row in response.json()['history']],[included])
            self.assertNotIn(before,[row['id'] for row in response.json()['history']])
            self.assertEqual(client.get('/api/overview?tz=Not/A_Timezone').status_code,422)
    def test_reports_api_returns_only_the_requested_language(self):
        payload={'version':engine.RULE_VERSION,'sectors':[],'events':[],'today_event_ids':[],'lang':'zh'}
        with store.session() as db:
            db.execute("INSERT INTO reports(stamp,mode,signature,snapshot,narrative,lang) VALUES('2026-11-28','ai','zh',?,'{}','zh')",(store.dumps(payload),))
            payload['lang']='en'
            en_id=db.execute("INSERT INTO reports(stamp,mode,signature,snapshot,narrative,lang) VALUES('2026-11-28','ai','en',?,'{}','en')",(store.dumps(payload),)).lastrowid
        with TestClient(app) as client:
            self.assertEqual([row['id'] for row in client.get('/api/reports?lang=en').json()['history']],[en_id])
            self.assertEqual(client.get(f'/api/reports/{en_id}?lang=zh').status_code,404)
    def test_expanded_input_read_timeout_retries_with_normal_budget(self):
        events = [{'id': i} for i in range(65)]
        snap = self.snap(events)
        snap['events'] = events + [{'id': 100}]
        sources = [{'id': 1, 'status': 'read'}, {'id': 60, 'status': 'read'}]
        snap['research_sources'] = sources
        documents = [{'id': 1}, {'id': 60}]
        sent = []

        def model_call(snapshot, docs, *, _attempts):
            _attempts['count'] += 1
            sent.append((snapshot, docs))
            if len(sent) == 1:
                raise engine.requests.ReadTimeout()
            return {'market_summary': '市场继续观察。'}

        with (patch('api.engine.snapshot', return_value=snap),
              patch('api.engine.research.collect', return_value=(sources, documents)),
              patch('api.engine.model_call', side_effect=model_call), patch('api.engine.time.sleep')):
            engine.analyse(force=True)
        self.assertEqual([len(s['news_window_event_ids']) for s, _ in sent], [65, 48])
        self.assertEqual(sent[1][1], [{'id': 1}])
        with store.session() as db:
            report = db.execute('SELECT snapshot,mode FROM reports').fetchone()
        saved = json.loads(report['snapshot'])
        self.assertEqual(report['mode'], 'ai')
        self.assertEqual(saved['events'], events[:48] + [{'id': 100}])
        self.assertEqual(saved['today_event_ids'], saved['news_window_event_ids'])
        self.assertEqual(saved['research_sources'], sources[:1])

    def test_analysis_saves_news_and_sector_evidence_in_report(self):
        first=self.event('市场消息','2026-11-28T06:00:00+00:00')
        with store.session() as db:rows=news.window_events(db,self.when)
        snap=self.snap(rows);narrative={'market_summary':'市场观察。','news_summary':'当日市场消息。','news_refs':[first]}
        with patch('api.engine.snapshot',return_value=snap),patch('api.engine.model_enabled',return_value=True),patch('api.engine.model_call',return_value=narrative):engine.analyse(force=True)
        with store.session() as db:r=db.execute('SELECT snapshot,narrative FROM reports').fetchone()
        self.assertEqual(json.loads(r['snapshot'])['today_event_ids'],[first])
        self.assertEqual(json.loads(r['narrative'])['news_summary'],'当日市场消息。')
