import datetime as dt
import json
import os
import re
from dataclasses import asdict
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, HTTPException, Request, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from . import store, runtime, news, forecast, polymarket
from .admin import router as admin_router, init as admin_init
from .catalog import SERIES, registry, default_market_cards, MARKET_HIDDEN_KEYS
from .engine import RULE_VERSION, merge_calendar_events, model_enabled, recent_events, snapshot, market_changes
from .timing import clock, fresh
from .quotes import daily_history, latest_card_quote, market_quotes, price_observation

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
    if lang=='zh' and snap.get('prediction_markets'):
        snap['prediction_markets']=polymarket.localized_markets(db,snap['prediction_markets'])
    return snap


def translated_forecasts(db, report_id, lang):
    items=forecast.detail(db,report_id)
    if lang=='en':
        labels={'us':'US Equities','chips':'US Semiconductors','cn':'China Equities','hk':'Hong Kong Equities','eu':'European Equities','jp':'Japan Equities','tw':'Taiwan Equities','kr':'South Korea Equities','rates':'US Rates','cny':'Chinese Yuan','gold':'Gold','silver':'Silver','oil':'Oil','crypto':'Crypto'}
        for item in items:item['title']=labels.get(item['sector'],item['title'])
    return items


def overview_narrative(row, sectors, *, compact=False):
    narrative = json.loads(row['narrative'])
    fields = ('thesis', 'counter', 'action') if compact else ('thesis', 'counter', 'action', 'refs')
    return {sector['id']: {key: item[key] for key in fields if key in item}
            for sector in sectors if isinstance(item := narrative.get(sector['id']), dict)}


def overview_report(row, snapshot, *, latest=False, compact=False):
    if latest and compact:
        return {'id': row['id'], 'stamp': row['stamp'], 'mode': row['mode'],
                'narrative': overview_narrative(row, snapshot['sectors'], compact=True)}
    sectors = []
    for sector in snapshot['sectors']:
        point = sector.get('point')
        sectors.append({'id': sector['id'], 'primary': sector['primary'],
                        'point': {'id': point.get('id')} if latest and point else None,
                        **({'market_prices': sector.get('market_prices', {})} if latest else {}),
                        'frames': {h: {'side': sector['frames'][h]['side']} for h in ('short','swing')}})
    result = {'snapshot': {'sectors': sectors}}
    if latest:
        result.update(id=row['id'], stamp=row['stamp'], mode=row['mode'],
                      narrative=overview_narrative(row, sectors))
    return result


def overview_ai_summary(row, lang):
    summary = json.loads(row['market_summary'] or 'null')
    if not isinstance(summary, str):
        return []
    labels = r'Outlook|Action' if lang == 'en' else r'预测|建议'
    matches = list(re.finditer(rf'(?:^|(?<=[\s。！？.!?；;]))({labels})[：:]', summary, re.IGNORECASE))
    marks = json.loads(row['market_summary_directions'] or '[]') or []
    sections = []
    for i, match in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(summary)
        text = summary[match.start():end].strip()
        if not summary[match.end():end].strip():
            continue
        sections.append({'text': text, 'directions': [mark for mark in marks
                         if isinstance(mark, dict) and mark.get('quote') and mark['quote'] in text]})
    return sections


def overview_points(rows):
    return [{'period': row['period'], 'value': row['value']} for row in rows]

def market_card(key, series, rows, quotes, when):
    last = rows[-1] if rows else None
    mark = clock(series.market, when)
    close = mark.get('last_close') if last and last['period'] == mark['last'] and mark['state'] not in ('交易中','午间休市') else None
    quote = latest_card_quote(quotes.get(key), last, close)
    provider=(last or {}).get('source') or series.source
    return {'key': key, **asdict(series), 'source':quote['source'] if quote else provider, 'quote': quote,
            'price': price_observation(series, rows, quote) if not quote else None,
            'fresh': fresh(series, last, when) if last else False, 'clock': mark}



