import {lang,isEnglish,setLanguage,localizeAdminText,localizeAdminTree,marketGroupLabel} from './i18n.js?v=source-audit-1';
const $=id=>document.getElementById(id);
const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const date=value=>{if(!value)return '—';const locale=isEnglish()?'en-US':'zh-CN';const dateOnly=/^\d{4}-\d{2}-\d{2}$/.test(value);const parsed=dateOnly?(()=>{const [y,m,d]=value.split('-').map(Number);return new Date(y,m-1,d);})():new Date(value);return new Intl.DateTimeFormat(locale,{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).format(parsed);};
let csrf='',config=null,tab='research',layouts={},editing=null,working=false,modelChoices={research:[],translation:[],source_audit:[]};
let analysisState=null,analysisError='',analysisPending=false,analysisTimer=0,analysisLoading=false;
let translationRunState=null,translationError='',translationPending=false,translationTimer=0,translationLoading=false;
async function api(path,options={}){const response=await fetch('/api/admin/'+path,{...options,headers:{'Content-Type':'application/json','X-CSRF-Token':csrf,...options.headers}});let data;try{data=await response.json();}catch{throw Error('服务器返回异常，请重试');}if(!response.ok){if(response.status===401&&path!=='login')showLogin();throw Error(typeof data.detail==='string'?data.detail:'配置格式有误，请检查输入');}return data;}
const send=(path,data,method='POST')=>api(path,{method,body:JSON.stringify(data)});
function notice(message,error=false){$('notice').textContent=localizeAdminText(message);$('notice').classList.toggle('error',error);}
function showLogin(){$('workspace').hidden=true;$('user-tools').hidden=true;$('login-panel').hidden=false;$('loading').hidden=true;csrf='';clearTimeout(analysisTimer);clearTimeout(translationTimer);clearTimeout(auditTimer);auditState=null;auditRunId=null;analysisState=null;analysisError='';translationRunState=null;translationError='';}
async function enter(user){csrf=user.csrf;$('username').textContent=user.username;$('login-panel').hidden=true;$('workspace').hidden=false;$('user-tools').hidden=false;$('loading').hidden=true;await reload();}
async function reload(){config=await api('config');render();if(tab==='research')refreshAnalysis();if(tab==='source-audit')refreshAudit();}
const input=(title,name,value='',type='text',extra='')=>'<label>'+title+'<input name="'+name+'" type="'+type+'" value="'+esc(value)+'" '+extra+'></label>';
const keyInput=(title,name,configured)=>input(title,name,'','password','autocomplete="new-password" placeholder="'+(configured?'已配置，留空保留原密钥':'尚未配置')+'"');
const button=(text,type='submit',extra='')=>'<button class="primary" type="'+type+'" '+extra+'>'+text+'</button>';
function status(source){return !source.configured?'<span class="badge">待配置</span>':!source.enabled?'<span class="badge">已停用</span>':source.error?'<span class="badge error">重试中 · '+esc(source.error)+'</span>':source.success?'<span class="badge">正常</span>':'<span class="badge">等待采集</span>';}
function render(){document.querySelectorAll('[data-tab]').forEach(x=>{x.classList.toggle('selected',x.dataset.tab===tab);if(x.dataset.tab===tab)x.setAttribute('aria-current','page');else x.removeAttribute('aria-current');});$('content').innerHTML=({research:renderResearch,translation:renderTranslation,'source-audit':renderSourceAudit,prompts:renderPrompts,sources:renderSources,tickers:renderTickers,market:renderMarket,account:renderAccount}[tab])();$('content').querySelectorAll('[data-layout]').forEach(tickerLists);localizeAdminTree($('content'));if(tab==='source-audit')paintAudit();}
const CUSTOM_MODEL='__custom_model_entry__';
function modelOptions(profile,selected){const current=selected===CUSTOM_MODEL?'':selected;const choices=[current,...modelChoices[profile]].filter((value,index,all)=>value&&all.indexOf(value)===index);return choices.map(value=>'<option value="'+esc(value)+'" '+(value===current?'selected':'')+'>'+esc(value)+'</option>').join('')+'<option value="'+CUSTOM_MODEL+'" '+(selected===CUSTOM_MODEL?'selected':'')+'>手动填写模型名称…</option>';}
function syncCustomModel(select){const form=select.closest('form'),custom=select.value===CUSTOM_MODEL,label=form.querySelector('[data-custom-model]'),field=form.elements.model_custom;label.hidden=!custom;field.required=custom;}
function modelData(form){const data=Object.fromEntries(new FormData(form));if(data.model===CUSTOM_MODEL)data.model=(data.model_custom||'').trim();delete data.model_custom;return data;}
function modelFeedback(form,message,error=false){const target=form.querySelector('[data-model-feedback]');target.textContent=localizeAdminText(message);target.classList.toggle('error',error);target.classList.toggle('success',!error&&!!message);}
function modelForm(profile,title,model){
  const required=label=>label+' <span style="color:#b23a3a">*</span>';
  const keyRequired=model.key_configured?'':'required';
  return '<section class="card"><h2>'+title+'</h2><form data-model-profile="'+profile+'"><div class="form-grid">'+input('服务名称','name',model.name,'text','required maxlength="80"')+input(required('API 地址'),'base_url',model.base_url,'url','required maxlength="2048" placeholder="https://api.example.com/v1"')+'<label>'+required('模型名称')+'<select name="model" required data-model-select="'+profile+'">'+modelOptions(profile,model.model)+'</select></label><label data-custom-model hidden>手动填写模型名称<input name="model_custom" type="text" maxlength="150" autocomplete="off" placeholder="填写服务端模型 ID"></label><label>'+required('API 密钥')+'<input name="api_key" type="password" autocomplete="new-password" placeholder="'+(model.key_configured?'已配置，留空使用当前密钥':'请输入 API 密钥')+'" '+keyRequired+'></label></div><label class="check"><input type="checkbox" name="enabled" '+(model.enabled?'checked':'')+'>'+(profile==='research'?'启用 AI 研判':profile==='translation'?'启用新闻翻译':auditText('启用定时巡检','Enable scheduled audits'))+'</label>'+(profile==='translation'&&model.inherited?'<p class="help">当前沿用研判模型配置；保存后将建立独立的新闻翻译配置。</p>':'')+'<label class="check"><input type="checkbox" name="clear_key">清除已保存的 API 密钥</label><p class="help">API 地址可填写服务根地址、/v1 或完整 /v1/chat/completions。密钥不会回显；更换服务域名时请重新填写。</p><div class="actions"><button type="button" data-model-action="models">读取模型列表</button><button type="button" data-model-action="test">测试模型</button>'+button('保存设置')+'</div><p class="model-feedback" data-model-feedback role="status" aria-live="polite"></p></form></section>';
}
function usageLine(usage){
  if(!usage)return '';
  const number=value=>value==null?'—':Number(value).toLocaleString();
  const fields=[
    [auditText('模型请求','Model requests'),usage.requests],
    [auditText('输入 token','Input tokens'),usage.input_tokens],
    [auditText('输出 token','Output tokens'),usage.output_tokens],
    [auditText('缓存命中 token','Cached input tokens'),usage.cached_input_tokens],
  ];
  if(usage.local_titles!=null)fields.push([auditText('本地处理标题','Local headlines'),usage.local_titles],
    [auditText('复用译文','Reused translations'),usage.reused_titles]);
  const incomplete=usage.requests>usage.responses_with_usage?auditText(' · 部分或全部请求未返回用量',' · Usage unavailable for some or all requests'):'';
  return '<p class="help">'+esc(fields.map(([label,value])=>label+' '+number(value)).join(' · ')+incomplete)+'</p>';
}
function recentAnalysis(){
  const check=config.ai_status;
  const checkEn=config.ai_status_en;
  const error=check?.status==='ai_error'?'<p><span class="badge error">研判报错</span> '+esc(check.detail||'该次任务未保存详细错误信息')+'</p>':'';
  const errorEn=checkEn?.status==='ai_error'?'<p><span class="badge error">English analysis error</span> '+esc(checkEn.detail||'No error details')+'</p>':'';
  const status=x=>date(x?.stamp)+' · '+esc(({ai:'AI 研判成功',rules:'规则研判',unchanged:'证据未变',ai_error:'AI 调用失败'})[x?.status]||'等待检查');
  return '<p>中文研判：'+status(check)+'</p>'+usageLine(check?.model_usage)+error+'<p>English analysis: '+status(checkEn)+'</p>'+usageLine(checkEn?.model_usage)+errorEn;
}
function manualFeedback(){
  const run=analysisState?.run;
  const message=analysisError||(analysisPending?'正在提交研判任务…':analysisState?.busy?(run?.status==='running'?'手动研判正在运行…':'已有研判任务在运行。'):({succeeded:'手动研判已完成。',partial:'手动研判部分成功。',failed:'手动研判失败。',interrupted:'手动研判已中断。'})[run?.status]||'');
  if(!message)return '';
  const results=!analysisError&&!analysisPending&&!analysisState?.busy&&run?.results;
  const labels={ai:'AI 研判成功',ai_error:'AI 调用失败',rules:'规则研判',failed:'研判未完成'};
  const summary=esc(localizeAdminText(message))+(!analysisError&&!analysisState?.busy&&run?.finished?' · '+date(run.finished):'');
  return summary+(results?['zh','en'].map(k=>'<div>'+esc(localizeAdminText(k==='zh'?'中文研判：':'英文研判：'))+' '+esc(localizeAdminText(labels[results[k]?.status]||'研判未完成'))+'</div>').join(''):'');
}
function paintAnalysis(){
  const button=$('manual-analysis');if(!button)return;
  button.disabled=analysisPending||analysisLoading||!!analysisState?.busy;
  const feedback=$('manual-analysis-status'),html=manualFeedback();
  if(feedback.innerHTML!==html)feedback.innerHTML=html;
  const recent=$('recent-analysis'),details=recentAnalysis();
  if(recent.dataset.content!==details){recent.innerHTML=details;recent.dataset.content=details;localizeAdminTree(recent);}
}
async function refreshAnalysis(){
  if(tab!=='research'||!csrf||analysisPending||analysisLoading)return;
  clearTimeout(analysisTimer);
  analysisLoading=true;
  paintAnalysis();
  const token=csrf;
  try{
    const state=await api('analysis-run',{cache:'no-store'});
    if(csrf!==token||analysisPending)return;
    analysisState=state;
    if(state.busy)analysisError='';
    config.ai_status=state.checks.zh;config.ai_status_en=state.checks.en;
  }catch{
    // Preserve the last known state and retry an active run on a transient network error.
  }finally{
    analysisLoading=false;
    if(csrf===token&&tab==='research'){
      paintAnalysis();
      if(analysisState?.busy)analysisTimer=setTimeout(refreshAnalysis,4000);
    }
  }
}
async function startAnalysis(){
  if(analysisPending||analysisLoading||analysisState?.busy)return;
  const token=csrf;
  analysisPending=true;analysisError='';paintAnalysis();
  try{
    const state=await send('analysis-run',{});
    if(csrf===token)analysisState=state;
  }catch(error){if(csrf===token)analysisError=error.message;}
  finally{analysisPending=false;if(csrf===token){paintAnalysis();refreshAnalysis();}}
}
function renderResearch(){
  return '<section class="card"><h1>AI 研判</h1><form id="interval-form"><div class="form-grid">'+input('检查频率 / 分钟','interval',config.interval,'number','min="5" max="10080" step="5" required')+'</div>'+button('保存检查频率')+'</form></section>'+modelForm('research','AI 市场研判',config.ai)+'<section class="card"><div class="toolbar"><h2>最近任务</h2>'+button('手动发起研判','button','id="manual-analysis"'+(analysisPending||analysisLoading||analysisState?.busy?' disabled':''))+'</div><div id="manual-analysis-status" class="model-feedback" role="status" aria-live="polite">'+manualFeedback()+'</div><div id="recent-analysis">'+recentAnalysis()+'</div></section>';
}
function recentTranslation(){
  const translation=translationRunState?.jobs?.zh??config.translation_status;
  const translationEn=translationRunState?.jobs?.en??config.translation_status_en;
  const error=translation?.error?'<p><span class="badge error">翻译报错</span> '+esc(translation.error)+'</p>':'';
  const errorEn=translationEn?.error?'<p><span class="badge error">English translation error</span> '+esc(translationEn.error)+'</p>':'';
  return '<p>中文标题：最近成功 '+date(translation?.success)+' · 最近检查 '+date(translation?.checked)+'</p>'+usageLine(translation?.model_usage)+error+'<p>English headlines: last success '+date(translationEn?.success)+' · last check '+date(translationEn?.checked)+'</p>'+usageLine(translationEn?.model_usage)+errorEn;
}
function renderTranslation(){
  const run=translationRunState?.run;
  const summary=translationResultText(run,translationError,translationPending,!!translationRunState?.busy);
  return '<section class="card"><h1>新闻翻译</h1><form id="translation-interval-form"><div class="form-grid">'+input('翻译频率 / 分钟','translation_interval',config.translation_interval,'number','min="5" max="10080" step="5" required')+'</div><p class="help">采集任务每 5 分钟检查一次；手动翻译会立即处理待翻译标题。</p><div class="actions">'+button('保存翻译频率')+'</div></form></section>'+modelForm('translation','新闻标题翻译',config.translation_ai)+'<section class="card"><div class="toolbar"><h2>最近任务</h2><button id="manual-translation" type="button" '+(translationPending||translationLoading||translationRunState?.busy?'disabled':'')+'>手动发起翻译</button></div><div id="translation-run-status" class="model-feedback" role="status" aria-live="polite">'+summary+'</div><div id="recent-translation">'+recentTranslation()+'</div></section>';
}
function translationResultText(run,error,pending,busy){
  const message=error||(pending?'正在提交翻译任务…':busy?(run?.status==='running'?'手动翻译正在运行…':'已有翻译任务在运行。'):({succeeded:'手动翻译已完成。',partial:'手动翻译部分成功。',failed:'手动翻译失败。',interrupted:'手动翻译已中断。'})[run?.status]||'');
  const top=message?'<div>'+esc(localizeAdminText(message))+(!error&&!pending&&!busy&&run?.finished?' · '+date(run.finished):'')+'</div>':'';
  const details=run?.results?['zh','en'].map(k=>{const item=run.results[k]||{},label=k==='zh'?'中文标题：':'English headlines: ',state={success:'翻译成功',no_work:'没有待翻译标题',waiting:'等待下次翻译',disabled:'翻译已停用',failed:'翻译失败'}[item.status]||'翻译未完成';return '<div>'+esc(localizeAdminText(label+state))+(item.count?' · '+item.count+' '+esc(localizeAdminText('条')):'')+(item.error?' · '+esc(item.error):'')+'</div>';}).join(''):'';
  return top+details;
}
function paintTranslation(){
  const button=$('manual-translation');if(!button)return;
  button.disabled=translationPending||translationLoading||!!translationRunState?.busy;
  const feedback=$('translation-run-status');if(!feedback)return;
  const value=translationResultText(translationRunState?.run,translationError,translationPending,!!translationRunState?.busy);
  if(feedback.innerHTML!==value){feedback.innerHTML=value;localizeAdminTree(feedback);}
  const recent=$('recent-translation'),details=recentTranslation();
  if(recent.dataset.content!==details){recent.innerHTML=details;recent.dataset.content=details;localizeAdminTree(recent);}
}
async function refreshTranslation(){
  if(tab!=='translation'||!csrf||translationPending||translationLoading)return;
  clearTimeout(translationTimer);translationLoading=true;paintTranslation();const token=csrf;
  try{const state=await api('translation-run',{cache:'no-store'});if(csrf!==token||translationPending)return;translationRunState=state;if(state.busy)translationError='';}
  catch{}
  finally{translationLoading=false;if(csrf===token&&tab==='translation'){paintTranslation();if(translationRunState?.busy)translationTimer=setTimeout(refreshTranslation,4000);}}
}
async function startTranslation(){
  if(translationPending||translationLoading||translationRunState?.busy)return;
  const token=csrf;translationPending=true;translationError='';paintTranslation();
  try{const state=await send('translation-run',{});if(csrf===token)translationRunState=state;}
  catch(error){if(csrf===token)translationError=error.message;}
  finally{translationPending=false;if(csrf===token){paintTranslation();refreshTranslation();}}
}
function renderPrompts(){const field=(key,title,rows)=>'<fieldset><legend>'+title+'</legend><textarea id="prompt-'+key+'" name="'+key+'" rows="'+rows+'" maxlength="12000" required>'+esc(config.prompts[key])+'</textarea><button type="button" data-default-prompt="'+key+'">恢复默认</button></fieldset>';return '<section class="card"><h1>大模型提示词</h1><p class="muted">中文和英文的研判与新闻标题翻译分别保存、分别生成；模型与研判频率共用。</p><form id="prompt-form"><div class="actions" role="tablist"><button type="button" class="primary" role="tab" aria-selected="true" data-prompt-language="zh">中文</button><button type="button" role="tab" aria-selected="false" data-prompt-language="en">English</button></div><div data-prompt-panel="zh">'+field('research_zh','中文市场研判',13)+field('translation_zh','中文新闻标题翻译',7)+'</div><div data-prompt-panel="en" hidden>'+field('research_en','English Market Research',13)+field('translation_en','English News Headline Translation',7)+'<p class="help">The English analysis is global in scope. China is included only when evidence shows material cross-market impact; there is no dedicated China-rates analysis.</p></div><div class="actions">'+button('保存全部提示词')+'</div></form></section>';}
function renderSources(){const builtins=config.sources.filter(x=>!x.key.startsWith('custom_'));return '<section class="card"><h1>数据源配置与状态</h1><p class="muted">停用采集后仍保留已有数据。采集间隔以分钟计，最小 5 分钟。</p><form id="sources-form"><div class="table-scroll"><table><thead><tr><th>启用</th><th>来源</th><th>'+auditText('数据源 API 接口地址','Data source API endpoint')+'</th><th>间隔 / 分钟</th><th>状态</th><th>最近检查 / 成功</th><th>连续失败</th></tr></thead><tbody>'+builtins.map(s=>'<tr data-source="'+esc(s.key)+'"><td><input type="checkbox" aria-label="启用 '+esc(s.name)+'" '+(s.desired_enabled?'checked':'')+'></td><td>'+esc(s.name)+'</td><td>'+sourceAddresses(s)+'</td><td><input type="number" aria-label="'+esc(s.name)+'采集间隔" min="5" max="10080" step="5" value="'+s.interval+'" required></td><td>'+status(s)+'</td><td>'+date(s.checked)+'<small class="row-note">'+date(s.success)+'</small></td><td>'+(s.failures||0)+'</td></tr>').join('')+'</tbody></table></div><div class="actions">'+button('保存采集设置')+'<button type="button" data-refresh>刷新状态</button></div></form></section><section class="card"><div class="toolbar"><h2>自定义 JSON 数据源</h2><button type="button" data-new-source>添加数据源</button></div><p class="help">每个接口映射一个指标。支持公开 HTTPS GET、嵌套 JSON 数组及 API Key 认证，可选择参与某些领域的 AI 研判。</p><div class="source-list">'+(config.custom_sources.map(s=>{const state=config.sources.find(x=>x.key===s.key);return '<article class="source-item"><div><b>'+esc(s.name)+'</b><p>'+esc(marketGroupLabel(s.group))+' · '+esc(s.unit)+' · 每 '+s.interval+' 分钟</p><p>'+status(state||{configured:true,enabled:s.enabled})+' · 最近成功 '+date(state?.success)+'</p>'+sourceAddresses(state)+'</div><button data-edit-source="'+esc(s.key)+'" type="button">配置</button></article>';}).join('')||'<p class="muted">尚未添加自定义接口。</p>')+'</div></section>';}
function renderTickers(){return '<h1>总览图表</h1>'+layoutForm('cross_market','跨市场对照','保存跨市场对照')+layoutForm('tickers','顶部图卡','保存图卡布局');}
let marketGroup='',marketDrafts={};
function renderMarket(){
  const groups=Object.keys(config.defaults.market_cards);
  if(!groups.includes(marketGroup))marketGroup=groups[0];
  const options=groups.map(group=>'<option value="'+esc(group)+'" '+(group===marketGroup?'selected':'')+'>'+esc(marketGroupLabel(group))+'</option>').join('');
  const selected=marketDrafts[marketGroup]===null?config.defaults.market_cards[marketGroup]:marketDrafts[marketGroup]??config.market_cards[marketGroup]??config.defaults.market_cards[marketGroup];
  return '<h1>市场卡片</h1>'+layoutForm('market_cards','市场与宏观','保存本组布局',selected,'<label>市场分类<select data-market-layout-group>'+options+'</select></label>');
}
function layoutForm(field,title,save,selected=config[field],extra=''){layouts[field]=[...selected];return '<form class="card" data-layout="'+field+'"><h2>'+title+'</h2>'+extra+'<div class="ticker-list" data-selected></div><div class="actions">'+button(save)+'<button type="button" data-default-layout>'+(field==='market_cards'?'恢复本组默认布局':'恢复默认布局')+'</button></div><h3>添加指标</h3><input data-ticker-search placeholder="搜索名称或市场分类" aria-label="搜索指标"><p data-ticker-count class="help"></p><div class="candidate-list" data-candidates></div></form>';}
function tickerLists(form){
  const selected=layouts[form.dataset.layout],query=form.querySelector('[data-ticker-search]').value.trim().toLowerCase();
  form.querySelector('[data-selected]').innerHTML=selected.map((key,i)=>{const s=config.series.find(x=>x.key===key);return '<div class="ticker-row"><label class="check"><input type="checkbox" checked data-ticker="'+esc(key)+'">'+(i+1)+'. '+esc(s?.name||key)+'</label><small>'+esc(marketGroupLabel(s?.group))+'</small><button type="button" data-move="'+i+'" data-direction="-1" aria-label="上移 '+esc(s?.name||key)+'" '+(i===0?'disabled':'')+'>↑</button><button type="button" data-move="'+i+'" data-direction="1" aria-label="下移 '+esc(s?.name||key)+'" '+(i===selected.length-1?'disabled':'')+'>↓</button></div>';}).join('')||'<p class="muted">尚未选择图卡。</p>';
  const available=form.dataset.layout==='market_cards'?new Set(config.defaults.market_cards[marketGroup]):null;
  const items=config.series.filter(s=>(!available||available.has(s.key))&&!selected.includes(s.key)&&(!query||(s.name+' '+s.group+' '+marketGroupLabel(s.group)+' '+s.key).toLowerCase().includes(query)));
  form.querySelector('[data-candidates]').innerHTML=items.map(s=>'<label class="check"><input type="checkbox" data-ticker="'+esc(s.key)+'">'+esc(s.name)+'<small>'+esc(marketGroupLabel(s.group))+'</small></label>').join('');
  form.querySelector('[data-ticker-count]').textContent='已选 '+selected.length+' 张 · 可添加 '+items.length+' 项';localizeAdminTree(form);
}
function renderAccount(){return '<section class="card"><h1>管理员账号</h1><p class="muted">修改账号或密码需要验证当前密码。保存后所有登录会话失效。</p><form id="account-form">'+input('用户名','username',$('username').textContent,'text','autocomplete="username" maxlength="64" required')+input('当前密码','current_password','','password','autocomplete="current-password" required')+input('新密码','password','','password','autocomplete="new-password" minlength="8" maxlength="256" required')+input('确认新密码','confirm','','password','autocomplete="new-password" minlength="8" required')+button('更新账号并重新登录')+'</form></section>';}
function sourceEditor(source=null){editing=source?.key||null;const s=source||{name:'',url:'',records_path:'data',date_path:'date',value_path:'close',group:'美国股市',unit:'点',freq:'日线',date_format:'iso',interval:60,params:{},auth_type:'none',auth_name:'',enabled:false,sectors:[],fresh_days:6};$('source-title').textContent=localizeAdminText(source?'配置 JSON 数据源':'添加 JSON 数据源');$('source-editor').innerHTML='<form id="custom-form"><div class="form-grid">'+input('指标 / 来源名称','name',s.name,'text','required maxlength="100"')+input('公网 HTTPS 接口地址','url',s.url,'url','required placeholder="https://api.example.com/history"')+'<label>市场分类<select name="group">'+config.groups.map(g=>'<option value="'+esc(g)+'" '+(g===s.group?'selected':'')+'>'+esc(marketGroupLabel(g))+'</option>').join('')+'</select></label>'+input('单位','unit',s.unit,'text','required')+input('数据频率说明','freq',s.freq,'text','required')+input('采集间隔 / 分钟','interval',s.interval,'number','min="5" max="10080" step="5" required')+input('记录数组路径','records_path',s.records_path,'text','placeholder="$ 表示根数组；也可填 data.items"')+input('记录中的时间字段','date_path',s.date_path,'text','required placeholder="date"')+input('记录中的数值字段','value_path',s.value_path,'text','required placeholder="close"')+'<label>时间格式<select name="date_format">'+[['iso','ISO 日期 / 带时区时间'],['unix','Unix 秒'],['unix_ms','Unix 毫秒']].map(([v,n])=>'<option value="'+v+'" '+(s.date_format===v?'selected':'')+'>'+n+'</option>').join('')+'</select></label>'+input('数据有效期 / 天','fresh_days',s.fresh_days,'number','min="1" max="365" required')+'<label>认证方式<select name="auth_type">'+[['none','无需认证'],['bearer','Bearer Token'],['header','自定义请求头 API Key'],['query','查询参数 API Key']].map(([v,n])=>'<option value="'+v+'" '+(s.auth_type===v?'selected':'')+'>'+n+'</option>').join('')+'</select></label>'+input('认证参数名（请求头 / 查询参数）','auth_name',s.auth_name)+keyInput('接口密钥','api_key',s.key_configured)+'</div><label>查询参数（JSON 键值对象）<textarea class="code" name="params" rows="3">'+esc(JSON.stringify(s.params,null,2))+'</textarea></label><p class="help">例如接口返回 {"data":[{"date":"2026-11-28","close":100}]}，填写记录路径 data、时间字段 date、数值字段 close。根数组填写 $。认证密钥请填写到“接口密钥”，不要放入普通查询参数。</p><label class="check"><input type="checkbox" name="enabled" '+(s.enabled?'checked':'')+'>启用定时采集</label><label class="check"><input type="checkbox" name="clear_key">清除保存的接口密钥</label><h3>'+auditText('参与 AI 研判的领域（启用时必选）','AI research sectors (required for enabled sources)')+'</h3><div class="sectors">'+config.sectors.map(x=>'<label class="check"><input name="sector" type="checkbox" value="'+esc(x.key)+'" '+(s.sectors.includes(x.key)?'checked':'')+'>'+esc(x.name)+'</label>').join('')+'</div><p class="help">启用时至少选一个领域。新鲜数据会自动纳入中英文研判的补充证据。中国利率专属来源在英文版归入人民币领域。</p><div class="actions"><button type="button" data-preview>预览解析结果</button>'+button('保存数据源')+'</div><div id="source-preview" class="preview" aria-live="polite"></div></form>';localizeAdminTree($('source-editor'));$('source-dialog').showModal();}
function customData(){const f=$('custom-form'),data=Object.fromEntries(new FormData(f));data.key=editing;data.params=JSON.parse(data.params);data.interval=Number(data.interval);data.fresh_days=Number(data.fresh_days);data.enabled=f.elements.enabled.checked;data.clear_key=f.elements.clear_key.checked;data.sectors=[...f.querySelectorAll('[name=sector]:checked')].map(x=>x.value);return data;}
async function busy(form,action){if(working)return;working=true;const controls=[...form.querySelectorAll('button:not(:disabled)')];controls.forEach(x=>x.disabled=true);try{await action();}catch(e){if(form.id==='custom-form')$('source-preview').textContent=localizeAdminText(e.message);else if(form.dataset.modelProfile)modelFeedback(form,e.message,true);else notice(e.message,true);}finally{working=false;controls.forEach(x=>x.disabled=false);}}
$('login-form').addEventListener('submit',async e=>{e.preventDefault();const form=e.target;form.querySelector('button').disabled=true;$('login-message').textContent='';try{await enter(await send('login',Object.fromEntries(new FormData(form))));form.elements.password.value='';}catch(error){$('login-message').textContent=localizeAdminText(error.message);}finally{form.querySelector('button').disabled=false;}});
$('logout').addEventListener('click',async()=>{try{await send('logout',{});showLogin();}catch(e){notice(e.message,true);}});
document.querySelectorAll('[data-tab]').forEach(x=>x.addEventListener('click',()=>{tab=x.dataset.tab;notice('');render();if(tab==='research')refreshAnalysis();else clearTimeout(analysisTimer);if(tab==='translation')refreshTranslation();else clearTimeout(translationTimer);if(tab==='source-audit'){auditRunId=null;refreshAudit();}else clearTimeout(auditTimer);}));
  $('content').addEventListener('submit',e=>{
    e.preventDefault();
    const f=e.target,data=f.dataset.modelProfile?modelData(f):Object.fromEntries(new FormData(f));
    busy(f,async()=>{
      if(f.id==='interval-form')await send('config',{interval:Number(data.interval)},'PUT');
      if(f.id==='translation-interval-form')await send('config',{translation_interval:Number(data.translation_interval)},'PUT');
      if(f.dataset.modelProfile){
        const profile=f.dataset.modelProfile;
        const settings={name:data.name,base_url:data.base_url,model:data.model,api_key:data.api_key,clear_key:f.elements.clear_key.checked};
        settings.enabled=f.elements.enabled.checked;
        await send('config',{[{research:'ai',translation:'translation_ai',source_audit:'source_audit_ai'}[profile]]:settings},'PUT');
      }
      if(f.id==='audit-settings-form')await send('config',{prompts:{source_audit:data.source_audit}},'PUT');
      if(f.id==='source-backup-form'){
        const save=e.submitter?.value==='true',feedback=$('backup-feedback');
        feedback.textContent=auditText('正在试采并比对…','Checking the sample…');
        try{
          const result=await send('source-backups',{...data,confirmed:f.elements.confirmed.checked,save});
          const message=auditText(save?'验证通过，已登记。':'验证通过。',save?'Sample verified and registered.':'Sample verified.')+' '+date(result.backup.period);
          if(save){await reload();notice(message);}else feedback.textContent=message;
        }catch(error){feedback.textContent=error.message;}
        return;
      }
      if(f.id==='prompt-form')await send('config',{prompts:data},'PUT');
      if(f.id==='sources-form')await send('config',{sources:[...f.querySelectorAll('[data-source]')].map(row=>({key:row.dataset.source,enabled:row.querySelector('[type=checkbox]').checked,interval:Number(row.querySelector('[type=number]').value)}))},'PUT');
      if(f.dataset.layout){
        const field=f.dataset.layout,selected=[...layouts[field]];
        if(field==='market_cards'){
          const group=marketGroup,keys=marketDrafts[group]===null?null:selected;
          await send('config',{market_cards:{[group]:keys}},'PUT');
          if(keys===null)delete config.market_cards[group];else config.market_cards[group]=keys;
          delete marketDrafts[group];notice('已保存。');return;
        }
        await send('config',{[field]:selected},'PUT');
        config[field]=selected;notice('已保存。');return;
      }
      if(f.id==='account-form'){
        if(data.password!==data.confirm)throw Error('两次输入的新密码不一致');
        await send('account',data);showLogin();$('login-message').textContent=localizeAdminText('账号已更新，请使用新账号密码登录。');return;
      }
      await reload();notice(f.id==='translation-interval-form'?'翻译频率已保存。':'已保存。');
    });
  });
$('content').addEventListener('click',async e=>{
  const b=e.target.closest('button');if(!b)return;
  if(b.id==='manual-analysis'){await startAnalysis();return;}
  if(b.id==='manual-translation'){await startTranslation();return;}
  if(b.id==='manual-source-audit'){
    if(auditPending||auditState?.busy)return;
    auditPending=true;auditRunId=null;paintAudit();
    try{await send('source-audit-run',{});}
    catch(error){notice(error.message,true);}
    finally{auditPending=false;await refreshAudit();paintAudit();}
    return;
  }
  if(b.dataset.switchBack||b.dataset.removeBackup){
    await busy(b.closest('.card'),async()=>{
      const target=encodeURIComponent(b.dataset.switchBack||b.dataset.removeBackup);
      if(b.dataset.switchBack)await send('source-backups/'+target+'/switch-back',{});
      else await api('source-backups/'+target,{method:'DELETE'});
      await reload();notice(auditText('备用源设置已更新。','Backup settings updated.'));
    });return;
  }
  if(b.dataset.promptLanguage){const language=b.dataset.promptLanguage;$('content').querySelectorAll('[data-prompt-language]').forEach(tab=>{const active=tab.dataset.promptLanguage===language;tab.setAttribute('aria-selected',String(active));tab.classList.toggle('primary',active);});$('content').querySelectorAll('[data-prompt-panel]').forEach(panel=>panel.hidden=panel.dataset.promptPanel!==language);return;}
  if(b.dataset.modelAction){
    const form=b.closest('form'),profile=form.dataset.modelProfile;
    await busy(form,async()=>{
      const data={...modelData(form),profile};
      if(b.dataset.modelAction==='test'){
        modelFeedback(form,'正在测试模型连接…');
        const result=await send('model-test',data);modelFeedback(form,result.message||'模型连接成功。');
      }else{
        modelFeedback(form,'正在读取模型列表…');
        const result=await send('models',data),select=form.querySelector('[data-model-select]');
        modelChoices[profile]=result.models||[];
        const prior=select.value,chosen=prior===CUSTOM_MODEL&&modelChoices[profile].length?modelChoices[profile][0]:prior;
        select.innerHTML=modelOptions(profile,chosen);syncCustomModel(select);localizeAdminTree(form);
        const message=result.note||('已读取 '+modelChoices[profile].length+' 个模型，请从下拉框选择。');
        modelFeedback(form,message,!modelChoices[profile].length);
      }
    });
    return;
  }
  if(b.dataset.defaultPrompt){const kind=b.dataset.defaultPrompt;const input=$('prompt-'+kind);if(input)input.value=config.defaults.prompts[kind];}
  const layout=b.closest('[data-layout]');
  if(layout){
    if(working)return;
    const field=layout.dataset.layout,selected=layouts[field];
    if(b.hasAttribute('data-default-layout')){
      if(field==='market_cards'){marketDrafts[marketGroup]=null;layouts[field]=[...config.defaults[field][marketGroup]];}
      else layouts[field]=[...config.defaults[field]];
      tickerLists(layout);
    }
    if(b.dataset.move!==undefined){const i=Number(b.dataset.move),j=i+Number(b.dataset.direction);if(j<0||j>=selected.length)return;[selected[i],selected[j]]=[selected[j],selected[i]];if(field==='market_cards')marketDrafts[marketGroup]=selected;tickerLists(layout);layout.querySelector('[data-move="'+j+'"][data-direction="'+b.dataset.direction+'"]:not(:disabled)')?.focus();}
  }
  if(b.hasAttribute('data-new-source'))sourceEditor();
  if(b.dataset.editSource)sourceEditor(config.custom_sources.find(x=>x.key===b.dataset.editSource));
  if(b.hasAttribute('data-refresh')){try{await reload();notice('数据源状态已更新。');}catch(e){notice(e.message,true);}}
});
$('content').addEventListener('change',e=>{if(e.target.id==='audit-run-select'){auditRunId=e.target.value;paintAudit();return;}const backup=e.target.closest('#source-backup-form');if(backup&&['task','series','adapter'].includes(e.target.name)){syncBackup(backup,e.target.name);return;}if(e.target.matches('[data-market-layout-group]')){if(working){e.target.value=marketGroup;return;}marketGroup=e.target.value;notice('');render();$('content').querySelector('[data-market-layout-group]')?.focus();return;}if(e.target.matches('[data-model-select]'))syncCustomModel(e.target);if(e.target.dataset.ticker){const form=e.target.closest('[data-layout]'),field=form.dataset.layout,key=e.target.dataset.ticker,selected=layouts[field];if(working){e.target.checked=selected.includes(key);return;}if(e.target.checked)selected.push(key);else layouts[field]=selected.filter(x=>x!==key);if(field==='market_cards')marketDrafts[marketGroup]=layouts[field];tickerLists(form);}});
$('content').addEventListener('input',e=>{if(e.target.matches('[data-ticker-search]'))tickerLists(e.target.closest('[data-layout]'));});
$('close-source').addEventListener('click',()=>{if(!working)$('source-dialog').close();});
$('source-editor').addEventListener('submit',e=>{e.preventDefault();busy(e.target,async()=>{await send(editing?'sources/'+editing:'sources',customData(),editing?'PUT':'POST');$('source-dialog').close();await reload();notice('数据源已保存。启用后将在下一轮采集时执行。');});});
$('source-editor').addEventListener('click',e=>{if(!e.target.closest('[data-preview]'))return;busy($('custom-form'),async()=>{$('source-preview').textContent='正在请求接口并解析…';const result=await send('sources/preview',customData());$('source-preview').innerHTML='<h3>解析成功 · '+result.count+' 条记录</h3><table><thead><tr><th>时间</th><th>数值</th></tr></thead><tbody>'+result.points.map(p=>'<tr><td>'+esc(p.period)+'</td><td>'+esc(p.value)+'</td></tr>').join('')+'</tbody></table><p class="help">预览未写入正式数据。</p>';localizeAdminTree($('source-preview'));});});
function auditText(zh,en){return isEnglish()?en:zh;}
let auditState=null,auditTimer=0,auditLoading=false,auditPending=false,auditRunId=null;
function endpointHtml(address){
  if(!address?.url)return '—';
  const url=esc(address.url);
  return '<small class="source-endpoint"><strong>'+esc(address.method||'API')+'</strong> <code>'+url+'</code></small>';
}
function sourceAddresses(source){
  const addresses=source?.addresses||[],active=(source?.backups||[]).filter(x=>x.active);
  const main=addresses.length>1?'<details><summary>'+auditText('查看接口','View endpoints')+' ('+addresses.length+')</summary>'+addresses.map(endpointHtml).join('')+'</details>':endpointHtml(addresses[0]);
  return main+active.map(item=>'<small class="row-note">'+auditText('备用源接管中','Backup active')+' · '+esc(item.provider)+'</small>'+endpointHtml({url:item.url})).join('');
}
const auditStatus={running:['运行中','Running'],success:['已完成','Completed'],partial:['部分完成','Completed with issues'],failed:['失败','Failed'],interrupted:['已中断','Interrupted'],inventory:['检查现有来源','Checking current sources'],discovery:['搜索与试采','Searching and sampling'],model:['整理巡检结论','Reviewing evidence'],complete:['已完成','Complete'],verified:['已试采通过','Sample verified'],unverified:['待核实','Unverified'],unavailable:['不可用','Unavailable'],missing_quote:['没有报价','Missing quote'],stale_quote:['报价滞后','Stale quote'],delayed_quote:['报价有延迟','Delayed quote'],missing_history:['没有历史数据','Missing history'],stale_observation:['观测滞后','Stale observation'],insufficient_history:['不足 61 条历史数据','Fewer than 61 observations'],no_configured_source:['未配置来源','No configured source'],no_recent_publication:['近期未采到条目','No recent items'],missing_future_calendar:['未采到未来日程','No upcoming entries'],failover:['备用源接管','Backup activated'],failback:['切回主源','Primary restored'],registered:['已验证登记','Verified and registered'],removed:['已移除','Removed'],not_configured:['未配置','Unconfigured'],collector_error:['采集器报错','Collector error'],official:['官方公告','Official'],media:['媒体新闻','Media'],calendar:['日历','Calendar']};
Object.assign(auditStatus, {
  news:['新闻','News'], covered:['正常／已覆盖','Healthy / covered'], not_checked:['尚未采集','Not yet collected'],
  single_failure:['单次采集失败','Single collection failure'], collection_failed:['连续采集失败','Repeated collection failures'],
  partial_coverage:['部分覆盖','Partial coverage'], no_expected_release:['已配置日程暂无发布','No release listed by configured calendars'],
  market_closed:['休市','Market closed'], market_clock_unknown:['交易时段待核实','Trading session unavailable'],
  quote_current:['在预期时效内','Within expected latency'], expected_quote_delay:['在正常延迟范围内','Within normal delay'],
  probe_access_denied:['巡检探测受限','Audit probe blocked'], cpi_official_unavailable:['官方基期缺值，待下一期','Official comparison base missing'],
  cpi_comparison_missing:['未计算出涨幅，需核对数据','Change unavailable, check the underlying series'],
  cpi_release_overdue:['发布后尚未更新','Observation missing after scheduled release'],
  awaiting_publication:['等待收盘数据发布','Awaiting end-of-day publication'], awaiting_collection:['等待下一次采集','Awaiting next collection'],
  no_listed_release:['已配置日历未列出日程','No entries in configured calendars'], Global:['全球／跨市场','Global / cross-market'],
  sample_date_unknown:['接口可访问，观测日期待核实','Accessible; observation date unverified'],
  readme_html_checked:['已读取公开 README','Public README checked'], readme_checked:['已读取 README','README checked'],
  readme_cached:['复用已核验文档','Reused verified documentation'],
  data_access:['取数线索','Data access lead'], reference:['参考资料','Reference material'],
  requires_endpoint_verification:['接口待核验','Endpoint verification pending'], already_in_production:['已接入生产','In production'],
  year_on_year:['同比','Year over year'], month_on_month:['环比','Month over month'],
  publisher:['发布机构','Publisher'], headline:['标题提及','Headline mention'], topic:['采集主题','Feed topic'],
  Unclassified:['地区未归类','Unclassified region'], US:['美国','United States'], CN:['中国大陆','Mainland China'],
  Europe:['欧洲','Europe'], Japan:['日本','Japan'], Korea:['韩国','South Korea'], Taiwan:['台湾','Taiwan'], 'Hong Kong':['香港','Hong Kong'],
  Canada:['加拿大','Canada'], Australia:['澳大利亚','Australia'], India:['印度','India'], Brazil:['巴西','Brazil'], Mexico:['墨西哥','Mexico'],
  Chile:['智利','Chile'], Colombia:['哥伦比亚','Colombia'], Argentina:['阿根廷','Argentina'], Peru:['秘鲁','Peru'],
});
function auditLabel(key){return auditStatus[key]?auditText(...auditStatus[key]):key;}
function auditLink(url,label){
  const safe=typeof url==='string'&&/^https:\/\//.test(url);
  return safe?'<a href="'+esc(url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+'</a>':esc(label);
}
function auditList(items){return items.length?'<ul class="audit-list">'+items.map(item=>'<li>'+item+'</li>').join('')+'</ul>':'<p class="muted">'+auditText('暂无记录。','No items.')+'</p>';}
function auditDate(value){return /^\d{4}(?:-\d{2}(?:-\d{2})?)?$/.test(value||'')?value:date(value);}
function auditSample(item){
  const regions=Object.entries(item.region_basis||{}).map(([region,basis])=>auditLabel(region)+' ('+auditLabel(basis)+')').join('、');
  const copies=(item.providers||[]).map(provider=>auditLink(provider.url,provider.source)).join(' · ');
  return auditLink(item.url,item.title)+'<small class="row-note">'+esc(auditDate(item.stamp))+' · '+esc(item.source)+
    (item.topic?' · '+esc(item.topic):'')+(regions?' · '+esc(regions):'')+'</small>'+
    (item.duplicates?'<small class="row-note">'+auditText('合并记录','Merged records')+' '+esc(item.duplicates)+(copies?' · '+copies:'')+'</small>':'');
}
function auditEvents(result){
  if(!result.event_metrics){
    const totals=result.event_coverage_totals;
    if(!totals)return '';
    const summary=Object.entries(totals).map(([kind,count])=>esc(auditLabel(kind))+' '+esc(count)).join(' · ');
    return '<details><summary>'+auditText('历史采集记录数','Historical collection counts')+'</summary><p>'+summary+'</p>'+
      auditList((result.event_coverage||[]).map(item=>esc(item.source)+' · '+esc(item.topic)+' · '+esc(item.count)+' · '+esc(auditDate(item.latest))))+'</details>';
  }
  const kinds=['official','media','calendar'];
  const metrics=kinds.map(kind=>{
    const item=result.event_metrics[kind];
    const label=esc(auditLabel(kind))+' · '+auditText('入库','Stored')+' '+esc(item.raw)+' · '+auditText('去重后','Unique')+' '+esc(item.unique)+' · '+auditText('发布者','Publishers')+' '+esc(item.publishers);
    return '<details><summary>'+label+'</summary><p class="muted">'+auditText('最新时间','Latest')+' '+esc(auditDate(item.latest))+'</p>'+auditList(item.samples.map(auditSample))+'</details>';
  }).join('');
  const coverage=kinds.map(kind=>{
    const rows=(result.event_regions||[]).filter(item=>item.kind===kind);
    return '<details><summary>'+esc(auditLabel(kind))+'</summary>'+auditList(rows.map(item=>{
      const label=esc(auditLabel(item.region))+' · '+esc(auditLabel(item.issue))+' · '+auditText('地区专用采集器','Regional collectors')+' '+esc(item.configured)+' · '+auditText('去重后','Unique')+' '+esc(item.unique);
      const collectors=item.collectors.length?'<small class="row-note">'+esc(item.collectors.join(' · '))+'</small>':'';
      return item.samples.length?'<details><summary>'+label+'</summary>'+collectors+auditList(item.samples.map(auditSample))+'</details>':label+collectors;
    }))+'</details>';
  }).join('');
  const counts=(result.event_coverage||[]).map(item=>esc(item.source)+' · '+esc(item.topic)+' · '+esc(auditLabel(item.kind))+' · '+esc(item.count)+' · '+esc(auditDate(item.latest)));
  return '<details><summary>'+auditText('新闻与日历实际采集量','Collected news and calendar volume')+'</summary>'+
    '<p class="muted">'+auditText('新闻统计过去 7 天，日历统计未来 7 天。统计时点','News covers the past 7 days and calendars the next 7 days. As of')+' '+esc(auditDate(result.event_as_of))+'</p>'+metrics+
    '<details><summary>'+auditText('按发布者与主题查看原始记录数','Raw counts by publisher and topic')+'</summary>'+auditList(counts)+'</details></details>'+
    '<details><summary>'+auditText('地区覆盖与复核样例','Regional coverage and evidence samples')+'</summary>'+
    (result.coverage_scope?'<p class="muted">'+auditText('此处统计官方公告、媒体新闻和发布日程。宏观数值系列的覆盖由采集器清单评估。','This section counts official announcements, media articles and release schedules. The collector inventory tracks numeric macro series.')+'</p>':'')+
    '<p class="muted">'+auditText('一条新闻可涉及多个地区。标题与主题归类供复核，日历覆盖依据已配置机构的发布日程。','An article can mention multiple regions. Review headline and topic classifications against the samples. Calendar coverage uses configured agencies’ schedules.')+'</p>'+coverage+'</details>';
}
function auditCollector(item,label){
  const issues=(item.issues||[]).map(issue=>{
    const quote=issue.current_quote;
    return esc(label(issue.series))+(issue.change_basis?' · '+esc(auditLabel(issue.change_basis)):'')+' · '+esc(auditLabel(issue.issue))+(issue.period?' '+esc(auditDate(issue.period)):'')+
      (issue.baseline?' · '+auditText('缺少基期','Missing base period')+' '+esc(issue.baseline):'')+
      (issue.parent_period?' · '+auditText('原始指数观测期','Underlying index period')+' '+esc(auditDate(issue.parent_period)):'')+
      (issue.retry_after?' · '+auditText('下一复核时点','Recheck after')+' '+esc(auditDate(issue.retry_after)):'')+
      (quote?' · '+auditText('日线之后的报价','Quote after last daily observation')+' '+esc(auditDate(quote.stamp))+
        (quote.source?' · '+esc(quote.source):''):'');
  });
  const quotes=(item.quote_states||[]).map(quote=>esc(label(quote.series))+' · '+esc(auditLabel(quote.issue))+
    ' · '+auditText('报价','Quote time')+' '+esc(auditDate(quote.stamp))+
    ' · '+auditText('采集','Collected')+' '+esc(auditDate(quote.seen))+
    (quote.quote_age!=null?' · '+auditText('报价距今','Quote age')+' '+esc(quote.quote_age)+' '+auditText('分钟','min'):'')+
    ' · '+auditText('预期／上限（分钟）','Expected / max age (minutes)')+' '+esc(quote.expected_minutes)+' / '+esc(quote.limit_minutes));
  const observations=(item.observations||[]).map(row=>esc(label(row.series))+' · '+auditText('最后有效观测','Last valid observation')+' '+esc(auditDate(row.period))+' · '+auditLink(row.url,row.source||auditText('来源','Source')));
  return auditLink(item.url,item.name)+(item.error?' · '+esc(auditLabel(item.collector_status||item.error))+' · '+esc(item.error)+' ('+esc(item.failures)+')':'')+
    (item.provider?' · '+auditText('本轮取数','Fetched using')+' '+esc(item.provider):'')+
    [...issues,...quotes,...observations].map(line=>'<small class="row-note">'+line+'</small>').join('');
}
function auditRunStatus(run){
  const label=auditLabel(run.status),warnings=run.result?.verification_warnings?.length||0;
  if(run.status!=='success'||!warnings)return label;
  return label+' · '+auditText(`${warnings} 条核验告警`,`${warnings} verification ${warnings===1?'warning':'warnings'}`);
}
function auditReport(run){
  if(!run)return '';
  const result=run.result||{},waitingCodes=['awaiting_publication','awaiting_collection'];
  const waiting=(result.sources||[]).filter(s=>s.enabled&&s.issues.some(i=>waitingCodes.includes(i.issue)));
  const sources=(result.sources||[]).filter(s=>s.enabled&&(s.issues.some(i=>!waitingCodes.includes(i.issue))||s.error||s.provider));
  const tasks=result.coverage_tasks||[],gaps=(result.coverage_gaps||[]).filter(x=>!result.coverage_tasks||x.issue!=='no_configured_source');
  const label=key=>config.series.find(s=>s.key===key)?.name||key;
  return '<p class="muted">'+esc(result.stage==='complete'?auditRunStatus(run):auditLabel(result.stage))+' · '+auditText('已检查','Sources checked')+' '+(result.checked_sources??'—')+' · '+auditText('候选','Candidates')+' '+(result.candidates?.length??'—')+'</p>'+
    (result.review?'<p class="audit-review">'+esc(result.review[isEnglish()?'en':'zh'])+'</p>':'')+
    ((result.errors||[]).length?'<h3>'+auditText('未完成项与报错','Incomplete steps and errors')+'</h3>'+auditList(result.errors.map(x=>esc(auditLabel(x)))):'')+
    ((result.verification_warnings||[]).length?'<details open><summary>'+auditText('候选验证受限与待复核','Candidate verification limits and follow-ups')+' ('+result.verification_warnings.length+')</summary>'+auditList(result.verification_warnings.map(esc))+'</details>':'')+
    '<details open><summary>'+auditText('采集故障与数据状态','Collector errors and data status')+' ('+sources.length+')</summary>'+auditList(sources.map(s=>auditCollector(s,label)))+'</details>'+
    (waiting.length?'<details><summary>'+auditText('等待发布与采集','Awaiting publication or collection')+' ('+waiting.length+')</summary>'+auditList(waiting.map(s=>auditCollector(s,label)))+'</details>':'')+
    '<details><summary>'+auditText('重点报价时效','Priority quote freshness')+'</summary>'+auditList((result.sources||[]).filter(s=>['quote_nqintel','quote_vix','quote_usdjpy'].includes(s.task)&&s.enabled&&s.quote_states?.length).map(s=>auditCollector(s,label)))+'</details>'+
    '<details><summary>'+auditText('覆盖缺口','Coverage gaps')+' ('+gaps.length+')</summary>'+auditList(gaps.map(item=>esc(item.region?auditLabel(item.region):label(item.series))+' · '+esc(auditLabel(item.kind))+' · '+esc(auditLabel(item.issue))))+'</details>'+
    (tasks.length?'<details><summary>'+auditText('覆盖建设待办（非采集故障）','Coverage expansion tasks (not collector failures)')+' ('+tasks.length+')</summary>'+auditList(tasks.map(item=>esc(item.region?auditLabel(item.region):label(item.series))+' · '+esc(auditLabel(item.kind))+' · '+esc(auditLabel(item.issue))))+'</details>':'')+
    '<details open><summary>'+auditText('候选来源与试采','Candidate sources and samples')+' ('+(result.candidates?.length||0)+')</summary>'+auditList((result.candidates||[]).map(item=>'<strong>'+esc(item.id)+'</strong> · '+auditLink(item.docs,item.name)+' · '+esc(auditLabel(item.status))+(item.region?' · '+esc(auditLabel(item.region)):'')+(item.url?' · '+auditLink(item.url,auditText('接口','Endpoint')):'')+(item.sample_count?' · '+auditText('样本','Samples')+' '+item.sample_count:'')+(item.sample_latest?' · '+(item.sample_time_basis==='completed_candle_close'?auditText('已完成 K 线收盘','Completed candle close'):auditText('观测期','Observation period'))+' '+esc(auditDate(item.sample_latest)):'')+(item.provider_updated?' · '+auditText('提供方更新时间','Provider updated')+' '+esc(item.provider_updated):'')+(item.sample_checked?' · '+auditText('试采时间','Sample checked')+' '+esc(auditDate(item.sample_checked)):'')+(item.detail?' · '+esc(item.detail):'')+(item.probe_status?' · '+esc(auditLabel(item.probe_status)):'')+(item.candidate_role?' · '+esc(auditLabel(item.candidate_role)):'')+(item.adoption_status?' · '+esc(auditLabel(item.adoption_status)):'')+(item.production_state?' · '+esc(auditLabel(item.production_state)):'')+(item.production_success?' · '+auditText('生产上次成功','Last production success')+' '+esc(auditDate(item.production_success)):'')+(item.production_error?' · '+auditText('生产采集错误','Production error')+' '+esc(item.production_error):'')+(item.docs_status?' · '+auditText('文档读取','Documentation')+' '+esc(auditLabel(item.docs_status)):'')+(item.auth?' · '+auditText('试采无需密钥','Sample requires no key'):'')+(item.terms?' · '+auditText('条款','Terms')+' '+esc(item.terms==='review_required'?auditText('待复核','Review required'):item.terms):'')+(item.terms_excerpt?'<small class="row-note">'+esc(item.terms_excerpt)+'</small>':'')))+'</details>'+
    (result.github_excluded?'<p class="muted">'+auditText('已过滤无关 GitHub 仓库','Unrelated GitHub repositories filtered')+' '+esc(result.github_excluded)+'</p>':'')+
    auditEvents(result)+
    '<details><summary>'+auditText('备用源切换记录','Backup switch history')+' ('+(result.switches?.length||0)+')</summary>'+auditList((result.switches||[]).map(item=>esc(date(item.stamp))+' · '+esc(item.target)+' · '+esc(auditLabel(item.action))+' · '+esc(item.provider)+(item.period?' · '+esc(date(item.period)):'')+(item.reason?' · '+esc(auditLabel(item.reason)):'')))+'</details>';
}
function paintAudit(){
  const panel=$('audit-results');if(!panel)return;
  const runs=auditState?.runs||[],run=runs.find(x=>String(x.id)===String(auditRunId))||runs[0];
  const control=$('manual-source-audit');control.disabled=auditPending||!!auditState?.busy;
  const state=$('audit-run-message');state.textContent=auditPending?auditText('正在发起…','Starting…'):auditState?.busy?auditText('巡检正在运行。','Audit is running.'):'';
  const content=(runs.length?'<label>'+auditText('巡检记录','Audit runs')+'<select id="audit-run-select">'+runs.map(x=>'<option value="'+x.id+'" '+(x.id===run?.id?'selected':'')+'>'+esc(date(x.started))+' · #'+x.id+' · '+esc(auditRunStatus(x))+'</option>').join('')+'</select></label>':'')+(run?auditReport(run):'<p class="muted">'+auditText('等待首轮巡检。','Waiting for the first audit.')+'</p>');
  if(panel.dataset.rendered!==content){panel.dataset.rendered=content;panel.innerHTML=content;localizeAdminTree(panel);}
}
async function refreshAudit(){
  if(tab!=='source-audit'||!csrf||auditLoading)return;
  const token=csrf;auditLoading=true;clearTimeout(auditTimer);
  try{const data=await api('source-audit-run',{cache:'no-store'});if(token===csrf){auditState=data;paintAudit();}}
  catch(error){if(token===csrf)notice(error.message,true);}
  finally{auditLoading=false;if(token===csrf&&tab==='source-audit'&&(auditState?.busy||auditPending))auditTimer=setTimeout(refreshAudit,4000);}
}
function renderSourceAudit(){
  const profile=config.source_audit_ai;
  return '<h1>'+auditText('数据源巡检','Source Audit')+'</h1><p class="help">'+auditText('启用后每天按服务器当地时间 04:15 巡检。也可手动运行，暂未配置模型时仍会生成程序巡检结果。','Scheduled daily at 04:15 server time when enabled. Manual runs can produce a coverage report without a model.')+'</p>'+
    modelForm('source_audit',auditText('巡检模型','Audit model'),profile)+
    '<section class="card"><h2>'+auditText('巡检提示词与搜索','Audit prompt and search')+'</h2><form id="audit-settings-form"><label>'+auditText('巡检提示词','Audit prompt')+'<textarea name="source_audit" rows="5" required maxlength="12000">'+esc(config.prompts.source_audit)+'</textarea></label>'+'<p class="help">'+auditText('自动搜索公开的 GitHub 仓库与欧盟开放数据目录，并试采已登记的官方数据源。','Searches public GitHub repositories and the EU open data catalog, and samples registered official sources.')+'</p>'+button(auditText('保存巡检设置','Save audit settings'))+'</form></section>'+
    '<section class="card"><div class="toolbar"><h2>'+auditText('最近任务','Recent runs')+'</h2>'+button(auditText('手动发起巡检','Run audit'), 'button','id="manual-source-audit"')+'</div><p id="audit-run-message" role="status"></p><div id="audit-results"></div></section>'+renderBackups();
}
function renderBackups(){
  const items=config.source_backups||[];
  const task=key=>config.sources.find(s=>s.key===key);
  const names=key=>config.series.find(s=>s.key===key)?.name||key;
  return '<section class="card"><h2>'+auditText('备用源与接管','Backup sources and failover')+'</h2><p class="help">'+auditText('登记后，主源连续两次失效才试用备用源。自定义备用映射需先在数据源配置中保存为停用。','A registered backup is tried after two failed primary checks. Save custom backup mappings as disabled sources first.')+'</p>'+
    auditList(items.map(item=>'<strong>'+esc(names(item.series))+'</strong> · '+esc(task(item.task)?.name||item.task)+' · '+esc(item.provider)+' · '+(item.active?auditText('备用已接管','Backup active'):auditText('主源运行中','Primary selected'))+(item.backup_error?' · '+esc(auditLabel(item.backup_error)):'')+(item.can_switch?' · '+auditText('主源已恢复','Primary recovered'):'')+endpointHtml({url:item.url})+(item.active?'<button type="button" data-switch-back="'+esc(item.target)+'" '+(item.can_switch?'':'disabled')+'>'+auditText('切回主源','Switch back')+'</button>':'<button type="button" data-remove-backup="'+esc(item.target)+'">'+auditText('移除备用','Remove backup')+'</button>')))+
    '<form id="source-backup-form"><div class="form-grid"><label>'+auditText('主采集器','Primary collector')+'<select name="task" required><option value="">'+auditText('请选择','Select')+'</option>'+Object.keys(config.backup_adapters||{}).filter(key=>Object.keys(config.backup_adapters[key]).length).map(key=>'<option value="'+esc(key)+'">'+esc(task(key)?.name||key)+'</option>').join('')+'</select></label><label>'+auditText('指标','Series')+'<select name="series" required></select></label><label>'+auditText('备用适配器','Backup adapter')+'<select name="adapter" required></select></label><label data-backup-mapping hidden>'+auditText('自定义 JSON 映射','Custom JSON mapping')+'<select name="custom"></select></label><div data-backup-quote hidden>'+input(auditText('前收字段路径','Previous-close path'),'previous_close_path')+input(auditText('交易日字段路径','Trading-session date path'),'session_date_path')+'</div></div><label class="check"><input type="checkbox" name="confirmed" required>'+auditText('我已核对标的、交易场所、单位、币种、频率和时间口径。','I verified the instrument, venue, unit, currency, frequency and timestamp basis.')+'</label><div class="actions">'+button(auditText('仅试采','Verify sample'))+button(auditText('验证并登记','Verify and register'),'submit','name="save" value="true"')+'</div><p id="backup-feedback" role="status"></p></form></section>';
}
function syncBackup(form,changed){
  const f=form.elements,task=config.sources.find(item=>item.key===f.task.value),series=config.series.find(item=>item.key===f.series.value);
  const options=values=>'<option value="">'+auditText('请选择','Select')+'</option>'+values.map(([key,title])=>'<option value="'+esc(key)+'">'+esc(title)+'</option>').join('');
  if(changed==='task')f.series.innerHTML=options(Object.keys(config.backup_adapters[f.task.value]||{}).map(key=>[key,config.series.find(s=>s.key===key)?.name||key]));
  if(changed!=='adapter'){
    f.adapter.innerHTML=options(f.series.value?[...(config.backup_adapters[f.task.value][f.series.value]||[]).map(x=>[x.id,x.label]),['custom',auditText('自定义 JSON','Custom JSON')]]:[]);
    f.custom.innerHTML=options(config.custom_sources.filter(s=>series&&!s.enabled&&s.unit===series.unit&&s.group===series.group&&s.freq===(task?.kind==='quote'?'报价快照':series.freq)).map(s=>[s.key,s.name]));
  }
  const custom=f.adapter.value==='custom',quote=custom&&task?.kind==='quote';
  form.querySelector('[data-backup-mapping]').hidden=!custom;f.custom.required=custom;
  form.querySelector('[data-backup-quote]').hidden=!quote;f.previous_close_path.required=f.session_date_path.required=quote;
  $('backup-feedback').textContent='';
}

function applyAdminLanguage(){document.documentElement.lang=isEnglish()?'en':'zh-CN';document.title=isEnglish()?'Admin Console · GloMAV':'管理后台 · GloMAV';$('language-switch').value=lang;document.querySelector('.language-picker span').textContent=isEnglish()?'Language':'语言';document.querySelector('.language-picker select').setAttribute('aria-label',isEnglish()?'Language':'语言');localizeAdminTree(document.body);}
$('language-switch').addEventListener('change',()=>{setLanguage($('language-switch').value);applyAdminLanguage();if(config)render();});
applyAdminLanguage();
try{await enter(await api('session'));}catch(error){showLogin();if(!error.message.includes('登录'))$('login-message').textContent=localizeAdminText(error.message);}
