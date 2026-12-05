"""Select rolling 24-hour headlines and expose the saved research summary."""
import datetime as dt
import json
import re
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from unicodedata import normalize
from . import store
from .timing import CN

RETIRED_ORACLE = 'The Oracle by Polymarket'

ISO_TIMESTAMP=r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})'
WINDOW_INTRO=re.compile(rf'^\s*(?:新闻)?窗口\s*(?:为|[：:])\s*{ISO_TIMESTAMP}\s*(?:至|到)\s*{ISO_TIMESTAMP}\s*[。.]\s*')
SOURCE_INTRO=re.compile(
    r'^\s*(?:(?:以下|下列|上述|本次)(?:[一二三四五六七八九十两\d]+(?:条|项)(?:新闻|消息)?|新闻|消息|各项)'
    r'(?:均|都)?(?:来自|源自|依据|基于)媒体(?:报道)?标题[，,、；;]\s*)?'
    r'(?:暂(?:时)?无|未纳入|没有|未获取到)官方(?:公告)?原文摘录[。.]\s*')


def remove_window_intro(summary):
    if not isinstance(summary,str):return summary
    return SOURCE_INTRO.sub('',WINDOW_INTRO.sub('',summary,count=1),count=1)


def summary_display(narrative):
    original=narrative['news_summary']
    summary=remove_window_intro(original)
    directions=narrative.get('news_summary_directions',[])
    if summary==original:return summary,directions
    offset=len(original)-len(summary)
    return summary,[{**mark,'start':mark['start']-offset,'end':mark['end']-offset}
                    for mark in directions if mark['start']>=offset]


def event_time(value):
    try:
        stamp=dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=CN)
    except (TypeError,ValueError):return None


def known_at(event,when):
    published=event_time(event.get('stamp'));seen=event_time(event.get('seen'))
    return bool(published and published<=when and (not seen or seen<=when))


IRRELEVANT_HEADLINE=re.compile(
    r'\b(?:first half spread|race to \d+ points|moneyline|sportsbook|betting odds|game odds|match odds|spread betting|parlay|touchdown|home run|playoff|premier league|nba|nfl|mlb|nhl|ufc)\b'
    r'|\b(?:odds|spread|points)\b.{0,24}\b(?:bet|game|match|team|player)\b'
    r'|体育博彩|赔率|让分|上半场|率先得到\d+分|比赛比分|总进球|季后赛|联赛赛程|省委常委选举产生',re.I)


QUOTE_TITLE_PLACEHOLDER = re.compile(r'META_TITLE_QUOTE(?:\s+-\s+Yahoo Finance)?', re.I)


def is_placeholder_headline(title):
    return bool(QUOTE_TITLE_PLACEHOLDER.fullmatch((title or '').strip()))