@app.get('/api/overview')
def overview(lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None,
             compact: bool = False):
    local_zone=viewer_timezone(tz)
    with store.session() as db:
        db.execute('BEGIN')
        reports = db.execute('SELECT * FROM reports WHERE lang=? ORDER BY id DESC LIMIT 2',(lang,)).fetchall()
        published = reports[0] if reports else None
        check = db.execute('SELECT id,stamp,status,report,detail,lang FROM checks WHERE lang=? ORDER BY id DESC LIMIT 1',(lang,)).fetchone()
        quotes = market_quotes(db)
        when = dt.datetime.now(store.UTC)
        if published:
            saved = json.loads(published['snapshot'])
            snap = {'sectors': saved['sectors'], 'version': saved.get('version', RULE_VERSION)}
        else:
            snap = snapshot(db,lang,include_news=False,quotes=quotes,when=when)
        tickers = []
        config=runtime.read(db); definitions=registry(db,config)
        ticker_keys=config.get('tickers',runtime.DEFAULT_TICKERS)
        for key in ticker_keys:
            if key not in definitions:continue
            series=definitions[key]
            rows=daily_history(db,key,series,20,when)
            tickers.append({**market_card(key,series,rows,quotes,when),'points':overview_points(rows)})
        today = when.astimezone(local_zone).date()
        calendar_end = today + dt.timedelta(days=8)
        calendar_rows = db.execute(
            "SELECT * FROM events WHERE kind='calendar' AND stamp>=? AND stamp<? AND source IS NOT ? "
            'ORDER BY stamp DESC, id DESC',
            (today.isoformat(), calendar_end.isoformat(), news.RETIRED_ORACLE))
        calendar = merge_calendar_events(news.relevant_events(calendar_rows, 600))[:12]
        if compact:
            calendar = [event_display(item, calendar=True) for item in calendar]
        previous_ai = db.execute("SELECT id,stamp,narrative->'market_summary' AS market_summary,"
                                 "narrative->'market_summary_directions' AS market_summary_directions "
                                 "FROM reports WHERE mode='ai' AND lang=? ORDER BY id DESC LIMIT 1",(lang,)).fetchone()
        ai_payload = {'stamp': previous_ai['stamp'], 'ai_forecasts': translated_forecasts(db,previous_ai['id'],lang),
                      'summary_sections': overview_ai_summary(previous_ai,lang)} if previous_ai else None
        compare={}
        for key in config.get('cross_market',runtime.DEFAULT_CROSS_MARKET):
            if key not in definitions:continue
            series=definitions[key];rows=daily_history(db,key,series,2,when)
            compare[key]={**market_card(key,series,rows,quotes,when),'points':overview_points(rows)}
        latest = overview_report(published,snap,latest=True,compact=compact) if published else None
        if compact:
            sectors = []
            for sector in snap['sectors']:
                item = {key: value for key, value in sector.items() if key not in ('evidence', 'market_prices')}
                item['has_primary_price'] = bool(sector.get('market_prices', {}).get(sector['primary']))
                sectors.append(item)
            snap = {**snap, 'sectors': sectors}
        return {'snapshot': snap, 'latest': latest,
                'previous': overview_report(reports[1],json.loads(reports[1]['snapshot'])) if len(reports)>1 else None,
                'last_ai': ai_payload,
                'tickers': tickers, 'settings': {'ai': model_enabled()}, 'cross_market':compare,
                'changes':market_changes(db,ticker_keys,when),
                'check': dict(check) if check else None,
                'calendar': calendar, 'server_time': store.now() }


@app.get('/api/market')
def market(lang: str = Query(default='zh', pattern='^(zh|en)$'), compact: bool = False):
    result = []
    with store.session() as db:
        db.execute('BEGIN')
        config=runtime.read(db)
        definitions=registry(db,config)
        defaults=default_market_cards(definitions)
        layout=config.get('market_cards',{})
        keys=[key for group,available in defaults.items() for key in layout.get(group,available) if key in available]
        if not compact:
            keys.extend(key for key in definitions if key in MARKET_HIDDEN_KEYS)
        quotes = market_quotes(db)
        when = dt.datetime.now(store.UTC)
        for key in keys:
            series=definitions[key]
            points = daily_history(db, key, series, 60, when)
            if series.source == 'Alpaca IEX' and not points and not runtime.secret('alpaca_key'):
                continue
            last = points[-1] if points else None
            item = market_card(key,series,points,quotes,when)
            if compact:
                item.update(values=[p['value'] for p in points], periods=[p['period'] for p in points[-12:]],
                            last={k: last[k] for k in ('url','seen','published')} if last else None)
            else:
                item['points'] = points
            result.append(item)
    return {'series': result}


def event_display(item, *, calendar=False):
    fields = ('kind','stamp','url','source','topic','title','title_zh','title_en','related_sources')
    if calendar:
        fields += ('previous','forecast','forecast_seen','actual','unit','source_urls','sources')
    return {key:item[key] for key in fields if key in item}


def event_summary(db, lang, timezone, *, compact):
    summary = news.summary_view(db, lang=lang, timezone=timezone)
    translated_snapshot(db, summary, lang)
    if compact:
        summary['events'] = [event_display(item) for item in summary['events']]
    return summary


@app.get('/api/events/summary')
def events_summary(lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None):
    timezone = viewer_timezone(tz)
    with store.session() as db:
        return event_summary(db, lang, timezone, compact=True)


