"""Instrument definitions, units, and the identity of each quoted instrument."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Series:
    name: str
    group: str
    unit: str
    freq: str
    source: str
    market: str = ''
    max_age_days: int | None = None

SERIES = {}
def add(key, *args, **kwargs):
    SERIES[key] = Series(*args, **kwargs)

MARKET_GROUP_ORDER = ('美国股市','中国股市','全球股市','利率','贵金属','外汇','能源','加密货币','宏观')
BAO = {'csi300':'sh.000300','sse':'sh.000001','chinext':'sz.399006'}
for key,name in [('csi300','沪深 300'),('sse','上证指数'),('chinext','创业板指'),('hkfund','恒生 ETF · 159920'),('hktech','恒生科技 ETF · 513180'),('jp','日经 225 ETF · 513520'),('eu','德国 DAX ETF · 513030'),('gold','黄金 ETF · 518880'),('ndxfund','纳指 100 ETF · 513100')]:
    group = '中国股市' if key in ('csi300','sse','chinext','hkfund','hktech') else '全球股市' if key in ('jp','eu') else '贵金属' if key=='gold' else '美国股市'
    add(key,name,group,'点' if key in ('csi300','sse','chinext') else '人民币','日线','BaoStock','XSHG')
add('kospi','韩国综合股价指数 · KOSPI','全球股市','点','日线','Naver Finance','XKRX')
add('taiwan','台湾加权指数 · TAIEX','全球股市','点','日线','台湾证券交易所')
add('silver','白银主力合约 · SHFE','贵金属','元/千克','日结算','上海期货交易所')
for key in ('SPY','QQQ','SOXX','VGK','EWJ','GLD'):
    group='全球股市' if key in ('VGK','EWJ') else '贵金属' if key=='GLD' else '美国股市'
    add(key,key+' · IEX',group,'美元','日线','Alpaca IEX','XNYS')
    add(key+'_5m',key+' · IEX 盘中',group,'美元','5 分钟','Alpaca IEX','XNYS')
for key,name in [('spy_nav','标普 500 · SPY 净值'),('xsd_nav','美国半导体 · XSD 净值')]:
    add(key,name,'美国股市','美元','日净值','State Street','XNYS')
add('hsi','恒生指数 · 月末','中国股市','点','月度','香港金管局')
for key,name in [('us2','美国 2 年期国债'),('us10','美国 10 年期国债'),('real10','美国 10 年期实际利率')]:
    add(key,name,'利率','%','日度','美国财政部','USGOV')
for key,name in [('fed_hike_prob','美联储会议加息概率'),('fed_cut_prob','美联储会议降息概率')]:
    add(key,name,'利率','%','日度','亚特兰大联储 MPT')
for key,name in [('eurusd','欧元 / 美元'),('usdcny','美元 / 人民币'),('usdjpy','美元 / 日元')]:
    add(key,name,'外汇','汇率','日度参考价','欧洲央行','ECB')
for key,name in [('wti','WTI 现货'),('brent','Brent 现货'),('oilstock','美国商业原油库存')]:
    add(key,name,'能源','千桶' if key=='oilstock' else '美元/桶','周度' if key=='oilstock' else '日度现货','美国 EIA')
for key,name in [('btc','比特币'),('eth','以太坊')]:
    add(key,name,'加密货币','美元','日线 UTC','Kraken','24/7')
    add(key+'_5m',name+' · 盘中','加密货币','美元','5 分钟','Kraken','24/7')
for key,name,unit in [('uscpi','美国 CPI · 季调指数','指数'),('uscore','美国核心 CPI · 季调指数','指数'),('jobs','美国非农就业总人数','千人'),('unemp','美国失业率','%'),('cncpi','中国 CPI · 当月同比','%'),('pmi','中国制造业 PMI','点'),('industry','中国工业增加值 · 当月同比','%'),('retail','中国社零 · 当月同比','%'),('cnrate','中国 1 年期 LPR · 月末','%'),('usrate','美国政策利率 · 月末','%')]:
    source='美国 BLS' if key in ('uscpi','uscore','jobs','unemp') else ('BIS' if key.endswith('rate') else '国家统计局')
    add(key,name,'宏观',unit,'月度',source)
for key,name,group,unit,freq in [
    ('uscpi_yoy','美国 CPI · 同比','宏观','%','月度'),
    ('uscore_yoy','美国核心 CPI · 同比','宏观','%','月度'),
    ('jobs_delta','美国非农就业月增','宏观','千人','月度'),
    ('dollar','美元广义指数 · 美联储','外汇','指数','日度'),
    ('vix','VIX恐慌指数','宏观','点','日线'),
    ('hy_oas','美国高收益债 OAS','宏观','%','日度'),
]:
    add(key,name,group,unit,freq,'FRED')
INDEX_QUOTES = {
    'sp500':('^GSPC','标普 500 指数','美国股市','XNYS'),
    'nasdaq100':('^NDX','纳斯达克 100 指数','美国股市','XNYS'),
    'nasdaq':('^IXIC','纳斯达克综合指数','美国股市','XNYS'),
    'dow':('^DJI','道琼斯工业指数','美国股市','XNYS'),
    'sox':('^SOX','费城半导体指数','美国股市','XNYS'),
    'hsi_daily':('^HSI','恒生指数','中国股市','XHKG'),
    'hstech':('HSTECH.HK','恒生科技指数','中国股市','XHKG'),
    'nikkei225':('^N225','日经 225 指数','全球股市','XTKS'),
    'dax':('^GDAXI','德国 DAX 指数','全球股市','XETR'),
    'stoxx50':('^STOXX50E','欧洲斯托克 50 指数','全球股市','XETR'),
}
for key,(_,name,group,market) in INDEX_QUOTES.items():
    add(key,name,group,'点','日线','Yahoo Finance · 指数',market)
for key,name in [('nqintel','纳斯达克 CTA 人工智能指数 · NQINTEL'),('nqrobo','纳斯达克 CTA AI 与机器人指数 · NQROBO')]:
    add(key,name,'美国股市','点','日线','FRED · Nasdaq','XNYS')
SERIES['hstech'] = Series('恒生科技指数','中国股市','点','日线','东方财富 · 指数','XHKG')
add('au_main','黄金主力合约 · SHFE','贵金属','元/克','日收盘','上海期货交易所')
add('cn10','中国 10 年期国债收益率','利率','%','日度','中债收益率曲线',max_age_days=10)
add('cny_fix','美元兑人民币中间价','外汇','人民币/美元','日度','中国外汇交易中心',max_age_days=10)
add('uscore_mom','美国核心 CPI · 季调环比','宏观','%','月度','美国 BLS')
add('wages_mom','美国平均时薪 · 季调环比','宏观','%','月度','美国 BLS')
add('corepce_mom','美国核心 PCE · 季调环比','宏观','%','月度','BEA / FRED',max_age_days=95)
add('corepce_yoy','美国核心 PCE · 同比','宏观','%','月度','BEA / FRED',max_age_days=95)
add('cpi_nowcast','美国核心 CPI · 环比模型预测','宏观','%','模型估计','克利夫兰联储',max_age_days=8)
add('pce_nowcast','美国核心 PCE · 环比模型预测','宏观','%','模型估计','克利夫兰联储',max_age_days=8)
LEGACY_REPLACEMENTS={'spy_nav':'sp500','SPY':'sp500','QQQ':'nasdaq100','ndxfund':'nasdaq100','SOXX':'sox','xsd_nav':'sox','VGK':'stoxx50','EWJ':'nikkei225','GLD':'au_main','gold':'au_main','hkfund':'hsi_daily','hktech':'hstech','jp':'nikkei225','eu':'dax','hsi':'hsi_daily'}
LEGACY_REPLACEMENTS.update({key+'_5m':value for key,value in list(LEGACY_REPLACEMENTS.items()) if key in ('SPY','QQQ','SOXX','VGK','EWJ','GLD')})

def registry(db=None,config=None):
    from . import runtime, custom
    config=runtime.read(db) if config is None else config
    return {**{key:value for key,value in SERIES.items() if key not in LEGACY_REPLACEMENTS},**custom.definitions(config)}
