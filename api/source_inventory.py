"""Collector inventory, including actual request addresses and output series."""
from dataclasses import dataclass
import datetime as dt
from urllib.parse import quote, urlsplit

from . import feeds, macro, polymarket
from .catalog import BAO, SINA_CHINA_INDEXES, SINA_DOMESTIC_FUTURES, SINA_OIL_FUTURES, SPOT_METAL_SYMBOLS, YAHOO_QUOTE_CODES

YAHOO = 'https://query1.finance.yahoo.com/v8/finance/chart/'
SINA = 'https://hq.sinajs.cn/'
SINA_DAILY = 'https://stock2.finance.sina.com.cn/futures/api/jsonp.php/'
FRED = 'https://fred.stlouisfed.org/graph/fredgraph.csv'


def public_url(value):
    try:
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password or parsed.port not in (None, 443):
            return ''
        # Query strings and fragments may contain credentials. A custom URL can
        # also have a token in its path, so only vetted paths reach automatic logs.
        return parsed._replace(query='', fragment='').geturl()
    except (TypeError, ValueError):
        return ''


@dataclass(frozen=True)
class Source:
    urls: tuple
    series: tuple = ()
    kind: str = 'history'
    method: str = 'API'
    region: str = ''
    publisher: str = ''

    def addresses(self):
        return [{'url': url, 'method': 'CSV' if url == feeds.FRED_CSV else self.method} for url in self.urls]


SOURCES = {
    'bao': Source(('https://www.baostock.com/baostock/index.php',), tuple(BAO), method='SDK'),
    'index_vnindex': Source((feeds.VNDIRECT_HISTORY,), ('vnindex',)),
    'index_hstech': Source(('https://push2his.eastmoney.com/api/qt/stock/kline/get',), ('hstech',)),
    'silver': Source((SINA_DAILY+'var%20_S=/InnerFuturesNewService.getDailyKLine',), ('silver',), method='JSONP'),
    'gold_futures': Source((SINA_DAILY+'var%20_S=/InnerFuturesNewService.getDailyKLine',), ('au_main',), method='JSONP'),
    'fred': Source((FRED,), ('dollar','hy_oas','nqintel','nqrobo'), method='CSV'),
    'vix_history': Source(('https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv',), ('vix',), method='CSV'),
    'dxy_history': Source(('https://vip.stock.finance.sina.com.cn/forex/api/jsonp.php/var%20_fx=/NewForexService.getDayKLine',), ('dxy',), method='JSONP'),
    'nominal': Source((feeds.treasury_csv_url(False,dt.datetime.now(feeds.NY).year),feeds.FRED_CSV), ('us2','us10','us10_2'), method='CSV'),
    'real': Source((feeds.treasury_csv_url(True,dt.datetime.now(feeds.NY).year),feeds.FRED_CSV), ('real10',), method='CSV'),
    'ecb_bond_yield': Source(('https://data-api.ecb.europa.eu/service/data/YC/B.U2.EUR.4F.G_N_A.SV_C_YM.SR_10Y',), ('ea_aaa10',), method='CSV'),
    'fed_mpt': Source((feeds.FED_MPT,), ('fed_hike_prob','fed_cut_prob'), method='HTML'),
    'fx': Source((feeds.ECB,), ('eurusd','usdcny','usdjpy'), method='XML'),
    'wti': Source(('https://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls',), ('wti',), method='XLS'),
    'brent': Source(('https://www.eia.gov/dnav/pet/hist_xls/RBRTED.xls',), ('brent',), method='XLS'),
    'stocks': Source(('https://www.eia.gov/dnav/pet/hist_xls/WCESTUS1w.xls',), ('oilstock',), method='XLS'),
    'bls': Source((feeds.BLS,), ('uscpi','uscore','jobs','unemp','uscpi_mom','uscore_mom','uscpi_yoy','uscore_yoy','jobs_delta','wages_mom')),
    'corepce': Source((FRED,), ('corepce_mom','corepce_yoy'), method='CSV'),
    'cn10': Source((macro.CHINABOND,), ('cn10',), method='HTML'),
    'cny_fix': Source((macro.PARITY,), ('cny_fix',)),
    'inflation_nowcast': Source((macro.NOWCAST,), ('cpi_nowcast','pce_nowcast'), method='HTML'),
    'bis_cn': Source(('https://stats.bis.org/api/v1/data/WS_CBPOL/M.CN',), ('cnrate',)),
    'bis_us': Source(('https://stats.bis.org/api/v1/data/WS_CBPOL/M.US',), ('usrate',)),
    'nbs': Source((feeds.NBS,), ('cncpi','pmi','industry','retail'), method='HTML'),
    'quote_dxy': Source((SINA,), ('dxy',), 'quote', 'JSONP'),
    'quote_kospi': Source(('https://m.stock.naver.com/api/index/KOSPI/basic',), ('kospi',), 'quote'),
    'quote_taiwan': Source(('https://mis.twse.com.tw/stock/api/getStockInfo.jsp', YAHOO + quote('^TWII', safe='')), ('taiwan',), 'quote'),
    polymarket.MARKET_TASK: Source((polymarket.MARKETS,), kind='prediction', publisher='Polymarket'),
}
for key in ('btc','eth'):
    SOURCES[key] = Source((feeds.KRAKEN,), (key,))
    SOURCES[key+'_live'] = Source((feeds.KRAKEN,), (key+'_5m',), 'intraday')