@app.get('/api/events')
def events(lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None,
           compact: bool = False, list_only: bool = False, offset: int = Query(default=0, ge=0),
           kind: str = Query(default='all', pattern='^(all|official|media)$'), q: str = '',
           include_summary: bool = True):
    local_zone=viewer_timezone(tz)
    with store.session() as db:
        items = recent_events(db, 600, 7, local_zone)
        if lang=='en':items=news.limit_chinese_media(items)
        # recent_events reads the current titles directly from the events table.
        if compact:
            query=q.strip().casefold()
            title_field='title_en' if lang=='en' else 'title_zh'
            matches=[item for item in items if item['kind']!='calendar' and (kind=='all' or item['kind']==kind)
                     and (not query or query in ' '.join(str(value or '') for value in
                          (item.get(title_field) or item.get('title'),item.get('source'),item.get('topic'))).casefold())]
            result={'page':[event_display(item) for item in matches[offset:offset+20]], 'total':len(matches)}
            if list_only:
                return result
        else:
            translated_snapshot(db, {'events': items},lang)
        calendar=merge_calendar_events([item for item in items if item['kind']=='calendar'])
        items=[item for item in items if item['kind']!='calendar']+calendar
        summary = {'daily_summary': event_summary(db, lang, local_zone, compact=compact)} if include_summary else {}
        config=runtime.read(db)
        signals=polymarket.current_markets(db,dt.datetime.now(store.UTC),config)
        if lang=='zh':signals=polymarket.localized_markets(db,signals)
    end = dt.datetime.now(local_zone).date() + dt.timedelta(days=7)
    if compact:
        return {**result,'items':[event_display(item,calendar=True) for item in calendar],
                'calendar_max':end.isoformat(),**summary,
                'prediction_markets':signals}
    return {'items': items, 'calendar_max': end.isoformat(),**summary,
            'prediction_markets':signals}


def report_summary(row):
    if not row:
        return None
    return {'stamp':row['stamp'], 'narrative':{key:json.loads(row[key]) if row[key] else None
             for key in ('market_summary','market_summary_directions')},
            'snapshot':{'research_sources':json.loads(row['research_sources'] or '[]')}}


@app.get('/api/reports')
def reports(date: str | None = None, before_id: int | None = Query(default=None, ge=1), limit: int = Query(default=10, ge=1, le=100), lang: str = Query(default='zh', pattern='^(zh|en)$'), tz: str | None = None, compact: bool = False, list_only: bool = False):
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
        rows = db.execute(f"SELECT id,stamp,mode,json_extract(snapshot,'$.version') AS version FROM reports{clause} ORDER BY id DESC LIMIT ?",(*args,limit+1)).fetchall()
        has_more=len(rows)>limit
        history=[dict(row) for row in rows[:limit]]
        listing={'history':history,'version':RULE_VERSION,'has_more':has_more,
                 'next_before_id':history[-1]['id'] if has_more else None}
        if list_only:
            return listing
        metrics = [dict(r) for r in db.execute('SELECT o.horizon,count(*) AS samples,sum(o.hit) AS correct FROM outcomes o JOIN reports r ON r.id=o.report WHERE r.lang=? GROUP BY o.horizon',(lang,))]
        ai_metrics = forecast.metrics(db,lang)
        fields="stamp,narrative->'market_summary' AS market_summary,narrative->'market_summary_directions' AS market_summary_directions,snapshot->'research_sources' AS research_sources" if compact else '*'
        latest_ai = db.execute(f"SELECT {fields} FROM reports WHERE mode='ai' AND lang=? ORDER BY id DESC LIMIT 1",(lang,)).fetchone()
        ai_payload=report_summary(latest_ai) if compact else report_payload(latest_ai,db,lang)
        if ai_payload and not compact:
            translated_snapshot(db,ai_payload['snapshot'],lang)
            ai_payload['ai_forecasts']=translated_forecasts(db,ai_payload['id'],lang)
    return {**listing,'metrics':metrics,'ai_metrics':ai_metrics,'latest_ai':ai_payload}


@app.get('/api/reports/{report_id}')
def report(report_id: int, lang: str = Query(default='zh', pattern='^(zh|en)$'), compact: bool = False):
    with store.session() as db:
        row = db.execute('SELECT * FROM reports WHERE id=? AND lang=?', (report_id,lang)).fetchone()
        if not row:
            raise HTTPException(404)
        payload=report_payload(row,db,lang)
        translated_snapshot(db,payload['snapshot'],lang)
        payload['ai_forecasts']=translated_forecasts(db, report_id,lang)
        if compact:
            snap=payload['snapshot']
            narrative=payload['narrative']
            payload['narrative']={key:narrative[key] for key in
                                  ('market_summary','market_summary_directions',*(s['id'] for s in snap['sectors']))
                                  if key in narrative}
            payload['snapshot']={'version':snap['version'],'sectors':snap['sectors'],
                                 'research_sources':snap.get('research_sources',[]),
                                 'prediction_markets':snap.get('prediction_markets',[]),
                                 'events':[{**event_display(item),'id':item.get('id')} for item in snap['events']]}
            return payload
        return {**payload,
                'outcomes': [dict(r) for r in db.execute('SELECT * FROM outcomes WHERE report=?', (report_id,))]}


@app.get('/api/health')
def health():
    with store.session() as db:
        count = db.execute('SELECT count(DISTINCT series) FROM obs').fetchone()[0]
    return {'ok': True, 'series': count}
