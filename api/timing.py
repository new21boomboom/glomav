import datetime as dt
from functools import lru_cache
from threading import Lock
from zoneinfo import ZoneInfo
import exchange_calendars as xc
import pandas as pd
from .store import UTC

CN=ZoneInfo('Asia/Shanghai')
NY=ZoneInfo('America/New_York')
_calendar_lock=Lock()

_cached_calendar = lru_cache(maxsize=8)(xc.get_calendar)

def calendar(code):
    # Calendar construction can mutate shared state inside exchange_calendars.
    with _calendar_lock:
        return _cached_calendar(code)

def clock(market, when=None):
    t=pd.Timestamp(when or dt.datetime.now(UTC)).floor('min')
    if market in ('VIX', 'SHFE'):
        try:
            return vix_clock(t) if market == 'VIX' else shfe_clock(t)
        except (ValueError, IndexError):
            return {'state': '交易日历待更新', 'next': None, 'last': None}
    if market=='24/7':return {'state':'连续交易','next':(t.normalize()+pd.Timedelta(days=1)).isoformat(),'last':(t.normalize()-pd.Timedelta(days=1)).date().isoformat()}
    if market not in ('XSHG','XNYS','XKRX','XHKG','XTKS','XETR','XTAI'):return {'state':'按来源发布','next':None,'last':None}
    try:
        c=calendar(market); upcoming=c.next_close(t); last=c.previous_close(t+pd.Timedelta(minutes=1))
        return {'state':'交易中' if c.is_open_on_minute(t) else '休市','next':upcoming.isoformat(),'last':last.tz_convert(c.tz).date().isoformat()}
    except (ValueError,IndexError): return {'state':'交易日历待更新','next':None,'last':None}


def shfe_clock(t):
    local = t.tz_convert(CN)
    day = local.date()
    hhmm = local.hour * 100 + local.minute
    c = calendar('XSHG')
    is_day = c.is_session(day.isoformat())
    if is_day and hhmm >= 1500:
        last = day.isoformat()
    elif is_day:
        last = c.previous_session(day.isoformat()).date().isoformat()
    else:
        last = c.date_to_session(day.isoformat(), direction='previous').date().isoformat()
    is_open = is_day and (900 <= hhmm < 1015 or 1030 <= hhmm < 1130 or 1330 <= hhmm < 1500)
    if hhmm >= 2100 or hhmm < 230:
        night = day if hhmm >= 2100 else day - dt.timedelta(days=1)
        # Gold and silver trade at night before the next ordinary trading day.
        following = night + dt.timedelta(days=3 if night.weekday() == 4 else 1)
        is_open = c.is_session(night.isoformat()) and c.is_session(following.isoformat())
    return {'state': '交易中' if is_open else '休市', 'next': None, 'last': last}


def vix_clock(t):
    # Use the US equity session calendar for holidays and early closes.
    local = t.tz_convert(NY)
    day = local.date().isoformat()
    c = calendar('XNYS')
    if c.is_session(day):
        close = c.session_close(day) + pd.Timedelta(minutes=15)
        hhmm = local.hour * 100 + local.minute
        is_open = (315 <= hhmm < 925) or (hhmm >= 930 and t < close)
        last = day if t >= close else c.previous_session(day).date().isoformat()
        return {'state': '交易中' if is_open else '休市', 'next': close.isoformat() if t < close else None, 'last': last}
    last = c.date_to_session(day, direction='previous').date().isoformat()
    return {'state': '休市', 'next': None, 'last': last}


def fresh(series,row,when=None):
    if not row:return False
    t=when or dt.datetime.now(UTC); period=row['period']; mark=clock(series.market,t)
    if series.freq=='报价快照':
        return t-dt.datetime.fromisoformat(period)<=dt.timedelta(minutes=20)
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
