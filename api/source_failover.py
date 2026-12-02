"""Verified per-series backups, executed on the primary collector's cadence."""
import datetime as dt
import json
import math
from urllib.parse import quote, urlsplit
import re
from zoneinfo import ZoneInfo

from . import custom, feeds, runtime, store
from .catalog import YAHOO_QUOTE_CODES, registry
from .quotes import EXCHANGE_ZONES, completed_history, usable_quote
from .source_inventory import FRED, YAHOO, inventory, public_url
from .timing import CLOSED_STATES, clock, fresh

# The provider series are direct mirrors of the Treasury publication.
FRED_CODES = {'us2':'DGS2', 'us10':'DGS10', 'real10':'DFII10'}
FX_ZONES = {'au_main':'Asia/Shanghai', 'silver':'Asia/Shanghai', 'btc':'UTC', 'eth':'UTC'}
DAILY = {'日线','日线 UTC','日收盘','日结算','日度参考价','日度现货','日度','日净值'}


def supported(key, kind, definition):
    return kind=='quote' or (key not in ('fed_hike_prob','fed_cut_prob') and
        (definition.freq in DAILY or definition.freq in ('月度','周度') or '5 分钟' in definition.freq))


def builtins(task, key, kind):
    if kind == 'quote' and key in YAHOO_QUOTE_CODES and not any('finance.yahoo.com' in url for url in inventory(task, {}).urls):
        symbol = YAHOO_QUOTE_CODES[key][0]
        yield 'yahoo', 'Yahoo Finance', YAHOO+quote(symbol,safe='')
    if (task,key) in {('nominal','us2'), ('nominal','us10'), ('real','real10')}:
        yield 'fred', 'FRED', FRED


def state(db, target):
    row = db.execute('SELECT state FROM source_failovers WHERE target=?', (target,)).fetchone()
    return json.loads(row[0]) if row else {}


def save(db, target, value):
    db.execute('INSERT INTO source_failovers(target,state) VALUES(?,?) ON CONFLICT(target) DO UPDATE SET state=excluded.state',
               (target,store.dumps(value)))


def record(db, target, action, reason, provider, period):
    db.execute('INSERT INTO source_switches(target,stamp,action,reason,provider,period) VALUES(?,?,?,?,?,?)',
               (target,store.now(),action,reason,provider,period))
    db.execute('DELETE FROM source_switches WHERE id NOT IN (SELECT id FROM source_switches ORDER BY id DESC LIMIT 1000)')


def bucket(rows):
    return [dict(series=r[0],period=r[1],value=r[2],url=r[3],amount=r[4],published=r[5]) for r in rows]


def quote_row(row, when):
    return dict(zip(('series','value','previous_close','stamp','session_date','source','url','amount'),row),seen=when.isoformat())


def comparable(a, b, category):
    if not math.isfinite(a) or not math.isfinite(b):
        return False
    if category in ('债券','利率'):
        return abs(a-b) <= .03
    return abs(a-b) <= max(0.000001, .005*abs(b))


def validate_period(definition, row, when):
    freq = definition.freq
    period = row['period']
    if freq == '月度':
        return len(period) == 7 and period <= when.date().isoformat()[:7]
    if '5 分钟' in freq:
        return 'T' in period and dt.datetime.fromisoformat(period) <= when
    if freq in DAILY or freq == '周度':
        return len(period) == 10 and period <= when.date().isoformat()
    return False


def clean_history(rows, key, definition, when):
    valid=[]
    for row in rows:
        if row['series'] != key or not math.isfinite(row['value']) or not validate_period(definition,row,when):
            raise ValueError('Invalid observation format or period')
        if definition.group in ('美国股市','中国股市','全球股市','贵金属','外汇','加密货币') and row['value'] <= 0:
            raise ValueError('Invalid market price')
        valid.append(row)
    return completed_history(definition,sorted(valid,key=lambda row:row['period']),when)


