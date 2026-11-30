import datetime as dt
import json
import os
from dataclasses import asdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import store, runtime, news, forecast
from .admin import router as admin_router, init as admin_init
from .catalog import SERIES, registry
from .engine import RULE_VERSION, merge_calendar_events, model_enabled, recent_events, snapshot, market_changes
from .timing import clock, fresh

ROOT = Path(__file__).resolve().parents[1] / 'static'
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/assets', StaticFiles(directory=ROOT), name='assets')
app.include_router(admin_router)

def viewer_timezone(value: str | None):
    if not value:
        return dt.timezone.utc
    try:
        return ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, 'tz must be a valid IANA timezone')

@app.on_event('startup')
def initialize():
    store.init()
    admin_init()


@app.get('/')
def home():
    return FileResponse(ROOT / 'index.html', headers={'Cache-Control': 'no-cache'})


@app.middleware('http')
async def api_headers(request, call_next):
    response = await call_next(request)
    if request.url.path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-store'
    return response


def report_payload(row, db=None, lang='zh'):
    if not row:
        return None
    narrative=json.loads(row['narrative'])
    if 'news_summary' in narrative:
        summary,directions=news.summary_display(narrative)
        narrative['news_summary']=summary
        if 'news_summary_directions' in narrative:narrative['news_summary_directions']=directions
    return {'id': row['id'], 'stamp': row['stamp'], 'mode': row['mode'],
            'snapshot': json.loads(row['snapshot']), 'narrative': narrative}


def translated_snapshot(db, snap, lang='zh'):
    events=snap.get('events',[])
    ids=[int(event['id']) for event in events if event.get('id') is not None]
    if ids:
        marks=','.join('?' for _ in ids)
        field='title_en' if lang=='en' else 'title_zh'
        current={row['id']:row for row in db.execute(f'SELECT id,title,stamp,source,url,{field} FROM events WHERE id IN ({marks})',ids)}
        for event in events:
            row=current.get(event.get('id'))
            # Event IDs may be reused after retention deletes the highest row ID.
            # Match immutable identity fields before applying a current translation to an archived snapshot.
            if (row and row[field] and row['title']==event.get('title') and row['stamp']==event.get('stamp')
                    and row['source']==event.get('source') and row['url']==event.get('url')):
                event[field]=row[field]
    return snap


def translated_forecasts(db, report_id, lang):
    items=forecast.detail(db,report_id)
    if lang=='en':
        labels={'us':'US Equities','chips':'US Semiconductors','cn':'China Equities','hk':'Hong Kong Equities','eu':'European Equities','jp':'Japan Equities','tw':'Taiwan Equities','kr':'South Korea Equities','rates':'US Rates','cny':'Chinese Yuan','gold':'Gold','silver':'Silver','oil':'Oil','crypto':'Crypto'}
        for item in items:item['title']=labels.get(item['sector'],item['title'])
    return items


def market_quotes(db):
    quotes = {row['series']:dict(row) for row in db.execute('SELECT * FROM quotes')}
    for key in ('btc','eth'):
        bars = store.history(db,key+'_5m',1)
        if not bars:
            continue
        bar=bars[-1]
        baseline=store.history(db,key,3)
        previous=next((r['value'] for r in reversed(baseline) if r['period']<bar['period'][:10]),None)
        quotes[key]={'series':key,'value':bar['value'],'previous_close':previous,'stamp':bar['period'],
                     'session_date':bar['period'][:10],'source':'Kraken','url':bar['url'],'seen':bar['seen']}
    return quotes


@app.get('/api/overview')
def overview(lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None):
    local_zone=viewer_timezone(tz)
    with store.session() as db:
        db.execute('BEGIN')
        reports = db.execute('SELECT * FROM reports WHERE lang=? ORDER BY id DESC LIMIT 2',(lang,)).fetchall()
        check = db.execute('SELECT * FROM checks WHERE lang=? ORDER BY id DESC LIMIT 1',(lang,)).fetchone()
        snap = snapshot(db,lang)
        tickers = []
        quotes = market_quotes(db)
        config=runtime.read(db); definitions=registry(db,config)
        ticker_keys=config.get('tickers',runtime.DEFAULT_TICKERS)
        for key in ticker_keys:
            if key not in definitions:continue
            rows = store.history(db, key, 20)
            tickers.append({'key': key, **asdict(definitions[key]), 'points': rows, 'quote': quotes.get(key),
                            'fresh':fresh(definitions[key],rows[-1]) if rows else False,
                            'clock':clock(definitions[key].market)})
        events = recent_events(db,timezone=local_zone)
        today = dt.datetime.now(local_zone).date()
        calendar_end = (today + dt.timedelta(days=7)).isoformat()
        calendar = merge_calendar_events([event for event in recent_events(db, 600, 7, local_zone)
                    if event['kind'] == 'calendar'
                    and today.isoformat() <= event['stamp'][:10] <= calendar_end])
        previous_ai = db.execute("SELECT * FROM reports WHERE mode='ai' AND lang=? ORDER BY id DESC LIMIT 1",(lang,)).fetchone()
        payloads=[report_payload(row,db,lang) for row in reports]
        for payload in payloads:
            if payload:translated_snapshot(db,payload['snapshot'],lang)
        ai_payload=report_payload(previous_ai,db,lang) if previous_ai else None
        if ai_payload:
            translated_snapshot(db,ai_payload['snapshot'],lang)
            ai_payload['ai_forecasts']=translated_forecasts(db,ai_payload['id'],lang)
        compare={}
        for key in ('sp500','vix','hy_oas','real10','dxy'):
            if key not in definitions:continue
            rows=store.history(db,key,2);series=definitions[key]
            compare[key]={'key':key,**asdict(series),'points':rows,'quote':quotes.get(key),'clock':clock(series.market),
                          'fresh':fresh(series,rows[-1]) if rows else False}
        if lang=='en':
            translated_snapshot(db,{'events':events},lang)
            translated_snapshot(db,{'events':calendar},lang)
        return {'snapshot': snap, 'latest': payloads[0] if payloads else None,
                'previous': payloads[1] if len(payloads)>1 else None,
                'last_ai': ai_payload,
                'tickers': tickers, 'settings': {'ai': model_enabled()}, 'cross_market':compare,
                'changes':market_changes(db,ticker_keys),
                'check': dict(check) if check else None, 'events': events,
                'calendar': calendar[:12], 'server_time': store.now() }


