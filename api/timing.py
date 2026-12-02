import datetime as dt
from functools import lru_cache
from threading import Lock
from zoneinfo import ZoneInfo
import exchange_calendars as xc
import pandas as pd
from .store import UTC

CN=ZoneInfo('Asia/Shanghai')
NY=ZoneInfo('America/New_York')
JAKARTA=ZoneInfo('Asia/Jakarta')
HO_CHI_MINH=ZoneInfo('Asia/Ho_Chi_Minh')
_calendar_lock=Lock()

CLOSED_STATES = frozenset(('休市', '午间休市', '夜间休市', '周末休市'))

EQUITY_CALENDARS = frozenset(('XSHG','XNYS','XKRX','XHKG','XTKS','XETR','XTAI','XBOM','XIDX','BVMF'))
_cached_calendar = lru_cache(maxsize=len(EQUITY_CALENDARS))(xc.get_calendar)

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
    if market == 'XIDX':
        return regional_clock('XIDX', t, JAKARTA, ((9, 0, 12, 0), (13, 30, 16, 0)),
                              friday=((9, 0, 11, 30), (14, 0, 16, 0)))
    if market == 'XVN':
        return regional_clock('XVN', t, HO_CHI_MINH, ((9, 0, 11, 30), (13, 0, 14, 45)))
    if market not in EQUITY_CALENDARS:return {'state':'按来源发布','next':None,'last':None}
    try:
        c=calendar(market)
        local=t.tz_convert(c.tz)
        day=local.date().isoformat()
        is_session=c.is_session(day)
        session=day if is_session else c.date_to_session(day,direction='previous').date().isoformat()
        row=c.schedule.loc[session]
        open_at, close_at = row['open'], row['close']
        break_start, break_end = row.get('break_start'), row.get('break_end')
        if not is_session:
            state='周末休市' if local.weekday() >= 5 else '休市'
            upcoming=c.next_open(t)
        elif pd.notna(break_start) and pd.notna(break_end) and break_start <= t < break_end:
            state='午间休市'; upcoming=break_end
        elif open_at <= t < close_at and (pd.isna(break_start) or not (break_start <= t < break_end)):
            state='交易中'; upcoming=break_start if pd.notna(break_start) and t < break_start else close_at
        else:
            state='夜间休市'; upcoming=c.next_open(t)
        # `last` means the most recently completed daily candle, not the
        # current trading session. This is shared by audit freshness and trend history.
        completed = session
        if is_session and t < close_at:
            completed = c.previous_session(session).date().isoformat()
        completed_close = c.session_close(completed)
        return {'state':state,'next':upcoming.isoformat(),
                'last':completed, 'last_close':completed_close.isoformat()}
    except (ValueError,IndexError): return {'state':'交易日历待更新','next':None,'last':None}


def regional_clock(code, t, timezone, intervals, friday=None):
    """Clock for exchanges whose public calendar lacks the intraday break."""
    local=t.tz_convert(timezone)
    day=local.date()
    exchange_calendar = calendar(code) if code in EQUITY_CALENDARS else None
    is_session = exchange_calendar.is_session(day.isoformat()) if exchange_calendar else day.weekday() < 5
    if not is_session:
        previous = (exchange_calendar.date_to_session(day.isoformat(), direction='previous').date()
                    if exchange_calendar else day-dt.timedelta(days=day.weekday()-4))
        if exchange_calendar:
            next_open = exchange_calendar.next_open(t)
        else:
            next_day=day+dt.timedelta(days=1)
            while next_day.weekday() >= 5: next_day+=dt.timedelta(days=1)
            next_open=dt.datetime.combine(next_day,dt.time(*intervals[0][:2]),timezone)
        previous_intervals = friday if previous.weekday()==4 and friday else intervals
        return {'state':'周末休市' if day.weekday() >= 5 else '休市',
                'next':next_open.isoformat() if next_open is not None else None,
                'last':previous.isoformat(),
                'last_close':dt.datetime.combine(previous,dt.time(*previous_intervals[1][2:]),timezone).isoformat()}
    active=friday if friday and day.weekday()==4 else intervals
    minute=local.hour*60+local.minute
    first_start=active[0][0]*60+active[0][1]
    first_end=active[0][2]*60+active[0][3]
    second_start=active[1][0]*60+active[1][1]
    second_end=active[1][2]*60+active[1][3]
    if first_start <= minute < first_end or second_start <= minute < second_end:
        state='交易中'
    elif first_end <= minute < second_start:
        state='午间休市'
    else:
        state='夜间休市'
    # The trading date remains incomplete until the final session ends (including
    # the lunch break). Before then, keep the prior completed exchange session.
    if minute < second_end:
        previous_day=day-dt.timedelta(days=1)
        if exchange_calendar:
            last=exchange_calendar.date_to_session(previous_day.isoformat(), direction='previous').date()
        else:
            last=previous_day
            while last.weekday() >= 5:
                last-=dt.timedelta(days=1)
    else:
        last=day
    next_start=dt.datetime.combine(day,dt.time(*active[0][:2]),timezone)
    if minute >= second_end:
        next_day=day+dt.timedelta(days=1)
        while next_day.weekday() >= 5: next_day+=dt.timedelta(days=1)
        next_start=dt.datetime.combine(next_day,dt.time(*active[0][:2]),timezone)
    elif minute >= first_end:
        next_start=dt.datetime.combine(day,dt.time(*active[1][:2]),timezone)
    last_intervals = friday if friday and last.weekday()==4 else intervals
    return {'state':state,'next':next_start.isoformat(),'last':last.isoformat(),
            'last_close':dt.datetime.combine(last,dt.time(*last_intervals[1][2:]),timezone).isoformat()}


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
    if is_open:
        state='交易中'
    elif local.weekday() >= 5:
        state='周末休市'
    elif is_day and (1015 <= hhmm < 1030 or 1130 <= hhmm < 1330):
        state='午间休市'
    elif is_day and (hhmm >= 2100 or hhmm < 230):
        state='夜间休市'
    else:
        state='休市'
    return {'state': state, 'next': None, 'last': last,
            'last_close': dt.datetime.combine(dt.date.fromisoformat(last), dt.time(15), CN).isoformat()}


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
        weekend = (local.weekday() == 4 and local.hour >= 17) or local.weekday() == 5 or (local.weekday() == 6 and local.hour < 17)
        state='交易中' if is_open else ('周末休市' if weekend else '夜间休市')
        return {'state': state, 'next': close.isoformat() if t < close else None, 'last': last}
    last = c.date_to_session(day, direction='previous').date().isoformat()
    return {'state': '周末休市' if local.weekday() >= 5 else '休市', 'next': None, 'last': last}


def fresh(series,row,when=None):
    if not row:return False
    t=when or dt.datetime.now(UTC); period=row['period']; mark=clock(series.market,t)
    if series.freq=='报价快照':
        return t-dt.datetime.fromisoformat(period)<=dt.timedelta(minutes=20)
    if series.freq=='模型估计':
        as_of=row.get('published')
        return bool(as_of and 0<=(t.astimezone(NY).date()-dt.date.fromisoformat(as_of)).days<=series.max_age_days)
    if '5 分钟' in series.freq:
        if mark['state'] in CLOSED_STATES:return period[:10]>=(mark['last'] or '9999')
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
