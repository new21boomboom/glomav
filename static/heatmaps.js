const views = [
  {id:'economy', title:'宏观经济地图', url:'https://cn.tradingview.com/markets/world-economy/charts-global-trends/'},
  {id:'forex', title:'外汇热力图', url:'https://cn.tradingview.com/markets/currencies/cross-rates-heat-map/'},
  {id:'stocks', title:'股票热力图', url:'https://cn.tradingview.com/heatmap/stock/'},
  {id:'crypto', title:'加密货币热力图', url:'https://cn.tradingview.com/heatmap/crypto/'},
];
export function heatmaps(lang='zh') {
  const english=lang==='en',locale=english?'en':'cn';
  const titles=english?['World Economy Map','Stock Heatmap','Crypto Heatmap','Forex Heatmap']:views.map(x=>x.title);
  const urls=views.map(item=>item.url.replace('cn.tradingview.com',english?'www.tradingview.com':'cn.tradingview.com'));
  return `<section class="heatmaps-view" aria-labelledby="heatmaps-heading">
    <h1 id="heatmaps-heading">${english?'Market Heatmaps':'市场热力图'}</h1>
    <div class="heatmap-list">
      ${views.map(({id},index)=>{const title=titles[index],url=urls[index];return `<section aria-labelledby="heatmap-title-${id}">
        <h2 id="heatmap-title-${id}">${title}</h2>
        <div class="heatmap-frame-host" data-chart="${id}">
          <iframe title="${title}" data-src="./assets/tradingview-heatmap.html?v=2#${id}-${locale}"
            referrerpolicy="no-referrer"></iframe>
        </div>
        <div class="heatmap-attribution"><span>${english?'Source: TradingView · Refresh frequency follows the provider':'数据来源：TradingView · 更新频率以来源为准'}</span>
          <a class="source" href="${url}" aria-label="${english?'View on TradingView: ':'在 TradingView 查看'}${title}" target="_blank" rel="noopener noreferrer">${english?'View on TradingView':'在 TradingView 查看'}</a></div>
      </section>`}).join('')}
    </div>
  </section>`;
}

export function initHeatmaps(main,lang='zh') {
  main.querySelectorAll('.heatmap-frame-host iframe[data-src]').forEach(frame=>{
    frame.src=frame.dataset.src;
    frame.removeAttribute('data-src');
  });
}
