"""Calendar deduplication and reproducible event coverage from collected records."""
import datetime as dt
import re
from collections import defaultdict

from . import news
from .source_inventory import public_url
from .timing import NY


def event_source_url(value):
    if isinstance(value, str) and value.startswith("http://www.boj.or.jp/"):
        value = "https://" + value[len("http://"):]
    return public_url(value)

REGIONS = ('US','CN','Europe','Japan','Korea','Taiwan','Hong Kong','Canada','Australia','India',
           'Brazil','Mexico','Chile','Colombia','Argentina','Peru')
KINDS = ('official','media','calendar')
AGENCIES = {
    'bls': ('US', 'bls', '美国 bls', 'u.s. bureau of labor statistics', 'bureau of labor statistics'),
    'bea': ('US', 'bea', '美国 bea', '美国经济分析局', 'bureau of economic analysis'),
    'fed': ('US', 'fed', 'federal reserve', '美联储'),
    'dol': ('US', 'dol', '美国劳工统计局', 'department of labor'),
    'census': ('US', 'census', '美国人口普查局'),
    'treasury': ('US', 'treasury', '美国财政部'),
    'sec': ('US', 'sec', '美国 sec', '美国证券交易委员会'),
    'nbs': ('CN', 'nbs', '国家统计局'),
    'pboc': ('CN', 'pboc', '中国人民银行'),
    'ecb': ('Europe', 'ecb', '欧洲央行'),
    'boj': ('Japan', 'boj', '日本银行', 'bank of japan'),
    'bok': ('Korea', 'bok', '韩国央行', 'bank of korea'),
    'cbc': ('Taiwan', 'cbc', '台湾中央银行', 'central bank of the republic of china'),
    'hkma': ('Hong Kong', 'hkma', '香港金融管理局', 'hong kong monetary authority'),
    'boc': ('Canada', 'boc', '加拿大央行', 'bank of canada'),
    'rba': ('Australia', 'rba', '澳大利亚储备银行', 'reserve bank of australia'),
    'rbi': ('India', 'rbi', '印度储备银行', 'reserve bank of india'),
}
AGENCY_NAMES = {name:(key, aliases[0]) for key, aliases in AGENCIES.items() for name in aliases[1:]}
REGIONAL_TOPICS = {'中国市场':'CN','中国数据':'CN','中国经济':'CN','中国政策':'CN','美国数据':'US',
                   '美国政策':'US','欧洲政策':'Europe','日本政策与经济':'Japan','韩国政策与经济':'Korea',
                   '台湾经济与金融':'Taiwan','香港金融与市场':'Hong Kong','加拿大政策':'Canada',
                   '加拿大政策与经济':'Canada','澳大利亚政策':'Australia','澳大利亚政策与经济':'Australia',
                   '印度政策与经济':'India'}