for key, (symbol, *_) in feeds.INDEX_QUOTES.items():
    SOURCES[{'kospi':'korea','taiwan':'taiwan'}.get(key,'index_'+key)] = Source((YAHOO+quote(symbol,safe=''),), (key,))
for key, (symbol, _) in YAHOO_QUOTE_CODES.items():
    url = YAHOO + quote(symbol,safe='')
    urls = (url, url.replace('query1.', 'query2.')) if key in ('usdjpy','nqintel','vix') else (url,)
    SOURCES.setdefault('quote_'+key, Source(urls, (key,), 'quote'))
for key in set(SINA_CHINA_INDEXES) | set(SINA_DOMESTIC_FUTURES) | set(SINA_OIL_FUTURES) | set(SPOT_METAL_SYMBOLS):
    SOURCES['quote_'+key] = Source((SINA,), (key,), 'quote', 'JSONP')
for key in ('sse','szse','csi300','chinext'):
    SOURCES['quote_'+key] = Source((SINA, feeds.EASTMONEY_QUOTE), (key,), 'quote', 'JSONP / JSON')
for prefix, keys in (('oil_history_', SINA_OIL_FUTURES), ('spot_history_', SPOT_METAL_SYMBOLS)):
    for key in keys:
        SOURCES[prefix+key] = Source((SINA_DAILY+'{date}/GlobalFuturesService.getGlobalFuturesDailyKLine',), (key,), method='JSONP')
for key, url, publisher, region, method in (
    ('bea_news',macro.BEA_RSS,'BEA','US','RSS'), ('fed',feeds.FED,'Federal Reserve','US','RSS'),
    ('nbs_news',feeds.NBS,'NBS','CN','HTML'), ('pbc_news',feeds.PBC,'PBOC','CN','HTML'),
    ('ecb_news','https://www.ecb.europa.eu/rss/press.html','ECB','Europe','RSS'),
    ('sec_news',feeds.SEC_NEWS,'SEC','US','RSS'), ('boj_news',feeds.BOJ_NEWS,'BOJ','Japan','RSS'),
    ('google_news','https://news.google.com/rss/search','Google News','Global','RSS'),
    ('bok_news',feeds.BOK_PRESS,'Bank of Korea','Korea','RSS'),
    ('cbc_news',feeds.CBC_PRESS,'Central Bank of Taiwan','Taiwan','HTML'),
    ('hkma_news',feeds.HKMA_PRESS,'HKMA','Hong Kong','JSON API'),
    ('boc_news',feeds.BOC_PRESS,'Bank of Canada','Canada','RSS'),
    ('rba_news',feeds.RBA_PRESS,'RBA','Australia','RSS'),
    ('rbi_news',feeds.RBI_PRESS,'RBI','India','RSS'),
    ('bok_calendar',feeds.BOK_WEEKLY,'Bank of Korea','Korea','RSS + PDF'),
    ('boj_calendar',feeds.BOJ_CALENDAR,'BOJ','Japan','HTML'),
    ('boc_calendar',feeds.BOC_CALENDAR,'Bank of Canada','Canada','HTML'),
    ('rba_calendar',feeds.RBA_COMING_UP,'RBA','Australia','HTML'),
    ('bls_calendar','https://www.bls.gov/schedule/news_release/bls.ics','BLS','US','ICS'),
    ('xoomar_calendar',feeds.XOOMAR_CALENDAR,'XOOMAR','US','API'), ('bea_calendar',feeds.BEA_CALENDAR,'BEA','US','ICS'),
    ('nbs_calendar',feeds.NBS_CALENDAR,'NBS','CN','HTML'), ('ecb_calendar',feeds.ECB_CALENDAR,'ECB','Europe','HTML'),
    ('fed_calendar','https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm','Federal Reserve','US','HTML'),
):
    SOURCES[key] = Source((url,), kind='calendar' if key.endswith('_calendar') else 'news',
                          method=method, region=region, publisher=publisher)


def inventory(key, config):
    if key.startswith('custom_'):
        match = next((item for item in config.get('custom_sources', []) if item['key'] == key), None)
        if match:
            return Source((public_url(match['url']),), (key,))
    return SOURCES.get(key, Source(()))