@app.get('/api/market')
def market(lang: str = Query(default='zh', pattern='^(zh|en)$')):
    result = []
    with store.session() as db:
        quotes = market_quotes(db)
        for key, series in registry(db).items():
            points = store.history(db, key, 60)
            if series.source == 'Alpaca IEX' and not points and not runtime.secret('alpaca_key'):
                continue
            result.append({'key': key, **asdict(series), 'points': points, 'quote': quotes.get(key),
                           'fresh': fresh(series, points[-1]) if points else False,
                           'clock': clock(series.market)})
    return {'series': result}


@app.get('/api/events')
def events(lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None):
    local_zone=viewer_timezone(tz)
    with store.session() as db:
        items = recent_events(db, 600, 7, local_zone)
        if lang=='en':items=news.limit_chinese_media(items)
        translated_snapshot(db, {'events': items},lang)
        calendar=merge_calendar_events([item for item in items if item['kind']=='calendar'])
        items=[item for item in items if item['kind']!='calendar']+calendar
        daily_summary=news.summary_view(db,lang=lang,timezone=local_zone)
        translated_snapshot(db,daily_summary,lang)
    end = dt.datetime.now(local_zone).date() + dt.timedelta(days=7)
    return {'items': items, 'calendar_max': end.isoformat(),'daily_summary':daily_summary}


@app.get('/api/reports')
def reports(date: str | None = None, before_id: int | None = Query(default=None, ge=1), limit: int = Query(default=10, ge=1, le=100), lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None):
    where=[]
    args=[]
    if date:
        try:
            day=dt.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(422, 'date must be YYYY-MM-DD')
        local_zone=viewer_timezone(tz)
        start=dt.datetime.combine(day,dt.time.min,local_zone).astimezone(dt.timezone.utc).isoformat(timespec='seconds')
        end=dt.datetime.combine(day+dt.timedelta(days=1),dt.time.min,local_zone).astimezone(dt.timezone.utc).isoformat(timespec='seconds')
        where.append('stamp>=? AND stamp<?');args.extend([start,end])
    where.append('lang=?');args.append(lang)
    if before_id is not None:
        where.append('id<?');args.append(before_id)
    clause=(' WHERE '+' AND '.join(where)) if where else ''
    with store.session() as db:
        rows = db.execute(f'SELECT id,stamp,mode,snapshot FROM reports{clause} ORDER BY id DESC LIMIT ?',(*args,limit+1)).fetchall()
        has_more=len(rows)>limit
        rows=rows[:limit]
        history = []
        for row in rows:
            snap = json.loads(row['snapshot'])
            history.append({'id': row['id'], 'stamp': row['stamp'], 'mode': row['mode'],
                            'version': snap['version']})
        metrics = [dict(r) for r in db.execute('SELECT o.horizon,count(*) AS samples,sum(o.hit) AS correct FROM outcomes o JOIN reports r ON r.id=o.report WHERE r.lang=? GROUP BY o.horizon',(lang,))]
        ai_metrics = forecast.metrics(db,lang)
        latest_ai = db.execute("SELECT * FROM reports WHERE mode='ai' AND lang=? ORDER BY id DESC LIMIT 1",(lang,)).fetchone()
        ai_payload=report_payload(latest_ai,db,lang)
        if ai_payload:
            translated_snapshot(db,ai_payload['snapshot'],lang)
            ai_payload['ai_forecasts']=translated_forecasts(db,ai_payload['id'],lang)
    return {'history': history, 'metrics': metrics, 'ai_metrics': ai_metrics, 'version': RULE_VERSION, 'has_more': has_more,
            'next_before_id': history[-1]['id'] if has_more and history else None,
            'latest_ai':ai_payload}


@app.get('/api/reports/{report_id}')
def report(report_id: int, lang: str = Query(default='zh', pattern='^(zh|en)$')):
    with store.session() as db:
        row = db.execute('SELECT * FROM reports WHERE id=? AND lang=?', (report_id,lang)).fetchone()
        if not row:
            raise HTTPException(404)
        payload=report_payload(row,db,lang)
        translated_snapshot(db,payload['snapshot'],lang)
        payload['ai_forecasts']=translated_forecasts(db, report_id,lang)
        return {**payload,
                'outcomes': [dict(r) for r in db.execute('SELECT * FROM outcomes WHERE report=?', (report_id,))]}


@app.get('/api/health')
def health():
    with store.session() as db:
        count = db.execute('SELECT count(DISTINCT series) FROM obs').fetchone()[0]
    return {'ok': True, 'series': count}
