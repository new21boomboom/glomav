import argparse, concurrent.futures, datetime as dt, logging, os, re, sqlite3
from dataclasses import dataclass, replace
from urllib.parse import urlsplit
import requests
from . import feeds, store, runtime, custom, headline_translation, macro, model_usage, news, polymarket
from .timing import CN, clock
from .catalog import SERIES, SINA_CHINA_INDEXES, SINA_DOMESTIC_FUTURES, SINA_OIL_FUTURES, SPOT_METAL_SYMBOLS, YAHOO_QUOTE_CODES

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
        Task('index_vnindex','VNDIRECT · 越南 VN-Index · 日线',60,feeds.vietnam_history),
        Task('index_hstech','东方财富 · 恒生科技指数',5,feeds.hang_seng_tech),
        Task('silver','Sina Finance · 白银主力合约结算',60,lambda:feeds.sina_domestic_futures_history('silver')),
        Task('gold_futures','Sina Finance · 黄金主力合约日线',60,lambda:feeds.sina_domestic_futures_history('au_main')),
        Task('fred','FRED · 广义美元、信用与 AI 指数',60,feeds.fred),
        Task('vix_history','Cboe · VIX 日线',60,feeds.cboe_vix_history),
        Task('dxy_history','Sina Finance · DXY 日线',60,feeds.sina_dxy_history),
        Task('quote_dxy','Sina Finance · DXY 报价',5,feeds.sina_dxy_quote),
        Task('nominal','美国财政部 · 名义收益率',60,lambda:feeds.treasury(False)),
        Task('ecb_bond_yield','欧洲央行 · 欧元区 AAA 国债收益率',60,feeds.ecb_bond_yield),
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
        Task('bok_news','韩国央行 · 公告',15,feeds.bok_news),
        Task('cbc_news','台湾中央银行 · 公告',15,feeds.cbc_news),
        Task('hkma_news','香港金融管理局 · 公告',15,feeds.hkma_news),
        Task('boc_news','加拿大央行 · 公告',15,feeds.boc_news),
        Task('rba_news','澳大利亚储备银行 · 公告',15,feeds.rba_news),
        Task('rbi_news','印度储备银行 · 公告',15,feeds.rbi_news),
        Task('bok_calendar','韩国央行 · 发布日程',720,feeds.bok_calendar),
        Task('boj_calendar','日本银行 · 发布日程',720,feeds.boj_calendar),
        Task('boc_calendar','加拿大央行 · 会议日历',720,feeds.boc_calendar),
        Task('rba_calendar','澳大利亚储备银行 · 发布日程',720,feeds.rba_calendar),
        Task('nbs_calendar','国家统计局 · 发布日程',720,feeds.nbs_calendar),
        Task('ecb_calendar','欧洲央行 · 会议日历',720,feeds.ecb_calendar),
        Task('fed_calendar','美联储 · 会议日历',120,feeds.fed_calendar),
        Task('google_news','Google 新闻 RSS · 英文与中文',15,feeds.google_news),
        Task(polymarket.MARKET_TASK,'Polymarket · Gamma API',15,polymarket.fetch_markets),
    ]

    existing_task_keys={'kospi':'korea','taiwan':'taiwan'}
    builtins.extend(
        Task(existing_task_keys.get(key,'index_'+key),'Yahoo Finance · '+name,5,lambda key=key:feeds.market_index(key))
        for key,(_,name,_,_) in feeds.INDEX_QUOTES.items()
    )
    builtins.extend(Task('quote_'+key,'Yahoo Finance · '+SERIES[key].name+' · 报价',5,
                         lambda key=key:feeds.yahoo_quote(key)) for key in YAHOO_QUOTE_CODES
                    if key not in SINA_CHINA_INDEXES and key not in ('kospi', 'taiwan'))
    builtins.append(Task('quote_kospi', 'Naver Finance · KOSPI · 实时报价', 5, feeds.kospi_quote))
    builtins.append(Task('quote_taiwan', 'TWSE / Yahoo Finance · 台湾加权指数 · 报价', 5, feeds.taiwan_index_quote))
    for key in SINA_CHINA_INDEXES:
        builtins.append(Task('quote_' + key, 'Sina Finance · ' + SERIES[key].name + ' · 报价', 5,
                             lambda key=key: feeds.china_index_quote(key)))
    for key in SINA_DOMESTIC_FUTURES:
        builtins.append(Task('quote_' + key, 'Sina Finance · ' + SERIES[key].name + ' · 报价', 5,
                             lambda key=key: feeds.sina_domestic_futures_quote(key)))
    for key, (symbol, _) in SINA_OIL_FUTURES.items():
        name = 'Sina Finance · ' + SERIES[key].name
        builtins.append(Task('quote_' + key, name + ' · 报价', 5,
                             lambda key=key: feeds.sina_oil_quote(key)))
        builtins.append(Task('oil_history_' + key, name + ' · 日线', 60,
                             lambda key=key, symbol=symbol: feeds.sina_global_history(key, symbol)))
    for key in SPOT_METAL_SYMBOLS:
        name = 'Sina Finance · ' + SERIES[key].name
        builtins.append(Task('quote_' + key, name + ' · 报价', 5,
                             lambda key=key: feeds.spot_metal_quote(key)))
        builtins.append(Task('spot_history_' + key, name + ' · 日线', 60,
                             lambda key=key: feeds.spot_metal_history(key)))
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
    elif isinstance(exc,feeds.YahooQuoteError):detail=str(exc)
    else:detail=type(exc).__name__
    log.warning('%s: %s',task.key,detail)
    with store.session() as db:
        db.execute('INSERT INTO jobs(name,checked,error,failures) VALUES(?,?,?,1) ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,error=excluded.error,failures=failures+1',(task.key,store.now(),detail))


