# GloMAV · Global Market AI View

**English** · [简体中文](README.zh-CN.md)

GloMAV is a self-hosted dashboard for global market and macroeconomic research. It brings market quotes, economic releases, official announcements and international news into one place. Scheduled AI research combines those inputs into a market outlook with directional views, evidence and conditions that would change the outlook.

**Live demo** [glomav.com](https://glomav.com/) · Choose English or Simplified Chinese in the header. Timestamps follow the browser's time zone.

## Screenshots

The screenshots are snapshots of the English interface on the public demo. Quotes, events and research change over time.

### Global Markets

![Global Markets overview with index charts, cross-market comparisons and directional views](docs/screenshots/overview-en.png)

<details>
<summary>Markets &amp; Macro</summary>

![Markets and Macro with category filters, quote times and price charts](docs/screenshots/markets-en.png)

</details>

<details>
<summary>Market News</summary>

![Market News with the AI news summary, event filters and seven-day economic calendar](docs/screenshots/events-en.png)

</details>

<details>
<summary>AI Research · full page</summary>

![AI Research with a market summary, report history, evidence and directional backtest](docs/screenshots/research-en.png)

</details>

## What the dashboard shows

- **Overview** brings together configurable charts, cross-market comparisons, directional views and an economic calendar. Key Changes flags moves that reach at least twice the median absolute historical change for a monitored instrument.
- **Markets & Macro** covers U.S., Chinese and global equities, bonds, precious metals, FX, energy, crypto and macro indicators. Cards display the latest available value, unit, change, source and observation time. Many quotes are checked every five minutes by default. Quote delays and release schedules depend on the provider.
- **Market Heatmaps** embeds TradingView maps for macroeconomic indicators, stocks, crypto and FX. The visitor's browser loads them directly. The widgets require no market-data API key and are separate from GloMAV's SQLite data and AI research inputs.
- **Market News** separates official releases from media reports, shows a seven-day economic calendar and displays a cached AI summary of the preceding 24 hours. The rolling window excludes future calendar events. The English edition uses fewer China-focused media stories. Headlines fall back to the source text when a translation is unavailable.
- **AI Research** shows a market summary, outlook and reversal conditions. Each language has its own prompts and saved reports. Select a historical run to see its summary and supporting evidence. The page shows the ten most recent reports and links to the full history.

## Data and research methodology

| Area | Sources and coverage |
| --- | --- |
| Equity indices | Yahoo Finance for major U.S., European and Asian benchmarks, including the S&P 500, Nasdaq indices, the Shenzhen Component (`399001.SZ`), Nikkei 225, KOSPI, Taiwan Weighted Index, DAX and Euro Stoxx 50. BaoStock supplies CSI 300 and ChiNext history, East Money provides Hang Seng TECH history, and FRED / Nasdaq supplies the CTA AI and robotics index series. |
| Intraday quotes and commodities | Yahoo Finance and Sina Finance supply current quotes across equities, FX, metals and energy. Coverage includes spot gold and silver, SHFE metal futures, DXY, WTI and Brent futures. Cboe publishes daily VIX data, EIA publishes oil reference prices and inventories, and Kraken provides crypto OHLC data. Continuous futures may show price jumps at contract roll. |
| Bonds and macro | U.S. Treasury nominal and real yields, BLS inflation and employment series, ECB rates and reference exchange rates, BIS policy rates, FRED series, and official Chinese data and releases. Each series follows its source's publication schedule. |
| News and calendar | Google News RSS is used for media discovery. Official sources include the Federal Reserve, BLS, BEA, ECB, China's National Bureau of Statistics and the People's Bank of China. XOOMAR adds medium- and high-impact U.S. releases when configured. Calendar rows retain source links, and forecast surprises require a consensus captured before release. |

The rule baseline uses 20- and 60-observation rolling averages with instrument-specific bands. Two consecutive observations outside a band confirm a direction. Two observations back inside return it to a range. The short-term and swing views are evaluated after 3 and 20 subsequent observations. Archived reports preserve the evidence, quotes, event references and rules available at the time. AI probability scores are compared with the rule baseline on matching matured samples using direction accuracy and the Brier score. The comparison is for research and excludes trading costs and portfolio weights.

The news summary and market research are generated in the same scheduled run for each language. The model receives a bounded selection of headlines and relevant market evidence. The dashboard reads the saved results from SQLite. If a research run fails, the prior valid report remains available and the homepage shows the failure status. A deployment without model credentials can still produce rule-based research.

## Deploy on Ubuntu

The installation script targets Ubuntu 24.04 LTS and uses Python 3.11+, SQLite, Nginx and systemd. The application listens on `127.0.0.1:18789` behind Nginx. Serving the dashboard requires no Node.js build or server-side browser.

From a Git checkout on the server, run:

```sh
sudo bash deploy/install.sh
```

| Deployment | CPU | RAM | SSD |
| --- | ---: | ---: | ---: |
| Personal trial or low traffic | 1 vCPU | 2 GB | 20 GB |
| Continuous collection and modest public traffic | 2 vCPU | 4 GB | 40 GB |

These are starting estimates. Leave room for operating-system updates, logs, the SQLite WAL and backups. A remote AI API does not require a GPU on the dashboard host. The host needs outbound access to the selected data and model providers.

See the [deployment and disaster-recovery guide](deploy/README.md) (Chinese) for Nginx setup, encrypted backups and restore commands. GitHub provides the application code for a fresh install. Restoring historical reports and settings also requires an off-host backup with the SQLite database and its matching encryption key. If you use a custom Nginx configuration for heatmaps, apply [the widget policy](deploy/heatmap-widget.conf) only to the `/assets/tradingview-heatmap.html` route.

### Model and calendar configuration

Set startup values in `/etc/finboard/finboard.env`. Replace the example URL and model ID with values from your provider, then fill in the keys for the services you use.

```ini
FINBOARD_DB=/var/lib/finboard/board.sqlite
FINBOARD_AI_NAME=finboard
FINBOARD_AI_BASE_URL=https://api.your-provider.example/v1
FINBOARD_AI_MODEL=your-provider-model-id
FINBOARD_AI_API_KEY=
XOOMAR_API_KEY=
```

- For `FINBOARD_AI_BASE_URL`, copy the OpenAI-compatible API URL from your model provider's documentation. The service root, `/v1` base URL, and full `/v1/chat/completions` endpoint are accepted. Use HTTPS for remote providers.
- Set `FINBOARD_AI_MODEL` to the exact model ID listed by the same provider. The admin console's **Load Models** button can retrieve the list if the provider supports it.
- For `FINBOARD_AI_API_KEY`, create a key in your model provider's console and paste it after `=`. GloMAV adds the `Bearer` prefix when making requests. Leave this blank to use rule-based research on a fresh install.
- For `XOOMAR_API_KEY`, obtain a key from [XOOMAR](https://xoomar.com/) for its U.S. economic calendar and paste it after `=`. The feed is optional and is checked every two hours. Official calendar sources continue to update independently.
- `FINBOARD_AI_NAME` is a legacy deployment example. Set the display name in the admin console. Saved admin settings take precedence over environment defaults. Legacy Alpaca IEX adapters have optional `APCA_API_KEY_ID` and `APCA_API_SECRET_KEY` settings.
- Keep the environment file owned by `root:root` with mode `0600`. Keep real tokens, the runtime database and the `admin.key` file out of version control. Third-party model providers receive the research inputs or titles sent to them.

After editing the file, run `sudo systemctl restart finboard` and use **Test Model** in `/admin` to check the connection.

The collection and research timers check for due work every five minutes. The research interval defaults to 30 minutes, and the headline translation interval defaults to five minutes. Both intervals can be changed in the admin console. The daily prune job removes news older than seven days and preserves calendar records and archived research snapshots.

```sh
systemctl status finboard
systemctl list-timers 'finboard-*'
journalctl -u finboard.service -n 100
journalctl -u finboard-worker@collect.service -n 100
```

### Admin console

Open `/admin`. A fresh database initializes `admin` / `admin123`. **Change the default password before exposing the service publicly.** The default Nginx setup blocks public access to management routes. Connect through an SSH tunnel and open `http://127.0.0.1:18789/admin`.

```sh
ssh -N -L 18789:127.0.0.1:18789 user@server
```

The console manages model endpoints and keys, research and translation schedules, separate Chinese and English prompts, collection status, and the selection and order of dashboard cards. Use Recent Tasks to launch research or translation manually. Saved settings are stored in SQLite and picked up by the web app and worker. Saved API keys use Fernet encryption, with the key file beside the database.

Custom JSON feeds can map a public HTTPS GET endpoint to one indicator. Configure a records path, timestamp and value fields, unit, category, refresh interval and optional authentication. Preview the parsed records before enabling collection. A custom indicator can be displayed on the dashboard and optionally included as AI evidence.

## Development

The public read-only endpoints include `/api/overview`, `/api/market`, `/api/events`, `/api/reports`, `/api/reports/{id}` and `/api/health`. Management requests under `/api/admin/*` require an admin session, with same-origin and CSRF checks for writes.

```sh
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
node --check static/board.js
node --check static/admin.js
```

## License

The project code is licensed under the [MIT License](LICENSE). Third-party data, news and widgets remain subject to their providers' terms. The dashboard is for macroeconomic research and does not constitute investment advice.
