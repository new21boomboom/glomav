import argparse, concurrent.futures, datetime as dt, logging, os, re, sqlite3
from dataclasses import dataclass, replace
from urllib.parse import urlsplit
import requests
from . import feeds, store, runtime, custom, macro
from .timing import CN, clock

log=logging.getLogger('finboard')
@dataclass(frozen=True)
class Task:
    key:str
    name:str
    every:int
    fetch:object
    enabled:bool=True


def tasks(config=None):
    config=runtime.read() if config is None else config
    builtins = [
        Task('bao','BaoStock · 中国指数',60,feeds.bao),
        Task('korea','Naver · 韩国 KOSPI 指数',60,feeds.korea_index),
        Task('taiwan','TWSE · 台湾加权指数',720,feeds.taiwan_index),
        Task('silver','SHFE · 白银主力合约',720,feeds.shfe_silver),
        Task('gold_futures','SHFE · 黄金主力合约',5,feeds.shfe_gold),
        Task('fred','FRED · 美元、VIX 与信用',60,feeds.fred),
        Task('nominal','美国财政部 · 名义收益率',60,lambda:feeds.treasury(False)),
        Task('real','美国财政部 · 实际收益率',60,lambda:feeds.treasury(True)),
        Task('fed_mpt','亚特兰大联储 · 会议加降息概率',60,feeds.fed_probabilities),
        Task('fx','欧洲央行 · 参考汇率',60,feeds.fx),
        Task('wti','EIA · WTI 现货',60,lambda:feeds.energy('wti','RWTCd')),
        Task('brent','EIA · Brent 现货',60,lambda:feeds.energy('brent','RBRTED')),
        Task('stocks','EIA · 原油库存',120,lambda:feeds.energy('oilstock','WCESTUS1w')),
        Task('btc','Kraken · BTC 日线',60,lambda:feeds.kraken('btc',1440)),
        Task('eth','Kraken · ETH 日线',60,lambda:feeds.kraken('eth',1440)),
        Task('btc_live','Kraken · BTC 盘中',5,lambda:feeds.kraken('btc',5)),
        Task('eth_live','Kraken · ETH 盘中',5,lambda:feeds.kraken('eth',5)),
        Task('bls','美国 BLS · 主要指标',360,feeds.bls),
        Task('corepce','BEA / FRED · 核心 PCE',60,macro.corepce),
        Task('cn10','中债 · 中国国债收益率',60,macro.chinabond),
        Task('cny_fix','中国外汇交易中心 · 人民币中间价',30,macro.parity),
        Task('inflation_nowcast','克利夫兰联储 · 通胀即时预测',120,macro.inflation_nowcast),
        Task('bea_news','美国 BEA · 经济数据原文',20,macro.bea_news),
        Task('bis_cn','BIS · 人民币政策利率',360,lambda:feeds.bis('CN')),
        Task('bis_us','BIS · 美国政策利率',360,lambda:feeds.bis('US')),
        Task('nbs','国家统计局 · 主要指标',60,lambda:feeds.china_macro()),
        Task('fed','美联储 · 公告',15,feeds.federal),
        Task('nbs_news','国家统计局 · 公告',15,feeds.chinese_news),
        Task('pbc_news','中国人民银行 · 公告',15,feeds.pboc_news),
        Task('bls_calendar','美国 BLS · 发布日历',120,feeds.bls_calendar),
        Task('xoomar_calendar','XOOMAR · 美国经济日历',120,feeds.xoomar_calendar),
        Task('bea_calendar','美国 BEA · GDP 与 PCE 发布日历',720,feeds.bea_calendar),
        Task('ecb_news','欧洲央行 · 公告',15,feeds.ecb_news),
        Task('sec_news','美国 SEC · 公告',15,feeds.sec_news),
        Task('boj_news','日本银行 · 公告',15,feeds.boj_news),
        Task('nbs_calendar','国家统计局 · 发布日程',720,feeds.nbs_calendar),
        Task('ecb_calendar','欧洲央行 · 会议日历',720,feeds.ecb_calendar),
        Task('fed_calendar','美联储 · 会议日历',120,feeds.fed_calendar),
        Task('google_news','Google 新闻 RSS · 英文与中文',15,feeds.google_news),
    ]

    builtins.extend(Task('index_'+key,'指数 · '+item[1],5,lambda key=key:feeds.market_index(key)) for key,item in feeds.INDEX_QUOTES.items())
    result=[]
    for task in builtins:
        options=config.get('sources',{}).get(task.key,{})
        result.append(replace(task,every=int(options.get('interval',task.every)),enabled=task.enabled and options.get('enabled',True)))
    for source in config.get('custom_sources',[]):
        result.append(Task(source['key'],source['name'],source['interval'],lambda source=source:custom.fetch(source),source['enabled']))
    return result

REQUIRED_DATA={'bao','korea','taiwan','silver','alpaca','alpaca_live','spy_nav','xsd_nav','hkma','nominal','real','fx','fred','wti','brent','stocks','btc','eth','btc_live','eth_live','bls','bis_cn','bis_us','nbs','corepce','cn10','cny_fix'}

def failure(task,exc):
    if getattr(exc,'response',None) is not None:detail=f'HTTP {exc.response.status_code}'
    else:detail=type(exc).__name__
    log.warning('%s: %s',task.key,detail)
    with store.session() as db:
        db.execute('INSERT INTO jobs(name,checked,error,failures) VALUES(?,?,?,1) ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,error=excluded.error,failures=failures+1',(task.key,store.now(),detail))


