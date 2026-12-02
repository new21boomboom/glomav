from . import runtime
"""Fetchers return validated observations/events before opening a DB transaction."""
import csv, datetime as dt, email.utils, io, json, math, os, re, subprocess, sys, time, unicodedata
import xml.etree.ElementTree as ET
from itertools import islice
from urllib.parse import quote,urljoin,urlparse
from zoneinfo import ZoneInfo
import requests, xlrd, openpyxl
from bs4 import BeautifulSoup
from icalendar import Calendar
from .catalog import (INDEX_QUOTES, SINA_CHINA_INDEXES, SINA_DOMESTIC_FUTURES,
                      SINA_OIL_FUTURES, SPOT_METAL_SYMBOLS, YAHOO_QUOTE_CODES)
from .store import UTC
from .timing import CN,NY,clock

BLS='https://api.bls.gov/publicAPI/v2/timeseries/data/'
NBS='https://www.stats.gov.cn/sj/zxfb/'
NBS_CALENDAR='https://www.stats.gov.cn/sj/fbrc/bnxxfb/'
PBC='https://www.pbc.gov.cn/goutongjiaoliu/113456/113469/index.html'
FED='https://www.federalreserve.gov/feeds/press_all.xml'
SEC_NEWS='https://www.sec.gov/rss/news/press.xml'
BOJ_NEWS='https://www.boj.or.jp/en/rss/whatsnew.xml'
ECB='https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml'
ECB_CALENDAR='https://www.ecb.europa.eu/press/calendars/mgcgc/html/index.en.html'
TREAS='https://home.treasury.gov/resource-center/data-chart-center/interest-rates/pages/xml'
TREAS_ARCHIVE=TREAS.removesuffix('pages/xml') + 'daily-treasury-rate-archives/'


def treasury_csv_url(real, year):
    curve = 'par-real-yield-curve' if real else 'par-yield-curve'
    return f'{TREAS_ARCHIVE}{curve}-rates-{year}.csv'

FRED_CSV='https://fred.stlouisfed.org/graph/fredgraph.csv'
TREASURY_SERIES={False:{'BC_2YEAR':('us2','DGS2'),'BC_10YEAR':('us10','DGS10')},
                 True:{'TC_10YEAR':('real10','DFII10')}}
KRAKEN='https://api.kraken.com/0/public/OHLC'
FED_MPT='https://www.atlantafed.org/research-and-data/data/market-probability-tracker'
XOOMAR_CALENDAR='https://xoomar.com/api/markets/calendar'
BEA_CALENDAR='https://www.bea.gov/news/schedule/ics/online-calendar-subscription.ics'
BOK_PRESS='https://www.bok.or.kr/eng/bbs/E0000634/news.rss?menuNo=400069'
BOK_WEEKLY='https://www.bok.or.kr/portal/bbs/P0001726/news.rss?menuNo=200039'
RBA_PRESS='https://www.rba.gov.au/rss/rss-cb-media-releases.xml'
RBA_COMING_UP='https://www.rba.gov.au/coming-up/index.html'
HKMA_PRESS='https://api.hkma.gov.hk/public/press-releases'
CBC_PRESS='https://www.cbc.gov.tw/en/lp-448-2.html'
BOC_PRESS='https://www.bankofcanada.ca/content_type/press-releases/feed/'
BOC_CALENDAR='https://www.bankofcanada.ca/core-functions/monetary-policy/key-interest-rate/'
BOJ_CALENDAR='https://www.boj.or.jp/en/about/calendar/'
RBI_PRESS='https://rbi.org.in/pressreleases_rss.xml'
SEOUL=ZoneInfo('Asia/Seoul')
TOKYO=ZoneInfo('Asia/Tokyo')
SYDNEY=ZoneInfo('Australia/Sydney')
TORONTO=ZoneInfo('America/Toronto')
INDIA=ZoneInfo('Asia/Kolkata')

def get(url,**kw):
    headers={'User-Agent':'Finboard/1.0 (personal market research)'};headers.update(kw.pop('headers',{}))
    r=requests.get(url,headers=headers,timeout=(5,22),**kw);r.raise_for_status();return r

def obs(key,date,val,url,amount=None,pub=None):return (key,str(date),float(val),url,None if amount is None else float(amount),pub)
def tag(e):return e.tag.split('}')[-1]

def bao():
    # BaoStock's socket is process-wide and can block indefinitely.
    r=subprocess.run([sys.executable,'-m','api.bao'],capture_output=True,text=True,check=True,timeout=85)
    return json.loads(r.stdout.split('FINBOARD_JSON\n')[-1]),[]

def yahoo_chart(symbol, history_range, interval):
    url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol,safe='')
    data=get(url,params={'range':history_range,'interval':interval},headers={'User-Agent':'Mozilla/5.0'}).json()
    return data['chart']['result'][0]


def market_index(key):
    symbol=INDEX_QUOTES[key][0]
    url='https://query1.finance.yahoo.com/v8/finance/chart/'+quote(symbol,safe='')
    result=yahoo_chart(symbol,'1y','1d');meta=result['meta']
    if meta.get('symbol')!=symbol or meta.get('instrumentType')!='INDEX':
        raise ValueError('Expected the requested market index')
    stamps=result.get('timestamp',[]);values=result['indicators']['quote'][0]['close']
    if len(stamps)!=len(values):raise ValueError('Index timestamp mismatch')
    zone=ZoneInfo(meta['exchangeTimezoneName']);rows=[]
    for stamp,value in zip(stamps,values):
        if value is None:continue
        if not math.isfinite(float(value)) or float(value)<=0:raise ValueError('Invalid index value')
        day=dt.datetime.fromtimestamp(stamp,UTC).astimezone(zone).date()
        rows.append(obs(key,day,value,url))
    if len(rows)<61:raise ValueError('Index history incomplete')
    return rows,[]

def positive_price(value):
    if isinstance(value,bool) or value is None:
        raise ValueError('Invalid quote price')
    price=float(value)
    if not math.isfinite(price) or price<=0:
        raise ValueError('Invalid quote price')
    return price


def quote_baseline(value):
    try:
        return positive_price(value)
    except (TypeError, ValueError):
        return None


def quote_stamp(stamp):
    if stamp.tzinfo is None or not dt.datetime(2000,1,1,tzinfo=UTC)<=stamp<=dt.datetime.now(UTC)+dt.timedelta(minutes=2):
        raise ValueError('Invalid upstream quote timestamp')
    return stamp.astimezone(UTC).isoformat(timespec='seconds')


VNDIRECT_HISTORY = 'https://dchart-api.vndirect.com.vn/dchart/history'
EASTMONEY_QUOTE = 'https://push2.eastmoney.com/api/qt/stock/get'


def vietnam_history():
    now = dt.datetime.now(UTC)
    data = get(VNDIRECT_HISTORY, params={'symbol':'VNINDEX','resolution':'D',
               'from':int((now-dt.timedelta(days=365)).timestamp()),'to':int(now.timestamp())},
               headers={'User-Agent':'Mozilla/5.0','Referer':'https://dstock.vndirect.com.vn/'}).json()
    stamps, closes = data.get('t', []), data.get('c', [])
    if data.get('s') != 'ok' or len(stamps) != len(closes):
        raise ValueError('Invalid VNDIRECT VN-Index history')
    local = now.astimezone(ZoneInfo('Asia/Ho_Chi_Minh'))
    last_closed = local.date() - dt.timedelta(days=local.hour < 15)
    rows = {}
    for stamp, value in zip(stamps, closes):
        day = dt.datetime.fromtimestamp(stamp, UTC).astimezone(local.tzinfo).date()
        if day <= last_closed and value is not None:
            rows[day] = obs('vnindex', day, positive_price(value), VNDIRECT_HISTORY)
    if len(rows) < 61:
        raise ValueError('VN-Index history incomplete')
    return [rows[day] for day in sorted(rows)], []


def with_index_quote_fallback(primary, fallback, market):
    now = dt.datetime.now(UTC)
    mark = clock(market, now)
    quote = None
    try:
        quote = primary()
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
        pass
    if quote and (mark['state'] != '交易中' or now - dt.datetime.fromisoformat(quote[3]) <= dt.timedelta(minutes=15)):
        return quote
    candidate = fallback()
    if quote and candidate[3] <= quote[3]:
        return quote
    return candidate


