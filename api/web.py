import datetime as dt
import json
import os
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import store, runtime, news, forecast
from .admin import router as admin_router, init as admin_init
from .catalog import SERIES, registry
from .engine import RULE_VERSION, model_enabled, recent_events, snapshot
from .timing import CN, clock, fresh

ROOT = Path(__file__).resolve().parents[1] / 'static'
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.mount('/assets', StaticFiles(directory=ROOT), name='assets')
app.include_router(admin_router)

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


def report_payload(row):
    if not row:
        return None
    return {'id': row['id'], 'stamp': row['stamp'], 'mode': row['mode'],
            'snapshot': json.loads(row['snapshot']), 'narrative': json.loads(row['narrative'])}


def translated_snapshot(db, snap):
    events=snap.get('events',[])
    ids=[int(event['id']) for event in events if event.get('id') is not None]
    if ids:
        marks=','.join('?' for _ in ids)
        titles={row['id']:row['title_zh'] for row in db.execute(f'SELECT id,title_zh FROM events WHERE id IN ({marks})',ids) if row['title_zh']}
        for event in events:
            if event.get('id') in titles:event['title_zh']=titles[event['id']]
    return snap


@app.get('/api/overview')
def overview():
    with store.session() as db:
        db.execute('BEGIN')
        reports = db.execute('SELECT * FROM reports ORDER BY id DESC LIMIT 2').fetchall()
        check = db.execute('SELECT * FROM checks ORDER BY id DESC LIMIT 1').fetchone()
        snap = snapshot(db)
        tickers = []
        config=runtime.read(db); definitions=registry(db,config)
        for key in config.get('tickers',runtime.DEFAULT_TICKERS):
            if key not in definitions:continue
            rows = store.history(db, key, 20)
            tickers.append({'key': key, **asdict(definitions[key]), 'points': rows})
        events = recent_events(db)
        today = dt.datetime.now(CN).date()
        calendar_end = (today + dt.timedelta(days=7)).isoformat()
        calendar = [event for event in recent_events(db, 600, 7)
                    if event['kind'] == 'calendar'
                    and today.isoformat() <= event['stamp'][:10] <= calendar_end]
        previous_ai = db.execute("SELECT * FROM reports WHERE mode='ai' ORDER BY id DESC LIMIT 1").fetchone()
        payloads=[report_payload(row) for row in reports]
        for payload in payloads:
            if payload:translated_snapshot(db,payload['snapshot'])
        ai_payload=report_payload(previous_ai) if previous_ai else None
        if ai_payload:translated_snapshot(db,ai_payload['snapshot'])
        return {'snapshot': snap, 'latest': payloads[0] if payloads else None,
                'previous': payloads[1] if len(payloads)>1 else None,
                'last_ai': ai_payload,
                'tickers': tickers, 'settings': {'ai': model_enabled()},
                'check': dict(check) if check else None, 'events': events,
                'calendar': calendar[:12], 'server_time': store.now() }


@app.get('/api/market')
def market():
    result = []
    with store.session() as db:
        for key, series in registry(db).items():
            points = store.history(db, key, 60)
            if series.source == 'Alpaca IEX' and not points and not runtime.secret('alpaca_key'):
                continue
            result.append({'key': key, **asdict(series), 'points': points,
                           'fresh': fresh(series, points[-1]) if points else False,
                           'clock': clock(series.market)})
    return {'series': result}


@app.get('/api/events')
def events():
    with store.session() as db:
        items = recent_events(db, 600, 7)
        translated_snapshot(db, {'events': items})
        daily_summary=news.summary_view(db)
        translated_snapshot(db,daily_summary)
    end = dt.datetime.now(CN).date() + dt.timedelta(days=7)
    return {'items': items, 'calendar_max': end.isoformat(),'daily_summary':daily_summary}


@app.get('/api/reports')
def reports(date: str | None = None, before_id: int | None = Query(default=None, ge=1), limit: int = Query(default=10, ge=1, le=100)):
    where=[]
    args=[]
    if date:
        try:
            day=dt.date.fromisoformat(date)
        except ValueError:
            raise HTTPException(422, 'date must be YYYY-MM-DD')
        start=dt.datetime.combine(day,dt.time.min,CN).astimezone(dt.timezone.utc).isoformat(timespec='seconds')
        end=dt.datetime.combine(day+dt.timedelta(days=1),dt.time.min,CN).astimezone(dt.timezone.utc).isoformat(timespec='seconds')
        where.append('stamp>=? AND stamp<?');args.extend([start,end])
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
        metrics = [dict(r) for r in db.execute('SELECT horizon,count(*) AS samples,sum(hit) AS correct FROM outcomes GROUP BY horizon')]
        ai_metrics = forecast.metrics(db)
        latest_ai = db.execute("SELECT * FROM reports WHERE mode='ai' ORDER BY id DESC LIMIT 1").fetchone()
        ai_payload=report_payload(latest_ai)
        if ai_payload:translated_snapshot(db,ai_payload['snapshot'])
    return {'history': history, 'metrics': metrics, 'ai_metrics': ai_metrics, 'version': RULE_VERSION, 'has_more': has_more,
            'next_before_id': history[-1]['id'] if has_more and history else None,
            'latest_ai':ai_payload}


@app.get('/api/reports/{report_id}')
def report(report_id: int):
    with store.session() as db:
        row = db.execute('SELECT * FROM reports WHERE id=?', (report_id,)).fetchone()
        if not row:
            raise HTTPException(404)
        payload=report_payload(row)
        translated_snapshot(db,payload['snapshot'])
        return {**payload, 'ai_forecasts': forecast.detail(db, report_id),
                'outcomes': [dict(r) for r in db.execute('SELECT * FROM outcomes WHERE report=?', (report_id,))]}


@app.get('/api/health')
def health():
    with store.session() as db:
        count = db.execute('SELECT count(DISTINCT series) FROM obs').fetchone()[0]
    return {'ok': True, 'series': count}