REGIONAL_TERMS = {
    'US': r'\b(?:united states|wall street|federal reserve|fomc)\b|\bu\.s\.(?!\w)|\bus(?= (?:cpi|pce|gdp|inflation|payrolls?|stocks?|treasuries)\b)|美国|美联储',
    'CN': r'\b(?:china|chinese stocks|pboc)\b|中国|A股|央行逆回购',
    'Europe': r'\b(?:eurozone|european central bank|euro area|bank of england|united kingdom|germany|france)\b|欧元区|欧洲央行|英国|德国|法国',
    'Japan': r'\b(?:japan|nikkei|bank of japan)\b|日本|日经',
    'Korea': r'\b(?:south korea|kospi|bank of korea)\b|韩国|韩国央行',
    'Taiwan': r'\b(?:taiwan|taiex)\b|台湾|臺灣|台股',
    'Hong Kong': r'\b(?:hong kong|hang seng)\b|香港|港股|恒生',
    'Canada': r'\b(?:canada|bank of canada)\b|加拿大',
    'Australia': r'\b(?:australia|reserve bank of australia|asx 200)\b|澳大利亚|澳洲联储',
    'India': r'\b(?:india|reserve bank of india|nifty 50|sensex)\b|印度',
    'Brazil': r'\b(?:brazil|brasil|bovespa|ibovespa)\b|巴西',
    'Mexico': r'\b(?:mexico|méxico|banxico)\b|墨西哥',
    'Chile': r'\bchile\b|智利', 'Colombia': r'\bcolombia\b|哥伦比亚',
    'Argentina': r'\bargentina\b|阿根廷', 'Peru': r'\b(?:peru|perú)\b|秘鲁',
}
REGIONAL_TERMS = {region:re.compile(pattern,re.I) for region,pattern in REGIONAL_TERMS.items()}
CALENDAR_TITLES = (
    ('employment', r'employment situation|nonfarm payroll|非农就业|就业形势'),
    ('jolts', r'\bjolts\b|job openings and labor turnover survey|职位空缺'),
    ('claims', r'jobless claims|unemployment claims|失业救济'),
    ('cpi', r'\bcpi\b|consumer price index|消费者价格'),
    ('pce', r'\bpce\b|personal income and outlays|个人收入和支出'),
    ('gdp', r'\bgdp\b|gross domestic product|国内生产总值'),
    ('fomc', r'fomc rate decision|federal funds rate decision|fomc 会议末日|利率决议'),
)


def agency(item):
    source = str(item.get('source') or '').strip().casefold()
    source = re.sub(r'^xoomar\s*[·:–-]\s*', '', source)
    if item.get('kind')=='media':
        aliases={'bloomberg.com':'bloomberg','www.bloomberg.com':'bloomberg',
                 'reuters.com':'reuters','www.reuters.com':'reuters',
                 'yahoo! finance':'yahoo finance','finance.yahoo.com':'yahoo finance',
                 '手机新浪网':'新浪','新浪财经':'新浪','新浪网':'新浪','新浪财经_金融信息服务商':'新浪',
                 '新浪新闻_手机新浪网':'新浪','sohu':'搜狐'}
        source=aliases.get(source,source)
    return AGENCY_NAMES.get(source, (source, None))


def regions_for(item):
    _, region = agency(item)
    topic_region = REGIONAL_TOPICS.get(item.get('topic'))
    if item.get('kind') != 'media':
        return ([region or topic_region], 'publisher' if region else 'topic') if region or topic_region else ([], 'unclassified')
    title = str(item.get('title') or '')
    matches = [name for name, pattern in REGIONAL_TERMS.items() if pattern.search(title)]
    if matches:
        return matches, 'headline'
    if re.search(r'\b(?:global|worldwide|cross.market)\b|全球|跨市场|国际市场',title,re.I):
        return ['Global'], 'headline'
    return ([topic_region], 'topic') if topic_region else ([], 'unclassified')


def title_key(title):
    return re.sub(r'[^\w]+', '', str(title or '').casefold()).replace('_','')


def month_period(value):
    text = str(value or '').strip()
    match = re.search(r'\b(20\d{2})[-年](0?[1-9]|1[0-2])(?:月|\b)',text)
    if match:
        return f'{match[1]}-{int(match[2]):02d}'
    match = re.fullmatch(r'([A-Za-z]+) (20\d{2})',text)
    if match:
        for fmt in ('%B %Y','%b %Y'):
            try:
                return dt.datetime.strptime(text,fmt).strftime('%Y-%m')
            except ValueError:
                pass
    return None