def eastmoney_index_quote(key):
    symbol, label = SINA_CHINA_INDEXES[key]
    code = symbol[2:]
    market = '1' if symbol.startswith('sh') else '0'
    data = get(EASTMONEY_QUOTE, params={'secid':f'{market}.{code}',
               'fields':'f43,f48,f57,f58,f59,f60,f86'},
               headers={'User-Agent':'Mozilla/5.0','Referer':'https://quote.eastmoney.com/'}).json()
    item = data.get('data') or {}
    if data.get('rc') != 0 or item.get('f57') != code or item.get('f58') != label:
        raise ValueError('Unexpected Eastmoney index instrument')
    digits = item['f59']
    if type(digits) is not int or not 0 <= digits <= 4:
        raise ValueError('Invalid Eastmoney index precision')
    stamp = dt.datetime.fromtimestamp(int(item['f86']), UTC)
    scale = 10 ** digits
    previous = quote_baseline(item.get('f60'))
    return (key, positive_price(item['f43']) / scale, previous / scale if previous else None,
            quote_stamp(stamp), stamp.astimezone(CN).date().isoformat(), '东方财富',
            f'https://quote.eastmoney.com/zs{code}.html', quote_baseline(item.get('f48')))


def china_index_quote(key):
    if SINA_CHINA_INDEXES[key][0].startswith('rt_hk'):
        return sina_index_quote(key)
    return with_index_quote_fallback(lambda: sina_index_quote(key), lambda: eastmoney_index_quote(key), 'XSHG')


def taiwan_index_quote():
    return with_index_quote_fallback(taiwan_quote, lambda: yahoo_quote('taiwan'), 'XTAI')


def kospi_quote():
    url = 'https://m.stock.naver.com/api/index/KOSPI/basic'
    data = get(url, headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://m.stock.naver.com/'}).json()
    market = data.get('stockExchangeType') or {}
    if data.get('itemCode') != 'KOSPI' or market.get('zoneId') != 'Asia/Seoul':
        raise ValueError('Unexpected Naver index instrument')
    price = positive_price(str(data.get('closePrice', '')).replace(',', ''))
    try:
        change = float(str(data.get('compareToPreviousClosePrice', '')).replace(',', ''))
    except ValueError:
        change = math.nan
    stamp = dt.datetime.fromisoformat(data['localTradedAt'])
    return ('kospi', price, quote_baseline(price - change), quote_stamp(stamp),
            stamp.astimezone(ZoneInfo('Asia/Seoul')).date().isoformat(), 'Naver Finance',
            'https://m.stock.naver.com/domestic/index/KOSPI/total')


def taiwan_quote():
    url = 'https://mis.twse.com.tw/stock/api/getStockInfo.jsp'
    data = get(url, params={'ex_ch': 'tse_t00.tw', 'json': '1', 'delay': '0'},
               headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://mis.twse.com.tw/stock/index.jsp'}).json()
    quotes = data.get('msgArray') or []
    item = next((row for row in quotes if row.get('ch') == 't00.tw'), None)
    if data.get('rtcode') != '0000' or not item or item.get('n') != '發行量加權股價指數':
        raise ValueError('Unexpected TWSE index response')
    stamp = dt.datetime.fromtimestamp(int(item['tlong']) / 1000, UTC)
    session_date = stamp.astimezone(ZoneInfo('Asia/Taipei')).date()
    if item.get('d') != session_date.strftime('%Y%m%d'):
        raise ValueError('TWSE quote date mismatch')
    return ('taiwan', positive_price(item['z']), quote_baseline(item.get('y')), quote_stamp(stamp),
            session_date.isoformat(), '台湾证券交易所',
            'https://mis.twse.com.tw/stock/index.jsp')


class YahooQuoteError(ValueError):
    pass


def yahoo_quote_row(key, meta):
    symbol, instrument_type = YAHOO_QUOTE_CODES[key]
    symbols = (symbol, 'USDJPY=X') if key == 'usdjpy' else (symbol,)
    if meta.get('symbol') not in symbols or meta.get('instrumentType') != instrument_type:
        raise YahooQuoteError('Yahoo quote instrument mismatch')
    expected_currency = {'eurusd':'USD','usdcny':'CNY','usdjpy':'JPY'}.get(key)
    if expected_currency and meta.get('currency') not in (None, expected_currency):
        raise YahooQuoteError('Yahoo quote currency mismatch')
    try:
        stamp = dt.datetime.fromtimestamp(meta['regularMarketTime'], UTC)
        session = stamp.astimezone(ZoneInfo(meta['exchangeTimezoneName'])).date().isoformat()
        price = positive_price(meta['regularMarketPrice'])
        quoted_at = quote_stamp(stamp)
    except (TypeError, ValueError, KeyError, OverflowError, OSError) as exc:
        raise YahooQuoteError('Yahoo quote invalid price or timestamp') from exc
    previous = quote_baseline(meta.get('previousClose')) or quote_baseline(meta.get('chartPreviousClose'))
    return (key, price, previous, quoted_at, session, 'Yahoo Finance',
            'https://finance.yahoo.com/quote/'+quote(symbol,safe='')+'/')


def yahoo_quote(key):
    symbol, _ = YAHOO_QUOTE_CODES[key]
    try:
        return yahoo_quote_row(key, yahoo_chart(symbol,'1d','1m')['meta'])
    except (requests.RequestException, ValueError, TypeError, KeyError, IndexError):
        if key not in ('usdjpy', 'nqintel', 'vix'):
            raise
    url = 'https://query2.finance.yahoo.com/v8/finance/chart/'+quote(symbol,safe='')
    response = get(url, params={'range':'1d','interval':'1m'}, headers={'User-Agent':'Mozilla/5.0'})
    try:
        return yahoo_quote_row(key, response.json()['chart']['result'][0]['meta'])
    except (TypeError, KeyError, IndexError) as exc:
        raise YahooQuoteError('Yahoo quote response incomplete') from exc


SINA_MARKET_HEADERS = {'Referer': 'https://finance.sina.com.cn/', 'User-Agent': 'Mozilla/5.0'}


def sina_quote_fields(symbol):
    url = 'https://hq.sinajs.cn/?list=' + symbol
    response = get(url, headers=SINA_MARKET_HEADERS).content.decode('gb18030')
    match = re.search(r'var hq_str_' + re.escape(symbol) + r'="([^"\r\n]+)";', response)
    if not match:
        raise ValueError(f'Missing Sina quote for {symbol}')
    return match[1].split(',')


def sina_quote_row(key, price, previous, date, time, url):
    stamp = dt.datetime.fromisoformat(date.replace('/', '-') + 'T' + time).replace(tzinfo=CN)
    return (key, positive_price(price), quote_baseline(previous), quote_stamp(stamp),
            stamp.date().isoformat(), 'Sina Finance', url)


def spot_metal_quote(key):
    symbol = SPOT_METAL_SYMBOLS[key]
    fields = sina_quote_fields('hf_' + symbol)
    label = '伦敦金' if symbol == 'XAU' else '伦敦银'
    if len(fields) != 14 or not fields[-1].startswith(label):
        raise ValueError('Unexpected Sina spot metal quote format')
    return sina_quote_row(key, fields[0], fields[1], fields[12], fields[6], sina_futures_page(symbol))


def sina_futures_page(symbol):
    return 'https://finance.sina.com.cn/futures/quotes/' + symbol + '.shtml'


def sina_jsonp_list(response):
    start, end = response.find('['), response.rfind(']')
    if start < 0 or end <= start:
        raise ValueError('Missing Sina historical data')
    return json.loads(response[start:end + 1])


def daily_prices(key, bars, cutoff, url):
    values = {}
    for date, value, volume in bars:
        day = dt.date.fromisoformat(date)
        if day < cutoff:
            values[day] = (positive_price(value), volume)
    if len(values) < 61 or (cutoff - max(values)).days > 10:
        raise ValueError(f'{key} history incomplete or stale')
    return [obs(key, day, price, url, volume) for day, (price, volume) in sorted(values.items())], []


def spot_metal_history(key):
    return sina_global_history(key, SPOT_METAL_SYMBOLS[key])


def sina_global_history(key, symbol):
    now = dt.datetime.now(UTC)
    today = now.astimezone(CN).date()
    request_date = f'{today.year}_{today.month}_{today.day}'
    url = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/'
           f'var%20_S{request_date}=/GlobalFuturesService.getGlobalFuturesDailyKLine')
    payload = get(url, headers=SINA_MARKET_HEADERS,
                  params={'symbol': symbol, '_': request_date, 'source': 'web'}).text
    bars = ((item['date'], item['close'], None)
            for item in sina_jsonp_list(payload))
    # The feed includes a provisional daily bar for the current session.
    return daily_prices(key, bars, now.astimezone(NY).date(), sina_futures_page(symbol))


def sina_domestic_futures_quote(key):
    symbol, label, _ = SINA_DOMESTIC_FUTURES[key]
    fields = sina_quote_fields('nf_' + symbol)
    if len(fields) < 18 or not fields[0].startswith(label) or not re.fullmatch(r'\d{6}', fields[1]):
        raise ValueError('Unexpected Sina domestic futures quote')
    time = ':'.join(fields[1][i:i + 2] for i in (0, 2, 4))
    return sina_quote_row(key, fields[8], fields[10], fields[17], time, sina_futures_page(symbol))


def sina_domestic_futures_history(key):
    symbol, _, value_field = SINA_DOMESTIC_FUTURES[key]
    url = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_S=/'
           'InnerFuturesNewService.getDailyKLine')
    payload = get(url, headers=SINA_MARKET_HEADERS, params={'symbol': symbol}).text
    bars = ((item['d'], item[value_field], item.get('v') if key == 'au_main' else None)
            for item in sina_jsonp_list(payload)
            if item.get(value_field) and float(item[value_field]) > 0)
    now = dt.datetime.now(CN)
    # The domestic day session ends at 15:00 local time.
    cutoff = now.date() + dt.timedelta(days=int(now.hour >= 15))
    return daily_prices(key, bars, cutoff, sina_futures_page(symbol))