def run_task(task,backfill,config=None):
    config=runtime.read() if config is None else config
    fetch=lambda: feeds.china_macro(True) if task.key=='nbs' and backfill else task.fetch()
    availability = {}
    try:
        if task.key==polymarket.MARKET_TASK:
            stamp, signals=task.fetch()
            with store.session() as db:
                polymarket.save_cache(db,task.key,stamp,signals)
                db.execute('INSERT OR REPLACE INTO jobs(name,checked,success,error,failures) VALUES(?,?,?,NULL,0)',
                           (task.key,stamp,stamp))
            log.info('%s: %s prediction market signals',task.key,len(signals))
            return
        backups={target:entry for target,entry in config.get('source_backups',{}).items() if entry['task']==task.key}
        if backups:
            from . import source_failover
            if task.key in ('nominal','real'):
                fetch = lambda: feeds.treasury(task.key=='real',allow_mirror=False)
            return source_failover.collect(task,backups,fetch,config)
        if task.key.startswith('quote_'):
            quote=task.fetch()
            with store.session() as db:
                store.put_quote(db,*quote)
                db.execute('INSERT OR REPLACE INTO jobs(name,checked,success,error,failures) VALUES(?,?,?,NULL,0)',
                           (task.key,store.now(),store.now()))
            return
        rows,events=feeds.bls(availability) if task.key=='bls' and task.fetch is feeds.bls else fetch()
        if (task.key in REQUIRED_DATA or task.key.startswith(('custom_','index_')) or task.key=='gold_futures') and not rows:raise ValueError('empty market data')
        with store.session() as db:
            db.execute('BEGIN IMMEDIATE')
            from .catalog import registry
            definitions=registry(db)
            provider = None
            if task.key in ('nominal','real') and rows[0][3].startswith('https://fred.stlouisfed.org/series/'):
                provider = 'FRED · Federal Reserve H.15'
                overlaps = {}
                for series in {row[0] for row in rows} - {'us10_2'}:
                    overlaps[series] = {row['period']:row['value'] for row in db.execute(
                        "SELECT period,value FROM obs WHERE series=? AND (url LIKE ? OR url LIKE ?) ORDER BY id",
                        (series, feeds.TREAS + '%', feeds.TREAS_ARCHIVE + '%'))}
                tolerance = .01  # Both publications express yields as percent to two decimal places.
                for series, direct in overlaps.items():
                    compared = [(row[2], direct[row[1]]) for row in rows if row[0]==series and row[1] in direct][-5:]
                    if len(compared)<3 or any(abs(new-old)>tolerance+1e-9 for new,old in compared):
                        raise ValueError('FRED H.15 Treasury overlap could not be verified')
                rows = [row for row in rows if row[1] not in overlaps.get(row[0], overlaps.get('us10', {}))]
                log.info('%s: verified FRED H.15 mirror (%s non-overlapping observations)', task.key, len(rows))
            elif task.key in ('nominal','real') and rows[0][3].startswith(feeds.TREAS_ARCHIVE):
                provider = 'U.S. Treasury'
            for row in rows:
                store.put(db,*row,allowed=definitions,source=provider)
            if task.key=='bls' and task.fetch is feeds.bls:
                db.execute('DELETE FROM cpi_unavailable')
                db.executemany('INSERT INTO cpi_unavailable(series,period,baseline) VALUES(?,?,?)',
                               ((series,*periods) for series,periods in availability.items()))
            news_cutoff=dt.datetime.now(store.UTC)-dt.timedelta(days=7)
            for item in events:
                title,stamp,source,url,kind,topic,*metadata=item
                if kind == 'media' and news.is_placeholder_headline(title):
                    continue
                if kind in ('official','media'):
                    published=news.event_time(stamp)
                    if published is None or published < news_cutoff:
                        continue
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
            db.execute('INSERT OR REPLACE INTO jobs(name,checked,success,error,failures,provider) VALUES(?,?,?,NULL,0,?)',
                       (task.key,store.now(),store.now(),provider))
        log.info('%s: %s observations, %s events',task.key,len(rows),len(events))
    except (Exception,) as exc:failure(task,exc)


