const widget = document.getElementById('widget');
const status = document.getElementById('status');
const [kind,locale='cn'] = location.hash.slice(1).split('-');
const english=locale==='en';
const charts = new Map([
  ['stocks', {dataSource:'SPX500', blockSize:'market_cap_basic', blockColor:'change', grouping:'sector'}],
  ['crypto', {dataSource:'Crypto', blockSize:'market_cap_calc', blockColor:'change'}],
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
  const config=charts.get(kind);
  const script=document.createElement('script');
  script.type='module';
  script.src=`https://widgets.tradingview-widget.com/w/${english?'en':'zh_CN'}/tv-heatmap.js`;
  script.addEventListener('error',fail);
  const heatmap=document.createElement('tv-heatmap');
  heatmap.setAttribute('heatmap-type',kind==='stocks'?'stock':'crypto-coins');
  heatmap.setAttribute('data-source',config.dataSource);
  heatmap.setAttribute('block-size',config.blockSize);
  heatmap.setAttribute('block-color',config.blockColor);
  if(config.grouping)heatmap.setAttribute('grouping',config.grouping);
  heatmap.setAttribute('show-top-bar','');
  heatmap.setAttribute('theme','light');
  heatmap.style.cssText='display:block;width:100%;height:100%';
  customElements.whenDefined('tv-heatmap').then(()=>{status.hidden=true;}).catch(fail);
  widget.append(heatmap,script);
} else {
  fail();
}