def sina_oil_quote(key):
    symbol, label = SINA_OIL_FUTURES[key]
    fields = sina_quote_fields('hf_' + symbol)
    if len(fields) < 14 or not fields[13].startswith(label):
        raise ValueError('Unexpected Sina oil futures quote')
    return sina_quote_row(key, fields[0], fields[7], fields[12], fields[6], sina_futures_page(symbol))


def sina_index_quote(key):
    symbol, label = SINA_CHINA_INDEXES[key]
    fields = sina_quote_fields(symbol)
    if symbol.startswith('rt_hk'):
        if len(fields) < 19 or fields[1] != label:
            raise ValueError('Unexpected Sina Hong Kong index quote')
        page = 'https://finance.sina.com.cn/realstock/company/hk' + symbol[5:] + '/nc.shtml'
        return sina_quote_row(key, fields[6], fields[3], fields[17], fields[18], page)
    if len(fields) < 32 or fields[0] != label:
        raise ValueError('Unexpected Sina mainland index quote')
    page = 'https://finance.sina.com.cn/realstock/company/' + symbol + '/nc.shtml'
    quote = sina_quote_row(key, fields[3], fields[2], fields[30], fields[31], page)
    amount = float(fields[9]) if fields[9] and float(fields[9]) > 0 else None
    return (*quote, amount)


SINA_DXY_PAGE = 'https://finance.sina.com.cn/money/forex/hq/DINIW.shtml'


def sina_dxy_quote():
    fields = sina_quote_fields('DINIW')
    if len(fields) != 11 or fields[9] != '美元指数':
        raise ValueError('Unexpected Sina dollar index quote')
    return sina_quote_row('dxy', fields[8], fields[3], fields[10], fields[0], SINA_DXY_PAGE)


def sina_dxy_history():
    url = ('https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_fx=/'
           'NewForexService.getDayKLine')
    payload = get(url, headers=SINA_MARKET_HEADERS, params={'symbol': 'DINIW'}).text
    match = re.search(r'var _fx=\("([^"\r\n]+)"\);', payload)
    if not match:
        raise ValueError('Missing Sina dollar index history')
    fields = (line.split(',') for line in match[1].split('|'))
    bars = ((row[0], row[4], None) for row in fields)
    return daily_prices('dxy', bars, dt.datetime.now(NY).date(), SINA_DXY_PAGE)


def cboe_vix_history():
    url = 'https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv'
    records = csv.DictReader(io.StringIO(get(url).text))
    bars = ((dt.datetime.strptime(row['DATE'], '%m/%d/%Y').date().isoformat(), row['CLOSE'], None)
            for row in records)
    return daily_prices('vix', bars, dt.datetime.now(NY).date(), url)


def hang_seng_tech():
    url='https://push2his.eastmoney.com/api/qt/stock/kline/get'
    data=get(url,params={'secid':'124.HSTECH','klt':101,'fqt':0,'lmt':250,'end':'20500101','fields1':'f1,f2,f3,f4,f5,f6','fields2':'f51,f52,f53,f54,f55,f56'}).json()['data']
    if data.get('code')!='HSTECH' or data.get('market')!=124 or data.get('name')!='恒生科技指数':
        raise ValueError('Expected Hang Seng TECH index')
    rows=[]
    for line in data.get('klines',[]):
        day,opening,close,*rest=line.split(',')
        dt.date.fromisoformat(day)
        if float(close)<=0:raise ValueError('Invalid index close')
        rows.append(obs('hstech',day,close,url+'?secid=124.HSTECH'))
    if len(rows)<61:raise ValueError('Hang Seng TECH history incomplete')
    return rows,[]

def shfe_gold():
    from concurrent.futures import ThreadPoolExecutor
    from . import store
    # Separate series prevents mixing ETF and futures histories.
    with store.session() as db:existing=store.history(db,'au_main',130)
    days=10 if len(existing)>=61 else 210
    today=dt.datetime.now(CN).date()
    dates=[today-dt.timedelta(days=i) for i in range(days) if (today-dt.timedelta(days=i)).weekday()<5]
    def fetch_day(day):
        url=f'https://www.shfe.com.cn/data/tradedata/future/dailydata/kx{day:%Y%m%d}.dat'
        try:payload=get(url).json()
        except (requests.RequestException,ValueError):return None
        contracts=[x for x in payload.get('o_curinstrument',[]) if str(x.get('PRODUCTID','')).strip()=='au_f' and re.fullmatch(r'\d{4}',str(x.get('DELIVERYMONTH','')).strip()) and float(x.get('CLOSEPRICE') or 0)>0 and float(x.get('VOLUME') or 0)>0]
        if not contracts:return None
        main=max(contracts,key=lambda x:(float(x['VOLUME']),float(x.get('OPENINTEREST') or 0)))
        return obs('au_main',day,main['CLOSEPRICE'],url+'#au'+str(main['DELIVERYMONTH']),main['VOLUME'])
    with ThreadPoolExecutor(max_workers=6) as pool:rows=[row for row in pool.map(fetch_day,dates) if row]
    if not rows or (len(existing)<61 and len(rows)<61):raise ValueError('SHFE gold history incomplete')
    return sorted(rows,key=lambda row:row[1]),[]

def shfe_silver():
    today=dt.date.today();rows=[]
    for offset in range(210):
        day=today-dt.timedelta(days=offset)
        if day.weekday()>4:continue
        url=f'https://www.shfe.com.cn/data/tradedata/future/dailydata/kx{day:%Y%m%d}.dat'
        try:payload=get(url).json()
        except requests.RequestException:continue
        contracts=[x for x in payload.get('o_curinstrument',[]) if x.get('PRODUCTID')=='ag_f' and x.get('SETTLEMENTPRICE')]
        if contracts:
            main=max(contracts,key=lambda x:x.get('VOLUME') or 0)
            rows.append(obs('silver',day,main['SETTLEMENTPRICE'],url))
        if len(rows)>=100:break
        time.sleep(.08)
    if len(rows)<61:raise ValueError('SHFE silver history incomplete')
    return sorted(rows,key=lambda row:row[1]),[]

def completed_kraken_bars(payload, interval, when=None):
    if payload.get('error'):
        raise ValueError('Kraken response error')
    bars=next(v for k,v in payload['result'].items() if k!='last')
    # Kraken always includes the current, uncommitted candle as its last row.
    completed=bars[:-1]
    if when is None:
        return completed
    cutoff=when.timestamp()-interval*60
    return [bar for bar in completed if bar[0]<=cutoff]


def kraken(key,interval):
    r=get(KRAKEN,params={'pair':'XBTUSD' if key=='btc' else 'ETHUSD','interval':interval}); j=r.json()
    bars=completed_kraken_bars(j,interval)
    rows=[]
    for b in bars[-120:]:
        t=dt.datetime.fromtimestamp(b[0],UTC); period=t.date() if interval==1440 else (t+dt.timedelta(minutes=5)).isoformat(timespec='seconds')
        rows.append(obs(key if interval==1440 else key+'_5m',period,b[4],r.url))
    return rows,[]

