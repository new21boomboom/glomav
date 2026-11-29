"""As-issued AI probabilities, evaluated against the same observations as the rule baseline."""
import datetime as dt
import json

from . import news, store
from .catalog import SERIES
from .timing import clock

HORIZONS = {'short':3, 'swing':20}


def last_closed(series, when):
    mark=clock(SERIES[series].market, when)
    return mark['last'] or (when.astimezone(store.UTC).date()-dt.timedelta(days=1)).isoformat()


def eligible(snap):
    when=news.event_time(snap.get('news_as_of'))
    if not when:
        return []
    result=[]
    for sector in snap['sectors']:
        point=sector.get('point')
        if (not point or len(point['period'])!=10 or point['series'] not in SERIES
                or point['period']!=last_closed(point['series'],when)):
            continue
        horizons=[h for h in HORIZONS if sector['frames'][h]['side'] is not None]
        if horizons:
            result.append({'id':sector['id'],'horizons':horizons,'period':point['period']})
    return result


def parse(raw, targets):
    allowed={(target['id'],h) for target in targets for h in target['horizons']}
    found={}
    if not isinstance(raw,list):
        return []
    for row in raw[:len(allowed)]:
        if not isinstance(row,list) or len(row)!=4:
            continue
        key,horizon,p,invalid=row
        if (not isinstance(key,str) or not isinstance(horizon,str) or (key,horizon) not in allowed
                or not isinstance(p,list) or len(p)!=3 or any(type(x)!=int or not 0<=x<=100 for x in p)
                or sum(p)!=100 or not isinstance(invalid,str) or not 0<len(invalid.strip())<=80):
            continue
        found.setdefault((key,horizon),{'sector':key,'horizon':horizon,'p':p,'invalidation':invalid.strip()})
    return list(found.values())


def save(db, report, snap, forecasts, issued_at):
    sectors={s['id']:s for s in snap['sectors']}
    issued=news.event_time(issued_at)
    for item in forecasts:
        sector=sectors[item['sector']]; point=sector['point']; horizon=item['horizon']
        if db.execute('SELECT 1 FROM obs WHERE series=? AND period>? AND period<=? AND seen<=? LIMIT 1',
                      (point['series'],point['period'],last_closed(point['series'], issued),issued_at)).fetchone():
            continue
        db.execute('''INSERT OR IGNORE INTO ai_forecasts(report,sector,title,horizon,series,period,start,basis,baseline,p,invalidation)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)''',(report,sector['id'],sector['name'],horizon,point['series'],point['period'],
          point['value'],sector['basis'],sector['frames'][horizon]['side'],store.dumps(item['p']),item['invalidation']))


def review(db, when=None):
    when=when or dt.datetime.now(store.UTC)
    closed={}
    for row in db.execute('SELECT * FROM ai_forecasts WHERE realised IS NULL').fetchall():
        series=row['series']; horizon=row['horizon']; n=HORIZONS[horizon]
        if series not in closed:
            closed[series]=last_closed(series,when)
        end=db.execute('''SELECT period,value FROM obs WHERE id IN (
            SELECT max(id) FROM obs WHERE series=? AND period>? AND period<=? AND seen<=?
            GROUP BY period ORDER BY period ASC LIMIT ?) ORDER BY period ASC LIMIT 1 OFFSET ?''',
            (series,row['period'],closed[series],when.isoformat(timespec='seconds'),n,n-1)).fetchone()
        if not end:
            continue
        # The grouped query must return the Nth observation, not any live/partial period.
        delta=end['value']-row['start']
        band=.025 if row['basis'] in ('yield','real_yield') else abs(row['start'])*(.003 if horizon=='short' else .01)
        actual=1 if delta>band else -1 if delta<-band else 0
        p=json.loads(row['p'])
        brier=sum((value/100-int(index==actual+1))**2 for index,value in enumerate(p))
        db.execute('UPDATE ai_forecasts SET realised=?,endperiod=?,end_value=?,brier=? WHERE sector=? AND horizon=? AND series=? AND period=?',
                   (actual,end['period'],end['value'],brier,row['sector'],horizon,series,row['period']))


def detail(db, report):
    return [{**dict(row),'p':json.loads(row['p'])} for row in db.execute('SELECT * FROM ai_forecasts WHERE report=? ORDER BY sector,horizon', (report,))]


def metrics(db):
    result={h:{'horizon':h,'samples':0,'pending':0,'ai_correct':0,'rule_correct':0,'brier':None} for h in HORIZONS}
    for row in db.execute('SELECT horizon,baseline,p,realised,brier FROM ai_forecasts'):
        r=result[row['horizon']]
        if row['realised'] is None:
            r['pending']+=1
            continue
        r['samples']+=1
        p=json.loads(row['p']);actual=row['realised']
        r['ai_correct']+=p.count(max(p))==1 and p.index(max(p))==actual+1
        r['rule_correct']+=actual==row['baseline']
        r['brier']=(r['brier'] or 0)+row['brier']
    for row in result.values():
        if row['samples']:
            row['brier']=round(row['brier']/row['samples'],3)
    return list(result.values())
