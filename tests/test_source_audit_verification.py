import datetime as dt
import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from api import engine, runtime, source_audit, source_failover, store, worker

class SourceAuditVerification(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.env=patch.dict(os.environ, {'FINBOARD_DB':self.tmp.name+'/test.sqlite','FINBOARD_AI_BASE_URL':'https://model.example/v1','FINBOARD_AI_MODEL':'test','FINBOARD_AI_API_KEY':'test-key'}); self.env.start(); self.addCleanup(self.env.stop)
        store.init()

    def test_source_enters_chinese_and_english_model_input(self):
        config={'key':'custom_test','name':'Rates probe','url':'https://rates.example/api','records_path':'data','date_path':'date','value_path':'value','group':'利率','unit':'%','freq':'日线','date_format':'iso','interval':5,'params':{},'auth_type':'none','auth_name':'','enabled':True,'sectors':['cn_rates'],'fresh_days':5}
        with store.session() as db:
            db.execute("INSERT INTO obs(series,period,value,url,seen,source) VALUES(?,?,?,?,?,?)",('custom_test',dt.datetime.now(store.UTC).date().isoformat(),1.2,config['url'],store.now(),'Rates probe'))
            runtime.write(db, {**runtime.read(db),'custom_sources':[config]})
            def model_response(*args,**kwargs):
                body=json.loads(kwargs['json']['messages'][1]['content'])
                sectors=[{'id':item['id'],'thesis':'Observed.','counter':'Monitor.','action':'Wait.','refs':[int(i) for i in item['data']], 'event_refs':[]} for item in body['sectors']]
                response=Mock(ok=True,is_redirect=False); response.json.return_value={'choices':[{'message':{'content':json.dumps({'market_summary':'Await confirmation.','sectors':sectors,'news_summary':'No material news.','news_refs':[]})}}]}; return response
            with patch.object(engine.requests,'post',side_effect=model_response) as request:
                for lang,sector_id in [('zh','cn_rates'),('en','cny')]:
                    snap=engine.snapshot(db,lang)
                    self.assertEqual(next(x for x in snap['sectors'] if x['id']==sector_id)['evidence']['custom_test']['value'],1.2)
                    engine.model_call(snap)
                    self.assertTrue(any(x['series']=='custom_test' and x['value']==1.2 for x in json.loads(request.call_args.kwargs['json']['messages'][1]['content'])['sectors'] if x['id']==sector_id for x in x['data'].values()))

    def test_builtin_catalog_has_no_missing_endpoint_or_unknown_series(self):
        from api.source_inventory import SOURCES, inventory
        from api.catalog import registry
        from api.worker import tasks
        cfg=runtime.read()
        known=registry(config=cfg)
        gaps=[(task.key,series) for task in tasks(cfg) for series in inventory(task.key,cfg).series if series not in known]
        self.assertFalse(gaps,gaps)
        self.assertTrue(all(source.addresses() for source in SOURCES.values()))

    def test_catalog_candidates_keep_verified_and_unavailable_status(self):
        verified = source_audit.CATALOGS[0]
        with patch.object(source_audit, 'public_get', return_value=b'2026-12-01,1.2'):
            candidate = source_audit.catalog_candidate(verified)
        self.assertEqual(candidate['status'], 'verified')
        unavailable = source_audit.CATALOGS[1]
        with patch.object(source_audit, 'public_get', side_effect=ValueError('HTTP 403')):
            candidate = source_audit.catalog_candidate(unavailable)
        self.assertEqual(candidate['status'], 'unavailable')
        self.assertEqual(candidate['detail'], 'HTTP 403')
    def test_custom_obs_expiration_follows_admin_fresh_days(self):
        from api.catalog import registry
        with store.session() as db:
            definition=registry(db,{'custom_sources':[{'key':'custom_test','name':'Test','group':'美国股市','unit':'点','freq':'日线','fresh_days':2}]})['custom_test']
            item={'period':(dt.datetime.now(store.UTC).date()-dt.timedelta(days=4)).isoformat()}
            self.assertFalse(source_failover.fresh(definition,item))

if __name__=='__main__': unittest.main()