def treasury_xml(content, fields, start, end, url):
    rows = []
    for entry in ET.fromstring(content).iter():
        if tag(entry) != 'properties':
            continue
        record = {tag(child):child.text for child in entry}
        date = (record.get('NEW_DATE') or '')[:10]
        if not date or not start <= dt.date.fromisoformat(date) <= end:
            continue
        for field, (key, _) in fields.items():
            if record.get(field):
                rows.append(obs(key, date, record[field], url))
    return rows


def treasury_complete(rows, fields, start, end):
    expected = {key for key, _ in fields.values()}
    batches = {}
    for row in rows:
        if start <= dt.date.fromisoformat(row[1]) <= end:
            batch = batches.setdefault(row[1], {})
            if math.isfinite(row[2]):
                batch[row[0]] = row
    complete = [(period,batch) for period,batch in sorted(batches.items()) if expected <= batch.keys()]
    if not complete or complete[-1][0] != max(batches) or (end-dt.date.fromisoformat(complete[-1][0])).days > 7:
        raise ValueError('Treasury yield data missing or too old')
    result = []
    for _, batch in complete:
        result.extend(batch.values())
        if 'us10' in batch:
            long, short = batch['us10'], batch['us2']
            result.append(obs('us10_2', long[1], round((long[2] - short[2]) * 100, 2), long[3]))
    return result


def treasury_csv(content, real, start, end, url):
    columns = {'10 YR':'real10'} if real else {'2 YR':'us2','10 YR':'us10'}
    reader = csv.DictReader(io.StringIO(content.lstrip('﻿')))
    headers = {name.strip().upper():name for name in (reader.fieldnames or [])}
    if not {'DATE', *columns} <= headers.keys():
        raise ValueError('Treasury CSV missing required rate columns')
    rows = []
    for record in reader:
        date = dt.datetime.strptime((record[headers['DATE']] or '').strip(), '%m/%d/%Y').date()
        if not start <= date <= end:
            continue
        for header, key in columns.items():
            value = (record[headers[header]] or '').strip()
            # Match Treasury TextView's two decimals. Track missing rows for validation only.
            rate = math.nan if value in ('', 'N/A', '-') else round(float(value),2)
            rows.append(obs(key, date, rate, url))
    return rows


def treasury(real, allow_mirror=True):
    today = dt.datetime.now(NY).date()
    start = today - dt.timedelta(days=150)
    fields = TREASURY_SERIES[real]
    kind = 'real' if real else 'nominal'
    try:
        rows = []
        for year in range(start.year, today.year + 1):
            url = treasury_csv_url(real,year)
            rows.extend(treasury_csv(get(url).text, real, start, today, url))
        return treasury_complete(rows, fields, start, today), []
    except (requests.RequestException, ValueError, TypeError) as exc:
        if not allow_mirror:
            raise
        import logging
        response = getattr(exc, 'response', None)
        logging.getLogger(__name__).warning('Treasury %s CSV unavailable (%s); checking FRED H.15',
            kind, f'HTTP {response.status_code}' if response is not None else type(exc).__name__)
    rows = []
    for key, code in fields.values():
        response = get(FRED_CSV, params={'id':code, 'cosd':start.isoformat()})
        for record in csv.DictReader(io.StringIO(response.text)):
            if record.get(code) not in (None, '', '.', 'NA'):
                rows.append(obs(key, record.get('observation_date') or record['DATE'], record[code],
                                f'https://fred.stlouisfed.org/series/{code}'))
    return treasury_complete(rows, fields, start, today), []

def ecb_bond_yield():
    url='https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y'
    response=get(url,params={'lastNObservations':130,'format':'csvdata'})
    rows=[]
    for row in csv.DictReader(io.StringIO(response.text)):
        if not row.get('OBS_VALUE'):continue
        day=dt.date.fromisoformat(row['TIME_PERIOD'])
        value=float(row['OBS_VALUE'])
        if not math.isfinite(value):raise ValueError('invalid ECB bond yield')
        rows.append(obs('ea_aaa10',day,value,response.url))
    if len(rows)<60:raise ValueError('ECB bond yield history incomplete')
    return rows,[]

def fed_probabilities():
    html=get(FED_MPT).text
    meeting_match=re.search(r'\bvar\s+contract1_startDate\s*=\s*(\[[^;]+\]);',html)
    if not meeting_match:raise ValueError('Atlanta Fed MPT meeting date missing')
    meeting=json.loads(meeting_match.group(1))
    if not isinstance(meeting,list) or not meeting or not re.fullmatch(r'20\d{2}-\d{2}-\d{2}',meeting[0]):
        raise ValueError('Atlanta Fed MPT meeting date invalid')
    rows=[]
    for series,suffix in (('fed_hike_prob','Hike'),('fed_cut_prob','Cut')):
        match=re.search(rf'\bvar\s+contract1_Probs{suffix}\s*=\s*(\[[\s\S]*?\]);',html)
        if not match:raise ValueError(f'Atlanta Fed MPT {suffix} probabilities missing')
        values=json.loads(match.group(1))
        if not isinstance(values,list) or not values:raise ValueError(f'Atlanta Fed MPT {suffix} probabilities empty')
        for entry in values:
            if not isinstance(entry,list) or len(entry)!=2:raise ValueError('Atlanta Fed MPT probability schema changed')
            day=dt.date.fromisoformat(entry[0])
            probability=float(entry[1])
            if not 0<=probability<=100:raise ValueError('Atlanta Fed MPT probability out of range')
            rows.append(obs(series,day,probability,FED_MPT,pub=meeting[0]))
    return rows,[]


def fx():
    root=ET.fromstring(get(ECB).content);rows=[]
    for e in root.iter():
        if 'time' not in e.attrib:continue
        v={c.get('currency'):float(c.get('rate')) for c in e};day=e.get('time')
        for k,q in [('eurusd',v['USD']),('usdcny',v['CNY']/v['USD']),('usdjpy',v['JPY']/v['USD'])]:rows.append(obs(k,day,q,ECB))
    return rows,[]

def energy(key,code):
    u=f'https://www.eia.gov/dnav/pet/hist_xls/{code}.xls'; book=xlrd.open_workbook(file_contents=get(u).content);sh=book.sheet_by_index(1)
    if str(sh.cell_value(1,1)).upper()!=code[:-1].upper():raise ValueError('EIA series identifier changed')
    return [obs(key,xlrd.xldate_as_datetime(sh.cell_value(i,0),book.datemode).date(),sh.cell_value(i,1),u) for i in range(max(3,sh.nrows-130),sh.nrows) if sh.cell_type(i,1)==xlrd.XL_CELL_NUMBER],[]

def nav(symbol):
    u=f'https://www.ssga.com/library-content/products/fund-data/etfs/us/navhist-us-en-{symbol}.xlsx';w=openpyxl.load_workbook(io.BytesIO(get(u).content),read_only=True,data_only=True)
    try:
        it=w.active.values;head=list(islice(it,4));
        if str(head[1][1]).upper()!=symbol.upper() or 'NAV' not in str(head[-1][1]).upper():raise ValueError('NAV header changed')
        rows=[]
        for row in islice(it,140):
            val=row[0];day=val.date() if isinstance(val,dt.datetime) else dt.datetime.strptime(val,'%d-%b-%Y').date()
            rows.append(obs(symbol+'_nav',day,row[1],u))
        return rows,[]
    finally:w.close()

def alpaca(frame):
    syms=['SPY','QQQ','SOXX','VGK','EWJ','GLD']; t=dt.datetime.now(UTC); daily=frame=='1Day'; last=clock('XNYS')['last']; rows=[]; token=None
    params={'symbols':','.join(syms),'timeframe':frame,'start':(t-dt.timedelta(days=145 if daily else 4)).date().isoformat(),'feed':'iex','limit':10000,'adjustment':'split'}
    url='https://data.alpaca.markets/v2/stocks/bars';headers={'APCA-API-KEY-ID':runtime.secret('alpaca_key'),'APCA-API-SECRET-KEY':runtime.secret('alpaca_secret')}
    while True:
        j=get(url,headers=headers,params=params).json()
        for key, bars in j['bars'].items():
            for b in bars[-130:]:
                ts=dt.datetime.fromisoformat(b['t'].replace('Z','+00:00')); day=ts.astimezone(NY).date().isoformat();end=ts+dt.timedelta(minutes=5)
                if daily and day<=(last or ''):rows.append(obs(key,day,b['c'],url))
                elif not daily and end<=t:rows.append(obs(key+'_5m',end.isoformat(timespec='seconds'),b['c'],url))
        token=j.get('next_page_token');
        if not token:break
        params['page_token']=token
    return rows,[]

