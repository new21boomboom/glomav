# GloMAV · 全球金融AI看板

面向私人研究的全球金融市场看板，兼有官方公告、国际新闻发现、方向条件和历史复盘。首页区分 1–3 个交易日与 2–6 周两个观察周期，不下单，也不应把统计规则或语言模型输出当作个性化投资建议。

## 部署

需要 Python 3.11+、SQLite 和 Nginx。服务默认监听回环地址 `127.0.0.1:18789`，建议通过 Nginx 反向代理提供访问。`deploy/` 包含 Ubuntu systemd 单元和安装辅助脚本；安装脚本面向已有 Nginx 站点的主机，运行前请先检查脚本中的访问控制和站点集成方式，并按目标 VPS 调整。

生产环境配置放在 `/etc/finboard/finboard.env`，数据库和 Fernet 密钥文件放在 `/var/lib/finboard/`。这些运行时文件、数据库和真实 API 凭据不应提交到 Git。公网部署还需自行配置域名、HTTPS、防火墙和管理后台访问策略。

> 服务器故障后，可用 GitHub 重新部署代码。要恢复原来的历史数据及设置，请同时准备[加密异机备份](#灾难恢复)。

只读 API：`/api/overview`、`/api/market`、`/api/events`、`/api/reports`、`/api/reports/{id}`、`/api/health`。管理 API 位于 `/api/admin/*`，需要管理员会话并校验同源与 CSRF 令牌；原 `/api/settings` 写入口已移除。无需安装浏览器依赖或单独 JavaScript 构建。

## 数据与标注

市场热力图（`/#heatmaps`）包含 TradingView 宏观经济地图、股票、加密货币和外汇热力图。图表由访客浏览器直接从 TradingView 加载，不需要行情 API 密钥，也不会进入本地行情数据库或 AI 研判。部署自定义 Nginx 配置时，保留 `deploy/heatmap-widget.conf` 的隔离策略，并仅对 `/assets/tradingview-heatmap.html`（或对应挂载前缀）使用它；看板其他页面不必放宽 CSP。

- Yahoo Finance：标普 500、纳斯达克 100、纳斯达克综合、道琼斯、费城半导体、上证指数、深证成指（`399001.SZ`）、恒生指数、日经 225、韩国 KOSPI、台湾加权、德国 DAX、欧洲斯托克 50 的指数日线。采集时校验代码、指数类型和历史长度，默认每 5 分钟检查一次，可在管理页调整。网页行情可能延迟。
- 沪深 300、创业板指使用 BaoStock，恒生科技使用东方财富，纳斯达克 CTA 人工智能和 AI 与机器人指数使用 FRED / Nasdaq。Yahoo Finance 对这些指数的历史覆盖不足。沪深 300 的成交额继续用于研判。
- 盘中报价默认每 5 分钟采集一次。新浪财经提供现货金银、上期所金银主连、WTI 和 Brent 期货、DXY 及主要沪深和香港股指报价。其余主要股指、外汇和 VIX 盘中报价由 Yahoo Finance 提供。VIX 日线来自 Cboe，EIA 石油现货基准和商业原油库存按发布频率更新。卡片显示提供方的报价时间。
- SHFE：白银主力合约结算价。连续主力序列换月时可能产生口径跳变。
- 黄金：上海期货交易所黄金期货，按当日成交量最大（相同则持仓量较大）的有效交割合约选取主力，使用收盘价，单位元/克；源链接附所选合约月份，默认每小时检查官方日行情。主力连续序列未做换月价差调整。黄金期货与旧黄金 ETF 使用不同 series，价格历史不拼接。
- 旧 ETF 与基金净值不再进入当前行情、市场总览或新研判；已保存的总览代码自动迁移为实际指数/期货并保持顺序，历史报告保留当时数据。
- 美国财政部名义/实际收益率、BLS 官方月度序列与发布日期历、XOOMAR 美国经济日历（高/中影响）、国家统计局发布公告及年度统计发布日程、人民银行公告、欧洲央行每日参考汇率与管委会会议日历、BIS 政策利率、EIA 油价/库存、Kraken 加密 OHLC 与 FRED 美元/VIX/高收益债 OAS。
- 美国 CPI/Core CPI 同比和非农月增由有发布日期标记的 BLS 历史观察值计算；BLS 缺失值或修订期不会由估算填补。中国 PMI、CPI、工业增加值和社零来自各自最新官方公报；不同类别的参考期并不相同。
- Google News RSS 只用于新闻发现，分类为“媒体线索”；美联储、BLS、ECB、国家统计局和人民银行的官方公告分开标记。
- BLS、BEA 与 XOOMAR 经济日历按指标和参考期合并展示，并保留各来源链接。市场预期仅在发布时刻之前已采集到时才作为“预期”或预期差展示；历史补录的预期不冒充发布前共识。BEA 官方日程补充 GDP 与个人收入和支出发布日。
- 首页跨市场对照展示标普 500、VIX、高收益债信用利差、美国 10 年期实际利率与美元的最新同频观测；显著异动以本地历史样本中位绝对涨幅为基准，至少达到 2 倍才提示，不构成交易信号。
- AI 概率预测按原始报告冻结保存，并与规则基线在相同到期样本上比较方向命中率及 Brier 评分。样本量较小时仅供审计，不代表统计显著性或未来收益预期。
- 行情栏目顺序为美国股市、中国股市（含香港）、全球股市（日本、韩国、台湾、欧洲），随后是利率、贵金属、外汇、能源、加密货币和宏观。每项显示来源、单位、频率、观察期、采集时点、交易状态和陈旧判断。欧股展示欧洲斯托克 50 与德国 DAX 指数，日股展示日经 225，港股展示恒生与恒生科技指数。韩国以 KOSPI 指数呈现，非韩国全部上市证券。

## 过去24小时新闻总结

重点事件页顶部显示“AI 过去24小时重点新闻总结”，与市场研判使用同一次 AI 请求和现有检查频率更新，网页读取缓存，不触发额外模型调用。按每轮研判的截止时刻向前滚动 24 小时，筛选已发布且已采集的官方公告和媒体消息，排除未来日历，按类别和市场轮流选取，单一发布来源最多 4 条、总计最多 48 条，避免单个来源挤占输入。

AI 基于采集到的标题总结过去24小时重点新闻及可能的市场影响，保留引用事件 ID，并区分官方事实、媒体报道与待验证的影响。窗口内消息同时进入综合市场总结和各领域论点/反证/行动，新闻引用和数值引用分别校验。每期报告永久保存窗口起止时刻、当时消息、AI 新闻总结以及各领域新闻引用；AI研判及历史详情只显示融合新闻影响的市场总结和各领域研判，不单设新闻总结面板；点击历史时间会切换当期市场研判及其引用证据。独立新闻总结仅在重点事件页展示。页面只沿用新闻引用仍处于当前24小时窗口内的最近总结，避免过期新闻继续显示为当前重点。

## 方向规则与复盘

对最近 20 和 60 个观察值分别计算滚动均值和波动过滤边界。股票/商品/外汇基准为窗口均值的 ±0.15%/±0.30%；美国名义收益率使用 ±2.5/±5 个基点。连续两次位于边界外才把信号置为强弱方向；连续两次返回边界内改为震荡。A 股 20 日向上还需要最近成交额不低于此前 20 日均值。美国收益率及美元兑人民币用本身方向解释，不把收益率上行说成债券看多，也不把美元兑人民币上行说成人民币走强。

每轮保存当时可见的行情、引用 ID、事件、规则版本与研判文本；相同有效证据不会重复生成报告。盘中 1% 以上变化和趋势条件变化触发新研判。短线与波段的方向样本分别在后续 3/20 个交易观察期到齐时完成简单方向复核；未跨越中性缓冲区的观测不冒充方向胜负。此汇总不是严格可交易回测，也不计成本或资金权重。

## AI 与密钥

XOOMAR 经济日历密钥通过服务器环境文件 `XOOMAR_API_KEY` 配置，仅采集进程使用；当前适配器每 2 小时获取一次美国高/中影响事件。该接口不覆盖其他国家/地区，全球其他日程仍由现有官方来源提供。页面展示 XOOMAR 与其底层数据源署名。

没有 AI 密钥时，系统仍生成可追溯规则研判，设置页显示“AI 接口待接入”。需要启用已有 OpenAI 兼容接口时，以管理员权限编辑服务器上的 `/etc/finboard/finboard.env`，配置并解除注释：

```ini
FINBOARD_AI_BASE_URL=https://api.provider.example/v1
FINBOARD_AI_MODEL=provider-model-name
FINBOARD_AI_API_KEY=replace-with-private-key
```

`FINBOARD_AI_BASE_URL` 可填 `/v1`，也可直接填完整 `/v1/chat/completions`。外部端点必须使用 HTTPS；HTTP 仅允许回环地址用于本机模型。将密钥文件保持为 `root:root 0600`，然后运行：

```sh
systemctl restart finboard
systemctl start finboard-worker@analyse.service
```

每次研判 AI 请求只发送相关领域的数值证据、发布期、来源标签、条件方向和官方公告标题；标题翻译任务仅发送事件 ID 与标题文本，不发送 API 密钥。翻译结果缓存于服务器数据库，失败时重试且页面显示“AI 翻译处理中”。第三方模型服务会接收这些市场资料及标题；按自己的隐私要求选择服务商。超时或格式/引用校验失败时保留上次有效 AI 报告，并在首页标明失败；第一次连接失败时显示规则研判。密钥没有在浏览器或 HTML 中暴露。

Alpaca IEX 盘中可选凭据同样放在服务器文件中：`APCA_API_KEY_ID` 和 `APCA_API_SECRET_KEY`。凭据不会传入前端。

## 定时任务

采集 timer 每 5 分钟触发一次，worker 按数据源间隔决定本轮任务。实际行情时效由数据源决定。研判 timer 每 5 分钟检查一次是否到达后台设置的研判周期，默认间隔为 30 分钟。证据无变化时只记录检查。

```sh
systemctl status finboard
systemctl list-timers 'finboard-*'
journalctl -u finboard.service -n 100
journalctl -u finboard-worker@collect.service -n 100
```

## 灾难恢复

在 Ubuntu 24.04 上使用 GitHub 的代码重建 GloMAV。恢复原来的历史行情、新闻、研判、复盘、管理员账号、提示词和后台设置，还需要最新的**加密异机备份**。恢复点以最近一份通过校验的异机备份为准。请单独保管备份口令、私有 GitHub 仓库的读取权限、管理员登录凭据和域名及 Cloudflare 账户的恢复方式。

### 在旧服务器生成备份

在当前 Ubuntu 服务器的 root Bash 中执行。先运行 `apt install -y sqlite3 gnupg`，并确认当前发布版本对应的 GitHub 提交号。以下命令使用 SQLite 的在线备份接口读取一致快照，数据库可继续服务。当前 Tunnel 使用 `/etc/cloudflared/glomav-web.yml`，其 `credentials-file` 指向 `/root/.cloudflared/` 内的 JSON 凭据。备份只收集该 Tunnel 所需的文件。若改变后端目录或 Tunnel 配置，先修改下面的路径。

```bash
(
  set -euo pipefail
  umask 077
  stage=$(mktemp -d /root/finboard-backup.XXXXXX)
  trap 'rm -rf -- "$stage"' EXIT
  archive="/root/finboard-$(date -u +%Y%m%dT%H%M%SZ).tar.gz.gpg"
  test ! -e "$archive"

  sqlite3 -bail -cmd '.timeout 20000' /var/lib/finboard/board.sqlite \
    ".backup '$stage/board.sqlite'"
  test "$(sqlite3 "$stage/board.sqlite" 'PRAGMA quick_check;')" = ok
  if test -f /var/lib/finboard/admin.key; then
    install -m 0600 /var/lib/finboard/admin.key "$stage/admin.key"
  fi
  cp --parents /etc/finboard/finboard.env /etc/finboard/allowed.conf \
    /etc/nginx/sites-available/codex-homepage "$stage/"

  tunnel_config=/etc/cloudflared/glomav-web.yml
  tunnel_key=$(awk '$1 == "credentials-file:" {print $2}' "$tunnel_config")
  test -f "$tunnel_key"
  cp --parents "$tunnel_config" "$tunnel_key" \
    /etc/systemd/system/cloudflared.service "$stage/"

  read -rp '实际部署的 GitHub 提交号（40 位）: ' deployed_commit
  [[ "$deployed_commit" =~ ^[0-9a-f]{40}$ ]]
  printf '%s\n' "$deployed_commit" > "$stage/git-commit.txt"
  bundle=$(mktemp -d /root/finboard-encrypted.XXXXXX)
  trap 'rm -rf -- "$stage" "$bundle"' EXIT
  tar -C "$stage" -czf - . | gpg --symmetric --cipher-algo AES256 --output "$bundle/backup.gpg"
  gpg --decrypt "$bundle/backup.gpg" | tar -tzf -
  mv -- "$bundle/backup.gpg" "$archive"
  sha256sum "$archive"
)
```

`admin.key` 只在保存过加密凭据时生成。已有加密凭据的数据库必须和原来的 `admin.key` 成对恢复。归档还包含服务器环境变量中的 XOOMAR、AI 等凭据。若不用 Tunnel，可省略 Tunnel 相关命令。线上目录通过文件同步部署时没有 Git 元数据。每次发布时记录实际部署的 GitHub 提交号，备份时填写到 `git-commit.txt`。

把 `.gpg` 归档和 SHA-256 校验值移到服务器以外的可信存储，记录备份日期和提交号。使用另一台可信设备核验校验值并用 `gpg --decrypt 归档文件 | tar -tzf -` 检查解密和目录清单。建议每日备份，修改后台配置或凭据后再备份一次。备份加密完成前，临时目录及其中的数据只对 root 可见。

### 在新服务器还原

1. 在空白 Ubuntu 24.04 主机上安装依赖并检出发布版本。用有仓库访问权限的账号执行 clone，再用 `sudo` 安装文件。对于私有仓库，使用已配置的 GitHub SSH 身份或只读部署密钥。`finboard` 是仓库名和服务名，站点名为 GloMAV。

   ```bash
   set -euo pipefail
   sudo apt update
   sudo apt install -y git python3 python3-venv nginx sqlite3 gnupg curl
   git clone --branch main git@github.com:new21boomboom/finboard.git ~/finboard-recovery
   # 按备份记录检出对应提交：git -C ~/finboard-recovery checkout --detach 提交号
   git -C ~/finboard-recovery rev-parse HEAD
   sudo install -d -m 0755 /opt/finboard
   git -C ~/finboard-recovery archive HEAD | sudo tar -x -C /opt/finboard
   sudo python3 -m venv /opt/finboard/venv
   sudo /opt/finboard/venv/bin/python -m pip install -r /opt/finboard/requirements.txt
   ```

2. 以 root 还原数据。下面假定归档已从异机复制到 `/root/finboard-backup.tar.gz.gpg`，归档校验值已核对，新主机尚未初始化 Finboard。先将 80 端口限制在本机或可信内网，在同一个 root Bash 会话中执行后续步骤，解密目录会在退出该会话时清理。替换现有实例时，先停止采集与研判 timer、两个 worker 和 Web 服务，保留现有数据库及 WAL、SHM 和密钥，然后使用空的数据目录还原。

   ```bash
   set -euo pipefail
   umask 077
   restore=$(mktemp -d /root/finboard-restore.XXXXXX)
   trap 'rm -rf -- "$restore"' EXIT
   gpg --decrypt /root/finboard-backup.tar.gz.gpg | tar -xz -C "$restore"
   test -s "$restore/board.sqlite"
   test "$(sqlite3 "$restore/board.sqlite" 'PRAGMA quick_check;')" = ok

   getent passwd finboard >/dev/null || useradd --system --user-group \
     --home-dir /var/lib/finboard --shell /usr/sbin/nologin finboard
   install -d -o finboard -g finboard -m 0750 /var/lib/finboard
   install -d -m 0750 /etc/finboard
   test ! -e /var/lib/finboard/board.sqlite
   test ! -e /var/lib/finboard/board.sqlite-wal
   test ! -e /var/lib/finboard/board.sqlite-shm
   test ! -e /var/lib/finboard/admin.key
   install -o finboard -g finboard -m 0640 "$restore/board.sqlite" /var/lib/finboard/board.sqlite
   if test -f "$restore/admin.key"; then
     install -o finboard -g finboard -m 0600 "$restore/admin.key" /var/lib/finboard/admin.key
   fi
   install -m 0600 "$restore/etc/finboard/finboard.env" /etc/finboard/finboard.env
   install -m 0644 "$restore/etc/finboard/allowed.conf" /etc/finboard/allowed.conf
   install -m 0644 "$restore/etc/nginx/sites-available/codex-homepage" \
     /etc/nginx/sites-available/codex-homepage
   ln -s /etc/nginx/sites-available/codex-homepage /etc/nginx/sites-enabled/codex-homepage
   if test -L /etc/nginx/sites-enabled/default; then unlink /etc/nginx/sites-enabled/default; fi
   cd /opt/finboard
   bash deploy/install.sh 127.0.0.1
   ```

   上述 Nginx 命令用于有 Ubuntu 默认站点的空白主机。已还原的 `allowed.conf` 优先于安装脚本参数，恢复后按新网络修改允许访问管理页的地址。Cloudflare Tunnel 转发到回环地址时，Nginx 可能把外部请求视为本机。因此先在 Cloudflare Access 保护 `/admin`、`/api/admin` 及其子路径，也覆盖旧 `/finboard/` 前缀下的同类路径，或在公网入口阻断这些路径，用 SSH 转发 `127.0.0.1:18789` 管理。数据库还原后使用备份时的管理员账号密码。

3. 先验证源站。健康接口应返回 `ok: true`，行情系列数应与备份时间相符。通过 SSH 转发打开后台，核对历史记录、中英文研判和后台配置，并检查 XOOMAR 日历任务日志。

   ```bash
   nginx -t
   systemctl is-active finboard nginx finboard-collect.timer finboard-analyse.timer
   systemctl list-timers 'finboard-*'
   curl --retry 5 --retry-delay 2 --retry-connrefused -fsS http://127.0.0.1/api/health
   curl -fsS -o /dev/null http://127.0.0.1/
   journalctl -u finboard-worker@collect.service -u finboard-worker@analyse.service -n 60 --no-pager
   ```

4. 恢复公开访问。在新服务器安装 [Cloudflare 官方 `cloudflared` 软件包](https://pkg.cloudflare.com/) 后，执行下面的命令。先在 Cloudflare 控制台确认 `glomav.com` 的 DNS 路由和后台访问规则。若旧隧道不可用，在控制台新建隧道、更新 DNS 路由，并使用新隧道生成的配置与凭据。源站地址填写 `http://127.0.0.1:80`。

   ```bash
   tunnel_config=/etc/cloudflared/glomav-web.yml
   tunnel_key=$(awk '$1 == "credentials-file:" {print $2}' "$restore$tunnel_config")
   case "$tunnel_key" in /root/.cloudflared/*.json) ;; *) exit 1 ;; esac
   test -s "$restore$tunnel_key"
   install -d -m 0700 /etc/cloudflared /root/.cloudflared
   install -o root -g root -m 0600 "$restore$tunnel_config" "$tunnel_config"
   install -o root -g root -m 0600 "$restore$tunnel_key" "$tunnel_key"
   install -m 0644 "$restore/etc/systemd/system/cloudflared.service" /etc/systemd/system/cloudflared.service
   test -x /usr/bin/cloudflared
   /usr/bin/cloudflared --config "$tunnel_config" tunnel ingress validate
   systemctl daemon-reload
   systemctl enable --now cloudflared.service
   systemctl is-active cloudflared.service
   curl --retry 5 --retry-delay 2 --retry-all-errors -fsS https://glomav.com/api/health
   ```

   从外部网络打开 `https://glomav.com/`，验证首页和公开接口，再用无授权的浏览器访问 `/admin`、`/api/admin` 及 `/finboard/` 下对应的管理路径，确认触发 Cloudflare 登录保护或返回 403。最后退出 root Bash 以清理解密目录。

### 只有 GitHub 时重建空站

完成「在新服务器还原」的第 1 步后，在空白 Ubuntu 主机的 root Bash 中执行。以下配置通过 Nginx 提供根站点，管理页面只通过 SSH 转发访问。

```bash
cd /opt/finboard
cat > /etc/nginx/sites-available/codex-homepage <<'NGINX'
server {
    listen 80 default_server;
    server_name _;
    include /etc/finboard/nginx.conf;

    if ($uri ~ ^/(finboard/)?(admin|api/admin)(/|$)) {
        return 403;
    }
    location / {
        proxy_pass http://127.0.0.1:18789;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Proto $scheme;
        add_header Content-Security-Policy "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" always;
        add_header X-Content-Type-Options nosniff always;
        add_header Referrer-Policy no-referrer always;
    }
}
NGINX
ln -s /etc/nginx/sites-available/codex-homepage /etc/nginx/sites-enabled/codex-homepage
if test -L /etc/nginx/sites-enabled/default; then unlink /etc/nginx/sites-enabled/default; fi
bash deploy/install.sh 127.0.0.1
```

在管理电脑执行 `ssh -N -L 18789:127.0.0.1:18789 用户名@新服务器`，然后在浏览器打开 `http://127.0.0.1:18789/admin`，用首次建库的默认账号登录并立即改密。重新设置 AI 研判和新闻翻译模型、提示词及总览布局。用 `/etc/finboard/finboard.env` 恢复 `XOOMAR_API_KEY`。下一次采集任务会读取新环境，查看日志确认成功。最后在 Cloudflare 控制台创建隧道并绑定域名，按控制台给出的命令安装连接器，源站填 `http://127.0.0.1:80`。空站从新一轮采集开始积累数据。

更换行情供应方、公式或样本口径时，须升级 `RULE_VERSION`，已有报告不会被就地重写。

## 开发测试

```sh
python -m unittest discover -s tests -v
node --check static/board.js
```

生产进程和采集器以专用无登录 `finboard` 用户运行，只对数据目录写入；Finboard 通过 Nginx 根站 `/` 提供服务。


## 管理后台

访问 `/admin` 管理。首次初始化的默认凭据为 `admin` / `admin123`；**部署到公网前必须先更改默认密码**。默认账号仅首次创建，不会在重启时重置。登录会话有效期为 12 小时，连续 5 次失败后该客户端需等 15 分钟。

后台集中管理检查频率、模型 API 及密钥、市场研判和标题翻译提示词、采集任务启停、间隔及状态、总览图卡选择和顺序。配置保存到 SQLite，网页与 worker 都直接读取，无需重启；密钥留空保留原值，勾选清除才移除。模型 API 支持服务根地址、/v1 和完整 chat/completions 地址，更换域名须重新输入密钥。未在后台覆盖的配置继续使用原环境变量。

后台新存入的密钥使用 Fernet 加密，加密文件 admin.key 与数据库同目录，仅服务用户可读写。备份和恢复必须同时保留数据库与此文件；数据库在线备份继续使用 SQLite backup 接口，避免遗漏 WAL。不要将加密文件或数据库提交到版本库。修改研判模型、研判提示词或自定义指标配置后，下一研判槽位会按新的配置版本重新检查；失败时仍保留上一有效 AI 报告。

### 自定义 JSON 行情接口

一个自定义接口对应一个指标。填写公网 HTTPS GET 地址、普通查询参数（JSON 键值对象）、认证方式（无、Bearer、自定义 Header 或 Query API Key），以及 JSON 记录路径、时间字段和数值字段。认证密钥使用专用密钥字段，不放进普通参数。路径使用 data.items、date、close 或数字数组索引；根数组使用 $。时间支持 ISO 日期、带时区时间、Unix 秒和 Unix 毫秒。配置市场分类、单位、频率、采集间隔及有效期后，可先预览最后 10 条解析结果，再保存并启用；预览不会写入正式行情。

例如 Kraken 日线：URL https://api.kraken.com/0/public/OHLC，查询参数 {"pair":"XBTUSD","interval":1440}，记录路径 result.XXBTZUSD，时间字段 0，数值字段 4，时间格式 Unix 秒。

采集间隔为 5 至 10080 分钟的 5 分钟倍数，实际执行受每 5 分钟的采集 timer 与失败退避影响。停用来源不会删除已有观测。自定义指标默认供市场页展示，也可加入总览、关联所选领域的 AI 证据；领域方向与反转基准仍保持原规则。新闻源仍由已有适配器管理。

### 开发检查

安装 requirements-dev.txt 后，在临时 FINBOARD_DB 路径初始化 store.init() 并运行 unittest discover。新增管理测试使用独立临时数据库，不会修改线上账号或密钥；其余模型调用测试使用模拟响应。前端检查运行 node --check static/board.js 和 node --check static/admin.js。
