"""Shared quote selection and price comparisons for market cards and research."""
import datetime as dt
import math
from zoneinfo import ZoneInfo

from . import store
from .timing import CLOSED_STATES, clock

QUOTE_MAX_AGE = dt.timedelta(minutes=20)
CRYPTO_KEYS = ('btc', 'eth')
PRICE_GROUPS = {'美国股市', '中国股市', '全球股市', '贵金属', '外汇', '能源', '加密货币'}
PRICE_DAILY_FREQS = {'日线', '日线 UTC', '日收盘', '日结算', '日净值', '日度参考价', '日度现货', '日度'}
EXCHANGE_EQUITY_GROUPS = {'美国股市', '中国股市', '全球股市'}
EXCHANGE_ZONES = {'XNYS': 'America/New_York', 'XSHG': 'Asia/Shanghai', 'XHKG': 'Asia/Hong_Kong',
                  'XKRX': 'Asia/Seoul', 'XTKS': 'Asia/Tokyo', 'XETR': 'Europe/Berlin', 'XTAI': 'Asia/Taipei',
                  'XBOM': 'Asia/Kolkata', 'XIDX': 'Asia/Jakarta', 'XVN': 'Asia/Ho_Chi_Minh', 'BVMF': 'America/Sao_Paulo'}


def completed_history(series, rows, when):
    # Index providers can publish a forming daily candle before the exchange close.
    if rows and series.group in EXCHANGE_EQUITY_GROUPS and series.freq == '日线' and series.market in EXCHANGE_ZONES:
        completed = clock(series.market, when)['last']
        if completed:
            return [row for row in rows if row['period'] <= completed]
        local_day = when.astimezone(ZoneInfo(EXCHANGE_ZONES[series.market])).date().isoformat()
        return [row for row in rows if row['period'] < local_day]
    return rows


def daily_history(db, key, series, count, when):
    return completed_history(series, store.history(db, key, count + 1), when)[-count:]


def market_quotes(db, history=None):
    quotes = {row['series']: dict(row) for row in db.execute('SELECT * FROM quotes')}
    for key in CRYPTO_KEYS:
        bars = history.get(key + '_5m', []) if history is not None else store.history(db, key + '_5m', 1)
        if not bars:
            continue
        bar = bars[-1]
        end = dt.datetime.fromisoformat(bar['period']).astimezone(store.UTC)
        session = (end - dt.timedelta(microseconds=1)).date()
        previous_session = (session - dt.timedelta(days=1)).isoformat()
        daily = history.get(key, []) if history is not None else store.history(db, key, 3)
        previous = next((row['value'] for row in reversed(daily) if row['period'] == previous_session), None)
        quotes[key] = {'series': key, 'value': bar['value'], 'previous_close': previous,
                       'stamp': bar['period'], 'session_date': session.isoformat(),
                       'source': bar.get('source') or 'Kraken', 'url': bar['url'], 'seen': bar['seen'], 'amount': bar.get('amount')}
    return quotes


def price_change(value, baseline):
    if not math.isfinite(value) or value <= 0 or baseline is None or not math.isfinite(baseline) or baseline <= 0:
        return None, None
    move = (value / baseline - 1) * 100
    if not math.isfinite(move):
        return None, None
    return move, (value > baseline) - (value < baseline)


def usable_quote(quote, daily, when, *, max_age=QUOTE_MAX_AGE):
    if not quote or (daily and quote['session_date'] < daily['period'][:10]):
        return None
    try:
        dt.date.fromisoformat(quote['session_date'])
        stamp = dt.datetime.fromisoformat(quote['stamp'])
        seen = dt.datetime.fromisoformat(quote['seen'])
        timely = -dt.timedelta(minutes=2) <= when - stamp <= max_age
        collected = dt.timedelta(0) <= when - seen <= max_age
    except (TypeError, ValueError):
        return None
    if not timely or not collected or not math.isfinite(quote['value']) or quote['value'] <= 0:
        return None
    change_pct, direction = price_change(quote['value'], quote['previous_close'])
    return {**quote, 'change_pct': change_pct, 'direction': direction}


def research_quote(series, quote, daily, when):
    if quote and series.group in EXCHANGE_EQUITY_GROUPS and series.freq == '日线' and series.market in EXCHANGE_ZONES:
        market = clock(series.market, when)
        completed = market['last']
        if market['state'] in CLOSED_STATES and market.get('last_close') and quote['session_date'] == completed:
            if daily and daily['period'] >= completed:
                return None
            try:
                close = dt.datetime.fromisoformat(market['last_close'])
                stamp = dt.datetime.fromisoformat(quote['stamp'])
                seen = dt.datetime.fromisoformat(quote['seen'])
                local_date = stamp.astimezone(ZoneInfo(EXCHANGE_ZONES[series.market])).date().isoformat()
                # A post-close quote for this completed session stays usable until the daily bar arrives.
                if local_date == completed and close <= stamp <= when and close <= seen <= when:
                    checked = usable_quote(quote, daily, when, max_age=when - close)
                    if checked:
                        return {**checked, 'session_closed': True}
            except (TypeError, ValueError):
                return None
    return usable_quote(quote, daily, when)


def latest_card_quote(quote, daily, market_close=None):
    if not quote or (daily and quote['session_date'] < daily['period'][:10]):
        return None
    if daily and market_close and quote['session_date'] == daily['period'][:10]:
        if dt.datetime.fromisoformat(quote['stamp']) <= dt.datetime.fromisoformat(market_close):
            return None
    change_pct, direction = price_change(quote['value'], quote['previous_close'])
    return {**quote, 'change_pct': change_pct, 'direction': direction}


def price_observation(series, rows, quote):
    if quote:
        return {'kind': 'quote', **{k: quote[k] for k in (
            'session_date', 'stamp', 'value', 'previous_close', 'change_pct', 'direction', 'source')},
            'name': series.name, 'unit': series.unit, 'session_closed': quote.get('session_closed', False)}
    if not rows or (series.group not in PRICE_GROUPS and series.market != 'VIX') or series.freq not in PRICE_DAILY_FREQS:
        return None
    last = rows[-1]
    previous = rows[-2] if len(rows) > 1 else None
    baseline = previous['value'] if previous else None
    change_pct, direction = price_change(last['value'], baseline)
    return {'kind': 'daily_observation', 'session_date': last['period'], 'value': last['value'],
            'previous_close': baseline, 'previous_session_date': previous['period'] if previous else None,
            'change_pct': change_pct, 'direction': direction, 'source': last.get('source') or series.source,
            'name': series.name, 'frequency': series.freq, 'unit': series.unit}