def calendar_key(item):
    publisher, _ = agency(item)
    title = str(item.get('title') or item.get('title_zh') or '').casefold()
    stamp = str(item.get('stamp') or '')
    scheduled = news.event_time(stamp)
    slot = scheduled.astimezone(dt.timezone.utc).isoformat(timespec='minutes') if scheduled and len(stamp)>10 else stamp
    clean_title = title.split(' · ', 1)[0].strip()
    family = next((name for name, pattern in CALENDAR_TITLES if re.search(pattern,clean_title)), None)
    # Several distinct indicators can share a release slot. Only alias known headline releases.
    if family in ('cpi','pce') and re.search(r'\bcore\b|\bmom\b|\byoy\b|\b(?:annual|monthly|year.over.year|month.over.month)\b|核心|环比|同比',title):
        family = None
    if family == 'gdp' and re.search(r'county|state|industry|按州|按县',clean_title):
        family = None
    if family == 'gdp':
        stage = re.search(r'\b(advance|first|second|third|final)\b', title)
        family += ':' + ('advance' if stage and stage[1]=='first' else stage[1] if stage else '')
    return publisher, family or title_key(clean_title), slot


def calendar_groups(items):
    grouped = defaultdict(list)
    for item in items:
        grouped[calendar_key(item)].append(item)
    # A Fed meeting-end date and one timed rate decision describe the same event.
    # Never fold in the separate projections or press conference.
    for key in tuple(grouped):
        if key[:2] != ('fed','fomc') or len(key[2]) != 10:
            continue
        matching = [other for other in grouped if other[:2] == key[:2] and len(other[2]) > 10
                    and dt.datetime.fromisoformat(other[2]).astimezone(NY).date().isoformat() == key[2]]
        if len(matching) == 1:
            grouped[matching[0]].extend(grouped.pop(key))
    return grouped.values()


def calendar_priority(item):
    return (str(item.get('source') or '').casefold().startswith('xoomar'), item.get('kind') != 'official')


def merge_calendar_events(items):
    result = []
    for group in calendar_groups(items):
        primary, *alternates = sorted(group, key=calendar_priority)
        event = {**primary,'sources':list(dict.fromkeys(item.get('source','') for item in (primary,*alternates))),
                 'source_urls':[{'name':item.get('source',''),'url':item.get('url','')} for item in (primary,*alternates)]}
        for item in alternates:
            if len(event['stamp']) == 10 and len(item['stamp']) > 10:
                event['stamp'] = item['stamp']
                event['schedule_source'] = item.get('source')
            for field in ('previous','forecast','forecast_seen','actual','unit','period_label','title_zh','title_en'):
                if not event.get(field) and item.get(field):
                    event[field] = item[field]
        if primary.get('kind') == 'official':
            event['official_url'] = primary.get('url')
        result.append(event)
    return result


def event_records(db, when):
    start = when - dt.timedelta(days=7)
    calendar_end = when + dt.timedelta(days=7)
    rows = db.execute('SELECT * FROM events WHERE stamp>=? AND stamp<? AND source IS NOT ?',
                      ((start-dt.timedelta(days=1)).date().isoformat(),
                       (calendar_end+dt.timedelta(days=2)).date().isoformat(), news.RETIRED_ORACLE))
    records = []
    for row in rows:
        item = dict(row)
        stamp = news.event_time(item.get('stamp'))
        seen = news.event_time(item.get('seen'))
        if not stamp or (seen and seen > when):
            continue
        if item['kind']=='calendar':
            # Date-only schedules remain upcoming through that local day.
            if len(item['stamp']) == 10:
                eligible = when.astimezone(stamp.tzinfo).date() <= stamp.date() <= calendar_end.astimezone(stamp.tzinfo).date()
            else:
                eligible = when <= stamp < calendar_end
        else:
            eligible = item['kind'] in ('official','media') and start <= stamp <= when
        if eligible:
            records.append(item)
    return sorted(records,key=lambda item:news.event_time(item['stamp']),reverse=True)


def groups_for(records):
    articles = defaultdict(list)
    for item in records:
        if item['kind'] == 'calendar':
            continue
        title = str(item.get('title') or '')
        suffix = ' - '+str(item.get('source') or '')
        if title.casefold().endswith(suffix.casefold()):
            title = title[:-len(suffix)]
        key = title_key(title)
        if item['kind'] == 'official':
            key = (agency(item)[0], key, item['stamp'][:10])
        articles[item['kind'],key or item['id']].append(item)
    return [*articles.values(), *calendar_groups(item for item in records if item['kind']=='calendar')]


