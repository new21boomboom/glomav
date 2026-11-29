const views = [
  {id:'economy', title:'宏观经济地图', url:'https://cn.tradingview.com/markets/world-economy/charts-global-trends/'},
  {id:'stocks', title:'股票热力图', url:'https://cn.tradingview.com/heatmap/stock/'},
  {id:'crypto', title:'加密货币热力图', url:'https://cn.tradingview.com/heatmap/crypto/'},
  {id:'forex', title:'外汇热力图', url:'https://cn.tradingview.com/markets/currencies/cross-rates-heat-map/'},
];
export function heatmaps() {
  return `<section class="heatmaps-view" aria-labelledby="heatmaps-heading">
    <h1 id="heatmaps-heading">市场热力图</h1>
    <div class="heatmap-list">
      ${views.map(({id,title,url})=>`<section aria-labelledby="heatmap-title-${id}">
        <h2 id="heatmap-title-${id}">${title}</h2>
        <div class="heatmap-frame-host" data-chart="${id}">
          <iframe title="${title}" data-src="./assets/tradingview-heatmap.html?v=1#${id}"
            referrerpolicy="no-referrer"></iframe>
        </div>
        <div class="heatmap-attribution"><span>数据来源：TradingView · 更新频率以来源为准</span>
          <a class="source" href="${url}" aria-label="在 TradingView 查看${title}" target="_blank" rel="noopener noreferrer">在 TradingView 查看</a></div>
      </section>`).join('')}
    </div>
  </section>`;
}

export function initHeatmaps(main) {
  main.querySelectorAll('.heatmap-frame-host iframe[data-src]').forEach(frame=>{
    frame.src=frame.dataset.src;
    frame.removeAttribute('data-src');
  });
}
