"""Private management endpoints and single administrator sessions."""
import asyncio
import datetime as dt
import hashlib, hmac, json, secrets, sqlite3
import requests
from urllib.parse import urlsplit
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pathlib import Path
from . import store, runtime, custom, analysis_run, translation_run, source_audit, source_failover, model_usage
from .source_inventory import inventory, public_url

router=APIRouter()
COOKIE='finboard_admin'

def password_hash(password):
    salt=secrets.token_hex(16)
    digest=hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex()
    return salt+':'+digest

def password_ok(password,stored):
    try:
        salt,digest=stored.split(':')
        return hmac.compare_digest(hashlib.scrypt(password.encode(),salt=bytes.fromhex(salt),n=16384,r=8,p=1).hex(),digest)
    except (ValueError,TypeError):return False

def init():
    with store.session() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS admin_account(id INTEGER PRIMARY KEY CHECK(id=1),username TEXT NOT NULL,password TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_sessions(token TEXT PRIMARY KEY,csrf TEXT NOT NULL,expires TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS admin_attempts(ip TEXT NOT NULL,stamp TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS admin_attempt_stamp ON admin_attempts(stamp);
        ''')
        if not db.execute('SELECT 1 FROM admin_account WHERE id=1').fetchone():
            db.execute('INSERT OR IGNORE INTO admin_account VALUES(1,?,?)',('admin',password_hash('admin123')))
        runtime.ensure_prompts(db)
        runtime.ensure_emerging_market_cards(db)
    runtime.cipher()

def same_origin(request):
    origin=request.headers.get('origin','')
    scheme=request.headers.get('x-forwarded-proto',request.url.scheme)
    if origin!=scheme+'://'+request.headers.get('host',''):raise HTTPException(403,'请求来源无效')

def auth(request:Request):
    token=request.cookies.get(COOKIE,'')
    digest=hashlib.sha256(token.encode()).hexdigest()
    with store.session() as db:
        row=db.execute('SELECT * FROM admin_sessions WHERE token=? AND expires>?',(digest,store.now())).fetchone()
    if not row:raise HTTPException(401,'请登录管理后台')
    if request.method not in ('GET','HEAD'):
        same_origin(request)
        if not hmac.compare_digest(request.headers.get('x-csrf-token',''),row['csrf']):raise HTTPException(403,'请求校验失败，请刷新重试')
    return dict(row)

async def body(request):
    raw=await request.body()
    if len(raw)>65536:raise HTTPException(413,'配置内容过大')
    try:
        value=json.loads(raw)
        if not isinstance(value,dict):raise ValueError()
        return value
    except (ValueError,TypeError):raise HTTPException(422,'请输入有效 JSON 配置')

def checked(function,*args,**kwargs):
    try:return function(*args,**kwargs)
    except (ValueError,TypeError,KeyError,OverflowError,IndexError) as error:
        raise HTTPException(422,str(error)[:180])

@router.get('/admin',include_in_schema=False)
@router.get('/admin/',include_in_schema=False)
def page():return FileResponse(Path(__file__).resolve().parents[1]/'static'/'admin.html',headers={'Cache-Control':'no-store'})

@router.post('/api/admin/login')
async def login(request:Request,response:Response):
    same_origin(request)
    data=await body(request)
    username=str(data.get('username',''));password=str(data.get('password',''))
    if len(username)>64 or len(password)>256:raise HTTPException(422,'账号或密码过长')
    ip=request.client.host if request.client else 'unknown'
    # Uvicorn accepts forwarding only from the local reverse proxy.
    cutoff=(dt.datetime.now(store.UTC)-dt.timedelta(minutes=15)).isoformat(timespec='seconds')
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM admin_attempts WHERE stamp<?',(cutoff,))
        if db.execute('SELECT count(*) FROM admin_attempts WHERE ip=?',(ip,)).fetchone()[0]>=5:raise HTTPException(429,'登录失败次数过多，请 15 分钟后重试')
        account=db.execute('SELECT * FROM admin_account WHERE id=1').fetchone()
        valid=password_ok(password,account['password']) and hmac.compare_digest(username.encode(),account['username'].encode())
        if not valid:db.execute('INSERT INTO admin_attempts VALUES(?,?)',(ip,store.now()))
        else:
            db.execute('DELETE FROM admin_attempts WHERE ip=?',(ip,))
            db.execute('DELETE FROM admin_sessions WHERE expires<=?',(store.now(),))
            token=secrets.token_urlsafe(32);csrf=secrets.token_urlsafe(24)
            expires=(dt.datetime.now(store.UTC)+dt.timedelta(hours=12)).isoformat(timespec='seconds')
            db.execute('INSERT INTO admin_sessions VALUES(?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),csrf,expires))
    if not valid:raise HTTPException(401,'账号或密码错误')
    response.set_cookie(COOKIE,token,max_age=43200,httponly=True,samesite='strict',secure=request.headers.get('x-forwarded-proto',request.url.scheme)=='https',path='/')
    return {'username':username,'csrf':csrf}

@router.get('/api/admin/session')
def session(user=Depends(auth)):
    with store.session() as db:account=db.execute('SELECT username FROM admin_account WHERE id=1').fetchone()
    return {'username':account['username'],'csrf':user['csrf']}

@router.post('/api/admin/logout')
def logout(response:Response,user=Depends(auth)):
    with store.session() as db:db.execute('DELETE FROM admin_sessions WHERE token=?',(user['token'],))
    response.delete_cookie(COOKIE,path='/')
    return {'ok':True}

@router.get('/api/admin/analysis-run')
def analysis_status(response:Response,user=Depends(auth)):
    response.headers['Cache-Control']='no-store'
    state=analysis_run.status()
    state['checks']={lang:model_usage.view(row) for lang,row in analysis_run.latest_checks().items()}
    return state

@router.post('/api/admin/analysis-run',status_code=202)
def start_analysis(background:BackgroundTasks,user=Depends(auth)):
    from .engine import model_enabled
    lock=analysis_run.acquire()
    if lock is None:raise HTTPException(409,'已有研判任务在运行。')
    try:
        if not model_enabled():raise HTTPException(422,'请先启用 AI 研判并保存完整的模型配置。')
        state={'status':'running','started':store.now()}
        analysis_run.save(state)
        background.add_task(analysis_run.manual,lock,state)
    except BaseException:
        lock.close()
        raise
    return {'busy':True,'run':state}

@router.get('/api/admin/translation-run')
def translation_status(response:Response,user=Depends(auth)):
    response.headers['Cache-Control']='no-store'
    state = translation_run.status()
    with store.session() as db:
        state['jobs'] = {lang: model_usage.view(db.execute(
            'SELECT checked,success,error,failures,model_usage FROM jobs WHERE name=?',
            ('event_translation_' + lang,)).fetchone()) for lang in ('zh','en')}
    return state

@router.post('/api/admin/translation-run',status_code=202)
def start_translation(background:BackgroundTasks,user=Depends(auth)):
    from .engine import model_enabled
    lock=translation_run.acquire()
    if lock is None:raise HTTPException(409,'已有新闻翻译任务在运行。')
    try:
        if not model_enabled('translation'):raise HTTPException(422,'请先启用新闻翻译并保存完整的模型配置。')
        state={'status':'running','started':store.now()}
        translation_run.save(state)
        background.add_task(translation_run.manual,lock,state)
    except BaseException:
        lock.close()
        raise
    return {'busy':True,'run':state}

@router.get('/api/admin/source-audit-run')
def source_audit_status(response:Response,user=Depends(auth)):
    response.headers['Cache-Control']='no-store'
    return source_audit.status()


@router.post('/api/admin/source-audit-run',status_code=202)
def start_source_audit(background:BackgroundTasks,user=Depends(auth)):
    lock=source_audit.acquire()
    if lock is None:
        raise HTTPException(409,'已有数据源巡检在运行。')
    try:
        ident=source_audit.start('manual')
        background.add_task(source_audit.run,lock,ident,'manual')
    except BaseException:
        lock.close()
        raise
    return {'busy':True,'id':ident}


@router.post('/api/admin/source-backups')
async def verify_source_backup(request:Request,user=Depends(auth)):
    payload=await body(request)
    current=runtime.read()
    try:
        entry=await asyncio.to_thread(source_failover.prepare,payload,current)
    except (ValueError,KeyError) as exc:
        detail=str(exc) if str(exc) in ('stale_quote','not_expected','invalid_previous_close',
            'Backup observation is stale','Backup quote is older than the latest stored quote',
            'At least three comparable overlapping observations are required','Prior close does not match the existing series','This observation frequency is not supported for failover',
            'Contract-specific policy probabilities need a dedicated adapter',
            'Confirm instrument, venue, unit, currency, frequency and time basis',
            'Choose an enabled market data collector and one of its series','Unsupported built-in backup for this series',
            'Choose a disabled JSON mapping with a different host and matching group, unit and frequency',
            'Supply the previous-close and trading-session JSON paths','Previous-close mismatch') else 'Backup sample did not pass validation'
        raise HTTPException(422,detail)
    except Exception as exc:
        raise HTTPException(422,'Backup sample failed: '+source_failover.describe_error(exc))
    key=entry['task']+':'+entry['series']
    if payload.get('save') is True:
        with store.session() as db:
            db.execute('BEGIN IMMEDIATE')
            config=runtime.read(db)
            if source_failover.state(db,key).get('active'):
                raise HTTPException(409,'Switch back to the primary source before changing this backup')
            if (config.get('custom_sources')!=current.get('custom_sources') or config.get('sources')!=current.get('sources')
                or config.get('source_backups',{}).get(key)!=current.get('source_backups',{}).get(key)):
                raise HTTPException(409,'Source configuration changed; verify again')
            backups=config.setdefault('source_backups',{})
            if any(target!=key and existing['series']==entry['series'] and existing['kind']==entry['kind'] for target,existing in backups.items()):
                raise HTTPException(422,'This series already has a registered backup for this input type')
            backups[key]=entry
            source_failover.save(db,key,{})
            source_failover.record(db,key,'registered','sample_verified',entry['provider'],entry['period'])
            runtime.write(db,config)
    return {'target':key,'backup':{k:v for k,v in entry.items() if k not in ('revision','url')},'saved':payload.get('save') is True}


@router.post('/api/admin/source-backups/{target}/switch-back')
async def switch_source_back(target:str,user=Depends(auth)):
    from .worker import tasks
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE')
        config=runtime.read(db)
        entry=config.get('source_backups',{}).get(target)
        prior=source_failover.state(db,target)
        if not entry or not prior.get('active') or prior.get('recovered',0)<2 or not source_failover.can_switch(prior):
            raise HTTPException(409,'Primary source must pass two fresh, current checks before switching back')
        task=next((task for task in tasks(config) if task.key==entry['task'] and task.enabled),None)
        if not task:
            raise HTTPException(409,'Primary collector is disabled')
        source_failover.save(db,target,{'active':False,'failures':0,'recovered':0,'switched_back':store.now()})
        source_failover.record(db,target,'failback','admin_confirmed',task.name,prior['primary_period'])
    return {'ok':True}


@router.delete('/api/admin/source-backups/{target}')
def delete_source_backup(target:str,user=Depends(auth)):
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE')
        config=runtime.read(db)
        if target not in config.get('source_backups',{}):
            raise HTTPException(404,'Backup not found')
        if source_failover.state(db,target).get('active'):
            raise HTTPException(409,'Switch back to the primary source before removing this backup')
        entry=config['source_backups'].pop(target)
        db.execute('DELETE FROM source_failovers WHERE target=?',(target,))
        source_failover.record(db,target,'removed','admin_removed',entry['provider'],None)
        runtime.write(db,config)
    return {'ok':True}


def view(config,db):
    from .catalog import registry, default_market_cards
    from .worker import tasks
    from .engine import SECTORS
    model=runtime.model(config,'research')
    model.pop('api_key')
    model['key_configured']=bool(runtime.secret('ai_key',config))
    translation_model=runtime.model(config,'translation')
    translation_model.pop('api_key')
    translation_model['key_configured']=bool(runtime.secret('translation_ai_key',config) if 'translation_ai' in config else runtime.secret('ai_key',config))
    translation_model['inherited']='translation_ai' not in config
    audit_model=runtime.model(config,'source_audit')
    audit_model['key_configured']=bool(audit_model.pop('api_key'))
    audit_model['inherited']='source_audit_ai' not in config
    backups=[]
    for target,entry in config.get('source_backups',{}).items():
        status=source_failover.state(db,target)
        address=entry['url']
        backups.append({**{k:v for k,v in entry.items() if k not in ('revision','url')}, **status,
                        'target':target,'can_switch':source_failover.can_switch(status),'url':address})
    last={row['name']:dict(row) for row in db.execute('SELECT * FROM jobs')}
    sources=[]
    for task in tasks(config):
        detail=last.get(task.key,{})
        info=inventory(task.key,config)
        addresses=info.addresses()
        if task.key.startswith('custom_'):
            mapping=next(item for item in config['custom_sources'] if item['key']==task.key)
            addresses=[{**address,'url':source_failover.mask_custom_url(address['url'],mapping['auth_type']!='none')} for address in addresses]
        sources.append({'key':task.key,'name':task.name,'interval':task.every,'enabled':task.enabled,
            'desired_enabled':config.get('sources',{}).get(task.key,{}).get('enabled',task.enabled if task.key.startswith('custom_') else True),
            'addresses':addresses,'kind':info.kind,'series':list(info.series),
            'backups':[backup for backup in backups if backup['task']==task.key],
            'configured':task.key not in ('alpaca','alpaca_live') or bool(runtime.secret('alpaca_key',config) and runtime.secret('alpaca_secret',config)),
            **{k:detail.get(k) for k in ('checked','success','error','failures')}})
    customs=[]
    for source in config.get('custom_sources',[]):
        customs.append({k:v for k,v in source.items() if k!='auth_secret'}|{'key_configured':bool(source.get('auth_secret'))})
    ai_job=last.get('event_translation_zh',{})
    en_job=last.get('event_translation_en',{})
    check=db.execute("SELECT stamp,status,detail,model_usage FROM checks WHERE lang='zh' ORDER BY id DESC LIMIT 1").fetchone()
    check_en=db.execute("SELECT stamp,status,detail,model_usage FROM checks WHERE lang='en' ORDER BY id DESC LIMIT 1").fetchone()
    definitions=registry(db,config)
    market_defaults=default_market_cards(definitions)
    market_layout={group:[key for key in keys if key in market_defaults[group]]
                   for group,keys in config.get('market_cards',{}).items() if group in market_defaults}
    return {'interval':int(store.setting(db,'interval',30)),'ai':model,
        'prompts':{**{key:runtime.prompt(key,config) for key in runtime.PROMPT_DEFAULTS},'research':runtime.prompt('research_zh',config),'translation':runtime.prompt('translation_zh',config)},
        'defaults':{'prompts':runtime.PROMPT_DEFAULTS,'tickers':runtime.DEFAULT_TICKERS,'cross_market':runtime.DEFAULT_CROSS_MARKET,'market_cards':market_defaults},
        'tickers':config.get('tickers',runtime.DEFAULT_TICKERS),
        'cross_market':config.get('cross_market',runtime.DEFAULT_CROSS_MARKET),
        'market_cards':market_layout,
        'series':[{'key':key,'name':s.name,'group':s.group,'unit':s.unit,'freq':s.freq} for key,s in definitions.items()],
        'sources':sources,'custom_sources':customs,'groups':list(custom.MARKET_GROUP_ORDER),
        'sectors':[{'key':s.key,'name':s.name} for s in SECTORS],
        'alpaca':{'key_configured':bool(runtime.secret('alpaca_key',config)),'secret_configured':bool(runtime.secret('alpaca_secret',config))},
        'translation_ai':translation_model,'source_audit_ai':audit_model,'source_backups':backups,
        'backup_adapters':{s['key']:{key:[{'id':adapter,'label':label} for adapter,label,_ in source_failover.builtins(s['key'],key,s['kind'])]
            for key in s['series'] if key in definitions and source_failover.supported(key,s['kind'],definitions[key])} for s in sources if s['enabled'] and s['kind'] in ('history','quote','intraday')},
        'ai_status':model_usage.view(check),'ai_status_en':model_usage.view(check_en),
        'translation_interval':int(store.setting(db,'translation_interval',5)),
        'translation_status':model_usage.view({k:ai_job.get(k) for k in ('checked','success','error','failures','model_usage')}),
        'translation_status_en':model_usage.view({k:en_job.get(k) for k in ('checked','success','error','failures','model_usage')})}

@router.get('/api/admin/config')
def config_get(user=Depends(auth)):
    with store.session() as db:return view(runtime.read(db),db)

def apply_settings(data,config,db):
    changed=False
    if 'translation_interval' in data:
        interval=int(data['translation_interval'])
        if interval<5 or interval>10080 or interval%5:raise ValueError('翻译频率须为 5 至 10080 分钟，且为 5 的倍数')
        store.set_setting(db,'translation_interval',interval)
    if 'interval' in data:
        interval=int(data['interval'])
        if interval<5 or interval>10080 or interval%5:raise ValueError('检查频率须为 5 至 10080 分钟，且为 5 的倍数')
        store.set_setting(db,'interval',interval)
    for field,purpose,secret_name in (('ai','research','ai_key'),('translation_ai','translation','translation_ai_key'),('source_audit_ai','source_audit','source_audit_ai_key')):
        if field not in data:continue
        profile=data[field]
        previous=runtime.model(config,purpose)
        saved={key:str(profile.get(key,previous[key])).strip() for key in ('name','base_url','model')}
        if not saved['name'] or not saved['model'] or len(saved['model'])>150 or len(saved['name'])>80:raise ValueError('服务名称和模型不能为空')
        if not saved['base_url']:raise ValueError('大模型 API 地址不能为空')
        parsed=urlsplit(saved['base_url'])
        if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:raise ValueError('大模型 API 必须为 HTTPS 地址')
        if len(saved['base_url'])>2048:raise ValueError('API 地址过长')
        token=str(profile.get('api_key','')).strip()
        if len(token)>4096 or '\r' in token or '\n' in token:raise ValueError('API 密钥无效')
        if parsed.netloc.lower()!=urlsplit(previous['base_url']).netloc.lower() and not token and not profile.get('clear_key') and previous['api_key']:
            raise ValueError('更换 API 域名时请重新填写密钥')
        if token:config.setdefault('secrets',{})[secret_name]=runtime.seal(token)
        elif profile.get('clear_key'):config.setdefault('secrets',{})[secret_name]=''
        elif previous['api_key'] and purpose!='research' and secret_name not in config.get('secrets',{}):
            config.setdefault('secrets',{})[secret_name]=runtime.seal(previous['api_key'])
        if purpose=='research':
            saved['enabled']=bool(profile.get('enabled',previous['enabled']))
            changed=changed or saved!={key:previous[key] for key in saved} or bool(token) or bool(profile.get('clear_key'))
        else:
            saved['enabled']=bool(profile.get('enabled',previous['enabled']))
        config[field]=saved
    if 'prompts' in data:
        prompts=dict(data['prompts'])
        for legacy,canonical in (('research','research_zh'),('translation','translation_zh')):
            if legacy in prompts and canonical not in prompts:prompts[canonical]=prompts[legacy]
        for key in runtime.PROMPT_DEFAULTS:
            if key in prompts:
                text=str(prompts[key]).strip()
                if key=='research_zh' and runtime.RESEARCH_RULES not in text:
                    text+='\n\n'+runtime.RESEARCH_RULES
                if not text or len(text)>12000:raise ValueError('提示词须为 1 至 12000 字')
                if key.startswith('research_') and text!=runtime.prompt(key,config):changed=True
                config.setdefault('prompts',{})[key]=text
                if key=='research_zh':config['prompts']['research']=text
                if key=='translation_zh':config['prompts']['translation']=text
    if 'tickers' in data or 'cross_market' in data:
        from .catalog import registry
        available=registry(db,config)
        for field in ('tickers','cross_market'):
            if field not in data:continue
            keys=data[field]
            if (not isinstance(keys,list) or len(keys)>100
                or any(not isinstance(key,str) or key not in available for key in keys)
                or len(set(keys))!=len(keys)):raise ValueError('图卡列表含无效或重复指标')
            config[field]=keys
    if 'market_cards' in data:
        from .catalog import registry, default_market_cards
        defaults=default_market_cards(registry(db,config))
        updates=data['market_cards']
        if not isinstance(updates,dict) or any(group not in defaults for group in updates):
            raise ValueError('市场卡片分组无效')
        layout=config.setdefault('market_cards',{})
        for group,keys in updates.items():
            if keys is None:
                layout.pop(group,None)
                continue
            if (not isinstance(keys,list) or len(keys)>len(defaults[group])
                or any(not isinstance(key,str) or key not in defaults[group] for key in keys)
                or len(set(keys))!=len(keys)):
                raise ValueError('图卡列表含无效或重复指标')
            layout[group]=keys
    if 'sources' in data:
        from .worker import tasks
        allowed={task.key for task in tasks(config) if not task.key.startswith('custom_')}
        for item in data['sources']:
            if item['key'] not in allowed:raise ValueError('数据源无效')
            interval=int(item['interval'])
            if interval<5 or interval>10080 or interval%5:raise ValueError('采集间隔为 5 至 10080 分钟，且为 5 的倍数')
            config.setdefault('sources',{})[item['key']]={'enabled':bool(item['enabled']),'interval':interval}
    if 'alpaca' in data:
        for name in ('key','secret'):
            value=str(data['alpaca'].get(name,'')).strip()
            if len(value)>4096 or '\r' in value or '\n' in value:raise ValueError('凭据无效')
            if value:config.setdefault('secrets',{})['alpaca_'+name]=runtime.seal(value)
            if data['alpaca'].get('clear_'+name):config.setdefault('secrets',{})['alpaca_'+name]=''
    if changed:config['analysis_revision']=secrets.token_hex(8)
    runtime.write(db,config)

def model_settings(data,config,require_model=True):
    purpose=data.get('profile')
    if purpose not in ('research','translation','source_audit'):raise ValueError('模型用途无效')
    previous=runtime.model(config,purpose)
    base=str(data.get('base_url',previous['base_url'])).strip()
    model=str(data.get('model',previous['model'])).strip()
    token=str(data.get('api_key','')).strip()
    if not base or len(base)>2048:raise ValueError('请填写 API 地址')
    parsed=urlsplit(base)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('大模型 API 必须为 HTTPS 地址')
    if (require_model and not model) or len(model)>150:raise ValueError('请填写模型名称')
    if len(token)>4096 or '\r' in token or '\n' in token:raise ValueError('API 密钥无效')
    if parsed.netloc.lower()!=urlsplit(previous['base_url']).netloc.lower() and not token:
        raise ValueError('更换 API 域名时请重新填写密钥')
    token=token or previous['api_key']
    if not token:raise ValueError('请填写 API 密钥')
    return {'base_url':base,'model':model,'api_key':token}

def provider_error(exc):
    if isinstance(exc,requests.HTTPError):
        response=getattr(exc,'response',None)
        code=response.status_code if response is not None else 'unknown'
        return f'模型服务返回 HTTP {code}'
    if isinstance(exc,requests.Timeout):return '连接或等待模型服务响应超时'
    if isinstance(exc,requests.ConnectionError):return '无法连接模型服务，请检查 API 地址和网络'
    return '模型服务响应格式无效'

@router.post('/api/admin/models')
async def model_list(request:Request,user=Depends(auth)):
    data=await body(request)
    with store.session() as db:settings=checked(lambda payload,current:model_settings(payload,current,require_model=False),data,runtime.read(db))
    url=runtime.models_url(settings['base_url'])
    try:
        response=requests.get(url,headers={'Authorization':'Bearer '+settings['api_key']},timeout=(8,15),allow_redirects=False)
        if response.status_code in (404,405,501):return {'models':[],'note':'服务未提供模型列表接口，可直接填写模型名称。'}
        response.raise_for_status()
        result=response.json()
        rows=result.get('data',[]) if isinstance(result,dict) else []
        models=list(dict.fromkeys(item['id'] for item in rows if isinstance(item,dict) and isinstance(item.get('id'),str) and item['id'] and len(item['id'])<=150))
        return {'models':models[:500],'note':'' if models else '未发现可选模型，可直接填写模型名称。'}
    except requests.RequestException as exc:raise HTTPException(502,provider_error(exc))
    except (ValueError,TypeError):raise HTTPException(502,'模型列表响应格式无效')

@router.post('/api/admin/model-test')
async def model_test(request:Request,user=Depends(auth)):
    data=await body(request)
    with store.session() as db:settings=checked(model_settings,data,runtime.read(db))
    try:
        response=requests.post(runtime.model_url(settings['base_url']),headers={'Authorization':'Bearer '+settings['api_key']},json={
            'model':settings['model'],'messages':[{'role':'user','content':'Reply with OK.'}],'temperature':0,'max_tokens':8,
        },timeout=(8,30),allow_redirects=False)
        response.raise_for_status()
        result=response.json()
        if not result.get('choices') or not result['choices'][0].get('message',{}).get('content'):
            raise HTTPException(502,'模型接口未返回有效文本')
        return {'ok':True,'message':'模型连接正常，已收到回复。'}
    except requests.RequestException as exc:raise HTTPException(504 if isinstance(exc,requests.Timeout) else 502,provider_error(exc))
    except (ValueError,KeyError,TypeError,IndexError):raise HTTPException(502,'模型接口响应格式无效')

@router.put('/api/admin/config')
async def config_put(request:Request,user=Depends(auth)):
    data=await body(request)
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE')
        checked(apply_settings,data,runtime.read(db),db)
    return {'ok':True}

async def source_input(request,existing=None):
    data=await body(request)
    value=checked(custom.validate,data,(existing or {}).get('key','preview'))
    token=str(data.get('api_key','')).strip()
    if len(token)>4096 or '\r' in token or '\n' in token:raise HTTPException(422,'接口密钥无效')
    if existing and existing.get('auth_secret'):
        old=(urlsplit(existing['url']).hostname,existing.get('auth_type'),existing.get('auth_name'))
        new=(urlsplit(value['url']).hostname,value['auth_type'],value['auth_name'])
        if old!=new and not token and value['auth_type']!='none':raise HTTPException(422,'更换接口域名或认证方式时请重新填写密钥')
        if old==new:value['auth_secret']=existing['auth_secret']
    if token:value['auth_secret']=runtime.seal(token)
    if data.get('clear_key'):value.pop('auth_secret',None)
    if value['auth_type']=='none':value.pop('auth_secret',None)
    return value

@router.post('/api/admin/sources/preview')
async def preview(request:Request,user=Depends(auth)):
    # Saved credentials are looked up only by the source ID, never returned to the client.
    raw=await body(request);existing=None
    if raw.get('key'):
        existing=next((x for x in runtime.read().get('custom_sources',[]) if x['key']==raw['key']),None)
    config=await source_input(request,existing)
    import asyncio
    try:
        rows,_=await asyncio.to_thread(custom.fetch,config)
        return {'count':len(rows),'points':[{'period':r[1],'value':r[2]} for r in rows[-10:]]}
    except Exception:raise HTTPException(422,'预览失败：请检查公网 HTTPS 地址、认证和字段映射；响应须为有效 JSON，且不超过 2 MB')

def require_research_sectors(value):
    if value['enabled'] and not value['sectors']:
        raise HTTPException(422,'请至少选择一个 AI 研判领域。仅作备用的映射可以保持停用。')


@router.post('/api/admin/sources')
async def create_source(request:Request,user=Depends(auth)):
    value=await source_input(request)
    value['key']='custom_'+secrets.token_hex(6)
    require_research_sectors(value)
    if value['enabled'] and value['auth_type']!='none' and not value.get('auth_secret'):raise HTTPException(422,'请先配置接口密钥')
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE');config=runtime.read(db)
        if len(config.get('custom_sources',[]))>=100:raise HTTPException(422,'最多配置 100 个自定义数据源')
        config.setdefault('custom_sources',[]).append(value)
        config['analysis_revision']=secrets.token_hex(8);runtime.write(db,config)
    return {'key':value['key']}

@router.put('/api/admin/sources/{key}')
async def update_source(key:str,request:Request,user=Depends(auth)):
    current=runtime.read();existing=next((x for x in current.get('custom_sources',[]) if x['key']==key),None)
    if not existing:raise HTTPException(404,'数据源不存在')
    value=await source_input(request,existing)
    require_research_sectors(value)
    if value['enabled'] and value['auth_type']!='none' and not value.get('auth_secret'):raise HTTPException(422,'请先配置接口密钥')
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE');config=runtime.read(db)
        if value!=existing and any((entry.get('custom')==key or entry['task']==key) and source_failover.state(db,target).get('active')
                for target,entry in config.get('source_backups',{}).items()):
            raise HTTPException(409,'Switch back to the primary before modifying an active backup mapping')
        if value!=existing:
            for target,entry in list(config.get('source_backups',{}).items()):
                if entry.get('custom')==key or entry['task']==key:
                    config['source_backups'].pop(target)
                    db.execute('DELETE FROM source_failovers WHERE target=?',(target,))
                    source_failover.record(db,target,'removed','mapping_changed',entry['provider'],None)
        config['custom_sources']=[value if x['key']==key else x for x in config.get('custom_sources',[])]
        config['analysis_revision']=secrets.token_hex(8);runtime.write(db,config)
    return {'ok':True}

@router.post('/api/admin/account')
async def account(request:Request,response:Response,user=Depends(auth)):
    data=await body(request);username=str(data.get('username','')).strip();password=str(data.get('password',''))
    if not 1<=len(username)<=64 or not 8<=len(password)<=256:raise HTTPException(422,'用户名为 1 至 64 字，密码为 8 至 256 字')
    with store.session() as db:
        db.execute('BEGIN IMMEDIATE');row=db.execute('SELECT * FROM admin_account WHERE id=1').fetchone()
        if not password_ok(str(data.get('current_password','')),row['password']):raise HTTPException(403,'当前密码不正确')
        db.execute('UPDATE admin_account SET username=?,password=? WHERE id=1',(username,password_hash(password)))
        db.execute('DELETE FROM admin_sessions')
    response.delete_cookie(COOKIE,path='/')
    return {'ok':True}