CPI_CHANGE_BASES = {
    'uscpi_mom': ('uscpi',1), 'uscore_mom': ('uscore',1),
    'uscpi_yoy': ('uscpi',12), 'uscore_yoy': ('uscore',12),
}


def cpi_base_period(period, months):
    year, month = map(int, period.split('-'))
    year, month = divmod(year * 12 + month - 1 - months, 12)
    return f'{year:04d}-{month+1:02d}'


def bls(availability=None):
    keys={'CUSR0000SA0':'uscpi','CUSR0000SA0L1E':'uscore','CES0000000001':'jobs','LNS14000000':'unemp','CES0500000003':'wages'}
    unadjusted={'CUUR0000SA0':'uscpi_nsa','CUUR0000SA0L1E':'uscore_nsa'}
    code_map={**keys,**unadjusted}
    response=requests.post(BLS,json={'seriesid':list(code_map)},timeout=(5,22));response.raise_for_status();payload=response.json()
    if payload.get('status')!='REQUEST_SUCCEEDED':raise ValueError('BLS quota or service unavailable')
    rows=[]; unavailable=set()
    for series in payload['Results']['series']:
        code=series['seriesID'];key=code_map.get(code)
        if not key:continue
        for d in series['data']:
            if not re.fullmatch('M(0[1-9]|1[0-2])',d['period']):
                continue
            period = d['year']+'-'+d['period'][1:]
            if d['value'] not in ('-', '—', ''):
                rows.append(obs(key,period,d['value'],BLS+code))
            elif key in ('uscpi','uscore','uscpi_nsa','uscore_nsa') and any(note.get('code') == 'X' for note in (d.get('footnotes') or []) if isinstance(note,dict)):
                unavailable.add((key,period))
    values={key:{r[1]:r[2] for r in rows if r[0]==key} for key in code_map.values()}
    if any(not values[key] for key in keys.values()):raise ValueError('BLS incomplete response')
    rows=[r for r in rows if r[0] in keys.values() and r[0]!='wages']
    for target,(parent,months) in {**CPI_CHANGE_BASES,'wages_mom':('wages',1)}.items():
        # Match the BLS press release: seasonally adjusted monthly, unadjusted annual.
        source = f'{parent}_nsa' if months==12 else parent
        latest = max(values[parent])
        for period,value in values[source].items():
            previous = cpi_base_period(period, months)
            baseline = values[source].get(previous)
            if baseline and baseline>0:
                rows.append(obs(target,period,round(100*(value/baseline-1),4),BLS+next(c for c,k in code_map.items() if k==source)))
            elif availability is not None and target in CPI_CHANGE_BASES and period == latest and (source,previous) in unavailable:
                availability[target] = (period,previous)
    for period,value in values['jobs'].items():
        year,month=map(int,period.split('-'))
        previous=f'{year-1:04d}-{12:02d}' if month==1 else f'{year:04d}-{month-1:02d}'
        if previous in values['jobs']:
            rows.append(obs('jobs_delta',period,value-values['jobs'][previous],BLS+'CES0000000001'))
    return rows,[]

def fred():
    series={'DTWEXBGS':'dollar','BAMLH0A0HYM2':'hy_oas','NASDAQNQINTEL':'nqintel','NASDAQNQROBO':'nqrobo'};rows=[]
    for code,key in series.items():
        u='https://fred.stlouisfed.org/graph/fredgraph.csv'
        for line in get(u,params={'id':code,'cosd':(dt.date.today()-dt.timedelta(days=180)).isoformat()}).text.splitlines()[1:]:
            fields=line.split(',',1)
            if len(fields)==2 and fields[1] not in ('.','','NA'):
                rows.append(obs(key,fields[0],fields[1],f'https://fred.stlouisfed.org/series/{code}'))
    if {r[0] for r in rows}!=set(series.values()):raise ValueError('FRED daily series incomplete')
    return rows,[]

def bis(region):
    u=f'https://stats.bis.org/api/v1/data/WS_CBPOL/M.{region}?lastNObservations=36';key='cnrate' if region=='CN' else 'usrate'
    return [obs(key,x.attrib['TIME_PERIOD'],x.attrib['OBS_VALUE'],u) for x in ET.fromstring(get(u).content).iter() if tag(x)=='Obs' and 'OBS_VALUE' in x.attrib],[]

def hkma():
    u='https://api.hkma.gov.hk/public/market-data-and-statistics/monthly-statistical-bulletin/financial/capital-market-statistics?pagesize=60'
    return [obs('hsi',x['end_of_month'],x['eq_mkt_hs_index'],u) for x in get(u).json()['result']['records'] if x['eq_mkt_hs_index'] is not None],[]

def event(title,stamp,source,url,kind='official',topic='宏观政策',*,period_label=None,previous=None,forecast=None,actual=None,unit=None):
    parsed=urlparse(url)
    if parsed.scheme not in ('https','http') or not parsed.netloc:raise ValueError('invalid event link')
    metadata=tuple(str(value).strip()[:160] if value is not None and str(value).strip() else None
                   for value in (period_label,previous,forecast,actual,unit))
    return (re.sub(r'\s+',' ',title).strip()[:250],stamp,source,url,kind,topic,*metadata)

def federal():
    events=[]
    for x in ET.fromstring(get(FED).content).iter('item'):
        d={tag(c):c.text for c in x};title=d['title'];lower=title.lower()
        if not any(word in lower for word in ('monetary','interest rate','fomc','beige book','inflation','reserve bank operations','financial stability','balance sheet')):continue
        stamp=email.utils.parsedate_to_datetime(d['pubDate']).astimezone(UTC).isoformat()
        events.append(event(title,stamp,'美联储',d['link'],topic='美国政策'))
    return [],events

def nbs_index(url):
    result={}
    for a in BeautifulSoup(get(url).content,'html.parser').select('li a[href]'):
        link=urljoin(url,a['href']); title=a.get('title') or a.get_text(strip=True);day=re.search(r'\b20\d{2}-\d{2}-\d{2}\b',a.parent.get_text(' ',strip=True))
        if urlparse(link).hostname=='www.stats.gov.cn' and day and title and not title.endswith('...'):
            result[link]=(title,day.group())
    if not result:raise ValueError('NBS listing not parsed')
    return result

NBS_KEYS={'cncpi':'居民消费价格','pmi':'中国采购经理指数运行情况','industry':'规模以上工业增加值','retail':'社会消费品零售总额'}

def chinese_news():
    events=[event(title,day,'国家统计局',url,topic='中国经济') for url,(title,day) in nbs_index(NBS).items() if any(word in title for word in NBS_KEYS.values()) or '经济运行' in title]
    return [],events

def pboc_news():
    events=[]; root=BeautifulSoup(get(PBC).content,'html.parser')
    for a in root.select('a[href]'):
        m=re.search(r'/(20\d\d)(\d\d)(\d\d)(\d\d)(\d\d)\d+/index\.html',a['href']);title=a.get_text(' ',strip=True)
        if m and title and any(k in title for k in ('利率','公告','金融统计','货币政策','金融市场','金融稳定','流动性')):
            y,mo,d,h,mi=map(int,m.groups()); t=dt.datetime(y,mo,d,h,mi,tzinfo=CN).astimezone(UTC)
            events.append(event(title,t.isoformat(),'中国人民银行',urljoin(PBC,a['href']),topic='中国政策'))
    if not events:raise ValueError('PBOC listing not parsed')
    return [],events

