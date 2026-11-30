"""Bounded lookup of original announcements from curated public feeds."""
import concurrent.futures
import datetime as dt
import re
import time
from urllib.parse import urlsplit

import requests
from bs4 import BeautifulSoup

from . import news, store

OFFICIAL = {
    'www.federalreserve.gov': '/newsevents/', 'www.bea.gov': '/news/',
    'www.bls.gov': '/news.release/', 'www.ecb.europa.eu': '/press/',
    'www.boj.or.jp': '/en/', 'www.stats.gov.cn': '/sj/',
    'www.pbc.gov.cn': '/goutongjiaoliu/', 'www.sec.gov': '/newsroom/',
}
IMPORTANT = re.compile(r'FOMC|monetary policy|interest rates?|policy rates?|target range|balance sheet|financial stability|consumer price|personal income and outlays|inflation|employment situation|payroll|\bGDP\b|\bCPI\b|采购经理|工业增加值|经济运行|价格|利率|降准|货币政策|流动性|业绩|earnings|guidance', re.I)


def allowed(url):
    parsed = urlsplit(url)
    prefix = OFFICIAL.get(parsed.hostname)
    return bool(prefix and parsed.scheme=='https' and parsed.netloc==parsed.hostname
                and parsed.path.startswith(prefix) and not parsed.query and len(url)<=600)


def excerpt(content, host=None):
    soup = BeautifulSoup(content, 'html.parser')
    body = None
    if host == 'www.stats.gov.cn':
        body = soup.select_one('.detail-text-content .txt-content, .xilan_con .trs_editor_view')
    if body is None:
        body = soup.select_one('#article, #zoom, .ECB-content, .TRS_Editor, article, #main-content, main, [role=main]')
    if not body:
        return ''
    for node in body.select('script, style, header, footer, nav, aside, form, .breadcrumb, [hidden], [aria-hidden=true]'):
        node.decompose()
    paras = [' '.join(node.stripped_strings) for node in body.select('p, li') if not node.find(('p', 'li'))]
    text = ' '.join(p for p in paras if len(p.strip())>30)
    return re.sub(r'\s+', ' ', text).strip()[:1800] if len(text)>=100 else ''


def read(url):
    if not allowed(url):
        return ''
    try:
        deadline = time.monotonic()+9
        with requests.Session() as client:
            client.trust_env = False
            with client.get(url, headers={'Accept':'text/html'}, stream=True, timeout=(4,4), allow_redirects=False) as response:
                if response.status_code!=200 or 'text/html' not in response.headers.get('Content-Type','').lower():
                    return ''
                data = bytearray()
                for chunk in response.iter_content(8192):
                    data.extend(chunk)
                    if len(data)>800_000 or time.monotonic()>deadline:
                        return ''
        return excerpt(bytes(data), urlsplit(url).hostname)
    except (requests.RequestException, ValueError):
        return ''


def collect(events, as_of):
    when = news.event_time(as_of)
    selected = [e for e in events if e['kind']=='official' and IMPORTANT.search(e['title'])
                and allowed(e['url']) and news.known_at(e, when)
                and when-news.event_time(e['stamp'])<=dt.timedelta(hours=24)]
    selected.sort(key=lambda e:news.event_time(e['stamp']), reverse=True)
    # No more than two articles from one publisher, or four in one run.
    chosen=[]; counts={}; urls=set()
    for event in selected:
        host=urlsplit(event['url']).hostname
        if counts.get(host,0)<2 and event['url'] not in urls:
            chosen.append(event); urls.add(event['url']); counts[host]=counts.get(host,0)+1
        if len(chosen)==4:break
    if not chosen:
        return [], []
    with store.session() as db:
        ids=[e['id'] for e in chosen]
        cached={r['event']:dict(r) for r in db.execute(f"SELECT * FROM research_pages WHERE event IN ({','.join('?' for _ in ids)})", ids)}
    cutoff=(when.astimezone(store.UTC)-dt.timedelta(hours=2)).isoformat(timespec='seconds')
    pending=[e for e in chosen if e['id'] not in cached or (not cached[e['id']]['excerpt'] and cached[e['id']]['checked']<cutoff)]
    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(read, (e['url'] for e in pending)))
        with store.session() as db:
            for event, text in zip(pending, results):
                values={'event':event['id'],'checked':store.now(),'excerpt':text}
                db.execute('INSERT OR REPLACE INTO research_pages VALUES(:event,:checked,:excerpt)', values)
                cached[event['id']]=values
    status=[]; documents=[]
    for event in chosen:
        result=cached[event['id']]
        item={'id':event['id'],'title':event.get('title_zh') or event['title'],'url':event['url'],
              'publisher':event['source'],'published':event['stamp'],'checked':result['checked'],
              'status':'read' if result['excerpt'] else 'unavailable'}
        status.append(item)
        if result['excerpt']:
            documents.append({**item, 'excerpt':result['excerpt']})
    return status, documents