def quote_check(row, definition, daily, when, key):
    if not row or row['series'] != key:
        return False, 'empty_or_wrong_quote'
    zone = ZoneInfo(EXCHANGE_ZONES.get(definition.market, FX_ZONES.get(key, 'UTC')))
    stamp = dt.datetime.fromisoformat(row['stamp'])
    session_date=dt.date.fromisoformat(row['session_date'])
    slack=0 if definition.market in EXCHANGE_ZONES or key in FX_ZONES else 1
    if stamp.tzinfo is None or abs((stamp.astimezone(zone).date()-session_date).days)>slack:
        return False, 'invalid_session'
    mark = clock(definition.market, when)
    if mark['state'] in (*CLOSED_STATES, '交易日历待更新'):
        return False, 'not_expected'
    if not usable_quote(row,daily[-1] if daily else None,when):
        return False, 'stale_quote'
    baseline = row.get('previous_close')
    if baseline is None or not math.isfinite(baseline) or baseline <= 0:
        return False, 'invalid_previous_close'
    return True, ''


def fetch_backup(entry, config, when):
    key, adapter = entry['series'], entry['adapter']
    if adapter == 'yahoo':
        return quote_row(feeds.yahoo_quote(key),when)
    if adapter == 'fred':
        data = feeds.get(FRED,params={'id':FRED_CODES[key], 'cosd':(when.date()-dt.timedelta(days=180)).isoformat()}).text
        return bucket([feeds.obs(key,day,value,'https://fred.stlouisfed.org/series/'+FRED_CODES[key])
                       for line in data.splitlines()[1:] if ',' in line
                       for day,value in [line.split(',',1)] if value not in ('','.','NA')])
    source = next((item for item in config.get('custom_sources',[]) if item['key']==entry['custom']),None)
    if not source or store.digest(source) != entry['revision']:
        raise ValueError('Custom mapping changed; verify backup again')
    if entry['kind'] != 'quote':
        rows,_ = custom.fetch({**source,'key':key})
        return [{**row,'url':entry['url']} for row in bucket(rows)]
    token = runtime.unseal(source['auth_secret']) if source.get('auth_secret') else ''
    document = custom.download(source,token)
    records = custom.path_value(document,source['records_path'])
    if isinstance(records,dict):
        records=[records]
    if not isinstance(records,list) or not 1<=len(records)<=10000:
        raise ValueError('Invalid backup records')
    rows=[]
    for item in records:
        (_,stamp,value,_,*_) = custom.parse({**source,'key':key,'records_path':''},item)[0]
        previous = feeds.positive_price(custom.path_value(item,entry['previous_close_path']))
        session = dt.date.fromisoformat(str(custom.path_value(item,entry['session_date_path']))).isoformat()
        rows.append(quote_row((key,value,previous,stamp,session,source['name'],entry['url']),when))
    if not rows:
        raise ValueError('Backup response is empty')
    return max(rows,key=lambda row:row['stamp'])


def sample(db, key, kind, definition, when):
    rows = store.history(db,key,130)
    current = None
    if kind == 'quote':
        quote = db.execute('SELECT * FROM quotes WHERE series=?',(key,)).fetchone()
        current = dict(quote) if quote else None
    rows = clean_history(rows,key,definition,when) if kind != 'quote' else completed_history(definition,rows,when)
    return rows, current


def period(kind, value):
    return value['stamp'] if kind == 'quote' else value[-1]['period']


def match_history(candidate, known, definition):
    previous = {r['period']:r['value'] for r in known}
    overlap = [r for r in candidate if r['period'] in previous][-5:]
    return len(overlap)>=3 and all(comparable(r['value'],previous[r['period']],definition.group) for r in overlap)


def verify(entry, value, rows, current, definition, when):
    key, kind = entry['series'],entry['kind']
    if kind == 'quote':
        ok, reason = quote_check(value,definition,rows,when,key)
        if not ok:
            raise ValueError(reason)
        baseline = next((r['value'] for r in reversed(rows) if r['period'] < value['session_date']),None)
        if baseline is None or not comparable(value['previous_close'],baseline,definition.group):
            raise ValueError('Prior close does not match the existing series')
        if current and (value['session_date']<current['session_date'] or value['stamp']<current['stamp']):
            raise ValueError('Backup quote is older than the latest stored quote')
        if current and current.get('previous_close') and current['session_date']==value['session_date']:
            if not comparable(value['previous_close'],current['previous_close'],definition.group):
                raise ValueError('Previous-close mismatch')
        return value
    valid = clean_history(value,key,definition,when)
    if not valid or not fresh(definition,valid[-1],when) or (rows and valid[-1]['period']<rows[-1]['period']):
        raise ValueError('Backup observation is stale')
    if not match_history(valid,rows,definition):
        raise ValueError('At least three comparable overlapping observations are required')
    return valid


