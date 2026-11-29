"""Public macro series; estimates and official observations stay separate."""
import csv
import datetime as dt
import io
import math
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

from .feeds import get, obs, official_rss
from .timing import CN, NY

PCE = 'https://fred.stlouisfed.org/series/PCEPILFE'
CHINABOND = 'https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery'
PARITY = 'https://www.chinamoney.com.cn/r/cms/www/chinamoney/data/fx/ccpr.json'
NOWCAST = 'https://www.clevelandfed.org/indicators-and-data/inflation-nowcasting'
BEA_RSS = 'https://apps.bea.gov/rss/rss.xml'


def corepce():
    source = get('https://fred.stlouisfed.org/graph/fredgraph.csv', params={'id': 'PCEPILFE'})
    values = {}
    for row in csv.DictReader(io.StringIO(source.text)):
        if row['PCEPILFE'] not in ('', '.'):
            day = dt.date.fromisoformat(row['observation_date'])
            value = float(row['PCEPILFE'])
            if math.isfinite(value) and value > 0:
                values[day.strftime('%Y-%m')] = value
    rows = []
    for period in sorted(values)[-130:]:
        day = dt.date.fromisoformat(period + '-01')
        for key, previous in [('corepce_mom', (day-dt.timedelta(days=1)).strftime('%Y-%m')),
                              ('corepce_yoy', f'{day.year-1}-{day.month:02}')]:
            if previous in values:
                rows.append(obs(key, period, round(100*(values[period]/values[previous]-1), 4), PCE))
    if len(rows) < 120:
        raise ValueError('Core PCE history incomplete')
    return rows, []


def table_rows(table):
    return [[cell.get_text(' ', strip=True) for cell in row.select('th,td')] for row in table.select('tr')]


def parse_chinabond(content, start, end, url):
    rows = []
    for table in BeautifulSoup(content, 'html.parser').select('table'):
        data = table_rows(table)
        if not data or data[0][:2] != ['Yield Curve Name', 'Date'] or '10 Y' not in data[0]:
            continue
        index = data[0].index('10 Y')
        for line in data[1:]:
            if len(line)<=index or line[0] != 'ChinaBond Government Bond Yield Curve' or line[index] in ('','--'):
                continue
            day = dt.date.fromisoformat(line[1])
            value = float(line[index])
            if start <= day <= end and -5 < value < 25:
                rows.append(obs('cn10', day, value, url))
    return rows


def chinabond():
    end = dt.datetime.now(CN).date()
    start = end-dt.timedelta(days=200)
    result = get(CHINABOND, params={'startDate': start.isoformat(), 'endDate': end.isoformat(),
                                   'gjqx': '0', 'qxId': 'hzsylqx', 'locale': 'en_US'})
    rows = parse_chinabond(result.content, start, end, CHINABOND)
    if len(rows) < 61:
        raise ValueError('ChinaBond history incomplete')
    return rows, []


def parity():
    payload = get(PARITY).json()
    stamp = dt.datetime.fromisoformat(payload['data']['lastDate'].replace(' 9:', ' 09:')).replace(tzinfo=CN)
    items = [item for item in payload['records'] if item.get('vrtEName') == 'USD/CNY']
    if len(items)!=1 or stamp>dt.datetime.now(CN):
        raise ValueError('Invalid USD/CNY parity observation')
    value = float(items[0]['price'])
    if not 1 < value < 20:
        raise ValueError('Invalid USD/CNY parity rate')
    return [obs('cny_fix', stamp.date(), value, PARITY, pub=stamp.isoformat(timespec='seconds'))], []


def parse_nowcast(content, today):
    rows = []
    for table in BeautifulSoup(content, 'html.parser').select('table'):
        data = table_rows(table)
        if not data or data[0] != ['Month', 'CPI', 'Core CPI', 'PCE', 'Core PCE', 'Updated']:
            continue
        for line in data[1:]:
            if len(line) != 6:
                continue
            target = dt.datetime.strptime(line[0], '%B %Y').strftime('%Y-%m')
            month, day = map(int, line[-1].split('/'))
            updated = dt.date(today.year, month, day)
            if updated>today:
                updated = dt.date(today.year-1, month, day)
            for index, key in ((2,'cpi_nowcast'),(4,'pce_nowcast')):
                if not line[index]:
                    continue
                value = float(line[index].replace('−','-'))
                if -10 <= value <= 10:
                    rows.append(obs(key, target, value, NOWCAST, pub=updated.isoformat()))
        return rows
    raise ValueError('Cleveland Fed monthly nowcast table missing')


def inflation_nowcast():
    return parse_nowcast(get(NOWCAST).content, dt.datetime.now(NY).date()), []


def bea_news():
    return official_rss(BEA_RSS, '美国经济分析局', '美国数据', (
        'personal income and outlays', 'gdp', 'gross domestic product', 'international trade'),
        link_filter=lambda link: urlsplit(link).hostname=='www.bea.gov' and urlsplit(link).path.startswith('/news/'))
