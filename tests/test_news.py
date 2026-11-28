import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch
from fastapi.testclient import TestClient
from api import engine, news, store
from api.web import app


class NewsTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FINBOARD_DB':self.folder.name+'/board.sqlite','FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test-model','FINBOARD_AI_API_KEY':'test-only-key'})
        self.env.start();store.init()
        self.when=dt.datetime(2026,11,28,8,tzinfo=store.UTC)
    def tearDown(self):
        self.env.stop();self.folder.cleanup()
    def event(self,title,stamp,kind='media',source='Reuters',topic='美国与全球市场',seen=None):
        with store.session() as db:
            return db.execute('INSERT INTO events(fingerprint,title,title_zh,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?,?)',(store.digest([title,stamp,source,kind]),title,title,stamp,source,'https://example.com/news',kind,topic,seen or stamp)).lastrowid
    def snap(self,events):
        return {'version':engine.RULE_VERSION,'sectors':[],'events':events,'news_date':'2026-11-28','news_as_of':self.when.isoformat(),'today_event_ids':[e['id'] for e in events]}
    def save_report(self,snap,narrative,stamp=None):
        with store.session() as db:
            return db.execute('INSERT INTO reports(stamp,mode,signature,snapshot,narrative) VALUES(?,?,?,?,?)',(stamp or self.when.isoformat(),'ai','test',store.dumps(snap),store.dumps(narrative))).lastrowid
    def test_beijing_day_excludes_future_unseen_and_calendar(self):
        good=self.event('跨时区发布的新闻','2026-11-27T16:05:00+00:00')
        self.event('昨天的新闻','2026-11-27T15:59:00+00:00')
        self.event('尚未发布','2026-11-28T08:01:00+00:00')
        self.event('尚未采集','2026-11-28T07:00:00+00:00',seen='2026-11-28T08:01:00+00:00')
        self.event('今天日历','2026-11-28',kind='calendar')
        with store.session() as db:
            rows=news.today_events(db,self.when)
        self.assertEqual([e['id'] for e in rows],[good])
    def test_selection_balances_topics_and_limits_each_publisher(self):
        for i in range(20):self.event('中国新闻'+str(i),'2026-11-28T07:00:00+00:00',source='新浪',topic='中国市场')
        global_id=self.event('全球市场消息','2026-11-28T06:00:00+00:00')
        official_id=self.event('央行公告','2026-11-28',kind='official',source='央行',topic='政策')
        with store.session() as db:rows=news.today_events(db,self.when)
        self.assertIn(global_id,[e['id'] for e in rows]);self.assertIn(official_id,[e['id'] for e in rows])
        self.assertLessEqual(sum(e['source']=='新浪' for e in rows),4)
    def test_model_receives_media_and_rejects_unknown_news_evidence(self):
        self.event('美国市场消息','2026-11-28T07:00:00+00:00')
        with store.session() as db:rows=news.today_events(db,self.when)
        snap=self.snap(rows)
        snap['sectors']=[{'id':'us','name':'美国股市','frames':{},'focus':'观察消息与行情','evidence':{}}]
        answer={'market_summary':'市场等待确认。','news_summary':'媒体报道美国市场消息，影响仍需行情验证。','news_refs':[rows[0]['id']],'sectors':[{'id':'us','thesis':'市场消息待验证。','counter':'行情尚未确认。','action':'等待市场验证。','refs':[],'event_refs':[rows[0]['id']]}]}
        response=Mock(ok=True,is_redirect=False)
        response.json.side_effect=lambda:{'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]}
        with patch('api.engine.requests.post',return_value=response) as post:
            result=engine.model_call(snap)
            sent=json.loads(post.call_args.kwargs['json']['messages'][1]['content'])
            self.assertEqual(sent['events'][0]['kind'],'media');self.assertTrue(sent['events'][0]['is_today'])
            self.assertEqual(result['news_refs'],[rows[0]['id']])
            self.assertEqual(result['us']['event_refs'],[rows[0]['id']])
            answer['sectors'][0]['event_refs']=[99999]
            with self.assertRaises(ValueError):engine.model_call(snap)
            answer['sectors'][0]['event_refs']=[rows[0]['id']]
            answer['news_refs']=[99999]
            with self.assertRaises(ValueError):engine.model_call(snap)
            answer['news_refs']=[]
            with self.assertRaises(ValueError):engine.model_call(snap)
    def test_empty_day_has_explicit_message_and_signature_changes_with_date(self):
        snap=self.snap([])
        answer={'market_summary':'市场等待确认。','sectors':[]}
        response=Mock(ok=True,is_redirect=False)
        response.json.return_value={'choices':[{'message':{'content':json.dumps(answer,ensure_ascii=False)}}]}
        with patch('api.engine.requests.post',return_value=response):result=engine.model_call(snap)
        self.assertIn('尚无当天',result['news_summary'])
        other={**snap,'news_date':'2026-11-29'}
        self.assertNotEqual(engine.effective_signature(snap),engine.effective_signature(other))
    def test_summary_uses_same_day_snapshot_and_new_news_waits_for_next_run(self):
        first=self.event('央行公告','2026-11-28T06:00:00+00:00',kind='official',source='央行')
        with store.session() as db:rows=news.today_events(db,self.when)
        narrative={'news_summary':'央行发布公告，政策影响待确认。','news_refs':[first],'market_summary':'观察政策。'}
        snap=self.snap(rows);rid=self.save_report(snap,narrative)
        self.event('后续市场新闻','2026-11-28T07:30:00+00:00')
        with store.session() as db:result=news.summary_view(db,self.when)
        self.assertEqual(result['report_id'],rid);self.assertEqual(result['pending_count'],1)
        self.assertEqual([e['id'] for e in result['events']],[first])
        with store.session() as db:tomorrow=news.summary_view(db,self.when+dt.timedelta(days=1))
        self.assertIsNone(tomorrow['summary']);self.assertEqual(tomorrow['status'],'no_news')
        with TestClient(app) as client,patch('api.engine.model_call',side_effect=AssertionError('GET must not call AI')):
            response=client.get('/api/reports/'+str(rid))
            self.assertEqual(response.status_code,200)
            self.assertEqual(response.json()['narrative']['news_summary'],narrative['news_summary'])
            self.assertEqual(response.json()['snapshot']['today_event_ids'],[first])
            latest=client.get('/api/reports').json()['latest_ai']
            self.assertEqual(latest['snapshot']['news_date'],'2026-11-28')
            self.assertIn('daily_summary',client.get('/api/events').json())
    def test_analysis_saves_news_and_sector_evidence_in_report(self):
        first=self.event('市场消息','2026-11-28T06:00:00+00:00')
        with store.session() as db:rows=news.today_events(db,self.when)
        snap=self.snap(rows);narrative={'market_summary':'市场观察。','news_summary':'当日市场消息。','news_refs':[first]}
        with patch('api.engine.snapshot',return_value=snap),patch('api.engine.model_enabled',return_value=True),patch('api.engine.model_call',return_value=narrative):engine.analyse(force=True)
        with store.session() as db:r=db.execute('SELECT snapshot,narrative FROM reports').fetchone()
        self.assertEqual(json.loads(r['snapshot'])['today_event_ids'],[first])
        self.assertEqual(json.loads(r['narrative'])['news_summary'],'当日市场消息。')
