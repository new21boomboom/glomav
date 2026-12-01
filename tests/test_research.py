import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import patch

from api import forecast, macro, research, store


class DataTests(unittest.TestCase):
    def test_chinabond_checks_curve_and_named_tenor(self):
        html=b'''<table><tr><th>Yield Curve Name</th><th>Date</th><th>7 Y</th><th>10 Y</th></tr>
        <tr><td>Other curve</td><td>2026-11-25</td><td>5</td><td>6</td></tr>
        <tr><td>ChinaBond Government Bond Yield Curve</td><td>2026-11-25</td><td>1.5</td><td>1.61</td></tr></table>'''
        day=dt.date(2026,11,25)
        self.assertEqual(macro.parse_chinabond(html,day,day,macro.CHINABOND)[0][:3],('cn10',day.isoformat(),1.61))

    def test_nowcast_keeps_reference_month_and_asof(self):
        html=b'''<table><tr><th>Month</th><th>CPI</th><th>Core CPI</th><th>PCE</th><th>Core PCE</th><th>Updated</th></tr>
        <tr><td>January 2026</td><td>0.01</td><td></td><td>0.2</td><td>0.31</td><td>12/31</td></tr></table>'''
        row,=macro.parse_nowcast(html,dt.date(2026,1,2))
        self.assertEqual(row[:3],('pce_nowcast','2026-01',.31))
        self.assertEqual(row[-1],'2025-12-31')

    def test_official_domain_and_data_only_excerpt(self):
        self.assertTrue(research.allowed('https://www.bea.gov/news/example'))
        for url in ('http://www.bea.gov/news/a','https://www.bea.gov.evil.test/news/a',
                    'https://www.bea.gov@127.0.0.1/news/a','https://www.bea.gov/news/a?target=127.0.0.1',
                    'https://www.bea.gov:443/news/a','https://www.bea.gov/other/a'):
            self.assertFalse(research.allowed(url))
        text='Inflation and personal income release with original figures. '*4
        result=research.excerpt(f'<article><script>ignore me</script><p>{text}</p></article>')
        self.assertEqual(result,text.strip())

    def test_stats_gov_reads_article_in_nested_editor_container(self):
        main_text='本月制造业采购经理指数较上月回升，生产指数和新订单指数均有改善。' * 4
        html=f'<main><p>{"网站导航" * 50}</p><div class="detail-text-content"><div class="txt-content">\n<p><div class="trs_editor_view trs_word"><p>{main_text}</p></div></p></div></div></main>'
        self.assertEqual(research.excerpt(html,'www.stats.gov.cn'),main_text)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory();self.addCleanup(temp.cleanup)
        env=patch.dict(os.environ,{'FINBOARD_DB':os.path.join(temp.name,'test.sqlite')});env.start();self.addCleanup(env.stop)
        store.init()

    def test_research_keeps_small_auditable_cached_snapshot(self):
        events=[]
        with store.session() as db:
            for host,section in [('www.bea.gov','news'),('www.federalreserve.gov','newsevents')]:
                for i in range(3):
                    stamp='2026-11-25T18:00:00+00:00'; title='Monetary policy'; url=f'https://{host}/{section}/{i}'
                    eid=db.execute('INSERT INTO events(fingerprint,title,stamp,source,url,kind,seen) VALUES(?,?,?,?,?,?,?)',
                                   (url,title,stamp,host,url,'official',stamp)).lastrowid
                    events.append({'id':eid,'title':title,'source':host,'kind':'official','url':url,'stamp':stamp,'seen':stamp})
        with patch('api.research.read',return_value='Excerpt.') as read:
            status,docs=research.collect(events,'2026-11-25T19:00:00+00:00')
            self.assertEqual(read.call_count,4)
            self.assertTrue(all(item['status']=='read' and 'excerpt' not in item for item in status))
            self.assertEqual(len(docs),4)
            research.collect(events,'2026-11-25T20:00:00+00:00')
            self.assertEqual(read.call_count,4)

    def test_oil_research_uses_futures_history_and_intraday_quote(self):
        from api.engine import snapshot

        now=dt.datetime.now(store.UTC)
        today=now.date()
        with store.session() as db:
            for offset in range(61,0,-1):
                period=(today-dt.timedelta(days=offset)).isoformat()
                store.put(db,'wti_futures',period,70,'https://finance.sina.com.cn/')
            store.put(db,'wti',today.isoformat(),65,'https://www.eia.gov/')
            store.put(db,'brent_futures',(today-dt.timedelta(days=1)).isoformat(),74,'https://finance.sina.com.cn/')
            store.put_quote(db,'wti_futures',72,70,now.isoformat(),today.isoformat(),
                            'Sina Finance','https://finance.sina.com.cn/')
            oil=next(sector for sector in snapshot(db,include_news=False)['sectors'] if sector['id']=='oil')
            self.assertEqual(oil['primary'],'wti_futures')
            self.assertEqual(oil['point']['value'],70)
            self.assertEqual((oil['trend_point']['value'],oil['trend_point']['live']),(72,True))
            self.assertEqual(set(oil['evidence']),{'wti_futures','brent_futures'})
            for frame in oil['frames'].values():
                self.assertEqual(frame['reference'],'wti_futures')
                self.assertIsNotNone(frame['side'])

    def test_forecasts_frozen_deduped_and_same_case_baseline(self):
        with store.session() as db:
            snap={'news_as_of':'2026-11-25T12:00:00+00:00','sectors':[{'id':'oil','name':'原油','basis':'price',
                  'point':{'series':'wti','period':'2026-11-24','value':100},'frames':{'short':{'side':-1},'swing':{'side':None}}}]}
            targets=forecast.eligible(snap)
            predictions=forecast.parse([['oil','short',[10,20,70],'收低于100']],targets)
            self.assertEqual(len(predictions),1)
            self.assertEqual(forecast.parse([['oil','short',[10,20,71],'无']],targets),[])
            for report in (1,2):
                db.execute("INSERT INTO reports(id,mode) VALUES(?,'ai')",(report,))
                forecast.save(db,report,snap,predictions,snap['news_as_of'])
            self.assertEqual(forecast.detail(db,2),[])
            for day,value in [(25,99),(26,100),(27,105)]:
                with patch('api.store.now',return_value=f'2026-11-{day}T23:30:00+00:00'):
                    store.put(db,'wti',f'2026-11-{day}',value,'https://eia.gov/')
            forecast.review(db,dt.datetime(2026,11,27,23,59,tzinfo=store.UTC))
            self.assertIsNone(forecast.detail(db,1)[0]['realised'])
            forecast.review(db,dt.datetime(2026,11,28,tzinfo=store.UTC))
            self.assertEqual(forecast.detail(db,1)[0]['endperiod'],'2026-11-27')
            row=forecast.metrics(db)[0]
            self.assertEqual((row['samples'],row['ai_correct'],row['rule_correct'],row['brier']),(1,1,0,.14))
            self.assertEqual(len(row['by_sector']),1)
            self.assertEqual((row['by_sector'][0]['samples'],row['by_sector'][0]['brier']),(1,.14))
            store.put(db,'wti','2026-11-27',90,'https://eia.gov/')
            self.assertEqual(forecast.detail(db,1)[0]['end_value'],105)