def collect(force=False,only=None,backfill=False):
    with store.session() as db:previous={r['name']:dict(r) for r in db.execute('SELECT * FROM jobs')}
    now=dt.datetime.now(store.UTC); selected=[]
    config=runtime.read()
    enrolled={entry['task'] for entry in config.get('source_backups',{}).values()}
    for task in tasks(config):
        if not task.enabled or (only and task.key not in only):continue
        if not force and task.key=='alpaca_live' and clock('XNYS')['state']!='交易中' and now.minute%60!=0:continue
        r=previous.get(task.key); wait=task.every
        if r and r['error'] and task.key not in enrolled:wait=max(wait,min(180,5*2**min(r['failures'],5)))
        if not force and r and now-dt.datetime.fromisoformat(r['checked'])<dt.timedelta(minutes=max(1,wait-1)):continue
        selected.append(task)
    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        list(pool.map(lambda task:run_task(task,backfill,config),selected))


def translate_events(force=False):
    from .engine import model_enabled,model_error_detail,translate_event_titles
    if not model_enabled('translation'):return {'zh':{'status':'disabled'},'en':{'status':'disabled'}}
    now=dt.datetime.now(store.UTC);local_today=now.astimezone(CN).date();start=(local_today-dt.timedelta(days=14)).isoformat();end=(local_today+dt.timedelta(days=8)).isoformat()
    with store.session() as db:
        interval=int(store.setting(db,'translation_interval',5))
        pending=polymarket.pending_titles(db,now,runtime.read(db))
        db.create_function('is_placeholder_headline', 1, news.is_placeholder_headline, deterministic=True)
        todo = {}
        for lang in ('zh', 'en'):
            todo[lang] = [dict(row) for row in db.execute(
                f"SELECT id,title FROM events WHERE title_{lang} IS NULL AND stamp>=? AND stamp<? "
                "AND source IS NOT ? AND NOT (kind='media' AND is_placeholder_headline(title)) "
                "ORDER BY CASE WHEN kind='calendar' THEN 0 WHEN kind='official' THEN 1 ELSE 2 END, "
                'stamp DESC,id DESC LIMIT 80', (start, end, news.RETIRED_ORACLE))]
    # Reserve space in the Chinese batch so a busy news queue cannot starve displayed titles.
    news_rows=todo['zh']
    next_id=max((row['id'] for row in news_rows),default=0)+1
    polymarket_rows=dict(enumerate(pending,next_id))
    todo['zh']=[{'id':ident,'title':title} for ident,title in polymarket_rows.items()]+news_rows[:80-len(polymarket_rows)]
    results={}
    for lang,rows in todo.items():
        if not rows:
            results[lang]={'status':'no_work','count':0}
            continue
        name=f'event_translation_{lang}'
        usage = model_usage.counters()
        try:
            with store.session() as db:
                job=db.execute('SELECT checked FROM jobs WHERE name=?',(name,)).fetchone()
            if not force and job and now-dt.datetime.fromisoformat(job['checked'])<dt.timedelta(minutes=interval):
                results[lang]={'status':'waiting','count':0}
                continue
            extra = polymarket_rows if lang == 'zh' else {}
            with store.session() as db:
                titles, queued, duplicates, reused, local = headline_translation.plan(db, rows, lang, extra)
            usage.update(local_titles=local, reused_titles=reused)
            issues = []
            if queued:
                titles.update(translate_event_titles(queued,lang,issues=issues,usage=usage))
            repeated = {ident:titles[first] for ident,first in duplicates.items() if first in titles}
            titles.update(repeated)
            usage['reused_titles'] += len(repeated)
            pending = len(rows)-len(titles)
            detail = f'{pending} pending. '+ '; '.join(issues)[:400] if issues else None
            field = 'title_en' if lang=='en' else 'title_zh'
            checked = store.now()
            with store.session() as db:
                db.execute('BEGIN IMMEDIATE')
                db.executemany(f'UPDATE events SET {field}=? WHERE id=? AND {field} IS NULL',
                               [(title,ident) for ident,title in titles.items() if ident not in extra])
                db.executemany('INSERT OR IGNORE INTO polymarket_titles(title,title_zh) VALUES(?,?)',
                               [(extra[ident],title) for ident,title in titles.items() if ident in extra])
                db.execute('''INSERT INTO jobs(name,checked,success,error,failures,model_usage) VALUES(?,?,?,?,?,?)
                    ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,model_usage=excluded.model_usage,
                    success=COALESCE(excluded.success,jobs.success),error=excluded.error,
                    failures=CASE WHEN excluded.error IS NULL THEN 0 ELSE jobs.failures+1 END''',
                    (name,checked,checked if titles else None,detail,int(bool(detail)),store.dumps(usage)))
            if detail:
                log.warning('%s: %s titles translated; %s',name,len(titles),detail)
            else:
                log.info('%s: %s titles translated',name,len(titles))
            status = 'success' if not detail else 'partial' if titles else 'failed'
            results[lang] = {'status':status,'count':len(titles)}
            if detail:
                results[lang]['error'] = detail
        except Exception as exc:
            detail=model_error_detail(exc) if isinstance(exc,requests.RequestException) else f'{type(exc).__name__}: {str(exc)[:150]}'
            with store.session() as db:
                db.execute('INSERT INTO jobs(name,checked,error,failures,model_usage) VALUES(?,?,?,1,?) ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,error=excluded.error,failures=failures+1,model_usage=excluded.model_usage',(name,store.now(),detail,store.dumps(usage)))
            log.warning('%s: %s',name,detail)
            results[lang]={'status':'failed','error':detail}
    return results


def translate_content():
    # Kept as a compatibility entry point; full reports are generated in-language, never translated.
    return


def main():
    p=argparse.ArgumentParser();p.add_argument('mode',choices=('collect','analyse','prune','source-audit'));p.add_argument('--force',action='store_true');p.add_argument('--only',nargs='+');p.add_argument('--backfill',action='store_true');a=p.parse_args()
    logging.basicConfig(level=logging.INFO,format='%(levelname)s %(message)s');store.init()
    if a.mode=='collect':
        collect(a.force,a.only,a.backfill)
        from .translation_run import scheduled
        scheduled()
        translate_content()
    elif a.mode=='analyse':
        from .analysis_run import scheduled
        scheduled(a.force)
    elif a.mode=='source-audit':
        from .source_audit import scheduled
        scheduled(force=a.force)
    else:
        from .retention import prune_old_news
        prune_old_news()

if __name__=='__main__':main()