def prepare(payload, config):
    from .worker import tasks
    task,key,adapter = (str(payload.get(name,'')) for name in ('task','series','adapter'))
    source = inventory(task,config)
    if task not in {t.key for t in tasks(config) if t.enabled} or key not in source.series or source.kind not in ('history','quote','intraday'):
        raise ValueError('Choose an enabled market data collector and one of its series')
    if payload.get('confirmed') is not True:
        raise ValueError('Confirm instrument, venue, unit, currency, frequency and time basis')
    definition = registry(config=config)[key]
    entry = {'task':task,'series':key,'kind':source.kind,'adapter':adapter}
    if not supported(key,source.kind,definition):
        raise ValueError('This observation frequency is not supported for failover')
    if adapter == 'custom':
        mapping = next((item for item in config.get('custom_sources',[]) if item['key']==payload.get('custom')),None)
        if (not mapping or mapping['key']==key or mapping.get('enabled') or definition.unit!=mapping['unit'] or
                definition.group!=mapping['group'] or mapping['freq']!=('报价快照' if source.kind=='quote' else definition.freq) or
                urlsplit(mapping['url']).hostname in {urlsplit(url).hostname for url in source.urls}):
            raise ValueError('Choose a disabled JSON mapping with a different host and matching group, unit and frequency')
        entry.update(custom=mapping['key'],revision=store.digest(mapping),provider=mapping['name'],url=mask_custom_url(mapping['url'],mapping['auth_type']!='none'))
        if source.kind == 'quote':
            for field in ('previous_close_path','session_date_path'):
                value=str(payload.get(field,'')).strip()
                if not value or len(value)>160:
                    raise ValueError('Supply the previous-close and trading-session JSON paths')
                entry[field]=value
    else:
        match = next((row for row in builtins(task,key,source.kind) if row[0]==adapter),None)
        if not match:
            raise ValueError('Unsupported built-in backup for this series')
        entry.update(provider=match[1],url=match[2])
    when=dt.datetime.now(store.UTC)
    with store.session() as db:
        rows,current=sample(db,key,source.kind,definition,when)
    value=verify(entry,fetch_backup(entry,config,when),rows,current,definition,when)
    return {**entry,'verified':store.now(),'period':period(source.kind,value)}


def describe_error(exc):
    response=getattr(exc,'response',None)
    return f'HTTP {response.status_code}' if response is not None else type(exc).__name__


