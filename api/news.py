"""Select publication-day headlines and expose the saved research summary."""
import datetime as dt
import json
import re
from collections import defaultdict
from . import store
from .timing import CN


def event_time(value):
    try:
        stamp=dt.datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return stamp if stamp.tzinfo else stamp.replace(tzinfo=CN)
    except (TypeError,ValueError):return None


def known_at(event,when):
    published=event_time(event.get('stamp'));seen=event_time(event.get('seen'))
    return bool(published and published<=when and (not seen or seen<=when))


def today_events(db,when=None,limit=48):
    when=when or dt.datetime.now(store.UTC)
    day=when.astimezone(CN).date()
    # A broad SQL window accommodates both UTC timestamps and local date-only releases.
    rows=db.execute("SELECT * FROM events WHERE kind IN ('official','media') AND stamp>=? AND stamp<? ORDER BY stamp DESC,id DESC",((day-dt.timedelta(days=1)).isoformat(),(day+dt.timedelta(days=1)).isoformat()))
    candidates=[];seen=set()
    for row in rows:
        event=dict(row)
        if not known_at(event,when) or event_time(event['stamp']).astimezone(CN).date()!=day:continue
        headline=re.sub(r'[^\w一-龥]','',(event.get('title_zh') or event['title']).lower())
        if headline in seen:continue
        seen.add(headline);candidates.append(event)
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
    return result


def summary_view(db,when=None):
    when=when or dt.datetime.now(store.UTC)
    day=when.astimezone(CN).date();current=today_events(db,when)
    base={'date':day.isoformat(),'as_of':when.isoformat(timespec='seconds'),'status':'pending' if current else 'no_news','summary':None,'summary_directions':[],'events':[],'considered_count':0,'pending_count':len(current),'report_id':None,'stamp':None}
    start=dt.datetime.combine(day,dt.time.min,CN).astimezone(store.UTC).isoformat(timespec='seconds')
    rows=db.execute("SELECT id,stamp,snapshot,narrative FROM reports WHERE mode='ai' AND stamp>=? AND stamp<=? ORDER BY id DESC",(start,when.astimezone(store.UTC).isoformat(timespec='seconds')))
    for row in rows:
        snap=json.loads(row['snapshot']);narrative=json.loads(row['narrative'])
        if snap.get('news_date')!=day.isoformat() or not narrative.get('news_summary'):continue
        refs=set(narrative.get('news_refs',[]));included=set(snap.get('today_event_ids',[]))
        base.update(status='ready',summary=narrative['news_summary'],summary_directions=narrative.get('news_summary_directions',[]),events=[e for e in snap['events'] if e['id'] in refs],considered_count=len(included),pending_count=len({e['id'] for e in current}-included),report_id=row['id'],stamp=row['stamp'])
        break
    return base