def relevant_events(rows,limit=600):
    if limit<=0:return []
    official=[];other=[];seen=set()
    for row in rows:
        item=dict(row)
        title=item.get('title_zh') or item.get('title') or ''
        if item.get('kind')=='media' and (is_placeholder_headline(item.get('title')) or IRRELEVANT_HEADLINE.search(title)):continue
        normalized=re.sub(r'\|[^|]{2,80}$','',title)
        normalized=re.sub(r'[^\w一-龥]','',normalized.lower())
        identity=(item.get('kind'),normalized)
        if normalized and identity in seen:continue
        if normalized:seen.add(identity)
        (official if item.get('kind')=='official' else other).append(item)
    # Keep a portion of the page limit for official releases even when media dominates recency.
    official_limit=min(len(official),max(1,limit//3))
    selected=official[:official_limit]+other[:max(0,limit-official_limit)]
    return sorted(selected,key=lambda item:(str(item.get('stamp') or ''),item.get('id') or 0),reverse=True)

CN_MEDIA=re.compile(r'新浪|搜狐|证券之星|东方财富|财联社|中国证券报|上海证券报|证券时报|第一财经|界面新闻|每日经济新闻|澎湃|央视财经|人民网|新华|cnstock|eastmoney|sohu|sina|stcn|cls\.cn|yicai|jiemian',re.I)

def limit_chinese_media(items):
    media=[event for event in items if event.get('kind')=='media']
    other=sum(not CN_MEDIA.search((event.get('source') or '')+' '+(event.get('url') or '')) for event in media)
    allowed=int(other*.15/.85);count=0;filtered=[]
    for event in items:
        is_cn=event.get('kind')=='media' and CN_MEDIA.search((event.get('source') or '')+' '+(event.get('url') or ''))
        if is_cn:
            if count>=allowed:continue
            count+=1
        filtered.append(event)
    return filtered

NEWS_LIMIT = 48
PUBLISHER_LIMIT = 4
RELEASE = re.compile(
    r'\b(?:fomc|rate decision|monetary policy (?:decision|statement)|nonfarm payrolls?|employment situation|'
    r'consumer price index|personal income and outlays|(?:core )?(?:cpi|pce|pmi|gdp)|jobless claims|'
    r'consumer inflation|producer prices|gross domestic product)\b'
    r'|利率决议|货币政策(?:决定|声明)|非农就业|失业救济|消费者价格|居民消费价格|生产者价格|'
    r'通胀数据|(?:核心)?(?:CPI|PCE|PMI|GDP)|国内生产总值|采购经理指数', re.I)
RELEASE_ACTION = re.compile(
    r'\b(?:rises?|falls?|rose|fell|grew|shrank|slows?|accelerates?|jumps?|drops?|'
    r'beats?|misses?|unchanged|holds?|cuts?|hikes?|reports?|releases?|prints?|unexpectedly)\b'
    r'|公布|发布|上升|下降|上涨|下跌|增长|萎缩|加速|放缓|回落|超预期|不及预期|降息|加息|维持不变|\d+(?:\.\d+)?\s*%', re.I)
MARKET_SHOCK = re.compile(
    r'\b(?:emergency rate (?:cut|hike)|surprise rate (?:cut|hike)|'
    r'(?:fed|central bank|ecb|boj)\b.{0,35}\b(?:cuts?|hikes?|raises?|lowers?) (?:interest |policy )?rates?|'
    r'(?:agrees? (?:to|on)|announces?|agreed) (?:a )?ceasefire|(?:violates?|breaks?) (?:the )?ceasefire|'
    r'oil (?:supply|exports?) (?:disrupted|halted)|opec\+?\b.{0,30}\b(?:cuts?|raises?) (?:oil )?output|'
    r'(?:blocks?|closes?|reopens?) (?:the )?strait of hormuz|sovereign default|bank failure|'
    r'(?:imposes?|tightens?|lifts?|suspends?) (?:new )?(?:export controls|tariffs?))\b'
    r'|紧急降息|紧急加息|(?:央行|美联储).{0,12}(?:宣布|意外)(?:降息|加息)|(?:达成|违反)停火|'
    r'霍尔木兹海峡.{0,10}(?:封锁|关闭|重开)|原油.{0,8}(?:断供|减产|停产)|主权违约|银行倒闭|'
    r'(?:实施|收紧|放松|解除)出口管制|(?:宣布|实施)加征关税', re.I)
PREVIEW = re.compile(
    r'\b(?:preview|what to expect|ahead of|before the|could|may (?:cut|hike|rise|fall|hold|show)|'
    r'bets? on|forecasts? (?:that|a rise|a fall|an increase|a drop)|outlook|'
    r'expected to|expect(?:s|ed)? (?:another|an?|the fed to)|predicts?)\b'
    r'|前瞻|发布前|即将公布|或将|预计(?:将|会|上升|下降|增长|降息|加息)|预测(?:将|会)|能否|如何看待', re.I)
RELEASE_FAMILIES = {name: re.compile(pattern, re.I) for name, pattern in {
    'cpi': r'\b(?:cpi|consumer price index|consumer inflation)\b|消费者价格|居民消费价格|CPI',
    'pce': r'\b(?:pce|personal income and outlays)\b|PCE|个人消费支出物价',
    'jobs': r'\b(?:nonfarm payrolls?|employment situation)\b|非农就业',
    'gdp': r'\b(?:gdp|gross domestic product)\b|GDP|国内生产总值',
}.items()}
MONTHS = {month.casefold(): i for i, month in enumerate(
    'January February March April May June July August September October November December'.split(), 1)}
MONTHS.update({name[:3]: number for name, number in MONTHS.copy().items()})
PERIOD_MONTH = re.compile(r'\b(' + '|'.join(MONTHS) + r')\b|(?<!\d)(1[0-2]|[1-9])月(?:份)?', re.I)
THEMES = {name: re.compile(pattern, re.I) for name, pattern in {
    'policy': r'\b(?:fed|fomc|central bank|ecb|boj|monetary policy|rate decision|rate cut|rate hike)\b|央行|美联储|加息|降息|货币政策',
    'macro': RELEASE.pattern,
    'equities': r'\b(?:s&p 500|nasdaq|dow jones|equities|stock market|ftse|dax|nikkei|kospi|hang seng)\b|股市|股指|标普|纳指|日经|恒生|A股|港股',
    'bonds': r'\b(?:treasury|bonds?|bond yields?|credit spreads?)\b|国债|债券|信用利差',
    'metals': r'\b(?:gold|silver|bullion|xau|xag)\b|黄金|白银|贵金属',
    'fx': r'\b(?:dollar|yen|yuan|currency|forex|dxy)\b|美元|日元|人民币|欧元|外汇|汇率',
    'energy': r'\b(?:crude|oil prices?|brent|wti|natural gas|opec|hormuz)\b|原油|布伦特|天然气|霍尔木兹|欧佩克',
    'crypto': r'\b(?:bitcoin|ethereum|crypto(?:currency)?|stablecoins?|btc|eth)\b|比特币|以太坊|加密货币|稳定币',
    'technology': r'\b(?:ai|semiconductors?|nvidia|openai|chipmakers?)\b|人工智能|半导体|英伟达|大模型|算力',
}.items()}
STOP_WORDS = set('a an and as at by for from in is of on the to with'.split())
WORDS = re.compile(r'[a-z]+|\d+(?:\.\d+)?%?|[\u3400-\u9fff]+')
NUMBERS = re.compile(r'\d+(?:\.\d+)?%?')
UP = re.compile(r'\b(?:rise[sn]?|rose|rising|surge[sd]?|jump[sed]*|gain[sed]*|hikes?)\b|上涨|上升|拉升|上调|加息')
DOWN = re.compile(r'\b(?:fall[sn]?|fell|falling|drop[sped]*|slide[sd]?|decline[sd]*|cuts?)\b|下跌|下降|回落|下调|降息')


@dataclass(frozen=True)
class Headline:
    key: str
    terms: frozenset
    numbers: tuple
    direction: tuple


@dataclass(frozen=True)
class NewsCandidate:
    event: dict
    headlines: tuple
    publisher: str
    stamp: dt.datetime
    regions: tuple
    themes: tuple
    impact: int
    chinese_media: bool
    release: tuple | None


@lru_cache(maxsize=4096)
def publisher_key(name):
    key = re.sub(r'[^\w]+', '', normalize('NFKC', name).casefold())
    return {'路透社': 'reuters', 'reuterscom': 'reuters', '彭博社': 'bloomberg',
            'bloombergcom': 'bloomberg'}.get(key, key)


@lru_cache(maxsize=8192)
def article_title(title, source):
    for separator in (' - ', ' – ', ' | '):
        before, match, after = title.rpartition(separator)
        if match and publisher_key(after) == publisher_key(source):
            return before
    return title


@lru_cache(maxsize=8192)
def headline_profile(title):
    text = normalize('NFKC', title).casefold()
    terms = set()
    for word in WORDS.findall(text):
        if '\u3400' <= word[0] <= '\u9fff':
            terms.update(word[i:i+2] for i in range(max(1, len(word)-1)))
        elif word not in STOP_WORDS and len(word) > 1:
            terms.add(word)
    key = re.sub(r'[^\w.%]+', '', text)
    return Headline(key, frozenset(terms), tuple(sorted(NUMBERS.findall(text))),
                    (bool(UP.search(text)), bool(DOWN.search(text))))


def release_identity(titles, regions, official, published):
    # A named indicator and explicit period can link an official release to a paraphrased report.
    if len(regions) != 1:
        return None
    region = regions[0]
    for title in titles:
        if PREVIEW.search(title) or (not official and not RELEASE_ACTION.search(title)):
            continue
        if region == 'Europe' and not re.search(r'eurozone|euro area|欧元区', title, re.I):
            continue
        periods = {MONTHS[match[1].casefold()] if match[1] else int(match[2])
                   for match in PERIOD_MONTH.finditer(title) if match[1] != 'may'}
        families = [name for name, pattern in RELEASE_FAMILIES.items() if pattern.search(title)]
        years = {int(year) for year in re.findall(r'\b20\d{2}(?![\d.%])', title)}
        if len(periods) == len(families) == 1 and len(years) <= 1:
            month = periods.pop()
            year = next(iter(years), published.year - int(month > published.month))
            return region, families[0], year, month
    return None


@lru_cache(maxsize=8192)
def headline_metadata(titles, official):
    material = any((RELEASE.search(t) and (official or RELEASE_ACTION.search(t)) or MARKET_SHOCK.search(t))
                   and (official or not PREVIEW.search(t)) for t in titles)
    themes = tuple(name for name, pattern in THEMES.items() if any(pattern.search(t) for t in titles))
    return themes, (3 if official else 2) if material else int(official)


@lru_cache(maxsize=8192)
def headline_regions(original, localized, source, kind, topic):
    from .event_coverage import regions_for  # Coverage also uses this module's timestamp parser.

    tagged = {'title': original, 'source': source, 'kind': kind, 'topic': topic}
    regions, basis = regions_for(tagged)
    if localized and localized != original and basis != 'headline' and kind == 'media':
        translated, translated_basis = regions_for({**tagged, 'title': localized})
        if translated_basis == 'headline':
            return tuple(translated), translated_basis
    return tuple(regions), basis


def news_candidate(event, published, lang):
    source = event['source'] or ''
    original = article_title(event.get('title') or '', source)
    localized = article_title(event.get('title_'+lang) or '', source)
    titles = tuple(dict.fromkeys(t for t in (original, localized) if t))
    official = event['kind'] == 'official'
    if not titles or (not official and (is_placeholder_headline(original) or any(IRRELEVANT_HEADLINE.search(t) for t in titles))):
        return None
    regions, basis = headline_regions(original, localized, source, event['kind'], event.get('topic'))
    themes, impact = headline_metadata(titles, official)
    release = release_identity(titles, regions, official, published) if impact >= 2 and basis != 'topic' else None
    return NewsCandidate(event, tuple(headline_profile(t) for t in titles), publisher_key(source),
                         published, regions, themes, impact,
                         not official and bool(CN_MEDIA.search(source+' '+(event['url'] or ''))), release)

def same_headline(left, right):
    if left.key == right.key:
        return True
    if min(len(left.terms), len(right.terms)) < .72 * max(len(left.terms), len(right.terms)):
        return False
    if left.numbers and right.numbers and left.numbers != right.numbers:
        return False
    if (left.direction, right.direction) in (((True, False), (False, True)), ((False, True), (True, False))):
        return False
    common = len(left.terms & right.terms)
    return common >= 5 and common >= .72 * (len(left.terms) + len(right.terms) - common)


def group_news(candidates):
    # Index exact titles and uncommon terms to bound comparisons on high-volume feeds.
    exact = defaultdict(set)
    index = defaultdict(set)
    releases = defaultdict(set)
    frequency = Counter(term for item in candidates for title in item.headlines for term in title.terms)
    groups = []
    candidates.sort(key=lambda item: (item.event['kind'] == 'official', item.impact,
                                      item.stamp, item.event['id']), reverse=True)
    for item in candidates:
        release_matches = releases.get(item.release, ())
        matches = set(release_matches)
        terms = Counter()
        for title in item.headlines:
            matches.update(exact.get(title.key, ()))
            for term in title.terms:
                if group_ids := index.get(term):
                    terms.update(group_ids)
        matches.update(group_id for group_id, count in terms.items() if count >= 2)
        for group_id in sorted(matches):
            primary = groups[group_id][0]
            if item.regions and primary.regions and not set(item.regions).intersection(primary.regions):
                continue
            if group_id in release_matches or any(same_headline(a, b) for a in item.headlines for b in primary.headlines):
                groups[group_id].append(item)
                break
        else:
            group_id = len(groups)
            groups.append([item])
            if item.release:
                releases[item.release].add(group_id)
            for title in item.headlines:
                exact[title.key].add(group_id)
                for term in sorted(title.terms, key=lambda term: (frequency[term], term))[:8]:
                    if frequency[term] <= 40:
                        index[term].add(group_id)
    return groups


def selected_news(groups, limit, lang):
    ranked = sorted(groups, key=lambda group: (group[0].impact, group[0].stamp, group[0].event['id']), reverse=True)
    # Count material events after deduplication, so multiple headlines about one release do not expand the budget.
    if limit is None:
        material = sum(group[0].impact >= 2 for group in ranked)
        limit = 80 if material >= 28 else 64 if material >= 16 else NEWS_LIMIT
    result = []
    selected_ids = set()
    publishers = Counter()
    media = Counter()
    covered_regions = set()
    covered_themes = set()

    def add(group):
        primary = group[0]
        item = primary.event
        if len(result) >= limit or item['id'] in selected_ids:
            return False
        is_media = item['kind'] == 'media'
        if is_media and publishers[primary.publisher] >= PUBLISHER_LIMIT:
            return False
        if lang == 'en' and primary.chinese_media and (media[True]+1)*100 > (sum(media.values())+1)*15:
            return False
        if is_media:
            publishers[primary.publisher] += 1
            media[primary.chinese_media] += 1
        selected_ids.add(item['id'])
        covered_regions.update(primary.regions)
        covered_themes.update(primary.themes)
        sources = {primary.publisher}
        urls = {item['url']}
        alternatives = []
        for related in group[1:]:
            url = related.event['url']
            if related.publisher in sources or not url or url in urls:
                continue
            sources.add(related.publisher)
            urls.add(url)
            alternatives.append({k: related.event[k] for k in ('id', 'source', 'url')})
            if len(alternatives) == 3:
                break
        result.append({**item, 'related_sources': alternatives} if alternatives else item)
        return True

    for group in ranked:
        if group[0].impact == 3:
            add(group)
    coverage_slots = min(16, limit//3)
    for group in ranked:
        if not coverage_slots or len(result) >= limit:
            break
        primary = group[0]
        adds_coverage = (set(primary.regions) - covered_regions or set(primary.themes) - covered_themes)
        if (primary.impact or primary.themes) and adds_coverage and add(group):
            coverage_slots -= 1
    deferred = deque()
    for group in ranked:
        if len(result) >= limit:
            break
        if add(group):
            # A newly selected non-Chinese outlet can free a slot for an earlier ranked Chinese story.
            while deferred and (media[True]+1)*100 <= (sum(media.values())+1)*15 and len(result) < limit:
                add(deferred.popleft())
        elif lang == 'en' and group[0].chinese_media and group[0].event['id'] not in selected_ids:
            deferred.append(group)
    return result


def window_events(db, when=None, limit=None, lang='zh'):
    when = when or dt.datetime.now(store.UTC)
    cutoff = when - dt.timedelta(hours=24)
    day = when.astimezone(CN).date()
    # Stored events mix UTC, local offsets, and date-only values; check parsed timestamps.
    rows = db.execute("SELECT * FROM events WHERE kind IN ('official','media') AND stamp>=? AND stamp<? AND source IS NOT ?",
                      ((day-dt.timedelta(days=2)).isoformat(), (day+dt.timedelta(days=1)).isoformat(), RETIRED_ORACLE))
    candidates = []
    for row in rows:
        event = dict(row)
        published = event_time(event['stamp'])
        seen = event_time(event.get('seen'))
        if published and cutoff <= published <= when and (not seen or seen <= when):
            candidate = news_candidate(event, published, lang)
            if candidate:
                candidates.append(candidate)
    return selected_news(group_news(candidates), limit, lang)

today_events=window_events


def summary_view(db,when=None,lang='zh',timezone=CN):
    when=when or dt.datetime.now(store.UTC)
    day=when.astimezone(timezone).date();cutoff=when-dt.timedelta(hours=24);current=window_events(db,when,lang=lang)
    base={'date':day.isoformat(),'window_start':cutoff.isoformat(timespec='seconds'),'window_end':when.isoformat(timespec='seconds'),'as_of':when.isoformat(timespec='seconds'),'status':'pending' if current else 'no_news','summary':None,'summary_directions':[],'events':[],'considered_count':0,'pending_count':len(current),'report_id':None,'stamp':None}
    start=cutoff.astimezone(store.UTC).isoformat(timespec='seconds')
    rows=db.execute("SELECT id,stamp,snapshot,narrative FROM reports WHERE mode='ai' AND lang=? AND stamp>=? AND stamp<=? ORDER BY id DESC",(lang,start,when.astimezone(store.UTC).isoformat(timespec='seconds')))
    for row in rows:
        snap=json.loads(row['snapshot']);narrative=json.loads(row['narrative'])
        if snap.get('lang','zh')!=lang or not snap.get('news_window_start') or not narrative.get('news_summary'):continue
        refs=set(narrative.get('news_refs',[]));included=set(snap.get('news_window_event_ids',[]))
        if any(e.get('source')==RETIRED_ORACLE and e.get('id') in refs | included for e in snap.get('events',[])):continue
        referenced={e['id']:e for e in snap.get('events',[]) if e.get('id') in refs}
        if refs and (set(referenced)!=refs or any(not known_at(event,when) or event_time(event['stamp'])<cutoff for event in referenced.values())):continue
        if current and (not refs or not refs<=included):continue
        summary,directions=summary_display(narrative)
        represented = included | {source['id'] for event in snap['events'] if event['id'] in included
                                  for source in event.get('related_sources', [])}
        pending = sum(represented.isdisjoint([event['id'], *(source['id'] for source in event.get('related_sources', []))])
                      for event in current[:snap.get('news_event_limit', len(current))])
        base.update(status='ready',summary=summary,summary_directions=directions,events=[e for e in snap['events'] if e['id'] in refs],considered_count=len(included),pending_count=pending,window_start=snap['news_window_start'],window_end=snap.get('news_window_end',snap.get('news_as_of')),report_id=row['id'],stamp=row['stamp'])
        break
    return base
