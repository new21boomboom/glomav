"""Public Polymarket prediction market signals."""
import datetime as dt
import json
import math
import re
from collections import Counter
from urllib.parse import urlsplit

from . import feeds, store

MARKETS = 'https://gamma-api.polymarket.com/markets/keyset'
MARKET_TASK = 'polymarket_markets'
MAX_AGE = dt.timedelta(hours=2)
TOPICS = tuple((name, re.compile(pattern, re.I)) for name, pattern in (
    ('rates', r'\b(?:Fed|FOMC|ECB|BOJ|PBOC|central bank|federal reserve|interest rates?|rate cuts?|rate hikes?)\b'),
    ('macro', r'\b(?:inflation|CPI|PCE|GDP|recession|nonfarm payrolls?|unemployment|tariffs?|yen intervention)\b'),
    ('energy', r'\b(?:crude oil|brent|WTI|OPEC|oil stocks|oil prices?|diesel export)\b'),
    ('geopolitics', r'\b(?:ceasefire|strait of hormuz|trade deal|trade sanctions)\b'),
    ('markets', r'\b(?:S&P 500|Nasdaq|Dow Jones|gold price|silver price|gold reach|silver reach|VIX)\b'),
    ('crypto', r'\b(?:Bitcoin|Ethereum|BTC|ETH)\b'),
))


def timestamp(value):
    parsed = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if parsed.tzinfo is None:
        raise ValueError('Missing Polymarket time zone')
    return parsed.astimezone(store.UTC)


def number(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def market_signal(market, when):
    if not isinstance(market, dict) or not market.get('active') or market.get('closed') or not market.get('acceptingOrders'):
        return None
    question = ' '.join(str(market.get('question') or '').split())
    topic = next((name for name, pattern in TOPICS if pattern.search(question)), None)
    if not topic or len(question) > 240:
        return None
    try:
        updated = timestamp(market.get('updatedAt'))
        end = timestamp(market.get('endDate'))
        outcomes = market.get('outcomes')
        outcomes = json.loads(outcomes) if isinstance(outcomes, str) else outcomes
        prices = market.get('outcomePrices')
        prices = json.loads(prices) if isinstance(prices, str) else prices
    except (ValueError, TypeError):
        return None
    # Gamma's day change accompanies the first token. Only use Yes/No pairs in that order.
    if (outcomes != ['Yes', 'No'] or not isinstance(prices, list) or len(prices) != 2
            or not when-MAX_AGE <= updated <= when or end <= when):
        return None
    yes, no = map(number, prices)
    volume = number(market.get('volume24hr'))
    if (yes is None or no is None or not 0 <= yes <= 1 or not 0 <= no <= 1
            or abs(yes + no - 1) > .02 or volume is None or volume < 1000):
        return None
    ident = str(market.get('id') or '')
    slug = str(market.get('slug') or '')
    if not re.fullmatch(r'[0-9]{1,20}', ident) or not re.fullmatch(r'[a-z0-9-]{1,240}', slug):
        return None
    events = market.get('events')
    event_slug = events[0].get('slug', '') if isinstance(events, list) and events and isinstance(events[0], dict) else ''
    path = event_slug+'/'+slug if isinstance(event_slug, str) and re.fullmatch(r'[a-z0-9-]{1,240}', event_slug) and event_slug != slug else slug
    change = number(market.get('oneDayPriceChange'))
    return {'market_id': ident, 'question': question, 'topic': topic,
            'probability_pct': round(yes*100, 2),
            'change_24h_pp': round(change*100, 2) if change is not None and -1 <= change <= 1 else None,
            'volume_24h': round(volume, 2), 'updated_at': updated.isoformat(timespec='seconds'),
            'end_at': end.isoformat(timespec='seconds'), 'url': 'https://polymarket.com/event/'+path}


def fetch_markets():
    data = feeds.get(MARKETS, params={'active':'true', 'closed':'false', 'limit':100,
                                     'order':'volume24hr', 'ascending':'false'}, allow_redirects=False).json()
    when = dt.datetime.now(store.UTC)
    markets = data.get('markets') if isinstance(data, dict) else None
    if not markets or not isinstance(markets, list):
        raise ValueError('Polymarket market list missing')
    candidates = [signal for market in markets if (signal := market_signal(market, when))]
    if not candidates:
        raise ValueError('Polymarket returned no fresh, eligible markets')
    selected, counts, ids = [], Counter(), set()
    for signal in sorted(candidates, key=lambda item: -item['volume_24h']):
        topic, ident = signal['topic'], signal['market_id']
        if counts[topic] >= (3 if topic == 'rates' else 2) or ident in ids:
            continue
        selected.append(signal)
        counts[topic] += 1
        ids.add(ident)
        if len(selected) == 8:
            break
    return when.isoformat(timespec='seconds'), selected


def save_cache(db, feed, stamp, items):
    db.execute('''INSERT INTO polymarket_cache(feed,stamp,items) VALUES(?,?,?)
        ON CONFLICT(feed) DO UPDATE SET stamp=excluded.stamp,items=excluded.items
        WHERE excluded.stamp>=polymarket_cache.stamp''', (feed, stamp, store.dumps(items)))


def current_markets(db, when, config):
    if not config.get('sources', {}).get(MARKET_TASK, {}).get('enabled', True):
        return []
    row = db.execute('SELECT stamp,items FROM polymarket_cache WHERE feed=?', (MARKET_TASK,)).fetchone()
    if not row or not when-MAX_AGE <= timestamp(row['stamp']) <= when:
        return []
    return [item for item in json.loads(row['items'])
            if when-MAX_AGE <= timestamp(item['updated_at']) <= when < timestamp(item['end_at'])]


def chinese_titles(db, titles):
    titles = tuple(dict.fromkeys(titles))
    if not titles:
        return {}
    marks = ','.join('?' for _ in titles)
    return dict(db.execute(f'SELECT title,title_zh FROM polymarket_titles WHERE title IN ({marks})', titles))


def localized_markets(db, items):
    translations = chinese_titles(db, (item['question'] for item in items))
    return [{**item, 'question_zh': translations[item['question']]} if item['question'] in translations else item
            for item in items]


def pending_titles(db, when, config):
    questions = tuple(dict.fromkeys(item['question'] for item in current_markets(db, when, config)))
    translated = chinese_titles(db, questions)
    return [question for question in questions if question not in translated]