def china_macro(backfill=False):
    listings={}
    for url in [NBS]+([urljoin(NBS,f'index_{i}.html') for i in range(1,4)] if backfill else []):listings.update(nbs_index(url))
    todo={}
    for url,(title,day) in sorted(listings.items(),key=lambda x:x[1][1],reverse=True):
        key=next((k for k,v in NBS_KEYS.items() if v in title),None)
        m=re.search(r'(20\d{2})年(?:\d{1,2}[—–－-])?(\d{1,2})月',title)
        if key and m:
            year,month=map(int,m.groups());todo.setdefault((key,year,month),(url,title,day))
    rows=[]
    for (key,year,month),(url,title,day) in todo.items():
        text=title
        if key in ('pmi','retail'):
            root=BeautifulSoup(get(url).content,'html.parser');body=root.select_one('.TRS_Editor, .trs_editor, .TRS_UEDITOR, #zoom, .article-content')
            if not body:continue
            text=re.sub(r'\s+','',unicodedata.normalize('NFKC',body.get_text(' ',strip=True)))
        expr={'cncpi':r'同比(上涨|下降)(\d+(?:\.\d+)?)%', 'industry':r'(增长|下降)(\d+(?:\.\d+)?)%', 'pmi':r'制造业采购经理指数\(PMI\)为(\d+(?:\.\d+)?)%', 'retail':rf'(?<![0-9—–－-]){month}月份[,，]?社会消费品零售总额[\d.]+亿元[,，]?同比(增长|下降)(\d+(?:\.\d+)?)%'}[key]
        m=re.search(expr,text)
        if key=='cncpi' and '同比持平' in text:value=0
        elif m:value=float(m.groups()[-1])*(-1 if m.group(1)=='下降' else 1)
        else:continue
        # A combined January–February bulletin is not a February-only observation.
        if key=='industry' and re.search(r'年\d+[—–－-]\d+月',title):continue
        rows.append(obs(key,f'{year}-{month:02}',value,url,pub=day))
    if not rows:raise ValueError('NBS indicators not parsed')
    return rows,[]

def bls_calendar():
    u='https://www.bls.gov/schedule/news_release/bls.ics';events=[]; today=dt.datetime.now(UTC).date()
    for x in Calendar.from_ical(get(u).content).walk('VEVENT'):
        title=str(x.get('SUMMARY',''));begin=x.decoded('DTSTART');date=begin.date() if isinstance(begin,dt.datetime) else begin
        if not today<=date<=today+dt.timedelta(days=35):continue
        if not any(k in title for k in ('Employment Situation','Consumer Price Index','Job Openings','Producer Price Index')):continue
        stamp=begin.astimezone(UTC).isoformat() if isinstance(begin,dt.datetime) else begin.isoformat()
        link=str(x.get('URL') or 'https://www.bls.gov/schedule/news_release/');events.append(event(title,stamp,'美国 BLS',link,'calendar','美国数据'))
    return [],events

def parse_xoomar_calendar(payload,today=None):
    rows=payload.get('data') if isinstance(payload,dict) else None
    if not isinstance(rows,list):raise ValueError('XOOMAR calendar response missing data')
    today=today or dt.datetime.now(UTC).date();end=today+dt.timedelta(days=35);events=[]
    agencies={'bea':'BEA','bls':'BLS','census':'美国人口普查局','dol':'美国劳工统计局','fed':'美联储','treasury':'美国财政部'}
    for row in rows:
        if not isinstance(row,dict) or row.get('importance') not in ('high','med','medium'):continue
        agency=row.get('source');title=row.get('eventName');scheduled=row.get('scheduledAt');url=row.get('canonicalUrl') or payload.get('canonicalUrl')
        if agency not in agencies or not isinstance(title,str) or not title.strip() or not isinstance(scheduled,str):continue
        try:stamp=dt.datetime.fromisoformat(scheduled.replace('Z','+00:00'))
        except ValueError:continue
        if stamp.tzinfo is None:continue
        if not today<=stamp.astimezone(UTC).date()<=end:continue
        if not isinstance(url,str):continue
        parsed=urlparse(url)
        if parsed.scheme!='https' or parsed.hostname!='xoomar.com':continue
        period=row.get('periodLabel')
        if isinstance(period,str) and period.strip():title=f'{title.strip()} · {period.strip()}'
        events.append(event(title,stamp.astimezone(UTC).isoformat(),f'XOOMAR · {agencies[agency]}',url,'calendar','美国政策' if agency=='fed' else '美国数据',
                            period_label=period,previous=row.get('previous'),forecast=row.get('forecast'),actual=row.get('actual'),unit=row.get('unit')))
    return events

def parse_bea_calendar(content,today=None):
    today=today or dt.datetime.now(UTC).date();end=today+dt.timedelta(days=35);items=[]
    for entry in Calendar.from_ical(content).walk('VEVENT'):
        title=str(entry.get('SUMMARY','')).strip();lower=title.lower()
        if not any(term in lower for term in ('gross domestic product','personal income and outlays')):continue
        begin=entry.decoded('DTSTART');date=begin.date() if isinstance(begin,dt.datetime) else begin
        if not today<=date<=end:continue
        stamp=begin.astimezone(UTC).isoformat() if isinstance(begin,dt.datetime) else begin.isoformat()
        url=str(entry.get('URL') or BEA_CALENDAR)
        items.append(event(title,stamp,'美国 BEA',url,'calendar','美国数据'))
    if not items:raise ValueError('BEA release calendar has no upcoming GDP or PCE dates')
    return items

def bea_calendar():
    return [],parse_bea_calendar(get(BEA_CALENDAR).content)

def xoomar_calendar():
    key=os.getenv('XOOMAR_API_KEY','').strip()
    headers={'X-API-Key':key} if key else {}
    payload=get(XOOMAR_CALENDAR,headers=headers).json()
    return [],parse_xoomar_calendar(payload)

def parse_nbs_calendar(content,today=None):
    soup=BeautifulSoup(content,'html.parser');text=soup.get_text(' ',strip=True)
    year_match=re.search(r'(20\d{2})年国家统计局主要统计信息发布日程表',text)
    table=next((t for t in soup.find_all('table') if '序号' in t.get_text() and '12月' in t.get_text()),None)
    if not year_match or not table:raise ValueError('NBS release calendar not parsed')
    year=int(year_match.group(1));today=today or dt.datetime.now(CN).date();end=today+dt.timedelta(days=180)
    weekdays='一二三四五六日';items=[]
    for row in table.find_all('tr'):
        cells=row.find_all(['td','th'],recursive=False)
        if len(cells)!=14 or not re.fullmatch(r'\d+',cells[0].get_text(strip=True)):continue
        title=cells[1].get_text(' ',strip=True)
        scheduled=[]
        for month,cell in enumerate(cells[2:],1):
            dates=re.findall(r'(?<!\d)(\d{1,2})/([一二三四五六日])',cell.get_text(' ',strip=True))
            if dates:scheduled.append((month,dates))
        time_row=row.find_next_sibling('tr')
        times=re.findall(r'\b(\d{1,2}:\d{2})\b',time_row.get_text(' ',strip=True)) if time_row else []
        if len(times)!=len(scheduled):raise ValueError(f'NBS calendar time mismatch: {title}')
        for (month,dates),time in zip(scheduled,times):
            hour,minute=map(int,time.split(':'))
            for day,weekday in dates:
                date=dt.date(year,month,int(day))
                if weekdays[date.weekday()]!=weekday:raise ValueError(f'NBS calendar weekday mismatch: {title}')
                if not today<=date<=end:continue
                stamp=dt.datetime(year,month,int(day),hour,minute,tzinfo=CN).isoformat()
                items.append(event(f'{title} · {year}年{month}月发布',stamp,'国家统计局',NBS_CALENDAR,'calendar','中国数据'))
    if not items:raise ValueError('NBS release calendar has no upcoming dates')
    return items

def nbs_calendar():
    return [],parse_nbs_calendar(get(NBS_CALENDAR).content)

def parse_ecb_calendar(content,today=None):
    soup=BeautifulSoup(content,'html.parser');listing=soup.select_one('.definition-list dl')
    if not listing:raise ValueError('ECB meeting calendar not parsed')
    today=today or dt.datetime.now(CN).date();end=today+dt.timedelta(days=180);items=[]
    for date_node in listing.find_all('dt',recursive=False):
        detail=date_node.find_next_sibling('dd')
        if not detail:continue
        description=detail.get_text(' ',strip=True)
        if 'non-monetary policy meeting' in description.lower() or 'monetary policy meeting' not in description.lower():continue
        try:date=dt.datetime.strptime(date_node.get_text(' ',strip=True),'%d/%m/%Y').date()
        except ValueError:continue
        if not today<=date<=end:continue
        day=re.search(r'\(Day (\d+)\)',description,re.I)
        part=f'第{day.group(1)}日' if day else '会议日'
        press='，含新闻发布会' if 'followed by press conference' in description.lower() else ''
        title=f'欧洲央行管理委员会货币政策会议 · {date.isoformat()}（{part}{press}）'
        items.append(event(title,date.isoformat(),'欧洲央行',ECB_CALENDAR,'calendar','欧洲政策'))
    if not items:raise ValueError('ECB calendar has no upcoming monetary policy dates')
    return items

