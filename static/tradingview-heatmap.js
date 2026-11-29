const widget = document.getElementById('widget');
const status = document.getElementById('status');
const [kind,locale='cn'] = location.hash.slice(1).split('-');
const english=locale==='en';
const common = {width:'100%', height:'100%', colorTheme:'light', locale:english?'en':'zh_CN'};
const treemap = {blockColor:'change', hasTopBar:true, isDataSetEnabled:true, isZoomEnabled:true, hasSymbolTooltip:true};
const charts = new Map([
  ['stocks', ['stock-heatmap', {...treemap, dataSource:'SPX500', blockSize:'market_cap_basic', grouping:'sector', exchanges:[]}]],
  ['crypto', ['crypto-coins-heatmap', {...treemap, dataSource:'Crypto', blockSize:'market_cap_calc'}]],
]);

function fail() {
  status.hidden=false;
  status.textContent=english?'TradingView chart could not be loaded.':'TradingView 图表暂时无法加载。';
}

if (kind==='economy'||kind==='forex') {
  const element=kind==='economy'?'tv-economic-map':'tv-forex-table';
  const script=document.createElement('script');
  script.type='module';
  script.src=`https://widgets.tradingview-widget.com/w/${english?'en':'zh_CN'}/${element}.js`;
  script.addEventListener('error',fail);
  const map=document.createElement(element);
  map.setAttribute('theme','light');
  if (kind==='forex') {
    map.setAttribute('heatmap','');
    map.setAttribute('displayed-value','dailyChange');
    map.setAttribute('currencies','EUR,USD,JPY,GBP,CHF,AUD,CAD,NZD,CNY');
  }
  widget.append(map,script);
  customElements.whenDefined(element).then(()=>{status.hidden=true;});
} else if (charts.has(kind)) {
  const [name, config]=charts.get(kind);
  const container=document.createElement('div');
  container.className='tradingview-widget-container';
  const target=document.createElement('div');
  target.className='tradingview-widget-container__widget';
  const script=document.createElement('script');
  script.src=`https://s3.tradingview.com/external-embedding/embed-widget-${name}.js`;
  script.async=true;
  script.textContent=JSON.stringify({...common,...config});
  script.addEventListener('error',fail);
  new MutationObserver((records, observer)=>{
    if (container.querySelector('iframe')) {status.hidden=true;observer.disconnect();}
  }).observe(container,{childList:true,subtree:true});
  container.append(target,script);
  widget.append(container);
} else {
  fail();
}
