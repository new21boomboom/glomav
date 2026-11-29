"""Select rolling 24-hour headlines and expose the saved research summary."""
import datetime as dt
import json
import re
from collections import defaultdict
from . import store
from .timing import CN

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
    r'\b(?:vs?\.?|first half spread|race to \d+ points|moneyline|sportsbook|betting odds|game odds|match odds|spread betting|parlay|touchdown|home run|playoff|premier league|nba|nfl|mlb|nhl|ufc)\b'
    r'|\b(?:odds|spread|points)\b.{0,24}\b(?:bet|game|match|team|player)\b'
    r'|体育博彩|赔率|让分|上半场|率先得到\d+分|比赛比分|总进球|季后赛|联赛赛程|省委常委选举产生',re.I)


def relevant_events(rows,limit=600):
    if limit<=0:return []
    official=[];other=[];seen=set()
    for row in rows:
        item=dict(row)
        title=item.get('title_zh') or item.get('title') or ''
        if item.get('kind')=='media' and IRRELEVANT_HEADLINE.search(title):continue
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

def window_events(db,when=None,limit=48,lang='zh'):
    when=when or dt.datetime.now(store.UTC)
    cutoff=when-dt.timedelta(hours=24)
    day=when.astimezone(CN).date()
    # Stored events mix UTC, local offsets, and date-only values; compare parsed timestamps.
    rows=db.execute("SELECT * FROM events WHERE kind IN ('official','media') AND stamp>=? AND stamp<? ORDER BY stamp DESC,id DESC",((day-dt.timedelta(days=2)).isoformat(),(day+dt.timedelta(days=1)).isoformat()))
    candidates=[]
    for row in rows:
        event=dict(row)
        published=event_time(event.get('stamp'))
        if not known_at(event,when) or not published or published<cutoff:continue
        candidates.append(event)
    candidates=relevant_events(candidates,limit=limit*8)
    candidates.sort(key=lambda e:(event_time(e['stamp']),e['id']),reverse=True)
    groups=defaultdict(list)
    for event in candidates:groups[(event['kind'],event.get('topic') or '')].append(event)
    keys=sorted(groups,key=lambda k:(k[0]!='official','中国' in k[1],k[1]))
    result=[];counts=defaultdict(int)
    while len(result)<limit:
        added=False
        for key in keys:
            bucket=groups[key]
            while bucket and counts[bucket[0]['source']]>=4:bucket.pop(0)
            if not bucket:continue
            event=bucket.pop(0);result.append(event);counts[event['source']]+=1;added=True
            if len(result)>=limit:break
        if not added:break
    return limit_chinese_media(result) if lang=='en' else result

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
        referenced={e['id']:e for e in snap.get('events',[]) if e.get('id') in refs}
        if refs and (set(referenced)!=refs or any(not known_at(event,when) or event_time(event['stamp'])<cutoff for event in referenced.values())):continue
        if current and (not refs or not refs<=included):continue
        summary,directions=summary_display(narrative)
        base.update(status='ready',summary=summary,summary_directions=directions,events=[e for e in snap['events'] if e['id'] in refs],considered_count=len(included),pending_count=len({e['id'] for e in current}-included),window_start=snap['news_window_start'],window_end=snap.get('news_window_end',snap.get('news_as_of')),report_id=row['id'],stamp=row['stamp'])
        break
    return base