def ecb_calendar():
    return [],parse_ecb_calendar(get(ECB_CALENDAR).content)

def gdelt():
    url='https://api.gdeltproject.org/api/v2/doc/doc';j=get(url,params={'query':'("federal reserve" OR "central bank" OR "oil prices") (inflation OR markets OR rates)','mode':'artlist','maxrecords':20,'format':'json','timespan':'24h','sort':'datedesc'}).json()
    return [],[event(x['title'],dt.datetime.strptime(x['seendate'],'%Y%m%dT%H%M%SZ').replace(tzinfo=UTC).isoformat(),x.get('domain','GDELT'),x['url'],'media','全球市场') for x in j.get('articles',[]) if x.get('title')]

def google_news():
    queries=(
        ('"Federal Reserve" OR inflation OR Treasury OR markets when:1d','en-US','US','US:en','English media','美国与全球市场'),
        ('中国人民银行 OR 国家统计局 OR 中国经济 OR A股 OR 港股 when:1d','zh-CN','CN','CN:zh-Hans','中文媒体','中国市场'),
        ('"artificial intelligence" OR "generative AI" OR "AI chip" OR OpenAI OR Nvidia when:1d','en-US','US','US:en','English media','AI 与科技产业'),
        ('人工智能 OR 生成式人工智能 OR AI芯片 OR 大模型 OR 算力 when:1d','zh-CN','CN','CN:zh-Hans','中文媒体','AI 与科技产业'),
    )
    items=[]
    for query,language,country,edition,fallback,topic in queries:
        url='https://news.google.com/rss/search'
        root=ET.fromstring(get(url,params={'q':query,'hl':language,'gl':country,'ceid':edition}).content)
        for item in root.iter('item'):
            fields={tag(child):child.text for child in item}
            if not fields.get('title') or not fields.get('link') or not fields.get('pubDate'):continue
            stamp=email.utils.parsedate_to_datetime(fields['pubDate']).astimezone(UTC).isoformat()
            publisher=next((c.text for c in item if tag(c)=='source' and c.text),fallback)
            items.append(event(fields['title'],stamp,publisher,fields['link'],'media',topic))
    if not items:raise ValueError('news feeds returned no items')
    return [],items



def ecb_news():
    url='https://www.ecb.europa.eu/rss/press.html';items=[]
    for entry in ET.fromstring(get(url).content).iter('item'):
        d={tag(child):child.text for child in entry};title=d['title']
        if not any(x in title.lower() for x in ('monetary','rate','inflation','financial stability','economic outlook','bank lending')):continue
        stamp=email.utils.parsedate_to_datetime(d['pubDate']).astimezone(UTC).isoformat()
        items.append(event(title,stamp,'欧洲央行',d['link'],topic='欧洲政策'))
    return [],items

def official_rss(url,source,topic,keywords,link_filter=None):
    items=[]
    for entry in ET.fromstring(get(url).content).iter('item'):
        fields={tag(child):child.text for child in entry}
        title=(fields.get('title') or '').strip()
        if not title or not fields.get('link') or not fields.get('pubDate') or not any(word in title.lower() for word in keywords):continue
        if link_filter and not link_filter(fields['link']):continue
        stamp=email.utils.parsedate_to_datetime(fields['pubDate']).astimezone(UTC).isoformat()
        items.append(event(title,stamp,source,fields['link'],topic=topic))
    if not items:raise ValueError(f'{source} RSS contained no relevant announcements')
    return [],items

def sec_news():
    return official_rss(SEC_NEWS,'美国证券交易委员会','美国市场监管',(
        'market','trading','securities','financial','capital','fund','crypto','investment','rule','exchange','credit','disclosure','broker','dealer','asset','audit trail','corporate',
    ))

def boj_news():
    return official_rss(BOJ_NEWS,'日本银行','日本政策与经济',(
        'monetary','outlook','price','economic','financial','market','rate','government bond','inflation','business conditions','minutes','statement','report','gdp',
    ))



def _official_items(root, source, topic, keywords, *, timezone=None, date_field='pubDate'):
    items=[]
    for entry in root.iter():
        if tag(entry)!='item':continue
        fields={tag(child):child.text for child in entry}
        title=(fields.get('title') or '').strip();link=(fields.get('link') or '').strip()
        raw=fields.get(date_field) or fields.get('pubDate') or fields.get('date')
        if not title or not link or not raw or not any(word in title.casefold() for word in keywords):continue
        try:
            stamp=email.utils.parsedate_to_datetime(raw) if date_field=='pubDate' and ',' in raw else dt.datetime.fromisoformat(raw.replace('Z','+00:00'))
            if stamp.tzinfo is None:stamp=stamp.replace(tzinfo=timezone or UTC)
            stamp=stamp.astimezone(UTC).isoformat()
            items.append(event(title,stamp,source,link,topic=topic))
        except (ValueError,TypeError,OverflowError):continue
    if not items:raise ValueError(f'{source} feed contained no relevant announcements')
    return items


def bok_news():
    return [],_official_items(ET.fromstring(get(BOK_PRESS).content),'韩国央行','韩国政策与经济',
        ('monetary','rate','inflation','economic outlook','financial stability','gdp','market','foreign exchange','bank of korea'))


def rba_news():
    return [],_official_items(ET.fromstring(get(RBA_PRESS).content),'澳大利亚储备银行','澳大利亚政策与经济',
        ('monetary','cash rate','inflation','economic','financial stability','market operations','financial conditions','payment','cash distribution','financial system','framework')),


def hkma_news():
    payload=get(HKMA_PRESS,params={'lang':'en','offset':0}).json()
    records=payload.get('result',{}).get('records')
    if payload.get('header',{}).get('success') is not True or not isinstance(records,list):raise ValueError('HKMA press-release API response invalid')
    items=[];keywords=('monetary','exchange fund','banking','financial','market','interest rate','economy','macro','property','liquidity','currency','capital','bond','credit')
    for row in records:
        title=row.get('title');url=row.get('link');day=row.get('date')
        if not isinstance(title,str) or not isinstance(url,str) or not isinstance(day,str) or not any(word in title.casefold() for word in keywords):continue
        try:stamp=dt.date.fromisoformat(day).isoformat()
        except ValueError:continue
        items.append(event(title,stamp,'香港金融管理局',url,topic='香港金融与市场'))
    if not items:raise ValueError('HKMA feed contained no relevant releases')
    return [],items


def cbc_news():
    url=CBC_PRESS;soup=BeautifulSoup(get(url).content,'html.parser');items=[]
    keywords=re.compile(r'bank|monetary|interest|inflation|financial|market|foreign exchange|reserve|credit|bond|payment|economic|GDP|investment|liquidity|trade',re.I)
    for link in soup.select('a[href]'):
        href=urljoin(url,link.get('href',''));title=link.get_text(' ',strip=True)
        if not title or not keywords.search(title) or not re.search(r'/en/cp-448-\d+-',href):continue
        context=link.parent.parent.get_text(' ',strip=True) if link.parent and link.parent.parent else link.parent.get_text(' ',strip=True)
        match=re.search(r'\b(20\d{2}-\d{2}-\d{2})\b',context)
        if not match:continue
        items.append(event(title,match.group(1),'台湾中央银行',href,topic='台湾经济与金融'))
    unique={item[3]:item for item in items}
    if not unique:raise ValueError('Taiwan CBC press-release list was not parsed')
    return [],list(unique.values())


def boc_news():
    return [],_official_items(ET.fromstring(get(BOC_PRESS).content),'加拿大央行','加拿大政策与经济',
        ('monetary policy','interest rate','inflation','financial stability','financial system','economic','gdp','bank rate','market'))


def rbi_news():
    return [],_official_items(ET.fromstring(get(RBI_PRESS).content),'印度储备银行','印度政策与经济',
        ('monetary policy','repo','inflation','interest rate','government securities','foreign exchange','liquidity','banking','financial stability','financial market','gdp','credit','reserve money'),timezone=INDIA)


