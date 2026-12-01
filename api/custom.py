"""Bounded JSON adapters. All outbound connections are pinned to validated public IPs."""
import datetime as dt
import ipaddress, json, math, re, socket, time
from urllib.parse import urlsplit
import urllib3
from . import runtime, store
from .catalog import MARKET_GROUP_ORDER, Series

SECTOR_IDS=('us','chips','cn','hk','eu','jp','tw','kr','rates','cn_rates','cny','gold','silver','oil','crypto')

def endpoint(url):
    p=urlsplit(url)
    if p.scheme!='https' or not p.hostname or p.username or p.password or p.query or p.fragment or p.port not in (None,443):
        raise ValueError('接口必须是公网 HTTPS 地址，查询参数请单独填写')
    return p

def public_addresses(host):
    addresses=list(dict.fromkeys(item[4][0] for item in socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)))
    if not addresses or any(not ipaddress.ip_address(address).is_global for address in addresses):
        raise ValueError('接口地址不能指向本机或私有网络')
    return addresses

def path_value(value,path):
    if path in ('','$'):return value
    parts=path.removeprefix('$.').split('.')
    if len(parts)>16:raise ValueError('字段路径过深')
    for part in parts:
        if isinstance(value,list) and part.isdigit():value=value[int(part)]
        elif isinstance(value,dict):value=value[part]
        else:raise ValueError('字段路径与 JSON 不匹配')
    return value

def validate(data, key=None):
    required=('name','url','records_path','date_path','value_path','group','unit','freq')
    result={field:str(data.get(field,'')).strip() for field in required}
    if any(not result[field] for field in ('name','url','date_path','value_path','unit','freq')):raise ValueError('请完整填写名称、接口与字段映射')
    if any(len(value)>2048 for value in result.values()):raise ValueError('配置字段过长')
    endpoint(result['url'])
    if result['group'] not in MARKET_GROUP_ORDER:raise ValueError('请选择已有市场分类')
    for field in ('records_path','date_path','value_path'):
        if result[field] and not re.fullmatch(r'\$|(?:\$\.)?[\w-]+(?:\.[\w-]+)*',result[field]):raise ValueError('字段路径使用 data.items 或 close 形式')
    interval=int(data.get('interval',60))
    if interval<5 or interval>10080 or interval%5:raise ValueError('采集间隔为 5 至 10080 分钟，且为 5 的倍数')
    result.update(key=key,interval=interval,enabled=bool(data.get('enabled',False)))
    result['params']=data.get('params',{})
    if not isinstance(result['params'],dict) or len(result['params'])>30 or any(not isinstance(v,(str,int,float,bool)) for v in result['params'].values()):raise ValueError('查询参数须为 JSON 键值对象')
    if len(json.dumps(result['params']))>8192:raise ValueError('查询参数过长')
    result['date_format']=data.get('date_format','iso')
    if result['date_format'] not in ('iso','unix','unix_ms'):raise ValueError('时间格式无效')
    result['auth_type']=data.get('auth_type','none')
    if result['auth_type'] not in ('none','bearer','header','query'):raise ValueError('认证方式无效')
    result['auth_name']=str(data.get('auth_name','')).strip()
    if result['auth_type'] in ('header','query') and (not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}',result['auth_name']) or result['auth_name'].lower() in ('host','cookie','content-length','connection','transfer-encoding','proxy-authorization')):raise ValueError('认证参数名无效')
    result['sectors']=list(dict.fromkeys(data.get('sectors',[])))
    if any(item not in SECTOR_IDS for item in result['sectors']):raise ValueError('研判领域无效')
    if result['enabled'] and not result['sectors']:
        raise ValueError('请选择至少一个 AI 研判领域')
    result['fresh_days']=int(data.get('fresh_days',6))
    if not 1<=result['fresh_days']<=365:raise ValueError('有效数据期为 1 至 365 天')
    return result

def download(config,token=''):
    p=endpoint(config['url']); addresses=public_addresses(p.hostname)
    params=dict(config.get('params',{}));headers={'Accept':'application/json','Accept-Encoding':'identity','User-Agent':'Finboard/1.0'}
    auth=config.get('auth_type','none')
    if auth!='none' and not token:raise ValueError('请填写接口密钥')
    if auth=='bearer':headers['Authorization']='Bearer '+token
    if auth=='header':headers[config['auth_name']]=token
    if auth=='query':params[config['auth_name']]=token
    if any('\r' in str(v) or '\n' in str(v) for v in headers.values()):raise ValueError('请求头无效')
    # Use the resolved public address for the socket, while validating TLS against the original host.
    pool=urllib3.HTTPSConnectionPool(addresses[0],port=443,server_hostname=p.hostname,assert_hostname=p.hostname,
        timeout=urllib3.Timeout(connect=6,read=12,total=20),retries=False)
    response=None
    try:
        headers['Host']=p.hostname
        response=pool.request('GET',p.path or '/',fields=params,headers=headers,redirect=False,preload_content=False)
        if response.status!=200:raise ValueError('接口 HTTP '+str(response.status))
        if response.headers.get('Content-Encoding','identity').lower() not in ('identity',''):raise ValueError('接口须返回未压缩 JSON')
        chunks=[];size=0;started=time.monotonic()
        while True:
            if time.monotonic()-started>20:raise ValueError('接口读取超时')
            chunk=response.read1(65536)
            if not chunk:break
            size+=len(chunk)
            if size>2_000_000:raise ValueError('JSON 响应超过 2 MB')
            chunks.append(chunk)
        return json.loads(b''.join(chunks))
    finally:
        if response:response.close()
        pool.close()

def parse(config,document):
    records=path_value(document,config['records_path'])
    if isinstance(records,dict):records=[records]
    if not isinstance(records,list) or not records or len(records)>10000:raise ValueError('记录须为非空 JSON 数组，最多 10000 条')
    rows=[]
    for record in records:
        date=path_value(record,config['date_path']);raw=path_value(record,config['value_path'])
        if isinstance(raw,bool):raise ValueError('数值字段无效')
        value=float(raw)
        if not math.isfinite(value):raise ValueError('数值必须为有限数字')
        if config['date_format'] in ('unix','unix_ms'):
            moment=dt.datetime.fromtimestamp(float(date)/(1000 if config['date_format']=='unix_ms' else 1),store.UTC)
            period=moment.isoformat(timespec='seconds')
        else:
            period=str(date).strip()
            if len(period)==7:dt.date.fromisoformat(period+'-01')
            elif len(period)==10:dt.date.fromisoformat(period)
            else:
                moment=dt.datetime.fromisoformat(period.replace('Z','+00:00'))
                if moment.tzinfo is None:raise ValueError('盘中时间必须包含时区')
                period=moment.astimezone(store.UTC).isoformat(timespec='seconds')
        rows.append((config['key'],period,value,config['url'],None,None))
    unique={row[1]:row for row in rows}
    return sorted(unique.values(),key=lambda row:row[1])

def fetch(config):
    token=runtime.unseal(config['auth_secret']) if config.get('auth_secret') else ''
    rows=parse(config,download(config,token))
    if config['auth_type']!='none':
        host=urlsplit(config['url']).netloc
        rows=[(*row[:3],f'https://{host}/',*row[4:]) for row in rows]
    return rows,[]

def definitions(config):
    return {item['key']:Series(item['name'],item['group'],item['unit'],item['freq'],item['name'],max_age_days=item.get('fresh_days',6)) for item in config.get('custom_sources',[])}
