import datetime as dt
import os
import tempfile
import unittest
from unittest.mock import patch
from api import feeds, store, runtime
from api.catalog import registry, INDEX_QUOTES
from api.engine import SECTORS

class InstrumentsTest(unittest.TestCase):
    def test_current_catalog_and_analysis_have_no_etf_proxies(self):
        definitions=registry(config={})
        self.assertFalse(any('ETF' in s.name or '净值' in s.name for s in definitions.values()))
        for sector in SECTORS:
            for key in (*sector.primary,*sector.watched):self.assertIn(key,definitions)
        self.assertEqual(definitions['nqintel'].group,'美国股市')
        self.assertEqual(definitions['nqrobo'].group,'美国股市')
        us_equities=[key for key,series in definitions.items() if series.group=='美国股市']
        self.assertEqual(us_equities[us_equities.index('sox')+1:us_equities.index('sox')+3],['nqintel','nqrobo'])
        self.assertTrue({'nqintel','nqrobo'}<=set(next(s for s in SECTORS if s.key=='chips').watched))
        self.assertEqual(definitions['au_main'].unit,'元/克')
        self.assertEqual(next(s for s in SECTORS if s.key=='gold').primary,('au_main',))

    def test_saved_tickers_migrate_without_mixing_histories(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'FINBOARD_DB':folder+'/board.sqlite'}):
            store.init()
            with store.session() as db:
                runtime.write(db,{'tickers':['spy_nav','SPY','gold','jp']})
                store.put(db,'gold','2026-11-27',8,'https://example.com/etf')
                self.assertEqual(runtime.read(db)['tickers'],['sp500','au_main','nikkei225'])
                self.assertEqual(store.history(db,'au_main'),[])

    def test_index_identity_timezone_and_missing_closes(self):
        stamps=[int(dt.datetime(2026,7,1,tzinfo=dt.timezone.utc).timestamp())+86400*i for i in range(62)]
        result={'meta':{'symbol':'^N225','instrumentType':'INDEX','exchangeTimezoneName':'Asia/Tokyo'},'timestamp':stamps,'indicators':{'quote':[{'close':[None]+[40000+i for i in range(61)]}]}}
        with patch.object(feeds,'get') as get:
            get.return_value.json.return_value={'chart':{'result':[result]}}
            rows,_=feeds.market_index('nikkei225')
            self.assertEqual(len(rows),61)
            self.assertEqual(rows[0][0],'nikkei225')
            result['meta']['instrumentType']='ETF'
            with self.assertRaises(ValueError):feeds.market_index('nikkei225')

    def test_gold_selects_traded_contract_by_numeric_volume_and_uses_close(self):
        with tempfile.TemporaryDirectory() as folder,patch.dict(os.environ,{'FINBOARD_DB':folder+'/board.sqlite'}):
            store.init()
            with patch.object(feeds,'get') as get:
                get.return_value.json.return_value={'o_curinstrument':[
                    {'PRODUCTID':'au_f','DELIVERYMONTH':'小计','CLOSEPRICE':999,'VOLUME':999999},
                    {'PRODUCTID':'au_f','DELIVERYMONTH':'2612','CLOSEPRICE':980,'SETTLEMENTPRICE':970,'VOLUME':'900'},
                    {'PRODUCTID':'au_f','DELIVERYMONTH':'2702','CLOSEPRICE':985,'SETTLEMENTPRICE':975,'VOLUME':'1000'},
                    {'PRODUCTID':'ag_f','DELIVERYMONTH':'2702','CLOSEPRICE':20000,'VOLUME':99999}]}
                rows,_=feeds.shfe_gold()
                self.assertGreaterEqual(len(rows),61)
                self.assertTrue(all(r[0]=='au_main' and r[2]==985 and r[3].endswith('#au2702') for r in rows))