def parse_boc_calendar(content,today=None):
    soup=BeautifulSoup(content,'html.parser');today=today or dt.datetime.now(TORONTO).date();end=today+dt.timedelta(days=190);items=[]
    for table in soup.select('table'):
        caption=table.find('caption');heading=(caption.get_text(' ',strip=True) if caption else table.get_text(' ',strip=True)[:100])
        year_match=re.search(r'20\d{2}',heading)
        if not year_match:continue
        year=int(year_match.group())
        for row in table.select('tbody tr'):
            cells=row.find_all(['td','th'])
            if len(cells)<2:continue
            date_text=cells[0].get_text(' ',strip=True);title=cells[1].get_text(' ',strip=True)
            try:day=dt.datetime.strptime(f'{date_text} {year}','%B %d %Y').date()
            except ValueError:continue
            if today<=day<=end and re.search(r'interest rate announcement|monetary policy report',title,re.I):
                items.append(event(f'Bank of Canada · {title}',day.isoformat(),'加拿大央行',BOC_CALENDAR,'calendar','加拿大政策'))
    if not items:raise ValueError('Bank of Canada schedule was not parsed')
    return items


def boc_calendar():
    return [],parse_boc_calendar(get(BOC_CALENDAR).content)


def parse_rba_calendar(content,today=None):
    soup=BeautifulSoup(content,'html.parser');today=today or dt.datetime.now(SYDNEY).date();end=today+dt.timedelta(days=190);items=[]
    relevant=re.compile(r'monetary policy|cash rate|inflation|consumer price|financial stability|financial conditions|statement on monetary policy|national accounts|labour force|employment|retail trade|business conditions|gdp',re.I)
    for article in soup.select('article.item'):
        heading=article.select_one('[itemprop=headline]') or article.select_one('h4');description=article.select_one('.description')
        if not heading:continue
        title=' · '.join(x.get_text(' ',strip=True) for x in (heading,description) if x and x.get_text(' ',strip=True))
        if not relevant.search(title):continue
        time_node=article.select_one('time[datetime]')
        if not time_node:continue
        raw=time_node.get('datetime','')
        try:
            stamp=dt.datetime.fromisoformat(raw.replace('Z','+00:00'))
            day=stamp.date() if stamp.tzinfo else stamp.date()
        except ValueError:continue
        if not today<=day<=end:continue
        items.append(event(title,stamp.isoformat() if stamp.tzinfo else day.isoformat(),'澳大利亚储备银行',RBA_COMING_UP,'calendar','澳大利亚政策'))
    if not items:raise ValueError('RBA upcoming release schedule was not parsed')
    return items


def rba_calendar():
    return [],parse_rba_calendar(get(RBA_COMING_UP).content)


def parse_boj_calendar(content, today=None):
    soup=BeautifulSoup(content,'html.parser');today=today or dt.datetime.now(TOKYO).date();end=today+dt.timedelta(days=40);items=[]
    table=next((node for node in soup.select('table') if 'Release Schedule' in node.get_text(' ',strip=True)),None)
    if not table:raise ValueError('BOJ release schedule table missing')
    schedule_year=today.year;previous=None;current=None
    relevant=re.compile(r'monetary policy|consumer price|core CPI|corporate goods price|tankan|GDP|gross domestic|industrial production|employment|trade statistics|money stock|monetary base|interest rates on loans|flow of funds|machinery orders|economic|balance of payments|wages|household spending|retail sales',re.I)
    for row in table.select('tr'):
        cells=row.find_all(['td','th'])
        if len(cells)<3:continue
        date_text=cells[0].get_text(' ',strip=True).replace('Sept.','Sep.')
        title=cells[2].get_text(' ',strip=True)
        if not title:continue
        explicit=re.fullmatch(r'([A-Za-z]{3,9})\.?\s+(\d{1,2})',date_text)
        numeric=re.fullmatch(r'(\d{1,2})',date_text)
        if explicit:
            try:month=dt.datetime.strptime(explicit.group(1)[:3],'%b').month
            except ValueError:continue
            day_number=int(explicit.group(2))
            try:candidate=dt.date(schedule_year,month,day_number)
            except ValueError:continue
            if candidate < today-dt.timedelta(days=40) or (previous and candidate < previous and previous.month>=11 and month<=2):
                schedule_year+=1
                try:candidate=dt.date(schedule_year,month,day_number)
                except ValueError:continue
            current=candidate
        elif numeric and current:
            day_number=int(numeric.group(1))
            try:current=dt.date(schedule_year,current.month,day_number)
            except ValueError:continue
        else:continue
        previous=current
        if relevant.search(title) and today<=current<=end:
            items.append(event(title,current.isoformat(),'日本银行',BOJ_CALENDAR,'calendar','日本政策与经济'))
    if not items:raise ValueError('BOJ release schedule has no upcoming macro releases')
    return items

def boj_calendar():
    return [],parse_boj_calendar(get(BOJ_CALENDAR).content)


def parse_bok_weekly_calendar(content, today=None):
    root=ET.fromstring(content);entry=next((node for node in root.iter() if tag(node)=='item'),None)
    if entry is None:raise ValueError('BOK weekly release schedule feed is empty')
    fields={tag(child):child.text for child in entry};link=fields.get('link');title=(fields.get('title') or '').strip()
    if not link or not title:raise ValueError('BOK weekly release schedule entry incomplete')
    page=BeautifulSoup(get(link).content,'html.parser')
    pdf=next((urljoin(link,a.get('href','')) for a in page.select('a[href]') if '.pdf' in a.get('href','').lower()),None)
    if not pdf:raise ValueError('BOK weekly schedule PDF not found')
    response=get(pdf)
    if len(response.content)>8_000_000:raise ValueError('BOK weekly schedule PDF exceeds size limit')
    try:process=subprocess.run(['pdftotext','-layout','-','-'],input=response.content,capture_output=True,timeout=15,check=True)
    except (OSError,subprocess.SubprocessError) as exc:raise ValueError(f'BOK schedule PDF text extraction failed: {type(exc).__name__}') from exc
    return parse_bok_calendar_text(process.stdout.decode('utf-8','replace'),pdf,today)


def parse_bok_calendar_text(text, url, today=None):
    today=today or dt.datetime.now(SEOUL).date();end=today+dt.timedelta(days=10);items=[]
    date_pattern=re.compile(r'^\s*(\d{1,2})\.(\d{1,2})\([월화수목금토일]\)\s+\d{1,2}\.\d{1,2}\([월화수목금토일]\)\s+\d{1,2}\.\d{1,2}\([월화수목금토일]\)\s+(.+?)\s*$')
    relevant=re.compile(r'경제|금리|물가|환율|외환|통화|금융|GDP|성장|소비|생산|수출|수입|고용|투자|채권|은행|시장|자금',re.I)
    previous=None;year=today.year
    for line in text.splitlines():
        match=date_pattern.match(line)
        if not match:continue
        month,day=int(match.group(1)),int(match.group(2));headline=match.group(3).strip()
        if not relevant.search(headline):continue
        try:scheduled=dt.date(year,month,day)
        except ValueError:continue
        # The PDF includes dates from neighboring weeks. Only roll over when
        # the schedule actually crosses New Year, not just because November is past.
        if scheduled < today-dt.timedelta(days=40) or (previous and scheduled < previous and previous.month>=11 and month<=2):
            year+=1
            try:scheduled=dt.date(year,month,day)
            except ValueError:continue
        previous=scheduled
        if today<=scheduled<=end:
            items.append(event(headline,scheduled.isoformat(),'韩国央行',url,'calendar','韩国政策与经济'))
    if not items:raise ValueError('BOK weekly release schedule contained no upcoming relevant releases')
    return items

def bok_calendar():
    return [],parse_bok_weekly_calendar(get(BOK_WEEKLY).content)


def fed_calendar():
    url='https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm';soup=BeautifulSoup(get(url).content,'html.parser');items=[]
    today=dt.datetime.now(NY).date()
    for meeting in soup.select('.fomc-meeting'):
        parent=meeting.find_parent(class_='panel'); heading=parent.select_one('.panel-heading') if parent else None
        year=re.search(r'\b20\d{2}\b',heading.get_text(' ',strip=True)) if heading else None
        month=meeting.select_one('.fomc-meeting__month'); dates=meeting.select_one('.fomc-meeting__date')
        if not (year and month and dates):continue
        months=re.findall(r'[A-Za-z]+',month.get_text(' ',strip=True));days=re.findall(r'\d{1,2}',dates.get_text(' ',strip=True))
        if not (months and days):continue
        try: day=dt.datetime.strptime(f'{year.group()} {months[-1][:3]} {days[-1]}','%Y %b %d').date()
        except ValueError:continue
        if today<=day<=today+dt.timedelta(days=35):
            items.append(event(f'FOMC 会议末日 · {day:%m月%d日}',day.isoformat(),'美联储',url,'calendar','美国政策'))
    return [],items

