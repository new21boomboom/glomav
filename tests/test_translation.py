import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from api import store, translation, web
from api.worker import translate_content


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'FINBOARD_DB':os.path.join(self.temp.name,'board.sqlite')})
        self.env.start();store.init()

    def tearDown(self):
        self.env.stop();self.temp.cleanup()

    def test_translation_migration_and_saved_outputs(self):
        with store.session() as db:
            db.execute("INSERT INTO reports(id,stamp,mode,signature,snapshot,narrative) VALUES(1,'2026-11-29T00:00:00+00:00','ai','x','{}',?)",(store.dumps({'market_summary':'市场偏强','us':{'thesis':'美股走强'}}),))
            db.execute("INSERT INTO ai_forecasts(report,sector,title,horizon,series,period,start,basis,baseline,p,invalidation) VALUES(1,'us','美股走势','short','sp500','2026-11',5000,'price',0,'[20,30,50]','跌破5000')")
            db.execute("INSERT INTO events(id,fingerprint,title,stamp,source,url,kind,seen) VALUES(2,'event','Stocks rise','2026-11-29','Wire','https://example.com','media','2026-11-29')")
        result={'reports':[{'id':1,'narrative':{'market_summary':'Markets are firm','us':{'thesis':'U.S. equities are strengthening'}},'forecasts':[{'title':'U.S. equity outlook','invalidation':'Below 5,000'}]}],
                'events':[{'id':2,'title':'Stocks advance'}]}
        with patch('api.translation.call',return_value=result):
            self.assertEqual(translation.run(),2)
        with store.session() as db:
            self.assertEqual(json.loads(db.execute('SELECT narrative_en FROM report_translations WHERE report=1').fetchone()[0]),result['reports'][0]['narrative'])
            self.assertEqual(json.loads(db.execute('SELECT forecast_en FROM report_translations WHERE report=1').fetchone()[0]),result['reports'][0]['forecasts'])
            self.assertEqual(db.execute('SELECT title_en FROM events WHERE id=2').fetchone()[0],'Stocks advance')
            self.assertEqual(translation.run(),0)

    def test_archived_snapshot_does_not_use_translation_from_reused_event_id(self):
        with store.session() as db:
            db.execute("INSERT INTO events(id,fingerprint,title,stamp,source,url,kind,seen,title_en) VALUES(2,'new','New story','2026-11-30','Wire','https://example.com/new','media','2026-11-30','New translation')")
            snapshot={'events':[{'id':2,'title':'Old story','stamp':'2026-11-20','source':'Wire','url':'https://example.com/old'}]}
            web.translated_snapshot(db,snapshot,'en')
        self.assertNotIn('title_en',snapshot['events'][0])

    def test_translation_response_must_cover_requested_ids(self):
        with store.session() as db:
            db.execute("INSERT INTO reports(id,stamp,mode,signature,snapshot,narrative) VALUES(1,'2026-11-29','ai','x','{}','{}')")
        with patch('api.translation.call',return_value={'reports':[],'events':[]}):
            with self.assertRaisesRegex(ValueError,'IDs do not match'):
                translation.run()

    def test_worker_does_not_translate_existing_reports(self):
        with patch('api.translation.run',side_effect=[24,1]) as run:
            translate_content()
        run.assert_not_called()

    def test_schema_migration_keeps_legacy_reports_in_chinese(self):
        path=os.path.join(self.temp.name,'legacy.sqlite')
        db=sqlite3.connect(path)
        db.executescript('''
          CREATE TABLE reports(id INTEGER PRIMARY KEY,stamp TEXT,mode TEXT,signature TEXT,snapshot TEXT,narrative TEXT);
          INSERT INTO reports VALUES(1,'2026-11-28','ai','sig','{}','{}');
          CREATE TABLE checks(id INTEGER PRIMARY KEY,stamp TEXT,status TEXT,report INTEGER,detail TEXT);
          CREATE TABLE ai_forecasts(report INTEGER NOT NULL,sector TEXT NOT NULL,title TEXT NOT NULL,horizon TEXT NOT NULL,
            series TEXT NOT NULL,period TEXT NOT NULL,start REAL NOT NULL,basis TEXT NOT NULL,baseline INTEGER NOT NULL,
            p TEXT NOT NULL,invalidation TEXT NOT NULL,realised INTEGER,endperiod TEXT,end_value REAL,brier REAL,
            PRIMARY KEY(sector,horizon,series,period));
          INSERT INTO ai_forecasts VALUES(1,'us','US equities','short','sp500','2026-11',5000,'price',0,'[20,30,50]','Below 5000',NULL,NULL,NULL,NULL);
        ''');db.close()
        with patch.dict(os.environ,{'FINBOARD_DB':path}):
            store.init()
            with store.session() as migrated:
                self.assertEqual(migrated.execute('SELECT lang FROM reports WHERE id=1').fetchone()[0],'zh')
                self.assertEqual(migrated.execute('SELECT lang FROM ai_forecasts WHERE report=1').fetchone()[0],'zh')
                self.assertEqual(migrated.execute('PRAGMA foreign_key_check').fetchall(),[])


if __name__=='__main__':
    unittest.main()
