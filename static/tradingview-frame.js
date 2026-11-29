const kind=location.hash.slice(1);
if (['economy','stocks','crypto','forex'].includes(kind)) {
  // The data document has an opaque origin without sandboxing TradingView's own data frame.
  const frame=document.createElement('iframe');
  const css=new URL('./tradingview-heatmap.css?v=1',location.href).href;
  const js=new URL('./tradingview-heatmap.js?v=1',location.href).href;
  const markup=`<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <meta name="color-scheme" content="light"><title>TradingView</title>
    <link rel="stylesheet" href="${css}"><script src="${js}" defer></script>
    <p id="status" role="status">正在加载 TradingView 数据…</p><div id="widget"></div></html>`;
  frame.title='TradingView';
  frame.referrerPolicy='no-referrer';
  frame.src=`data:text/html;charset=utf-8,${encodeURIComponent(markup)}#${kind}`;
  document.body.replaceChildren(frame);
}
