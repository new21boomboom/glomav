# Ubuntu 部署与灾备

适用 Ubuntu 24.04。GitHub 工作副本放在普通用户的目录中，执行部署脚本时使用 `sudo`。需要访问私有仓库时，先准备 GitHub 的读取权限。

## 安装

```bash
sudo bash deploy/install.sh
```

脚本安装系统依赖，从 Git 工作副本部署到 `/opt/finboard`，建立虚拟环境，配置 Nginx 和 systemd（含每日新闻清理定时器），再检查应用健康接口。可用 `--revision` 指定 Git 提交。已有部署也可以在 `/opt/finboard` 直接运行脚本，继续使用已有站点和配置。

新建的 Nginx 根站拦截管理路由。管理时运行 `ssh -N -L 18789:127.0.0.1:18789 用户名@服务器`，然后访问 `http://127.0.0.1:18789/admin`。首次建库使用 `admin` / `admin123`，请登录后改密。安装脚本的可选 IPv4 参数用于初始化旧 `/finboard/` 路径的访问名单，根站的管理路由仍通过 SSH 转发访问。

## 备份

在当前服务器安装 `sqlite3`、`gnupg`，将下面的 `DEPLOYED_COMMIT` 换成当前运行版本在 GitHub 上的 40 位提交号。

```bash
sudo bash deploy/backup.sh DEPLOYED_COMMIT
```

脚本在线创建 SQLite 快照，打包数据库、加密密钥、环境文件、Nginx 配置，以及当前 GloMAV 的 Cloudflare Tunnel 配置与凭据。未使用该 Tunnel 时，加 `--no-tunnel`。按 GPG 提示设置口令，校验成功后脚本会输出归档路径和 SHA-256。

把归档与校验值复制到可信的异机存储，将口令单独保管。归档包含生产凭据，须保存在 GitHub 之外。恢复点取决于异机保存的最近一份有效备份。

每日定时器清理超过 7 天的 `official` / `media` 新闻事件及关联网页摘录；不删除经济日历记录或历史研判快照。SQLite 会复用已释放的页面，数据库文件通常不会立即缩小。

## 恢复

在空白 Ubuntu 主机检出 GitHub 仓库的最新版本以获得恢复脚本，获取完整 Git 历史，并安装 `sqlite3`、`gnupg`。复制加密归档后，将下面的 `SHA256_HEX` 换成异机保存的 64 位校验值。

```bash
sudo bash deploy/recover.sh --archive /path/to/finboard-backup.tar.gz.gpg --sha256 SHA256_HEX
```

脚本会校验并解密归档，按备份记录部署 Git 提交，恢复数据库、配套密钥、环境配置和访问名单，再检查源站健康接口。旧 Nginx 站点配置单独保存在 `/etc/finboard/nginx-original.conf`，供核对自定义规则。新站默认通过 SSH 转发管理。已有 Finboard 状态时，脚本会拒绝覆盖。

若备份包含 Tunnel，脚本会把配置和凭据恢复到原路径。确认域名、DNS、Cloudflare Access、源站 `http://127.0.0.1:80` 及 systemd 单元中的可执行文件路径后，安装 `cloudflared` 并执行：

```bash
sudo cloudflared --config /etc/cloudflared/glomav-web.yml tunnel ingress validate
sudo systemctl enable --now cloudflared.service
curl -fsS https://glomav.com/api/health
```

通过 SSH 转发核对能否登录后台，以及历史记录、中英文研判和数据源配置。检查公开站点时，从外网确认 `/admin`、`/api/admin` 及旧前缀下对应路径受到保护。若只剩 GitHub，可按「安装」重建空站，再配置数据源和 AI 凭据。域名注册、Cloudflare 账户、DNS 与 Access 规则需要单独保留访问权限。