def run_task(task,backfill):
    try:
        rows,events=feeds.china_macro(True) if task.key=='nbs' and backfill else task.fetch()
        if (task.key in REQUIRED_DATA or task.key.startswith(('custom_','index_')) or task.key=='gold_futures') and not rows:raise ValueError('empty market data')
        with store.session() as db:
            db.execute('BEGIN IMMEDIATE')
            from .catalog import registry
            definitions=registry(db)
            for row in rows:store.put(db,*row,allowed=definitions)
            for item in events:
                title,stamp,source,url,kind,topic,*metadata=item
                period_label,previous,forecast,actual,unit=(metadata+[None]*5)[:5]
                forecast_seen=store.now() if forecast is not None else None
                p=urlsplit(url); clean=p._replace(fragment='',query='').geturl()
                identity=store.digest([kind,source,title] if kind=='calendar' else [kind,re.sub(r'[^\w一-龥]','',title.lower())])
                db.execute('''INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen,period_label,previous,forecast,actual,unit,forecast_seen)
                    VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(fingerprint) DO UPDATE SET stamp=excluded.stamp,url=excluded.url,
                    period_label=COALESCE(excluded.period_label,events.period_label),previous=COALESCE(excluded.previous,events.previous),
                    forecast=COALESCE(excluded.forecast,events.forecast),forecast_seen=COALESCE(events.forecast_seen,excluded.forecast_seen),
                    actual=COALESCE(excluded.actual,events.actual),unit=COALESCE(excluded.unit,events.unit)
                    WHERE excluded.kind='calendar' ''',(identity,title,stamp,source,clean,kind,topic,store.now(),period_label,previous,forecast,actual,unit,forecast_seen))
            db.execute('INSERT OR REPLACE INTO jobs(name,checked,success,error,failures) VALUES(?,?,?,NULL,0)',(task.key,store.now(),store.now()))
        log.info('%s: %s observations, %s events',task.key,len(rows),len(events))
    except (Exception,) as exc:failure(task,exc)


def collect(force=False,only=None,backfill=False):
    with store.session() as db:previous={r['name']:dict(r) for r in db.execute('SELECT * FROM jobs')}
    now=dt.datetime.now(store.UTC); selected=[]
    for task in tasks():
        if not task.enabled or (only and task.key not in only):continue
        if not force and task.key=='alpaca_live' and clock('XNYS')['state']!='交易中' and now.minute%60!=0:continue
        r=previous.get(task.key); wait=task.every
        if r and r['error']:wait=max(wait,min(180,5*2**min(r['failures'],5)))
        if not force and r and now-dt.datetime.fromisoformat(r['checked'])<dt.timedelta(minutes=max(1,wait-1)):continue
        selected.append(task)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(lambda task:run_task(task,backfill),selected))


def translate_events(force=False):
    from .engine import model_enabled,model_error_detail,translate_event_titles
    if not model_enabled('translation'):return
    now=dt.datetime.now(store.UTC);local_today=now.astimezone(CN).date();start=(local_today-dt.timedelta(days=14)).isoformat();end=(local_today+dt.timedelta(days=8)).isoformat()
    with store.session() as db:
        todo={
            'zh':[dict(row) for row in db.execute('SELECT id,title FROM events WHERE title_zh IS NULL AND stamp>=? AND stamp<? ORDER BY CASE WHEN kind=\'official\' THEN 0 ELSE 1 END,stamp DESC,id DESC LIMIT 80',(start,end))],
            'en':[dict(row) for row in db.execute('SELECT id,title FROM events WHERE title_en IS NULL AND stamp>=? AND stamp<? ORDER BY CASE WHEN kind=\'official\' THEN 0 ELSE 1 END,stamp DESC,id DESC LIMIT 80',(start,end))],
        }
    for lang,rows in todo.items():
        if not rows:continue
        name=f'event_translation_{lang}'
        try:
            with store.session() as db:
                job=db.execute('SELECT checked FROM jobs WHERE name=?',(name,)).fetchone()
            if not force and job and now-dt.datetime.fromisoformat(job['checked'])<dt.timedelta(minutes=4):continue
            titles=translate_event_titles(rows,lang)
            field='title_en' if lang=='en' else 'title_zh'
            with store.session() as db:
                db.execute('BEGIN IMMEDIATE')
                db.executemany(f'UPDATE events SET {field}=? WHERE id=? AND {field} IS NULL',[(title,ident) for ident,title in titles.items()])
                db.execute('INSERT INTO jobs(name,checked,success,error,failures) VALUES(?,?,?,NULL,0) ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,success=excluded.success,error=NULL,failures=0',(name,store.now(),store.now()))
            log.info('%s: %s titles translated',name,len(titles))
        except Exception as exc:
            detail=model_error_detail(exc) if isinstance(exc,requests.RequestException) else f'{type(exc).__name__}: {str(exc)[:150]}'
            with store.session() as db:
                db.execute('INSERT INTO jobs(name,checked,error,failures) VALUES(?,?,?,1) ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,error=excluded.error,failures=failures+1',(name,store.now(),detail))
            log.warning('%s: %s',name,detail)


def translate_content():
    # Kept as a compatibility entry point; full reports are generated in-language, never translated.
    return


def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=('collect','analyse'));p.add_argument('--force',action='store_true');p.add_argument('--only',nargs='+');p.add_argument('--backfill',action='store_true');a=p.parse_args()
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s');store.init()
    if a.mode=='collect':
        collect(a.force,a.only,a.backfill)
        translate_events(a.force)
        translate_content()
    else:
        from .engine import analyse_both
        analyse_both(a.force)

if __name__=='__main__':main()