def coverage_details(records, sources, per_kind=50):
    groups = groups_for(records)
    metrics = {kind:{'raw':0,'unique':0,'publishers':set(),'latest':None,'samples':[]} for kind in KINDS}
    regions = defaultdict(lambda:{'unique':0,'publishers':set(),'samples':[]})
    rollups = defaultdict(list)
    for group in groups:
        primary = min(group,key=calendar_priority) if group[0]['kind']=='calendar' else group[0]
        kind = primary['kind']
        by_region = {}
        for item in group:
            tagged, basis = regions_for(item)
            if kind != 'media' or not news.IRRELEVANT_HEADLINE.search(str(item.get('title') or '')):
                for region in tagged:
                    if region not in by_region or basis == 'headline':
                        by_region[region] = basis
            rollups[kind,item['source'],item['topic']].append(item)
        sample = {key:primary.get(key) for key in ('id','title','stamp','source','topic')}
        sample.update(url=event_source_url(primary.get('url')), regions=sorted(by_region), region_basis=by_region,
                      duplicates=len(group)-1,
                      providers=[{'source':item.get('source'),'url':event_source_url(item.get('url'))} for item in group if item is not primary][:5])
        metric = metrics[kind]
        metric['raw'] += len(group)
        metric['unique'] += 1
        metric['publishers'].update(agency(item)[0] for item in group if item.get('source'))
        if not metric['latest'] or news.event_time(primary['stamp'])>news.event_time(metric['latest']):
            metric['latest'] = primary['stamp']
        if len(metric['samples']) < 8:
            metric['samples'].append(sample)
        elif kind=='calendar' and sample['duplicates'] and not any(row['duplicates'] for row in metric['samples']):
            metric['samples'][-1] = sample
        for region in by_region or ('Unclassified',):
            entry = regions[kind,region]
            entry['unique'] += 1
            entry['publishers'].update(agency(item)[0] for item in group if item.get('source'))
            if len(entry['samples']) < 2:
                entry['samples'].append(sample)
    for metric in metrics.values():
        metric['publishers'] = len(metric['publishers'])
    rows = []
    for kind in KINDS:
        ranked = sorted(((len(items),source,topic,max((item['stamp'] for item in items),key=news.event_time)) for (item_kind,source,topic),items in rollups.items()
                         if item_kind==kind),key=lambda row:(-row[0],row[1] or '',row[2] or ''))
        rows.extend({'kind':kind,'source':source,'topic':topic,'count':count,'latest':latest}
                    for count,source,topic,latest in ranked[:per_kind])
    matrix = []
    for kind in KINDS:
        for region in (*REGIONS,'Global','Unclassified'):
            entry = regions[kind,region]
            configured = [source for source in sources if source['enabled'] and source['region']==region
                          and source['kind']==('calendar' if kind=='calendar' else 'news')
                          and (source['task']=='google_news') == (kind=='media')]
            failures = [source for source in configured if source.get('error') and source.get('failures',0)>=2]
            successful = [source for source in configured if source.get('current_collection', bool(source.get('success'))) and not source.get('error')]
            if entry['unique']:
                # Observed records show coverage even when a global feed has no dedicated region.
                status = 'covered' if kind == 'media' or (successful and not failures) else 'partial_coverage'
            elif not configured:
                status = 'no_configured_source'
            elif len(failures)==len(configured):
                status = 'collection_failed'
            elif successful and len(successful)==len(configured) and kind in ('official','calendar'):
                status = 'no_listed_release' if kind=='calendar' else 'no_recent_publication'
            else:
                status = 'partial_coverage'
            if region in ('Global','Unclassified') and not entry['unique']:
                continue
            matrix.append({'kind':kind,'region':region,'issue':status,'unique':entry['unique'],
                           'publishers':len(entry['publishers']),'configured':len(configured),
                           'collectors':[s['name'] for s in configured], 'samples':entry['samples']})
    return rows, metrics, matrix