def collect(task, entries, fetch_primary, config):
    """Write unaffected rows normally and arbitrate each enrolled series transactionally."""
    when=dt.datetime.now(store.UTC)
    definitions=registry(config=config)
    if task.key.startswith('quote_') and all(clock(definitions[entry['series']].market,when)['state']
            in (*CLOSED_STATES, '交易日历待更新') for entry in entries.values()):
        return
    try:
        output=fetch_primary()
        primary = quote_row(output,when) if task.key.startswith('quote_') else bucket(output[0])
        error=''
    except Exception as exc:
        primary = None if task.key.startswith('quote_') else []
        error=describe_error(exc)
    decisions=[]
    locked={entry['series'] for entry in entries.values()}
    for target,entry in entries.items():
        key,kind=entry['series'],entry['kind']
        definition=definitions[key]
        with store.session() as db:
            prior=state(db,target)
            rows,current=sample(db,key,kind,definition,when)
        active=prior.get('active',False)
        try:
            if kind=='quote':
                value=primary
                good,reason=quote_check(value,definition,rows,when,key)
                if good and current and period(kind,value)<current['stamp']:
                    good,reason=False,'regressed_quote'
            else:
                value=clean_history([r for r in primary if r['series']==key],key,definition,when)
                good=bool(value and fresh(definition,value[-1],when) and (not rows or period(kind,value)>=rows[-1]['period']))
                reason='' if good else 'missing_or_stale_observation'
        except (TypeError,ValueError,OverflowError):
            value=None if kind=='quote' else []
            good,reason=False,'invalid_payload'
        if error:
            reason=error
        if reason=='not_expected':
            decisions.append((target,entry,prior,prior,None,None,None))
            continue
        failures=0 if good else min(prior.get('failures',0)+1,100000)
        recovered=min(2,prior.get('recovered',0)+1) if good and active else 0
        updated={**prior,'active':active,'failures':failures,'recovered':recovered,'checked':when.isoformat(),
                 'check_interval':task.every,'primary_error':None if good else reason,'primary_period':period(kind,value) if good else None}
        action=None
        if active or failures>=2:
            try:
                value_from_backup=verify(entry,fetch_backup(entry,config,when),rows,current,definition,when)
                backup_period=period(kind,value_from_backup)
                if updated['recovered'] and updated['primary_period']<backup_period:
                    updated['recovered']=0
                if not active:
                    action='failover'
                updated.update(active=True,backup_period=backup_period,backup_error=None)
                decisions.append((target,entry,prior,updated,value_from_backup,entry['provider'],action))
                continue
            except Exception as exc:
                updated['backup_error']=str(exc) if type(exc) is ValueError and str(exc) in ('Backup observation is stale','Backup quote is older than the latest stored quote','At least three comparable overlapping observations are required','Custom mapping changed; verify backup again','stale_quote','not_expected','invalid_previous_close') else describe_error(exc)
        decisions.append((target,entry,prior,updated,value if good and not active else None,None,action))
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE')
        latest=runtime.read(db).get('source_backups',{})
        # An administrator can change a mapping or request cutback during a fetch.
        for target,entry,prior,updated,value,provider,action in decisions:
            if latest.get(target)!=entry or state(db,target)!=prior:
                continue
            if value:
                definition=definitions[entry['series']]
                latest_rows,latest_quote=sample(db,entry['series'],entry['kind'],definition,when)
                latest_value=latest_quote if entry['kind']=='quote' else latest_rows
                if latest_value and period(entry['kind'],value)<period(entry['kind'],latest_value):
                    continue
                if entry['kind']=='quote':
                    store.put_quote(db,*(value.get(k) for k in ('series','value','previous_close','stamp','session_date','source','url','amount')))
                else:
                    floor=latest_rows[-1]['period'] if latest_rows else None
                    for row in value:
                        # Keep older history from its original provider on backup writes.
                        if provider and floor and row['period'] < floor:
                            continue
                        store.put(db,*(row[k] for k in ('series','period','value','url','amount','published')),allowed=definitions,source=provider)
            save(db,target,updated)
            if action:
                record(db,target,action,updated['primary_error'],provider,updated['backup_period'])
        if not task.key.startswith('quote_'):
            for row in primary:
                if row['series'] not in locked:
                    store.put(db,*(row[k] for k in ('series','period','value','url','amount','published')),allowed=definitions)
        main_error=error or next((item[3].get('primary_error') for item in decisions if item[3].get('primary_error')),None)
        checked=store.now()
        db.execute('''INSERT INTO jobs(name,checked,success,error,failures) VALUES(?,?,?,?,?)
            ON CONFLICT(name) DO UPDATE SET checked=excluded.checked, success=COALESCE(excluded.success,jobs.success),
            error=excluded.error, failures=CASE WHEN excluded.error IS NULL THEN 0 ELSE jobs.failures+1 END''',
                   (task.key,checked,checked if not main_error else None,main_error,int(bool(main_error))))


def mask_custom_url(url, authenticated=False):
    clean=public_url(url)
    if not clean:
        return ''
    parsed=urlsplit(clean)
    if authenticated or re.search(r'(?i)(?:token|secret|api[_-]?key|signature|password|auth)|[A-Za-z0-9_-]{24,}',parsed.path):
        return f'https://{parsed.netloc}/…'
    return clean


def can_switch(prior):
    if not prior.get('active') or prior.get('recovered',0)<2 or not prior.get('primary_period'):
        return False
    try:
        current=dt.datetime.now(store.UTC)
        if current-dt.datetime.fromisoformat(prior['checked'])>dt.timedelta(minutes=max(20,prior.get('check_interval',0)+2)):
            return False
        if 'T' in prior['primary_period'] and current-dt.datetime.fromisoformat(prior['primary_period'])>dt.timedelta(minutes=20):
            return False
    except (ValueError,KeyError,TypeError):
        return False
    return prior['primary_period'] >= (prior.get('backup_period') or '')
