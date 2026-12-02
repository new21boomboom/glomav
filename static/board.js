import {heatmaps, initHeatmaps} from './heatmaps.js?v=6';
import {lang, isEnglish, setLanguage, localizeHtml, localizeLabel, marketGroupLabel} from './i18n.js?v=vix-label-space-1';

const el = (id) => document.getElementById(id);
const main = el('main');
const navigationMarkup=document.querySelector('nav').innerHTML;
const footerMarkup=document.querySelector('footer').innerHTML;
const footerEnglishMarkup='<span>Markets update according to their trading sessions or official release times.</span><span><a href="mailto:new21boomboom@gmail.com">Contact us</a></span><span>This site is for macroeconomic research only and does not constitute investment advice.</span>';
const pages = ['overview', 'market', 'heatmaps', 'events', 'reports', 'history'];
let timeFormat = new Intl.DateTimeFormat(lang==='en'?'en-US':'zh-CN', {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23'});
let numbers = new Intl.NumberFormat(lang==='en'?'en-US':'zh-CN', {maximumFractionDigits:4});
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({'&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'})[c]);
const formatTime = (s) => s ? esc(s.includes('T') ? timeFormat.format(new Date(s)) : s) : (isEnglish()?'Pending update':'待更新');
const fmt = (v) => v == null ? '—' : numbers.format(v);
const signed = (v, n=2) => v==null ? '—' : `${v>0?'+':''}${v.toFixed(n)}`;
const chip = (name, style='') => `<span class="chip ${style}">${esc(name)}</span>`;
const accent = ({side, direction}) => side==null ? 'muted' : direction==='人民币走强' ? 'up' : direction==='人民币走弱' ? 'down' : side>0 ? 'up' : side<0 ? 'down' : 'flat';
const safeUrl = (s) => { try { const u=new URL(s); return ['http:','https:'].includes(u.protocol) ? esc(u.href) : '#'; } catch { return '#'; } };
const heading = (eyebrow, title, text) => `<div class="hero"><span class="eyebrow">${eyebrow}</span><h1>${title}</h1><p>${text}</p></div>`;
const link = (s, title, arrow=true) => `<a class="source" href="${safeUrl(s)}" target="_blank" rel="noopener noreferrer">${esc(localizeLabel(title))}${arrow?' ↗':''}</a>`;
const glossary = () => {
  const terms=[
    ['VIX','芝加哥期权交易所波动率指数。'],
    ['ETF','交易型开放式指数基金。'],
    ['SPY','SPDR 标普 500 指数 ETF。'],
    ['XSD','SPDR 标普半导体 ETF。'],
    ['QQQ','纳斯达克 100 指数 ETF。'],
    ['SOXX','iShares 半导体 ETF。'],
    ['VGK','先锋欧洲股票 ETF。'],
    ['EWJ','iShares 日本股票 ETF。'],
    ['GLD','SPDR 黄金 ETF。'],
    ['KOSPI','韩国综合股价指数。'],
    ['TAIEX','台湾加权股价指数。'],
    ['DAX','德国股票指数。'],
    ['WTI','西德克萨斯中质原油。'],
    ['OAS','期权调整利差。'],
    ['CPI','消费者价格指数。'],
    ['PCE','个人消费支出。'],
    ['PMI','采购经理人指数。'],
    ['LPR','贷款市场报价利率。'],
    ['FOMC','美国联邦公开市场委员会。'],
    ['BLS','美国劳工统计局。'],
    ['FRED','美联储经济数据库。'],
    ['EIA','美国能源信息署。'],
    ['BIS','国际清算银行。'],
    ['NAV','基金资产净值。'],
    ['bp','基点。']
  ];
  return `<section class="glossary"><h3>英文缩写词解释</h3><dl>${terms.map(([term,meaning])=>`<div><dt>${term}</dt><dd>${meaning}</dd></div>`).join('')}</dl></section>`;
};
let current = null, generation=0, reportRequest=0, historyBefore=null, historyDate="";
let stopHeatmaps;
let marketSeries=new Map();
let eventSource=[],eventFilter='all',eventSearch='',eventTotal=0,eventRequest=0,eventSearchTimer;

async function api(path, options) {
  const url=new URL(`./api/${path}`,location.href);if(!url.searchParams.has('lang'))url.searchParams.set('lang',lang);if(!url.searchParams.has('tz'))url.searchParams.set('tz',Intl.DateTimeFormat().resolvedOptions().timeZone||'UTC');
  const r = await fetch(url, options);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return r.json();
}

function delta(points, unit, key=''){
  if(points.length<2) return {text:'—',side:0};
  const a=points.at(-1).value,b=points.at(-2).value;
  if(['fed_hike_prob','fed_cut_prob'].includes(key))return {text:`${signed(a-b,1)} 个百分点`,side:Math.sign(a-b)};
  if(key==='us10_2')return {text:`${signed(a-b,1)} bp`,side:Math.sign(a-b)};
  if(['us2','us10','real10','cn10','hy_oas','ea_aaa10'].includes(key))return {text:`${signed((a-b)*100,1)} bp`,side:Math.sign(a-b)};
  return {text:b===0?'—':`${signed((a/b-1)*100)}%`,side:Math.sign(a-b)};
}
function spark(points, side){
  if(points.length<2) return '';
  const values=points.map(p=>p.value), low=Math.min(...values), high=Math.max(...values);
  const path=values.map((val,i)=>`${(i*158/(values.length-1)+1).toFixed(1)},${(34-(val-low)/(high-low||1)*30).toFixed(1)}`).join(' ');
  const move=side ?? Math.sign(values.at(-1)-values.at(-2));
  const direction=move>0?'up':move<0?'down':'flat';
  return `<svg viewBox="0 0 160 36" class="spark ${direction}" aria-hidden="true"><polyline points="${path}" fill="none" vector-effect="non-scaling-stroke" /></svg>`;
}
function priceDelta(price){
  return price.change_pct==null ? {text:'—',side:0} : {text:`${signed(price.change_pct)}%`,side:price.direction};
}
function cardQuote(item){
  const quote=item.quote;
  if(!quote)return null;
  return {...quote,status:'最近报价',change:priceDelta(quote),fresh:true};
}
function cardDelta(item,quote){
  return quote?.change??(item.price?priceDelta(item.price):delta(item.points,item.unit,item.key));
}
function ticker(item){
  const quote=cardQuote(item), p=item.points.at(-1);
  const d=cardDelta(item,quote);
  const label=quote?quote.status:item.freq;
  const stamp=quote?.stamp??p?.period;
  const name=localizeLabel(item.key==='vix'?'VIX 恐慌指数':item.name);
  return `<article class="ticker"><div class="ticker-label">${esc(name)}</div><div class="ticker-val mono">${fmt(quote?.value??p?.value)}</div>${spark(item.points,d.side)}<div class="ticker-meta"><b class="${d.side>0?'pos':d.side<0?'neg':''}">${d.text}</b><span>${esc(label)} · ${formatTime(stamp)}</span></div></article>`;
}
function condition(frame, unit, next, showGuidance=true){
  if(frame.side==null) return `<p>${esc(frame.reason)}</p>`;
  const note=`${showGuidance?'边界随均线更新。连续两次越界确认方向，连续两次回到区间转为震荡。':''}${frame.volume_ok===false?'A 股向上还需成交额达到前 20 日均值。 ':''}${showGuidance?(next?`下一验证点 ${formatTime(next)} 后。`:'下一验证点为来源发布新数据后。'):''}`;
  return `<div class="condition"><div><span>上穿边界</span><b class="mono">${fmt(frame.upper)} <small>${esc(unit)}</small></b><em>${frame.up}/2 已确认</em></div><div><span>下穿边界</span><b class="mono">${fmt(frame.lower)} <small>${esc(unit)}</small></b><em>${frame.down}/2 已确认</em></div></div>${note?`<p class="quiet">${note}</p>`:''}`;
}
function score(s){ const f=s.frames.short; return ((f.side!==1&&f.up===1)||(f.side!==-1&&f.down===1)) ? 2 : 0; }
function forecastPanel(rows,point){
  if(!rows.length)return '';
  return `<section class="forecast-panel"><h4>AI 概率预测</h4>${rows.map(r=>{
    const stale=point&&(point.series!==r.series||point.period!==r.period);
    const labels=r.basis==='inverse'?['人民币走弱','震荡','人民币走强']:r.basis==='yield'?['收益率下行','震荡','收益率上行']:r.basis==='real_yield'?['实际利率下行','实际利率震荡','实际利率上行']:['下跌','震荡','上涨'];
    return `<div class="forecast-row"><b>${r.horizon==='short'?'短线 · 后续 3 期':'波段 · 后续 20 期'}</b>${stale?chip(`对应 ${formatTime(r.period)} 行情`,'muted'):''}<p>${labels.map((label,i)=>`${label} ${r.p[i]}%`).join(' · ')}</p><small>失效条件：${esc(r.invalidation)} · ${r.realised==null?'待验证':`已验证至 ${formatTime(r.endperiod)}`}</small></div>`;
  }).join('')}</section>`;
}
function sectorPrice(price, showName=false){
  if(!price)return '';
  const english=isEnglish(), quoted=price.kind==='quote';
  const label=price.session_closed?(english?'Post-close quote':'收盘后报价'):
    quoted?(english?'Price at report time':'研判时点行情'):(english?'Published observation':'已发布行情');
  const direction=price.direction>0?'pos':price.direction<0?'neg':'';
  const priceNumber=new Intl.NumberFormat(english?'en-US':'zh-CN',{maximumFractionDigits:6});
  const change=price.change_pct==null?'':` · <b class="${direction}">${signed(price.change_pct)}%</b> ${quoted?(english?'vs. prior close':'较前收'):(english?'vs. previous observation':'较前值')} ${priceNumber.format(price.previous_close)}${price.previous_session_date?` (${formatTime(price.previous_session_date)})`:''}`;
  const quoteTime=quoted?` · ${english?'Quote time':'报价时间'} ${formatTime(price.stamp)}`:` · ${esc(localizeLabel(price.frequency))}`;
  const name=showName?`<strong>${esc(localizeLabel(price.name))}</strong> · `:'';
  return `<p class="quiet sector-price">${name}${label} · ${formatTime(price.session_date)}${quoteTime} · <b>${priceNumber.format(price.value)} ${esc(localizeLabel(price.unit))}</b>${change} · ${esc(localizeLabel(price.source))}</p>`;
}
function sectorCard(s, narrative, old, {historical=false, forecasts=[], showDataDetails=true}={}){
  const f=s.frames.short, w=s.frames.swing;
  const changed=!!old && (old.frames.short.side!==f.side || old.frames.swing.side!==w.side);
  const showPrices=historical&&showDataDetails;
  let evidence="";
  if(showDataDetails){
    const rows=Object.values(s.evidence);
    const refs=(narrative?.refs||[]).map(id=>rows.find(x=>x.id===id)).filter(Boolean);
    evidence=`<div class="evidence"><h4>数据证据</h4>${(refs.length?refs:rows.slice(0,5)).map(p=>`<span>${link(p.url,p.name,false)} <b>${fmt(p.value)} ${esc(p.unit)}</b> <small>${formatTime(p.period)} · ${esc(p.source)}</small></span>`).join('')||'<span class="quiet">等候可用数据。</span>'}</div>`;
  }
  const status=changed?'方向已变':score(s)?'接近确认':f.side==null?'待确认':'持续观察';
  return `<details class="sector" data-sector="${s.id}"><summary>
      <span class="sector-title"><strong>${esc(s.name)}</strong><small>${esc(s.reference_name)} · ${formatTime(s.trend_point?.period||s.point?.period)}${s.trend_point?.live&&!(historical&&(s.has_primary_price??s.market_prices?.[s.primary]))?` · ${isEnglish()?'live':'实时'} ${fmt(s.trend_point.value)} ${esc(s.unit)}`:''}</small></span>
      <span class="sector-direction"><small>1–3 个交易日</small>${chip(f.direction,accent(f))}</span>
      <span class="sector-direction"><small>2–6 周</small>${chip(w.direction,accent(w))}</span>
      <span class="sector-state">${esc(status)} <b aria-hidden="true">⌄</b></span>
    </summary><div class="sector-body">
    ${showPrices?sectorPrice(s.market_prices?.[s.primary]):''}${forecastPanel(forecasts.filter(x=>x.sector===s.id),s.trend_point||s.point)}<div class="research"><div><h4>核心论点</h4><p>${esc(narrative?.thesis || '当前规则方向见上方。')}</p></div><div><h4>反证与观察</h4><p>${esc(narrative?.counter || s.focus)}</p></div><div><h4>行动建议</h4><p>${esc(narrative?.action || '等待下一次研判。')}</p></div></div>
    <div class="triggers"><div><h4>短线触发条件 · ${f.window} 期</h4>${condition(f,s.unit,historical?null:s.next,false)}</div><div><h4>波段触发条件 · ${w.window} 期</h4>${condition(w,s.unit,historical?null:s.next,false)}</div></div>
    ${evidence}
    ${showPrices?Object.entries(s.market_prices||{}).filter(([key])=>key!==s.primary).map(([,price])=>sectorPrice(price,true)).join(''):''}
    </div></details>`;
}
function eventTitle(e){return isEnglish()?(e.title_en||e.title_zh||e.title):(e.title_zh||e.title);}
function eventRows(items, groupByDate=false){
  const dateFormat=groupByDate?new Intl.DateTimeFormat(isEnglish()?'en-US':'zh-CN',{year:'numeric',month:'short',day:'numeric'}):null;
  let previousDate='';
  return items.map(e=>{
    let dateHeading='';
    if(dateFormat&&e.stamp){
      const date=new Date(e.stamp.includes('T')?e.stamp:`${e.stamp}T00:00:00`);
      if(Number.isFinite(date.getTime())){
        const label=dateFormat.format(date);
        if(label!==previousDate)dateHeading=`<h3 class="event-date">${esc(label)}</h3>`;
        previousDate=label;
      }
    }
    const related=(e.related_sources||[]).map(source=>link(source.url,source.source,false)).join(' · ');
    return `${dateHeading}<article class="event-row"><div>${chip(e.kind==='media'?'媒体线索':e.kind==='calendar'?'预定发布':'官方公告',e.kind==='official'?'up':'muted')}<small>${formatTime(e.stamp)}</small></div><div><strong>${link(e.url,eventTitle(e),false)}</strong><small>${esc(e.source)} · ${esc(e.topic)}</small>${related?`<small>其他报道 · ${related}</small>`:''}</div></article>`;
  }).join('') || '<p class="empty">当前没有已采集的项目。</p>';
}
function calendarRow(e){
  const expectedKnown=!!e.forecast&&!!e.forecast_seen&&!!e.stamp&&new Date(e.forecast_seen)<=new Date(e.stamp);
  const values=[['前值',e.previous],...(expectedKnown?[['预期',e.forecast]]:[]),['公布',e.actual]].filter(([,value])=>value!=null&&value!=='');
  const forecastValue=Number(e.forecast),actualValue=Number(e.actual);
  if(expectedKnown&&e.actual!=null&&Number.isFinite(forecastValue)&&Number.isFinite(actualValue))values.push(['预期差',`${actualValue-forecastValue>0?'+':''}${(actualValue-forecastValue).toLocaleString('zh-CN',{maximumFractionDigits:4})}`]);
  const sources=(e.source_urls||[]).map(s=>link(s.url,s.name,false)).join(' · ')||esc((e.sources||[e.source]).join(' · '));
  const title=eventTitle(e);
  return `<article class="home-calendar-row"><time>${formatTime(e.stamp)}</time><div><b>${esc(title)}</b><small>${sources} · ${esc(e.topic)}</small>${values.length?`<div class="calendar-values">${values.map(([label,value])=>`<span>${localizeLabel(label)} <strong>${esc(value)}${e.unit?` ${esc(e.unit)}`:''}</strong></span>`).join('')}</div>`:''}</div></article>`;
}
function overviewAdvice(report){
  const sections=report?.summary_sections||[];
  if(!sections.length)return '';
  return `<section class="aside-panel overview-advice"><h2>${isEnglish()?'AI Outlook & Advice':'AI 预测与建议'}</h2>${sections.map(section=>directionalSummary(section.text,section.directions,{research:true})).join('')}</section>`;
}
function overview(d){
  const latest=d.latest, prev=d.previous;
  const sectors=d.snapshot.sectors;
  const old=new Map((prev?.snapshot.sectors||[]).map(s=>[s.id,s]));
  const records=sectors.map(s=>({s,prior:old.get(s.id)}));
  const sameFrame=(a,b)=>!!a&&!!b&&a.primary===b.primary&&a.frames.short.side===b.frames.short.side&&a.frames.swing.side===b.frames.swing.side;
  const rank=(r)=> (r.prior&&!sameFrame(r.prior,r.s)?10:0)+score(r.s);
  records.sort((a,b)=>rank(b)-rank(a));
  const changes=d.changes||[];
  const notes=changes.map(item=>[item.name,`${signed(item.change_pct,2)}% · ${item.multiple} 倍常态波动 · ${formatTime(item.previous_period)} 至 ${formatTime(item.period)}`,item.url]);
  const crossLabels={sp500:'标普 500',vix:'VIX 恐慌指数',hy_oas:'高收益债利差',real10:'美国 10 年期实际利率',dxy:'美元指数 · DXY'};
  const crossMarket=Object.values(d.cross_market||{}).map(item=>{
    const quote=cardQuote(item),p=item.points.at(-1),change=cardDelta(item,quote);
    const state=quote?.status??(!p?'未取得':!item.fresh?'数据滞后':item.freq.includes('分钟')?'盘中':item.freq==='日度参考价'?item.freq:'最近收盘');
    const name=item.key==='nqintel'?localizeLabel(item.name).replace(/ · NQINTEL$/,''):crossLabels[item.key]||item.name;
    return `<div class="cross-item"><b>${esc(name)}</b><strong class="mono">${fmt(quote?.value??p?.value)}<span class="cross-unit">${esc(item.unit)}</span></strong><small><span class="cross-change ${change.side>0?'pos':change.side<0?'neg':''}">${change.text}</span> · ${state} · ${formatTime(quote?.stamp??p?.period)}</small></div>`;
  }).join('');
  const calendar=(d.calendar||[]).slice(0,6);
  const calendarPanel=`<div class="aside-panel home-calendar"><div class="section-head"><h2>经济日历</h2><a class="source" href="#events">查看全部</a></div>${calendar.length?calendar.map(calendarRow).join(''):'<p class="empty">未来七天暂无已采集日程。</p>'}<small class="calendar-attribution"><a href="https://xoomar.com/markets/calendar" target="_blank" rel="noopener">Data: XOOMAR</a> · BEA、BLS 及各央行官方日程。</small></div>`;
  el('time').textContent=`${formatTime(d.server_time)} ${isEnglish()?'Local time':'当地时间'}`;
  const check=d.check, isAi=latest?.mode==='ai';
  const status=check?.status==='ai_error' ? (isAi?'AI 调用失败 · 延用上次有效研判':'AI 调用失败 · 当前显示规则研判')
    : isAi?'AI 研判':!d.settings.ai?'规则研判 · AI 待接入':latest?'规则研判':'AI 等待首轮';
  const reportLabel=latest?`${isEnglish()?'Report':'报告'} #${latest.id} · ${formatTime(latest.stamp)}`:'等待首轮研判。';
  const forecasts=isAi?d.last_ai?.ai_forecasts||[]:[];
  return `${heading('市场情报','全球市场总览','AI 全球市场研判看板。结合行情、宏观数据和重点新闻，追踪市场方向、反转条件与风险。')}
  <div class="tickers">${d.tickers.map(ticker).join('')}</div>${crossMarket?`<section class="cross-market"><div class="section-head"><h2>跨市场对照</h2><span class="quiet">各市场独立显示观测时点</span></div><div class="cross-grid">${crossMarket}</div></section>`:''}
  <div class="over-grid"><section><div class="section-head"><div><h2>方向与反转</h2><p>${reportLabel}</p></div>${chip(status,isAi?'up':'flat')}</div>
  <div class="sector-list">${records.map(({s,prior})=>sectorCard(s,latest?.narrative[s.id],prior,{historical:Boolean(latest),forecasts,showDataDetails:false})).join('')}</div></section>
  <aside><div class="aside-panel"><h2>研判状态</h2><dl><dt>最近检查</dt><dd>${formatTime(check?.stamp)}</dd><dt>最近发布</dt><dd>${formatTime(latest?.stamp)}</dd>${d.last_ai&&latest?.mode!=='ai'?`<dt>上次 AI 研判</dt><dd>${formatTime(d.last_ai.stamp)}</dd>`:''}</dl>${check?.status==='unchanged'?'<p class="quiet">证据未变，维持上轮研判。</p>':''}<a class="source" href="#reports">查看历史研判</a></div>
  <div class="aside-panel"><h2>重点变化</h2>${notes.map(([title,body,url])=>`<div class="note"><b>${esc(title)}</b><p>${url?link(url,body,false):esc(body)}</p></div>`).join('')||`<p class="empty">${isEnglish()?'No unusual market moves detected.':'暂未检测到明显行情异动。'} <a class="source" href="#events">${isEnglish()?'View market news':'查看新闻热点'}</a></p>`}</div>
  ${isAi?overviewAdvice(d.last_ai):''}${calendarPanel}</aside></div>`;
}
function marketCard(s){
  const quote=cardQuote(s),p=s.points.at(-1);
  const d=cardDelta(s,quote);
  const trendClass=d.side>0?'up':d.side<0?'down':'flat';
  const state=s.clock?.state==='休市'?'最近收盘':s.freq.includes('分钟')&&s.clock?.state==='交易中'?'盘中':'';
  const badge=quote?.status??(p?s.clock.state:'未取得');
  const titleSource=quote?`${esc(quote.source)} · ${esc(s.freq)}`:`${esc(s.source)} · ${esc(s.freq)}`;
  return `<details class="market-card" data-market-key="${esc(s.key)}"><summary><span class="market-card-label"><b>${esc(s.name)}</b></span>${chip(badge,(quote||p)?trendClass:'muted')}<small class="market-card-source">${titleSource}</small><strong class="mono">${fmt(quote?.value??p?.value)}<small>${esc(s.unit)}</small></strong>${spark(s.points,d.side)}<small class="market-observation"><b class="${d.side>0?'pos':d.side<0?'neg':''}">${d.text}</b><span class="market-period-status">${formatTime(quote?.stamp??p?.period)}${!quote&&p&&state?` · ${state}`:''}</span><span class="market-collected">采集 ${formatTime(quote?.seen??p?.seen)}</span></small></summary><div class="market-more"></div></details>`;
}
function marketDetail(s){
  const quote=cardQuote(s),p=s.points.at(-1);
  const quoteInfo=quote?`<p>${link(quote.url,'报价来源',false)} · ${formatTime(quote.stamp)}</p>`:'';
  const publicationNote={
    wti:'EIA 现货基准按周发布日度数据。',
    brent:'EIA 现货基准按周发布日度数据。',
    oilstock:'EIA 按周发布商业原油库存。',
    dollar:'美联储按周发布广义美元指数的日度数据。',
    hy_oas:'信用利差按日公布。',
  }[s.key];
  const cpiGap=['uscpi_yoy','uscore_yoy'].includes(s.key)&&p?.period==='2026-09';
  const note=cpiGap?'因缺少 2025 年 10 月基期，BLS 未公布 2026 年 10 月同比。':publicationNote;
  const scheduleNote=note?`<p class="quiet">${esc(note)}</p>`:'';
  const history=p?`<p>${link(p.url,'原始来源')} · ${esc(s.freq)} · 数据期 ${formatTime(p.period)} · 采集 ${formatTime(p.seen)}${p.published?` · 发布 ${formatTime(p.published)}`:''}</p><table><thead><tr><th>数据期</th><th>值</th></tr></thead><tbody>${s.points.slice(-12).reverse().map(x=>`<tr><td>${formatTime(x.period)}</td><td class="mono">${fmt(x.value)}</td></tr>`).join('')}</tbody></table>`:'';
  return `${quoteInfo}${scheduleNote}${history||(!quote?'等待首条有效记录。':'')}`;
}
function renderMarketDetail(card){
  const detail=card.querySelector('.market-more');
  const series=marketSeries.get(card.dataset.marketKey);
  if(!detail||!series||detail.dataset.loaded)return;
  detail.innerHTML=localizeHtml(marketDetail(series));
  detail.dataset.loaded='true';
}
function market(d){
  // The 5-minute crypto series supply quotes for their daily cards.
  const visibleSeries = d.series.filter(series=>!['btc_5m','eth_5m'].includes(series.key)).map(series=>{
    if(!series.values)return series;
    const {values,periods,last}=series;
    const offset=values.length-periods.length;
    const points=values.map((value,index)=>({value,period:periods[index-offset]}));
    if(points.length)Object.assign(points.at(-1),last);
    return {...series,points};
  });
  marketSeries=new Map(visibleSeries.map(series=>[series.key,series]));
  const groups=new Map();
  for(const series of visibleSeries){
    if(!groups.has(series.group))groups.set(series.group,[]);
    groups.get(series.group).push(series);
  }
  return `${heading('资产与指标','市场与宏观','优先显示最新可用报价，报价可能延迟。其余指标按来源公布时间更新。')}<div class="filters" aria-label="按领域筛选"><button class="selected" data-group="all">全部</button>${[...groups.keys()].map(g=>`<button data-group="${esc(g)}">${esc(marketGroupLabel(g))}</button>`).join('')}</div>
  ${[...groups].map(([g,series])=>`<section class="market-section" data-market-group="${esc(g)}"><h2>${esc(marketGroupLabel(g))}</h2><div class="market-grid">${series.map(marketCard).join('')}</div></section>`).join('')||(isEnglish()?'<p class="empty">No market cards to display.</p>':'<p class="empty">暂无显示的市场卡片。</p>')}
  `;
}
function researchSummaryText(text){
  return esc(text).replace(/(^|[\s。！？.!?；;])(现状[：:]|预测[：:]|建议[：:]|Now:|Outlook:|Action:)/giu,
    '$1<strong class="summary-section-label">$2</strong>');
}
function directionalSummary(text, marks=[], {extraClass='', research=false}={}){
  const renderText=research?researchSummaryText:esc;
  const source=String(text??'').replace(/\r\n?/g,'\n').replace(/\n+/g,' ').replace(/[ \t]+/g,' ').trim();
  const selected=Array.isArray(marks)?marks:[];
  const annotations=selected.map(mark=>{
    const quote=mark.quote||'';
    const start=source.indexOf(quote);
    return {start,end:start+quote.length,direction:mark.direction};
  }).filter(mark=>mark.start>=0&&mark.end>mark.start&&mark.end<=source.length&&['up','down'].includes(mark.direction)).sort((a,b)=>a.start-b.start);
  let html='',cursor=0;
  for(const mark of annotations){
    if(mark.start<cursor)continue;
    const label=mark.direction==='up'?'上涨':'下跌';
    html+=`${renderText(source.slice(cursor,mark.start))}${renderText(source.slice(mark.start,mark.end))}<span class="summary-arrow ${mark.direction}" title="${label}" aria-label="${label}">${mark.direction==='up'?'↑':'↓'}</span>`;
    cursor=mark.end;
  }
  const className=extraClass?` ${esc(extraClass)}`:'';
  return `<p class="summary-text${className}">${html}${renderText(source.slice(cursor))}</p>`;
}
function newsSummaryPanel(d){
  const ready=!!d?.summary;
  const message=ready?d.summary:d?.status==='no_news'?'截至当前，过去24小时内尚无已采集的新闻消息。':'过去24小时重点新闻总结将在下一轮 AI 研判后生成。';
  return `<section class="panel news-summary" data-news-summary><div class="section-head"><div><h2>AI 过去24小时重点新闻总结</h2><p>${d?.stamp?`总结更新于 ${formatTime(d.stamp)}`:''}${ready?` · 纳入 ${d.considered_count||0} 条消息`:''}</p></div>${chip(ready?'AI':'待更新','muted')}</div>${directionalSummary(message,d?.summary_directions,{extraClass:'news-summary-text'})}${d?.pending_count&&ready?'<p class="quiet">已采集到新消息，将在下一轮研判中更新总结。</p>':''}${d?.events?.length?`<details class="news-references"><summary>引用的重点消息（${d.events.length}）</summary>${eventRows(d.events)}</details>`:''}<p class="quiet news-summary-note">依据已采集的新闻标题整理，官方公告与媒体线索分别标注。</p></section>`;
}
function predictionPanel(items=[],historical=false){
  if(!items.length)return '';
  const en=isEnglish();
  const title=historical?(en?'Polymarket signals in this report':'研判时点 · Polymarket 信号'):(en?'Polymarket prediction markets':'Polymarket 预测市场');
  const dateFormat=new Intl.DateTimeFormat(en?'en-US':'zh-CN',{year:'numeric',month:'short',day:'numeric'});
  const markets=items.map(item=>{
    const change=item.change_24h_pp;
    const movement=change==null?'':` · <span class="${change>0?'pos':change<0?'neg':''}">${signed(change)} ${en?'pp':'个百分点'}</span>`;
    return `<article class="event-row"><div><strong class="mono">${fmt(item.probability_pct)}%</strong><small>${en?'Yes price':'是 · 隐含概率'}</small></div><div>${link(item.url,en?item.question:(item.question_zh||item.question),false)}<small>${en?'24h volume':'24 小时成交量'} ${fmt(Math.round(item.volume_24h))}${movement} · ${en?'Updated':'更新于'} ${formatTime(item.updated_at)} · ${en?'Market end':'合约截止'} ${esc(dateFormat.format(new Date(item.end_at)))}</small></div></article>`;
  }).join('');
  const note=en?'Contract prices express market-implied probabilities. Changes are measured in percentage points over 24 hours.':'合约价格反映市场隐含概率。涨跌以过去 24 小时的百分点变化表示。';
  return `<details class="${historical?'news-references':'panel polymarket-panel'}"><summary>${title}</summary><p class="quiet">${note}</p>${markets}</details>`;
}
function sectorNews(report){
  const rows=report.snapshot.sectors.map(s=>{const ids=new Set(report.narrative[s.id]?.event_refs||[]);const events=report.snapshot.events.filter(e=>ids.has(e.id));return events.length?eventDisclosure(`${esc(s.name)} · 相关消息（${events.length}）`,events):'';}).join('');
  return rows?`<section class="sector-news"><h3>研判引用的新闻证据</h3>${rows}</section>`:'';
}
const reportEventLists=new Map();
function eventDisclosure(title,items){
  const key=reportEventLists.size;
  reportEventLists.set(String(key),items);
  return `<details class="news-references" data-report-events="${key}"><summary>${title}</summary><div></div></details>`;
}
function events(d){
  const today=new Intl.DateTimeFormat('en-CA',{year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  const calendar=d.items.filter(e=>e.kind==='calendar' && e.stamp.slice(0,10)>=today&&e.stamp.slice(0,10)<=d.calendar_max).sort((a,b)=>a.stamp.localeCompare(b.stamp));
  const released=d.items.filter(e=>e.kind==='calendar'&&e.stamp.slice(0,10)<today&&e.actual!=null).sort((a,b)=>b.stamp.localeCompare(a.stamp)).slice(0,8);
  eventSource=d.page;eventTotal=d.total;eventFilter='all';eventSearch='';
  return `${heading('政策与经济日历','新闻热点','美国、中国、欧洲及其他主要市场的政策决定、数据发布与市场事件。')}<section class="panel news-summary" data-news-summary aria-busy="true"><h2>AI 过去24小时重点新闻总结</h2><p class="quiet" role="status">正在读取…</p></section>${predictionPanel(d.prediction_markets)}<div class="event-grid"><section class="panel"><div class="event-toolbar"><h2>已发生 <span id="event-count" class="quiet"></span></h2><input id="event-search" type="search" aria-label="搜索事件" placeholder="搜索标题或来源"></div><div class="filters event-filters" role="group" aria-label="事件类别"><button class="selected" data-event-filter="all">全部</button><button data-event-filter="official">官方</button><button data-event-filter="media">媒体</button></div><div id="event-list"></div></section><section class="panel"><h2>未来七天</h2><p class="quiet">官方初步日程可能调整；未注明具体时刻的项目按全天日期显示。</p>${calendar.map(calendarRow).join('')}${released.length?`<h2 class="released-title">最近公布</h2>${released.map(calendarRow).join('')}`:''}<small class="calendar-attribution"><a href="https://xoomar.com/markets/calendar" target="_blank" rel="noopener">Data: XOOMAR</a> · Release dates and figures: Bureau of Labor Statistics, Bureau of Economic Analysis, Census Bureau, Federal Reserve Board, FRED (Federal Reserve Bank of St. Louis) and U.S. Treasury.</small></section></div>`;
}
async function fetchEventSummary(){
  const panel=main.querySelector('[data-news-summary]');if(!panel)return;
  const page=generation;
  panel.setAttribute('aria-busy','true');
  const status=panel.querySelector('[role="status"]');
  status.textContent=isEnglish()?'Loading…':'正在读取…';
  const active=()=>page===generation&&panel.isConnected;
  try{
    const summary=await api('events/summary');
    if(active())panel.outerHTML=localizeHtml(newsSummaryPanel(summary));
  }catch{
    if(active()){
      status.textContent=isEnglish()?'Could not load the news summary.':'新闻总结读取失败。';
      status.insertAdjacentHTML('afterend',`<button class="outline" data-summary-retry>${isEnglish()?'Retry':'重试'}</button>`);
      panel.setAttribute('aria-busy','false');
    }
  }
}
function renderEventList(){
  const list=el('event-list');if(!list)return;
  el('event-count').textContent=`${eventSource.length} / ${eventTotal}`;
  list.innerHTML=localizeHtml(`${eventRows(eventSource,true)}${eventSource.length<eventTotal?'<button class="outline event-more" data-event-more>显示更多</button>':''}`);
}
async function fetchEvents(append=false){
  const list=el('event-list');if(!list)return;
  const request=++eventRequest, route=generation, language=lang;
  const active=()=>request===eventRequest&&route===generation&&language===lang&&list.isConnected;
  const qs=new URLSearchParams({compact:'true',list_only:'true',kind:eventFilter,q:eventSearch,offset:String(append?eventSource.length:0)});
  const more=list.querySelector('[data-event-more]');if(more)more.disabled=true;
  if(!append){list.innerHTML=`<p class="empty">${isEnglish()?'Loading…':'正在读取…'}</p>`;el('event-count').textContent='';}
  list.setAttribute('aria-busy','true');
  try{
    const d=await api(`events?${qs}`);if(!active())return;
    eventSource=append?[...eventSource,...d.page]:d.page;eventTotal=d.total;
    renderEventList();
  }catch{if(active()){
    list.querySelector('[data-event-more], [data-event-retry]')?.remove();
    if(!append)list.innerHTML=`<p class="empty">${isEnglish()?'Could not load events.':'事件读取失败。'}</p>`;
    list.insertAdjacentHTML('beforeend',`<button class="outline" data-event-retry="${append?'append':'reset'}">${isEnglish()?'Retry':'重试'}</button>`);
  }}finally{if(active())list.removeAttribute('aria-busy');}
}
function historyPage(){return `${heading('历史研判','历史记录','按日期查看并打开过往研判。')}<section class="panel"><div class="history-toolbar"><label for="history-date">选择日期</label><input id="history-date" type="date"><button class="outline" data-history-search>查询</button><button class="outline" data-history-all>全部日期</button></div><p id="history-count" class="quiet">正在读取…</p><div class="report-grid history-grid"><div><div id="history-list" class="report-list"></div><button class="outline" id="history-more" data-history-more hidden>加载更早记录</button></div><section id="report-detail" class="panel"><p class="empty">选择一份研判查看详情。</p></section></div></section>`;}
async function fetchHistory(reset=true){
  const list=el('history-list');if(!list)return;
  if(reset){historyBefore=null;list.innerHTML='';}
  const date=el('history-date')?.value||'';historyDate=date;
  const qs=new URLSearchParams({limit:'50',list_only:'true'});if(date)qs.set('date',date);if(historyBefore)qs.set('before_id',String(historyBefore));
  try{
    const d=await api(`reports?${qs}`);
    const rows=d.history.map(r=>`<button class="outline" data-report="${r.id}">${formatTime(r.stamp)} <small>${r.mode==='ai'?'AI':'规则'} · #${r.id}</small></button>`).join('');
    list.insertAdjacentHTML('beforeend',localizeHtml(rows||(!historyBefore?'<p class="empty">该日期没有研判记录。</p>':'')));
    el('history-count').textContent=`${isEnglish()?'Showing':'已显示'} ${list.querySelectorAll('[data-report]').length} ${isEnglish()?'reports':'份'}`;
    historyBefore=d.next_before_id;el('history-more').hidden=!d.has_more;
  }catch{el('history-count').textContent=isEnglish()?'Could not load history. Please retry.':'历史记录读取失败，请重试。';}
}
function reports(d){
  const horizon=h=>h==='short'?'短线 · 3 个观察期':'波段 · 20 个观察期';
  const summary=d.latest_ai?.narrative?.market_summary;
  return `${heading('历史快照','AI研判','逐期核对当时的判断与后来走势。')}<section class="panel market-summary" id="selected-market-summary"><div class="section-head"><div><h2>AI 当前市场总结</h2><p>${summary?`${formatTime(d.latest_ai.stamp)} · 最近一次成功研判`:'尚无成功的 AI 市场总结'}</p></div>${chip(summary?'AI':'待生成',summary?'up':'muted')}</div><div data-market-summary>${directionalSummary(summary||'AI 接口尚未生成有效报告。',d.latest_ai?.narrative?.market_summary_directions,{research:true})}</div>${researchSources(d.latest_ai)}</section><div class="report-grid"><aside class="panel"><h2>方向回测</h2>${['short','swing'].map(h=>{const m=d.metrics.find(x=>x.horizon===h);return `<div class="note"><b>${horizon(h)}</b><p>${m?`${m.correct} / ${m.samples} 样本同向`:'等待样本达到评估期限'}</p></div>`;}).join('')}${aiScore(d)}<div class="section-head"><h2>历史记录</h2><a class="source" href="#history">查看全部历史</a></div><div class="report-list">${d.history.map(r=>`<button class="outline" data-report="${r.id}">${formatTime(r.stamp)} <small>${r.mode==='ai'?'AI':'规则'} · #${r.id}</small></button>`).join('')||'<p class="empty">等待首轮研判。</p>'}</div>${glossary()}</aside><section id="report-detail" class="panel"><p class="empty">选择一份研判查看证据。</p></section></div>`;
}
function researchSources(report){
  const items=report?.snapshot?.research_sources||[];
  if(!items.length)return '';
  return `<details class="news-references"><summary>联网查证来源（${items.filter(x=>x.status==='read').length} / ${items.length} 已读）</summary>${items.map(s=>`<p>${link(s.url,s.title,false)} <small class="quiet">${esc(s.publisher)} · ${formatTime(s.published)} · ${s.status==='read'?'已读原文摘录':'原文不可用，仅有标题'}</small></p>`).join('')}</details>`;
}
function aiForecasts(report){
  const rows=report?.ai_forecasts||[];
  if(!rows.length)return '';
  return `<details class="news-references"><summary>当期 AI 预测留档（${rows.length} 条）</summary>${rows.map(r=>{
    const directions=r.basis==='inverse'?['人民币走强','震荡','人民币走弱']:['下行','震荡','上行'];
    return `<p><b>${esc(r.title)} · ${r.horizon==='short'?'3':'20'} 期</b><br>${r.p.map((p,i)=>`${directions[i]} ${p}%`).join(' · ')}<br>失效：${esc(r.invalidation)}<br><small class="quiet">${r.realised==null?'待验证':`结果：${directions[r.realised+1]} · ${formatTime(r.endperiod)}`}</small></p>`;
  }).join('')}</details>`;
}
function aiScore(d){
  return `<section class="news-references"><h3>AI 独立回测</h3>${(d.ai_metrics||[]).map(m=>`<div class="note"><b>${m.horizon==='short'?'短线 · 3 个观察期':'波段 · 20 个观察期'}</b><p>${m.samples?`同一批样本：AI ${m.ai_correct}/${m.samples}，规则 ${m.rule_correct}/${m.samples}<br>Brier 评分：AI ${fmt(m.brier)} · 规则 ${fmt(m.rule_brier)}`:'暂无到期样本'}${m.pending?`<br>${m.pending} 条待验证`:''}</p>${m.by_sector?.length?`<div class="sector-scores">${m.by_sector.filter(s=>s.samples).map(s=>`<p><b>${esc(s.sector)}</b> · AI ${s.ai_correct}/${s.samples} · 规则 ${s.rule_correct}/${s.samples} · Brier ${fmt(s.brier)} / ${fmt(s.rule_brier)}</p>`).join('')}</div>`:''}</div>`).join('')}</section>`;
}
async function selectReport(id){
  const target=el('report-detail'); if(!target) return;
  const request=++reportRequest, requestedLanguage=lang;
  target.dataset.id=id;target.setAttribute('aria-busy','true');
  try{
    const d=await api(`reports/${id}?compact=true`); if(!target.isConnected||target.dataset.id!==String(id)||request!==reportRequest||requestedLanguage!==lang) return;
    const marketSummary=d.narrative?.market_summary;
    const summaryPanel=el('selected-market-summary');
    if(summaryPanel){
      summaryPanel.innerHTML=localizeHtml(`<div class="section-head"><div><h2>AI 当前市场总结</h2><p>${formatTime(d.stamp)} · 当前选中的研判 · #${d.id}</p></div>${chip(d.mode==='ai'?'AI':'规则','muted')}</div><div data-market-summary>${directionalSummary(marketSummary||'该期未保存 AI 市场总结。',d.narrative?.market_summary_directions,{research:true})}</div>${researchSources(d)}`);
    }
    reportEventLists.clear();
    target.innerHTML=localizeHtml(`<div class="section-head"><div><h2>${formatTime(d.stamp)} · ${d.mode==='ai'?'AI':'规则'}研判</h2></div></div>${!summaryPanel&&marketSummary?`<section class="report-summary"><h3>当时的 AI 市场总结</h3>${directionalSummary(marketSummary,d.narrative?.market_summary_directions,{research:true})}</section>`:''}${d.snapshot.sectors.map(s=>sectorCard(s,d.narrative[s.id],null,{historical:true,forecasts:d.ai_forecasts||[]})).join('')}<p class="quiet trigger-guidance">边界随均线更新。连续两次越界确认方向，连续两次回到区间转为震荡。下一验证点为来源发布新数据后。</p>${predictionPanel(d.snapshot.prediction_markets,true)}${sectorNews(d)}${eventDisclosure(`当时纳入研判的全部事件（${d.snapshot.events.length}）`,d.snapshot.events)}`);
    if(!summaryPanel)target.insertAdjacentHTML('beforeend',researchSources(d));
    target.insertAdjacentHTML('beforeend',aiForecasts(d));
    main.querySelectorAll('[data-report]').forEach(b=>b.classList.toggle('selected',b.dataset.report===String(id)));
  }catch{if(target.dataset.id===String(id)&&request===reportRequest&&requestedLanguage===lang)target.textContent=isEnglish()?'Could not load research. Please retry.':'研判读取失败，请重试。';}
  finally{if(request===reportRequest)target.setAttribute('aria-busy','false');}
}
async function load(refresh=false){
  const page=location.hash.slice(1)||'overview'; const route=pages.includes(page)?page:'overview';const id=++generation;
  clearTimeout(eventSearchTimer);
  if(!refresh)main.setAttribute('aria-busy','true');
  document.querySelectorAll('nav a').forEach(a=>a.getAttribute('href')===`#${route}`?a.setAttribute('aria-current','page'):a.removeAttribute('aria-current'));
  try{
    const path=route==='events'?'events?compact=true&include_summary=false':
      ['overview','market','reports'].includes(route)?`${route}?compact=true`:route;
    const d=route==='history'||route==='heatmaps'?null:await api(path);if(id!==generation)return;
    const open=refresh?[...main.querySelectorAll('.sector[open]')].map(x=>x.dataset.sector):[];
    const marketOpen=refresh?new Set([...main.querySelectorAll('details[data-market-key][open]')].map(x=>x.dataset.marketKey)):new Set();
    const marketGroup=refresh?main.querySelector('[data-group].selected')?.dataset.group:null;
    stopHeatmaps?.();stopHeatmaps=undefined;
    const renderer=route==='heatmaps'?()=>heatmaps(lang):({overview,market,heatmaps,reports,history:historyPage}[route]||events);
    main.innerHTML=localizeHtml(renderer(d));
    if(open.length)main.querySelectorAll('.sector').forEach(x=>{x.open=open.includes(x.dataset.sector);});
    if(marketOpen.size)main.querySelectorAll('details[data-market-key]').forEach(x=>{if(marketOpen.has(x.dataset.marketKey)){renderMarketDetail(x);x.open=true;}});
    if(marketGroup)main.querySelectorAll('[data-group]').forEach(x=>{if(x.dataset.group===marketGroup)x.click();});
    if(route==='reports'&&d.history.length)selectReport(d.history[0].id);if(route==='history')fetchHistory();
    if(route==='events'){renderEventList();fetchEventSummary();}
    if(current&&current!==route&&!refresh)window.scrollTo(0,0);
    if(route==='heatmaps')stopHeatmaps=initHeatmaps(main,lang);
    current=route;
  }catch{if(id===generation&&!refresh){
    stopHeatmaps?.();stopHeatmaps=undefined;
    main.innerHTML='<p class="empty">数据暂时不可用。<button class="outline" data-retry>重试</button></p>';
  }}
  finally{if(id===generation)main.setAttribute('aria-busy','false');}
}
main.addEventListener('toggle',(e)=>{
  if(e.target.matches('details[data-market-key][open]'))renderMarketDetail(e.target);
  if(e.target.matches('details[data-report-events][open]')){
    const body=e.target.lastElementChild, items=reportEventLists.get(e.target.dataset.reportEvents);
    if(items&&!body.hasChildNodes())body.innerHTML=localizeHtml(eventRows(items));
  }
},true);
main.addEventListener('click',(e)=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.hasAttribute('data-retry'))load();
  if(b.dataset.report)selectReport(b.dataset.report);if(b.hasAttribute("data-history-search"))fetchHistory();if(b.hasAttribute("data-history-all")){el("history-date").value="";fetchHistory();}if(b.hasAttribute("data-history-more"))fetchHistory(false);
  if(b.dataset.eventFilter){clearTimeout(eventSearchTimer);eventFilter=b.dataset.eventFilter;main.querySelectorAll('[data-event-filter]').forEach(x=>x.classList.toggle('selected',x===b));fetchEvents();}
  if(b.hasAttribute('data-summary-retry')){b.remove();fetchEventSummary();}
  if(b.hasAttribute('data-event-more'))fetchEvents(true);
  if(b.dataset.eventRetry)fetchEvents(b.dataset.eventRetry==='append');
  if(b.dataset.group){
    main.querySelectorAll('[data-group]').forEach(x=>x.classList.toggle('selected',x===b));
    main.querySelectorAll('[data-market-group]').forEach(x=>{x.hidden=b.dataset.group!=='all'&&x.dataset.marketGroup!==b.dataset.group;});
  }
});
main.addEventListener('input',(e)=>{if(e.target.id==='event-search'){
  eventSearch=e.target.value;++eventRequest;clearTimeout(eventSearchTimer);
  el('event-list')?.querySelector('[data-event-more]')?.setAttribute('disabled','');
  eventSearchTimer=setTimeout(()=>fetchEvents(),250);
}});
const languageSwitch=el('language-switch');
const englishContentObserver=new MutationObserver(records=>{
  if(!isEnglish())return;
  for(const record of records)for(const node of record.addedNodes){
    if(node.nodeType!==Node.ELEMENT_NODE)continue;
    const translated=localizeHtml(node.innerHTML);
    if(translated!==node.innerHTML)node.innerHTML=translated;
  }
});
englishContentObserver.observe(main,{childList:true,subtree:true});
function setPageLanguage(){
  document.documentElement.lang=isEnglish()?'en':'zh-CN';
  const seoTitle=isEnglish()?'GloMAV | AI Market Analysis':'GloMAV｜AI 全球市场研判';
  const seoDescription=isEnglish()?'GloMAV is an AI dashboard for global markets. Get analysis in English and Chinese on market direction, reversal conditions, and risks.':'GloMAV 是 AI 全球市场研判看板，结合行情、宏观数据和过去 24 小时的重点新闻，分析市场方向、反转条件与风险，提供中英文研判。';
  document.title=seoTitle;
  document.querySelector('meta[name="description"]')?.setAttribute('content',seoDescription);
  document.querySelector('meta[property="og:title"]')?.setAttribute('content',seoTitle);
  document.querySelector('meta[property="og:description"]')?.setAttribute('content',seoDescription);
  timeFormat=new Intl.DateTimeFormat(isEnglish()?'en-US':'zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
  numbers=new Intl.NumberFormat(isEnglish()?'en-US':'zh-CN',{maximumFractionDigits:4});
  languageSwitch.value=lang;
  el('brand-subtitle').textContent=isEnglish()?'Global Market AI View':'全球金融AI看板';
  const nav=document.querySelector('nav');nav.innerHTML=isEnglish()?localizeHtml(navigationMarkup):navigationMarkup;
  nav.setAttribute('aria-label',isEnglish()?'Primary navigation':'主导航');
  const footer=document.querySelector('footer');footer.innerHTML=isEnglish()?footerEnglishMarkup:footerMarkup;
  main.innerHTML=isEnglish()?localizeHtml(main.innerHTML):main.innerHTML;
}
languageSwitch.addEventListener('change',async()=>{
  reportRequest++;
  setLanguage(languageSwitch.value);setPageLanguage();await load();
});
setPageLanguage();
window.addEventListener('hashchange',()=>load());
setInterval(()=>{if(['overview','market'].includes(current)&&!document.hidden)load(true);},60000);
load();

