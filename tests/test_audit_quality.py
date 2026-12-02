import datetime as dt
import json
import os
import tempfile
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from api import event_coverage, feeds, source_audit as audit, store
from api.catalog import SERIES
from api.quotes import usable_quote
from api.timing import clock


class AuditQualityTests(unittest.TestCase):
    def setUp(self):
        folder=self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ,{'FINBOARD_DB':folder+'/audit.sqlite'}))
        store.init()
        self.now=dt.datetime.fromisoformat('2026-12-02T07:03:13+00:00')

    def test_close_publication_grace_does_not_hide_old_history(self):
        for key in ('csi300','chinext','silver','au_main'):
            meta=SERIES[key];mark=clock(meta.market,self.now)
            issue=audit.observation_issue(meta,{'period':'2026-12-01'},mark,{},60,self.now)
            self.assertEqual(issue['issue'],'awaiting_publication',key)
            issue=audit.observation_issue(meta,{'period':'2026-11-30'},mark,{},60,self.now)
            self.assertEqual(issue['issue'],'stale_observation',key)
        late=self.now+dt.timedelta(hours=3)
        self.assertEqual(audit.observation_issue(SERIES['csi300'],{'period':'2026-12-01'},
                         clock('XSHG',late),{},60,late)['issue'],'stale_observation')

    def test_gold_main_has_bounded_publication_grace(self):
        meta=SERIES['au_main']
        for offset,expected in ((59,'awaiting_publication'),(60,'stale_observation')):
            when=dt.datetime.fromisoformat('2026-12-02T07:00:00+00:00')+dt.timedelta(minutes=offset)
            issue=audit.observation_issue(meta,{'period':'2026-12-01'},clock(meta.market,when),{},60,when,series_key='au_main')
            self.assertEqual(issue['issue'],expected)

    def test_kraken_sample_uses_completed_candle_close(self):
        starts=[dt.datetime.fromisoformat('2026-12-02T07:'+minute+':00+00:00') for minute in ('20','25','30')]
        bars=[[int(start.timestamp()),1,1,1,1] for start in starts]
        payload={'error':[],'result':{'XXBTZUSD':bars,'last':bars[-1][0]}}
        self.assertEqual(feeds.completed_kraken_bars(payload,5),bars[:-1])
        data=json.dumps(payload).encode()
        before=audit.sample_details(data,'kraken',when=starts[-1]-dt.timedelta(seconds=13))
        self.assertEqual((before['sample_count'],before['sample_latest']),(1,starts[1].isoformat()))
        at_close=audit.sample_details(data,'kraken',when=starts[-1])
        self.assertEqual((at_close['sample_count'],at_close['sample_latest']),(2,starts[2].isoformat()))

    def test_official_boj_link_is_recoverable_and_sanitized(self):
        entry={'id':1,'kind':'official','stamp':self.now.isoformat(),'title':'Bank of Japan announcement',
               'source':'BOJ','topic':'Japan','url':'http://www.boj.or.jp/en/release.htm?token=placeholder#anchor'}
        _,metrics,_=event_coverage.coverage_details([entry],[])
        self.assertEqual(metrics['official']['samples'][0]['url'],'https://www.boj.or.jp/en/release.htm')
        self.assertEqual(event_coverage.event_source_url('http://www.boj.or.jp.example.com/test'),'')
        self.assertEqual(event_coverage.event_source_url('https://user:placeholder@www.boj.or.jp/test'),'')

    def test_completed_audit_distinguishes_candidate_warnings_and_task_errors(self):
        evidence={'sources':[],'coverage_gaps':[],'checked_sources':0}
        candidate={'name':'Official sample','docs':'https://example.org/','detail':'HTTP 403'}
        for review,expected in (({'zh':'完成','en':'Complete'},'success'),(None,'partial')):
            with self.subTest(expected=expected), \
                 patch.object(audit,'coverage',return_value=evidence), \
                 patch.object(audit,'catalog_candidate',return_value=candidate), \
                 patch.object(audit,'CATALOGS',[(candidate['name'],)]), \
                 patch.object(audit,'search',return_value=[]), \
                 patch.object(audit,'model_review',return_value=review):
                run_id=audit.start('manual')
                audit.run(nullcontext(),run_id,'manual')
            with store.session() as db:
                run=db.execute('SELECT * FROM source_audits WHERE id=?',(run_id,)).fetchone()
            self.assertEqual(run['status'],expected)
            self.assertEqual(len(audit.serialize(run)['result']['verification_warnings']),1)

    def test_legacy_warning_only_record_is_reported_as_completed(self):
        result={'stage':'complete','errors':[],'verification_warnings':['S1 HTTP 403']}
        row={'status':'partial','result':store.dumps(result)}
        self.assertEqual(audit.serialize(row),{'status':'success','result':result})
        result['errors']=['model: timeout']
        self.assertEqual(audit.serialize({**row,'result':store.dumps(result)})['status'],'partial')

    def test_repository_checks_rotate_failed_attempts_and_prioritize_data(self):
        def repository(name, description='Financial market data API'):
            return {'name':'owner/'+name,'description':description,'channel':'GitHub','updated':'2026-12-01'}
        checked=repository('a-market-feed')
        pending=repository('b-market-feed')
        reference=repository('awesome-market-data')
        unrelated=repository('market-plot','Financial market data plotting visualization')
        with store.session() as db:
            db.execute('INSERT INTO source_audits(started,status,result) VALUES(?,?,?)',
                       (store.now(),'partial',store.dumps({'candidates':[{**checked,'docs_status':'HTTP 403'}]})))
        self.assertEqual(audit.repository_checks([checked,pending,reference,unrelated],limit=2),[pending,checked])
        self.assertEqual(reference['candidate_role'],'reference')
        self.assertEqual(pending['adoption_status'],'requires_endpoint_verification')

    def test_waiting_for_next_collection_is_bounded(self):
        when=dt.datetime.fromisoformat('2026-12-02T07:25:00+00:00')
        meta=SERIES['sp500'];mark={'last':'2026-12-02','last_close':'2026-12-02T07:00:00+00:00'}
        job={'checked':'2026-12-02T06:55:00+00:00'}
        with patch.object(audit,'fresh',return_value=False),patch.object(audit,'clock',return_value={'last':'2026-12-01'}):
            self.assertEqual(audit.observation_issue(meta,{'period':'2026-12-01'},mark,job,60,when)['issue'],'awaiting_collection')
            self.assertEqual(audit.observation_issue(meta,{'period':'2026-12-01'},mark,job,60,when+dt.timedelta(hours=1))['issue'],'stale_observation')

    def test_audit_latency_does_not_relax_model_quote_limit(self):
        q={'value':100,'previous_close':99,'stamp':(self.now-dt.timedelta(minutes=25)).isoformat(),
           'seen':self.now.isoformat(),'session_date':'2026-12-02'}
        for key in ('nikkei225','jkse','vnindex'):
            self.assertEqual(audit.quote_audit(key,q,None,{'state':'交易中'},self.now)['issue'],'expected_quote_delay')
        self.assertIsNone(usable_quote(q,None,self.now))
        self.assertEqual(audit.quote_audit('vnindex',q,None,{'state':'交易中'},self.now+dt.timedelta(minutes=6))['issue'],'stale_quote')
        self.assertEqual(audit.quote_audit('vnindex',q,None,{'state':'午间休市'},self.now)['issue'],'market_closed')
        q['seen']=(self.now-dt.timedelta(minutes=31)).isoformat()
        self.assertEqual(audit.quote_audit('vnindex',q,None,{'state':'交易中'},self.now)['issue'],'stale_quote')

    def test_observation_date_is_distinct_from_metadata(self):
        data=[{'lastupdated':'2026-11-11'},[{'date':'2025','value':10},{'date':'2026','value':None}]]
        detail=audit.sample_details(json.dumps(data).encode(),'worldbank')
        self.assertEqual((detail['sample_latest'],detail['provider_updated'],detail['sample_count']),('2025','2026-11-11',1))
        detail=audit.sample_details(b'[{"Date":"1151201","ClosingIndex":"41540.04"}]','list')
        self.assertEqual(detail['sample_latest'],'2026-12-01')
        detail=audit.sample_details(b'<rss><channel><item><pubDate>Tue, 01 Dec 2026 23:50:00 GMT</pubDate></item></channel></rss>','rss')
        self.assertEqual(detail['sample_latest'],'2026-12-01T23:50:00+00:00')
        with patch.object(audit,'public_get',return_value=b'<rss><channel><item><title>No date</title></item></channel></rss>'):
            candidate=audit.catalog_candidate(audit.CATALOGS[3])
        self.assertEqual((candidate['status'],candidate['probe_status']),('unverified','sample_date_unknown'))

    def test_github_readme_fallback_and_cache(self):
        candidate={'name':'owner/finance','updated':'2026-12-01','channel':'GitHub','id':'S1'}
        with patch.object(audit,'public_get',side_effect=[ValueError('HTTP 403'),b'<article class="markdown-body">Financial data API docs.</article>']) as get:
            audit.inspect_repository(candidate)
        self.assertEqual(candidate['docs_status'],'readme_html_checked')
        self.assertEqual(get.call_count,2)
        with store.session() as db:
            db.execute('INSERT INTO source_audits(started,status,result) VALUES(?,?,?)',
                       (store.now(),'success',store.dumps({'candidates':[candidate]})))
        cached={'name':candidate['name'],'updated':candidate['updated']}
        with patch.object(audit,'public_get') as get:audit.inspect_repository(cached)
        get.assert_not_called();self.assertEqual(cached['docs_status'],'readme_cached')
        blocked={'name':'owner/blocked','id':'S2'}
        with patch.object(audit,'public_get',side_effect=ValueError('HTTP 403')):audit.inspect_repository(blocked)
        self.assertTrue(audit.verification_warnings([blocked]))

    def test_redirects_revalidate_public_destination_and_keep_query(self):
        first=Mock(status=308,headers={'Location':'https://other.example/data?format=csv'})
        second=Mock(status=200);second.stream.return_value=[b'data']
        pool1=Mock();pool1.request.return_value=first
        pool2=Mock();pool2.request.return_value=second
        with patch.object(audit.custom,'public_addresses',return_value=['1.1.1.1']) as resolve, \
             patch.object(audit.urllib3,'HTTPSConnectionPool',side_effect=[pool1,pool2]):
            self.assertEqual(audit.public_get('https://first.example/data'),b'data')
        self.assertEqual(resolve.call_count,2)
        self.assertEqual(pool2.request.call_args.kwargs['fields'],{'format':'csv'})
        first.headers={'Location':'https://private.example/data'}
        with patch.object(audit.custom,'public_addresses',side_effect=[['1.1.1.1'],ValueError('private destination')]), \
             patch.object(audit.urllib3,'HTTPSConnectionPool',return_value=pool1):
            with self.assertRaisesRegex(ValueError,'private destination'):audit.public_get('https://first.example/data')

    def test_complete_sentences_and_bounded_discovery(self):
        text='Complete sentence. '+'unfinished '*400
        self.assertEqual(audit.complete_summary(text),'Complete sentence.')
        payload={'result':{'results':[{'id':'old','title':{'en':'Old'},'description':{'en':'Frequency: Discontinued.'}},
                                     {'id':'new','title':{'en':'Current rates'},'description':{'en':'Business daily rates'}}]}}
        with patch.object(audit,'public_get',return_value=json.dumps(payload).encode()):
            self.assertEqual([x['name'] for x in audit.eu_data_search('rates')],['Current rates'])

    def test_model_review_retries_malformed_json_once(self):
        bad=Mock();bad.json.return_value={'choices':[{'message':{'content':'{"zh":"unfinished'}}]}
        good=Mock();good.json.return_value={'choices':[{'message':{'content':'Result:\n{"zh":"核对样本。","en":"Check samples."}'}}]}
        evidence={'sources':[],'event_coverage':[]}
        profile={'base_url':'https://model.example','api_key':'private','model':'test'}
        with patch.object(audit.runtime,'model',return_value=profile),patch.object(audit.requests,'post',side_effect=[bad,good]) as request:
            result=audit.model_review({},evidence)
            self.assertEqual(result,{'zh':'核对样本。','en':'Check samples.'})
            self.assertEqual(request.call_count,2)
        with patch.object(audit.runtime,'model',return_value=profile),patch.object(audit.requests,'post',return_value=bad) as request:
            with self.assertRaises(ValueError):audit.model_review({},evidence)
            self.assertEqual(request.call_count,2)

    def test_global_regions_and_publisher_aliases(self):
        base={'kind':'media','stamp':self.now.isoformat(),'url':'https://example.com','topic':'AI'}
        records=[{**base,'id':1,'title':'Global markets rise','source':'Bloomberg.com'},
                 {**base,'id':2,'title':'Worldwide inflation falls','source':'Bloomberg'}]
        _,metrics,matrix=event_coverage.coverage_details(records,[])
        self.assertEqual(metrics['media']['publishers'],1)
        self.assertEqual(next(x for x in matrix if x['region']=='Global')['unique'],2)


if __name__=='__main__':unittest.main()
