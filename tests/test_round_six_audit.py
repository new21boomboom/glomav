import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

from api import event_coverage, feeds, source_audit, store, worker
from api.catalog import SERIES


class RoundSixAuditTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {'FINBOARD_DB': f'{root}/test.sqlite'}))
        self.now = dt.datetime(2026, 12, 1, 17, 6, tzinfo=store.UTC)
        store.init()

    def test_treasury_xml_404_and_complete_same_date_mirror(self):
        failure = requests.HTTPError(response=Mock(status_code=404))
        start = self.now.date() - dt.timedelta(days=6)
        days = [start + dt.timedelta(days=i) for i in range(4)]
        canned = {
            code: Mock(text=f'observation_date,{code}\n'+''.join(f'{day},{value}\n' for day in days))
            for _, code, value in [('us2','DGS2',4.2),('us10','DGS10',4.5),('real10','DFII10',2.5)]
        }

        def get(url, *, params=None):
            if url.startswith(feeds.TREAS_ARCHIVE):
                raise failure
            return canned[params['id']]

        # Dates relative to the simulated collection clock; the latest point is 3 days old.
        with patch('api.feeds.dt.datetime', wraps=dt.datetime) as clock, patch.object(feeds,'get',side_effect=get):
            clock.now.return_value = self.now
            nominal,_ = feeds.treasury(False)
            real,_ = feeds.treasury(True)
            self.assertEqual(nominal[-1][0:3], ('us10_2',str(days[-1]),30.0))
            self.assertEqual(real[-1][0:3], ('real10',str(days[-1]),2.5))
            with self.assertRaises(requests.HTTPError):
                feeds.treasury(False,allow_mirror=False)

        task = worker.Task('nominal','Treasury',60,lambda:(nominal,[]))
        with store.session() as db:
            for key, value in [('us2',4.2),('us10',4.5)]:
                for day in days[:3]:
                    store.put(db,key,str(day),value,feeds.TREAS)
            direct = store.put(db,'us10',str(self.now.date()),4.9,feeds.TREAS)
        worker.run_task(task,False,{})
        with store.session() as db:
            self.assertEqual(store.history(db,'us10',3)[-1]['id'],direct)
            self.assertEqual(store.history(db,'us10',3)[-2]['source'],'FRED · Federal Reserve H.15')
        invalid = [(key, period, value+1, *rest) for key,period,value,*rest in nominal]
        worker.run_task(worker.Task('nominal','Treasury',60,lambda:(invalid,[])),False,{})
        with store.session() as db:
            self.assertEqual(db.execute("SELECT failures FROM jobs WHERE name='nominal'").fetchone()[0],1)
            self.assertEqual(store.history(db,'us10',3)[-2]['value'],4.5)

    def test_official_treasury_csv_has_separate_nominal_and_real_columns(self):
        for real, csv, expected in (
            (False,'Date,2 Yr,10 Yr\n11/30/2026,4.74,4.93\n',{'us2':4.74,'us10':4.93,'us10_2':19.0}),
            (True,'Date,10 YR\n11/30/2026,2.781898\n',{'real10':2.78}),
        ):
            with patch('api.feeds.dt.datetime', wraps=dt.datetime) as clock, patch.object(feeds,'get',return_value=Mock(text=csv)) as get:
                clock.now.return_value = self.now
                rows,_ = feeds.treasury(real,allow_mirror=False)
                self.assertEqual({r[0]:r[2] for r in rows},expected)
                get.assert_called_once_with(feeds.treasury_csv_url(real,2026))
        with self.assertRaisesRegex(ValueError,'missing required rate columns'):
            feeds.treasury_csv('Date,2 Yr\n11/30/2026,4.74',False,dt.date(2026,11,1),self.now.date(),feeds.TREAS)
        fields=feeds.TREASURY_SERIES[False]
        start,end=dt.date(2026,11,1),self.now.date()
        rows=feeds.treasury_csv('Date,2 Yr,10 Yr\n11/27/2026,4.7,4.8\n11/30/2026,N/A,N/A',False,start,end,feeds.TREAS)
        with self.assertRaisesRegex(ValueError,'missing or too old'):
            feeds.treasury_complete(rows,fields,start,end)

    def test_media_coverage_without_dedicated_regional_source(self):
        articles = [{'id':1,'kind':'media','title':'Brazil economy expands','stamp':self.now.isoformat(),
                     'source':'Reuters','url':'https://example.com/article?key=secret','topic':'Global'}]
        _, metrics, regions = event_coverage.coverage_details(articles,[])
        brazil=next(item for item in regions if item['kind']=='media' and item['region']=='Brazil')
        self.assertEqual((brazil['issue'],brazil['configured'],brazil['unique']),('covered',0,1))
        self.assertEqual(metrics['media']['samples'][0]['url'],'https://example.com/article')

    def test_fed_official_meeting_keeps_time_from_calendar_without_merging_projections(self):
        base={'kind':'calendar','topic':'US','source':'美联储','stamp':'2026-12-09','url':'https://federalreserve.gov/release'}
        official={**base,'id':1,'title':'FOMC 会议末日 · 12月09日'}
        xoomar={**base,'source':'XOOMAR · 美联储','stamp':'2026-12-09T19:00:00+00:00'}
        decision={**xoomar,'id':2,'title':'FOMC Rate Decision · December 2026'}
        projections={**xoomar,'id':3,'title':'FOMC Summary of Economic Projections · December 2026'}
        merged=event_coverage.merge_calendar_events([official,decision,projections])
        self.assertEqual({item['id'] for item in merged},{1,3})
        self.assertEqual(next(item for item in merged if item['id']==1)['stamp'],decision['stamp'])

    def test_treasury_missing_latest_tenor_requires_recovery(self):
        payload = b'<feed><properties><NEW_DATE>2026-11-27</NEW_DATE><BC_2YEAR>4.1</BC_2YEAR><BC_10YEAR>4.5</BC_10YEAR></properties><properties><NEW_DATE>2026-11-30</NEW_DATE><BC_2YEAR>4.2</BC_2YEAR></properties></feed>'
        start, end = dt.date(2026,11,1),self.now.date()
        fields = feeds.TREASURY_SERIES[False]
        rows = feeds.treasury_xml(payload,fields,start,end,feeds.TREAS)
        with self.assertRaisesRegex(ValueError,'missing or too old'):
            feeds.treasury_complete(rows,fields,start,end)
        self.assertEqual(feeds.treasury_complete(rows[:-1],fields,start,end)[-1][2],40)

    def test_cpi_official_missing_comparison_and_release_recovery(self):
        def response(recovered):
            series = []
            for code in ('CUSR0000SA0','CUSR0000SA0L1E','CUUR0000SA0','CUUR0000SA0L1E',
                         'CES0000000001','LNS14000000','CES0500000003'):
                data = [{'year':'2026','period':'M10','value':'110'}, {'year':'2026','period':'M09','value':'100'},
                        {'year':'2025','period':'M10','value':'-', 'footnotes':[{'code':'X'}]},
                        {'year':'2025','period':'M11','value':'100'}]
                if recovered:
                    data.insert(0,{'year':'2026','period':'M11','value':'112'})
                series.append({'seriesID':code,'data':data})
            return Mock(json=lambda:{'status':'REQUEST_SUCCEEDED','Results':{'series':series}})

        task = worker.Task('bls','BLS',360,feeds.bls)
        with patch.object(feeds.requests,'post',return_value=response(False)):
            worker.run_task(task,False,{})
        with store.session() as db:
            missing = dict(db.execute("SELECT * FROM cpi_unavailable WHERE series='uscpi_yoy'").fetchone())
            self.assertEqual(missing['baseline'],'2025-10')
            self.assertEqual(store.history(db,'uscpi_mom',1)[-1]['value'],10)
            latest={'uscpi':store.history(db,'uscpi',1)[0]}
            issue=source_audit.cpi_issue('uscpi_yoy',None,latest,{'uscpi_yoy':missing},'2026-10',self.now,SERIES['uscpi_yoy'])
            self.assertEqual(issue,('cpi_official_unavailable','2026-10'))
            self.assertEqual(source_audit.cpi_issue('uscpi_yoy',None,latest,{},'2026-11',self.now,SERIES['uscpi_yoy'])[0], 'cpi_release_overdue')
        with patch.object(feeds.requests,'post',return_value=response(True)):
            worker.run_task(task,False,{})
        with store.session() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM cpi_unavailable').fetchone()[0],0)
            annual=store.history(db,'uscpi_yoy',1)[-1]
            self.assertEqual((annual['period'],annual['value']),('2026-11',12))
            self.assertTrue(annual['url'].endswith('CUUR0000SA0'))

    def test_quote_latency_tracks_source_and_collection_times(self):
        quote={'stamp':(self.now-dt.timedelta(minutes=15)).isoformat(),'seen':self.now.isoformat(),
               'session_date':'2026-12-01','value':20.,'previous_close':21.}
        session={'state':'交易中'}
        info=source_audit.quote_audit('vix',quote,None,session,self.now)
        self.assertEqual((info['issue'],info['quote_age'],info['collection_age']),('expected_quote_delay',15.,0.))
        self.assertEqual(source_audit.quote_audit('nqintel',quote,None,session,self.now)['issue'],'delayed_quote')
        self.assertEqual(source_audit.quote_audit('usdjpy',quote,None,session,self.now+dt.timedelta(minutes=6))['issue'],'stale_quote')
        self.assertEqual(source_audit.quote_audit('usdjpy',quote,None,session,self.now+dt.timedelta(days=4))['issue'],'market_closed')

    def test_calendar_evidence_merges_xoomar_and_retains_official_link(self):
        items=[{'id':1,'kind':'calendar','title':'Nonfarm Payrolls (Employment Situation) · November 2026',
                'stamp':'2026-12-04T08:30:00-05:00','source':'XOOMAR · BLS','url':'https://xoomar.com/release?token=secret','topic':'美国数据','forecast':'120k'},
               {'id':2,'kind':'calendar','title':'Employment Situation','stamp':'2026-12-04T13:30:00+00:00',
                'source':'美国 BLS','url':'https://bls.gov/release','topic':'美国数据'}]
        merged=event_coverage.merge_calendar_events(items)
        self.assertEqual([(e['id'],e['forecast']) for e in merged],[(2,'120k')])
        sources=[{'enabled':True,'task':'ecb_calendar','kind':'calendar','region':'Europe','name':'ECB','success':store.now()}]
        rows, metrics, regions = event_coverage.coverage_details(items,sources)
        census=metrics['calendar']
        self.assertEqual((census['raw'],census['unique'],census['publishers']),(2,1,1))
        self.assertEqual(census['samples'][0]['providers'][0]['url'],'https://xoomar.com/release')
        statuses={(item['kind'],item['region']):item['issue'] for item in regions}
        self.assertEqual(statuses['calendar','Europe'],'no_listed_release')
        self.assertEqual(statuses['calendar','US'],'partial_coverage')
        self.assertEqual(statuses['calendar','Brazil'],'no_configured_source')

    def test_discovery_separates_probe_403_and_production_success(self):
        bls=next(item for item in source_audit.CATALOGS if item[0]=='BLS')
        with patch.object(source_audit,'public_get',side_effect=ValueError('HTTP 403')):
            candidate=source_audit.catalog_candidate(bls,{'task':'bls_calendar','enabled':True,
                                                        'success':self.now.isoformat(),'error':None,'collector_status':'covered'})
        self.assertEqual((candidate['status'],candidate['probe_status']),('unverified','probe_access_denied'))
        self.assertEqual(candidate['production_success'],self.now.isoformat())
        self.assertEqual(candidate['adoption_status'],'already_in_production')
        rba=next(item for item in source_audit.CATALOGS if item[0]=='Reserve Bank of Australia')
        with patch.object(source_audit,'public_get',side_effect=ValueError('HTTP 403')):
            candidate=source_audit.catalog_candidate(rba)
        self.assertEqual((candidate['status'],candidate['probe_status']),('unverified','probe_access_denied'))
        self.assertNotIn('production_state',candidate)
        self.assertFalse(source_audit.relevant_repository({'name':'finance/Remote-Jobs','description':'Employment opportunities'}))
        self.assertTrue(source_audit.relevant_repository({'name':'sample/bond-feed','description':'Treasury market data API'}))
