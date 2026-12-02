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
        self.assertEqual(next(s for s in SECTORS if s.key=='gold').primary,('xauusd',))
        self.assertEqual(next(s for s in SECTORS if s.key=='silver').primary,('xagusd',))

    def test_new_markets_extend_layout_and_hong_kong_is_china_evidence(self):
        from api.catalog import EMERGING_MARKET_REFERENCES, default_market_cards
        from api.engine import snapshot
        from api.worker import tasks
        from api.source_inventory import inventory

        self.assertTrue(set(EMERGING_MARKET_REFERENCES) <= set(default_market_cards(registry(config={}))['全球股市']))
        for key in EMERGING_MARKET_REFERENCES:
            for task_key in ('index_'+key, 'quote_'+key):
                self.assertIn(task_key, {task.key for task in tasks({})})
                self.assertEqual(inventory(task_key, {}).series, (key,))
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'FINBOARD_DB':folder+'/board.sqlite'}):
            store.init()
            when = dt.datetime(2026, 12, 2, 4, 25, tzinfo=store.UTC)
            with store.session() as db:
                runtime.write(db, {'market_cards':{'全球股市':['kospi']}})
                runtime.ensure_emerging_market_cards(db)
                self.assertEqual(runtime.read(db)['market_cards']['全球股市'], ['kospi', *EMERGING_MARKET_REFERENCES])
                for key in (*EMERGING_MARKET_REFERENCES, 'hsi_daily', 'hstech'):
                    store.put(db, key, '2026-12-01', 100, 'https://example.com/index')
                for lang in ('zh', 'en'):
                    snap = snapshot(db, lang, when=when)
                    sectors = {s['id']:s for s in snap['sectors']}
                    self.assertFalse({'hk', *EMERGING_MARKET_REFERENCES} & sectors.keys())
                    self.assertEqual(sectors['cn']['primary'], 'csi300')
                    self.assertTrue({'hsi_daily', 'hstech'} <= sectors['cn']['evidence'].keys())
                    self.assertEqual(set(snap['market_references']), set(EMERGING_MARKET_REFERENCES))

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
        for key, symbol, zone in [('szse','399001.SZ','Asia/Shanghai'),('nikkei225','^N225','Asia/Tokyo'),('kospi','^KS11','Asia/Seoul')]:
            with self.subTest(index=key), patch.object(feeds,'get') as get:
                result={'meta':{'symbol':symbol,'instrumentType':'INDEX','exchangeTimezoneName':zone},'timestamp':stamps,'indicators':{'quote':[{'close':[None]+[40000+i for i in range(61)]}]}}
                get.return_value.json.return_value={'chart':{'result':[result]}}
                rows,_=feeds.market_index(key)
                self.assertEqual(len(rows),61)
                self.assertEqual(rows[0][:3],(key,'2026-07-02',40000.0))
                self.assertTrue(rows[0][3].startswith('https://query1.finance.yahoo.com/'))
                result['meta']['instrumentType']='ETF'
                with self.assertRaises(ValueError):feeds.market_index(key)
                result['meta']['instrumentType']='INDEX'
                result['timestamp']=stamps[:1]
                result['indicators']['quote'][0]['close']=[40000]
                with self.assertRaisesRegex(ValueError,'history incomplete'):feeds.market_index(key)

    def test_latest_quotes_validate_instruments_and_preserve_upstream_time(self):
        stamp=dt.datetime.now(dt.timezone.utc).replace(microsecond=0)-dt.timedelta(minutes=2)
        meta={'symbol':'399001.SZ','instrumentType':'INDEX','regularMarketPrice':12000,
              'regularMarketTime':int(stamp.timestamp()),'exchangeTimezoneName':'Asia/Shanghai','previousClose':11800}
        with patch.object(feeds,'yahoo_chart',return_value={'meta':meta}) as yahoo:
            row=feeds.yahoo_quote('szse')
            yahoo.assert_called_once_with('399001.SZ','1d','1m')
            self.assertEqual(row[:4],('szse',12000,11800,stamp.isoformat()))
            meta['instrumentType']='ETF'
            with self.assertRaisesRegex(ValueError,'instrument'):
                feeds.yahoo_quote('szse')
        with patch.object(feeds,'get') as get:
            local = stamp.astimezone(feeds.CN)
            text = f'var hq_str_hf_XAG="44,43.717,44,44.45,44.97,43.61,{local:%H:%M:%S},43.72,43.76,0,0,0,{local:%Y-%m-%d},伦敦银（现货白银）";'
            get.return_value.content = text.encode('gb18030')
            row=feeds.spot_metal_quote('xagusd')
            self.assertEqual(row[:4],('xagusd',44,43.717,stamp.isoformat()))
            with self.assertRaisesRegex(ValueError,'Missing Sina quote'):
                feeds.spot_metal_quote('xauusd')
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{'FINBOARD_DB':folder+'/board.sqlite'}):
            store.init()
            with store.session() as db:
                store.put_quote(db,*row)
                older=(stamp-dt.timedelta(minutes=5)).isoformat()
                store.put_quote(db,row[0],41,None,older,*row[4:])
                self.assertEqual(db.execute('SELECT value,stamp FROM quotes').fetchone()[:],(44,stamp.isoformat()))
                self.assertEqual(store.history(db,'xagusd'),[])

    def test_mainland_index_quote_preserves_turnover_for_live_trend_confirmation(self):
        fields=['']*32
        fields[0]='沪深300'; fields[2]='4063.064'; fields[3]='4114.3166'
        fields[9]='703119399465'; fields[30]='2026-11-30'; fields[31]='15:35:39'
        with patch.object(feeds,'sina_quote_fields',return_value=fields):
            row=feeds.sina_index_quote('csi300')
        self.assertEqual(row[0],'csi300')
        self.assertEqual(row[-1],703119399465.0)

    def test_asian_quotes_use_source_trade_time_and_iso_session_date(self):
        stamp = dt.datetime(2026, 11, 30, 5, 20, tzinfo=dt.timezone.utc)
        with patch.object(feeds, 'get') as get, patch.object(feeds, 'quote_stamp', side_effect=lambda t: t.astimezone(dt.timezone.utc).isoformat()):
            get.return_value.json.return_value = {
                'itemCode': 'KOSPI', 'stockExchangeType': {'zoneId': 'Asia/Seoul'},
                'closePrice': '5,150.37', 'compareToPreviousClosePrice': '234.69',
                'localTradedAt': '2026-11-30T14:20:00+09:00',
            }
            row = feeds.kospi_quote()
            self.assertEqual(row[:2], ('kospi', 5150.37))
            self.assertAlmostEqual(row[2], 4915.68)
            self.assertEqual(row[3:5], (stamp.isoformat(), '2026-11-30'))
            item = {'ch': 't00.tw', 'n': '發行量加權股價指數', 'd': '20261130',
                    'z': '40933.34', 'y': '39308.08', 'tlong': str(int(stamp.timestamp() * 1000))}
            get.return_value.json.return_value = {'rtcode': '0000', 'msgArray': [item]}
            self.assertEqual(feeds.taiwan_quote()[:5], ('taiwan', 40933.34, 39308.08, stamp.isoformat(), '2026-11-30'))
            item['d'] = '20261129'
            with self.assertRaisesRegex(ValueError, 'date mismatch'):
                feeds.taiwan_quote()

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
