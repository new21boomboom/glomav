import contextlib, datetime as dt, hashlib, json, math, os, sqlite3
from pathlib import Path
from urllib.parse import urlparse
from .catalog import SERIES

UTC=dt.timezone.utc

def now():
    return dt.datetime.now(UTC).isoformat(timespec='seconds')

def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',',':'), allow_nan=False)

def digest(obj):
    return hashlib.sha256(dumps(obj).encode()).hexdigest()

def connect():
    path=Path(os.getenv('FINBOARD_DB','/var/lib/finboard/board.sqlite'))
    path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=20)
    db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    return db

@contextlib.contextmanager
def session():
    with contextlib.closing(connect()) as db, db:
        yield db

def init():
    with session() as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS obs(id INTEGER PRIMARY KEY, series TEXT, period TEXT, value REAL, amount REAL, published TEXT, seen TEXT, url TEXT);
        CREATE INDEX IF NOT EXISTS obs_time ON obs(series,period,id DESC);
        CREATE TABLE IF NOT EXISTS quotes(series TEXT PRIMARY KEY, value REAL NOT NULL, previous_close REAL,
          stamp TEXT NOT NULL, session_date TEXT NOT NULL, source TEXT NOT NULL, url TEXT NOT NULL, seen TEXT NOT NULL, amount REAL);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, fingerprint TEXT UNIQUE, title TEXT, stamp TEXT, source TEXT, url TEXT, kind TEXT, topic TEXT, seen TEXT);
        CREATE INDEX IF NOT EXISTS events_stamp ON events(stamp);
        CREATE TABLE IF NOT EXISTS jobs(name TEXT PRIMARY KEY, checked TEXT, success TEXT, error TEXT, failures INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS config(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS cpi_unavailable(series TEXT PRIMARY KEY, period TEXT NOT NULL, baseline TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS polymarket_cache(feed TEXT PRIMARY KEY, stamp TEXT NOT NULL, items TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS polymarket_titles(title TEXT PRIMARY KEY, title_zh TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS source_audits(id INTEGER PRIMARY KEY, started TEXT NOT NULL, finished TEXT, status TEXT NOT NULL, result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS source_failovers(target TEXT PRIMARY KEY,state TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS source_switches(id INTEGER PRIMARY KEY,target TEXT NOT NULL,stamp TEXT NOT NULL,action TEXT NOT NULL,reason TEXT,provider TEXT,period TEXT);
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, stamp TEXT, mode TEXT, signature TEXT, snapshot TEXT, narrative TEXT, lang TEXT NOT NULL DEFAULT 'zh');
        CREATE TABLE IF NOT EXISTS report_translations(report INTEGER PRIMARY KEY, narrative_en TEXT NOT NULL, forecast_en TEXT NOT NULL DEFAULT '[]', FOREIGN KEY(report) REFERENCES reports(id) ON DELETE CASCADE);
        CREATE TABLE IF NOT EXISTS checks(id INTEGER PRIMARY KEY, stamp TEXT, status TEXT, report INTEGER, detail TEXT, lang TEXT NOT NULL DEFAULT 'zh');
        CREATE TABLE IF NOT EXISTS outcomes(report INTEGER, sector TEXT, horizon TEXT, realised REAL, hit INTEGER, endperiod TEXT, PRIMARY KEY(report,sector,horizon));
        CREATE TABLE IF NOT EXISTS research_pages(event INTEGER PRIMARY KEY, checked TEXT NOT NULL, excerpt TEXT NOT NULL, FOREIGN KEY(event) REFERENCES events(id));
        CREATE TABLE IF NOT EXISTS ai_forecasts(report INTEGER NOT NULL, sector TEXT NOT NULL, title TEXT NOT NULL, horizon TEXT NOT NULL,
          series TEXT NOT NULL, period TEXT NOT NULL, start REAL NOT NULL, basis TEXT NOT NULL, baseline INTEGER NOT NULL,
          p TEXT NOT NULL, invalidation TEXT NOT NULL, realised INTEGER, endperiod TEXT, end_value REAL, brier REAL,
          lang TEXT NOT NULL DEFAULT 'zh', PRIMARY KEY(lang,sector,horizon,series,period), FOREIGN KEY(report) REFERENCES reports(id));
        CREATE INDEX IF NOT EXISTS ai_forecast_report ON ai_forecasts(report);
        CREATE INDEX IF NOT EXISTS ai_forecast_pending ON ai_forecasts(series,period) WHERE realised IS NULL;
        ''')
        job_columns={row['name'] for row in db.execute('PRAGMA table_info(jobs)')}
        if 'model_usage' not in job_columns:
            db.execute('ALTER TABLE jobs ADD COLUMN model_usage TEXT')
        if 'provider' not in job_columns:
            db.execute('ALTER TABLE jobs ADD COLUMN provider TEXT')
        if 'source' not in {row['name'] for row in db.execute('PRAGMA table_info(obs)')}:
            db.execute('ALTER TABLE obs ADD COLUMN source TEXT')
        quote_columns={row['name'] for row in db.execute('PRAGMA table_info(quotes)')}
        if 'amount' not in quote_columns: db.execute('ALTER TABLE quotes ADD COLUMN amount REAL')
        event_columns={row['name'] for row in db.execute('PRAGMA table_info(events)')}
        if 'title_en' not in event_columns:
            db.execute('ALTER TABLE events ADD COLUMN title_en TEXT')
        translation_columns={row['name'] for row in db.execute('PRAGMA table_info(report_translations)')}
        if 'forecast_en' not in translation_columns:
            db.execute("ALTER TABLE report_translations ADD COLUMN forecast_en TEXT NOT NULL DEFAULT '[]'")
        if 'title_zh' not in event_columns:
            db.execute('ALTER TABLE events ADD COLUMN title_zh TEXT')
        for name in ('period_label','previous','forecast','actual','unit','forecast_seen'):
            if name not in event_columns:
                db.execute(f'ALTER TABLE events ADD COLUMN {name} TEXT')
        check_columns={row['name'] for row in db.execute('PRAGMA table_info(checks)')}
        if 'model_usage' not in check_columns:
            db.execute('ALTER TABLE checks ADD COLUMN model_usage TEXT')
        db.execute('CREATE INDEX IF NOT EXISTS events_title ON events(title)')
        if 'detail' not in check_columns:
            db.execute('ALTER TABLE checks ADD COLUMN detail TEXT')
        report_columns={row['name'] for row in db.execute('PRAGMA table_info(reports)')}
        if 'lang' not in report_columns: db.execute("ALTER TABLE reports ADD COLUMN lang TEXT NOT NULL DEFAULT 'zh'")
        if 'lang' not in check_columns: db.execute("ALTER TABLE checks ADD COLUMN lang TEXT NOT NULL DEFAULT 'zh'")
        forecast_columns={row['name'] for row in db.execute('PRAGMA table_info(ai_forecasts)')}
        if 'lang' not in forecast_columns:
            db.execute('ALTER TABLE ai_forecasts RENAME TO ai_forecasts_legacy')
            db.execute('''CREATE TABLE ai_forecasts(report INTEGER NOT NULL, sector TEXT NOT NULL, title TEXT NOT NULL, horizon TEXT NOT NULL,
              series TEXT NOT NULL, period TEXT NOT NULL, start REAL NOT NULL, basis TEXT NOT NULL, baseline INTEGER NOT NULL,
              p TEXT NOT NULL, invalidation TEXT NOT NULL, realised INTEGER, endperiod TEXT, end_value REAL, brier REAL,
              lang TEXT NOT NULL DEFAULT 'zh', PRIMARY KEY(lang,sector,horizon,series,period), FOREIGN KEY(report) REFERENCES reports(id))''')
            db.execute('''INSERT INTO ai_forecasts(report,sector,title,horizon,series,period,start,basis,baseline,p,invalidation,realised,endperiod,end_value,brier,lang)
              SELECT report,sector,title,horizon,series,period,start,basis,baseline,p,invalidation,realised,endperiod,end_value,brier,'zh' FROM ai_forecasts_legacy''')
            db.execute('DROP TABLE ai_forecasts_legacy')
        db.execute('CREATE INDEX IF NOT EXISTS ai_forecast_report ON ai_forecasts(report)')
        db.execute('CREATE INDEX IF NOT EXISTS ai_forecast_pending ON ai_forecasts(series,period) WHERE realised IS NULL')

def put(db,series,period,value,url,amount=None,published=None,*,allowed=None,source=None):
    value=float(value)
    from .catalog import registry
    if (series not in (allowed if allowed is not None else SERIES) and series not in registry(db)) or not math.isfinite(value) or urlparse(url).scheme not in ('http','https'): raise ValueError('invalid observation')
    prev=db.execute('SELECT value,amount,published,source,id FROM obs WHERE series=? AND period=? ORDER BY id DESC LIMIT 1',(series,period)).fetchone()
    if prev and tuple(prev)[:4]==(value,amount,published,source): return prev['id']
    return db.execute('INSERT INTO obs(series,period,value,amount,published,seen,url,source) VALUES(?,?,?,?,?,?,?,?)',(series,period,value,amount,published,now(),url,source)).lastrowid

def put_quote(db, series, value, previous_close, stamp, session_date, source, url, amount=None):
    db.execute("""INSERT INTO quotes(series,value,previous_close,stamp,session_date,source,url,seen,amount) VALUES(?,?,?,?,?,?,?,?,?)
        ON CONFLICT(series) DO UPDATE SET value=excluded.value,previous_close=excluded.previous_close,
        stamp=excluded.stamp,session_date=excluded.session_date,source=excluded.source,url=excluded.url,
        seen=excluded.seen,amount=excluded.amount
        WHERE excluded.stamp>=quotes.stamp""", (series,value,previous_close,stamp,session_date,source,url,now(),amount))


def history(db,series,n=90,after=None):
    from .catalog import DAILY_WITH_LEGACY_SNAPSHOTS

    clause='AND period>?' if after else ''
    if series in DAILY_WITH_LEGACY_SNAPSHOTS:
        # Keep older quote rows addressable by report evidence IDs, outside daily charts.
        clause += ' AND length(period)=10'
    args=[series]+([after] if after else [])+[n]
    order='ASC' if after else 'DESC'
    rows=db.execute(f'SELECT * FROM obs WHERE id IN (SELECT max(id) FROM obs WHERE series=? {clause} GROUP BY period ORDER BY period {order} LIMIT ?) ORDER BY period',args)
    return [dict(r) for r in rows]

def setting(db,key,default):
    r=db.execute('SELECT value FROM config WHERE key=?',(key,)).fetchone()
    return r[0] if r else default

def set_setting(db,key,value):
    db.execute('INSERT OR REPLACE INTO config VALUES(?,?)',(key,str(value)))
