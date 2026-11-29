import datetime as dt
from functools import lru_cache
from zoneinfo import ZoneInfo
import exchange_calendars as xc
import pandas as pd
from .store import UTC

CN=ZoneInfo('Asia/Shanghai')
NY=ZoneInfo('America/New_York')
@lru_cache(maxsize=8)
def calendar(code):
    return xc.get_calendar(code)

def clock(market, when=None):
    t=pd.Timestamp(when or dt.datetime.now(UTC)).floor('min')
    if market=='24/7':return {'state':'连续交易','next':(t.normalize()+pd.Timedelta(days=1)).isoformat(),'last':(t.normalize()-pd.Timedelta(days=1)).date().isoformat()}
    if market not in ('XSHG','XNYS','XKRX','XHKG','XTKS','XETR'):return {'state':'按来源发布','next':None,'last':None}
    try:
        c=calendar(market); upcoming=c.next_close(t); last=c.previous_close(t+pd.Timedelta(minutes=1))
        return {'state':'交易中' if c.is_open_on_minute(t) else '休市','next':upcoming.isoformat(),'last':last.tz_convert(c.tz).date().isoformat()}
    except (ValueError,IndexError): return {'state':'交易日历待更新','next':None,'last':None}

def fresh(series,row,when=None):
    if not row:return False
    t=when or dt.datetime.now(UTC); period=row['period']; mark=clock(series.market,t)
    if series.freq=='模型估计':
        as_of=row.get('published')
        return bool(as_of and 0<=(t.astimezone(NY).date()-dt.date.fromisoformat(as_of)).days<=series.max_age_days)
    if '5 分钟' in series.freq:
        if mark['state']=='休市':return period[:10]>=(mark['last'] or '9999')
        return t-dt.datetime.fromisoformat(period)<dt.timedelta(minutes=18)
    if mark['last']:
        if period>=mark['last']:return True
        # Allow one business day for publishers of end-of-session observations.
        if series.market in ('XNYS','XSHG','XKRX'):
            c=calendar(series.market);prev=c.previous_session(mark['last']);return series.freq=='日净值' and period>=prev.date().isoformat()
        return False
    age=(t.date()-dt.date.fromisoformat(period[:10] if len(period)>=10 else period+'-01')).days
    if series.max_age_days is not None:return age<=series.max_age_days
    return age<=({'月度':75,'周度':17,'日度现货':12}.get(series.freq,6))
