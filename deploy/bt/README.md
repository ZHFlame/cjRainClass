# Debian 13 + 宝塔面板部署

这套方案让 **宝塔 Nginx 负责 80/443、HTTPS 和证书**，Docker 只运行应用，
并且只监听 `127.0.0.1:8000`。不启动仓库自带的 Caddy，避免和宝塔抢端口。

```text
浏览器
  │ HTTPS 443
  ▼
宝塔 Nginx（证书 / 反代 / SSE 长连接）
  │ http://127.0.0.1:8000
  ▼
Docker: rainclass-web
  ├── FastAPI + 构建好的前端
  └── ./data -> /data（SQLite、密钥、日志、trace）
```

适合个人长期自托管，也保留了“本地开发 → 测试 → 一条命令上线”的流程。

---

## 1. 服务器准备

### 1.1 安装 Docker

优先用宝塔「Docker」应用安装。若使用命令行，Debian 13（trixie）：

```bash
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg \
  -o /etc/apt/keyrings/docker.asc
sudo chmod a+r /etc/apt/keyrings/docker.asc

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] \
https://download.docker.com/linux/debian $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io \
  docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo docker run --rm hello-world
```

如果 Docker 官方源暂时没有 Debian 13 的包，用宝塔 Docker 应用安装即可；
不要为了装 Docker 去降级系统。

> 建议至少 2 GB 内存。1 GB 小机器构建前端可能 OOM，先加 1–2 GB swap。

### 1.2 宝塔建站

1. 「网站」→「添加站点」：
   - 域名：例如 `rain.example.com`
   - 根目录：例如 `/www/wwwroot/rainclass-site`（空目录即可）
   - PHP：纯静态 / 不使用 PHP
2. 「SSL」→ Let's Encrypt 申请证书，开启「强制 HTTPS」。
   如果套了 Cloudflare，SSL/TLS 模式用 **Full (strict)**，不要用 Flexible。
3. 域名 A/AAAA 记录指向服务器；云安全组和宝塔防火墙只放行 **80、443**。
   **不要放行 8000**。

WebSocket 不需要在 Nginx 配 upgrade：浏览器只连本站的 HTTP/SSE；
RainClass 的上游 WebSocket 是后端容器主动发起的。

---

## 2. 拉代码与首次配置

### 2.1 先推送本地代码

服务器从 Git 拉代码，所以本地未推送的提交必须先推上去：

```bash
# 开发机
git push origin main
```

### 2.2 服务器拉取

```bash
sudo mkdir -p /www/wwwroot
cd /www/wwwroot
git clone git@github.com:ZHFlame/cjRainClass.git rainclass
cd rainclass
```

私有仓库可以在宝塔「SSH 终端」里给 root 配 GitHub Deploy Key，或者用 HTTPS +
Personal Access Token。不要把 token 写进仓库。

### 2.3 写 `.env`

```bash
cd /www/wwwroot/rainclass
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，至少确认这些值：

```dotenv
# 即使宝塔接管 HTTPS，这个变量仍被 compose 读取；填真实域名即可
DOMAIN=rain.example.com
CADDY_EMAIL=you@example.com

# 宿主机运行容器的 UID/GID。用下面命令查，通常 www 是 1000。
# id -u www && id -g www
HOST_UID=1000
HOST_GID=1000

# 宝塔模式：应用只监听 127.0.0.1 的这个端口
APP_PORT=8000

# 宝塔已经配置 HTTPS，会话 Cookie 必须加 Secure
YKT_COOKIE_SECURE=true

# 长期收集课堂协议 trace（会持续占磁盘，见第 7 节）
YKT_CLASSROOM_TRACE=true
```

`DOMAIN` / `CADDY_EMAIL` 在宝塔模式下不会真的启动 Caddy，但 compose 会解析这两个变量，
所以保留它们可以避免配置校验报错。

### 2.4 数据目录权限

容器以 `HOST_UID:HOST_GID` 运行，必须能写 bind mount 的 `./data`：

```bash
cd /www/wwwroot/rainclass
mkdir -p data
sudo chown -R "$(id -u www):$(id -g www)" data
sudo chmod 700 data
```

如果你用别的用户运行 Docker，把 `www` 换成该用户；`.env` 里的 UID/GID 必须和
`data/` 属主一致。不要用 `chmod 777`。

> **从本地迁移旧数据**：先停本地应用，执行一次 `./deploy/backup.sh`，
> 把归档传到服务器后解压到 `data/`，再按上面 chown。不要直接复制正在写入的
> `app.db` 和 WAL 文件。`encryption.key`、`secret.key`、`vapid_private.pem`
> 必须和数据库一起迁移，否则已保存的雨课堂 Cookie 无法解密。

---

## 3. 启动应用

在仓库根目录执行：

```bash
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml up -d --build
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml ps
curl -fsS http://127.0.0.1:8000/api/health
```

如果改了 `.env` 的 `APP_PORT`，反代片段里的 `proxy_pass` 端口也要同步改。

预期：

```json
{"status":"ok","version":"0.1.0","database":"ok","classroom_trace":true}
```

注意：

- 宝塔模式**必须带 `-f deploy/bt/docker-compose.bt.yml`**。只执行默认
  `docker compose up -d` 会启动 Caddy，和宝塔抢 80/443。
- 应用固定单 worker；不要加副本、不要 `--scale app=2`。扫码会话、限流和课堂房间
  都在进程内。
- 首次构建需要拉 Node/Python 镜像并安装依赖；后续改代码会复用 Docker 层缓存。

---

## 4. 配置宝塔反向代理

### 方式 A：使用面板反向代理 + 自定义片段（推荐）

1. 「网站」→ 站点 →「设置」→「反向代理」→「添加反向代理」：
   - 代理名称：`rainclass`
   - 目标 URL：`http://127.0.0.1:8000`
   - 发送域名：`$host`
2. 保存后打开「配置文件」，找到刚生成的 `location / { ... }`（也可能在
   `/www/server/panel/vhost/nginx/proxy/<域名>/` 下），用
   [`nginx-location.conf`](./nginx-location.conf) 的内容替换。
3. 保留宝塔生成的 `ssl_certificate`、`ssl_certificate_key`、HTTP 跳转 HTTPS
   等配置，不要整段覆盖。
4. 保存 →「重载配置」。建议先在终端检查（宝塔的 Nginx 通常在下面这个路径）：

```bash
/www/server/nginx/sbin/nginx -t
```

片段里的关键点：

- `location ^~ /.well-known/acme-challenge/`：保留 Let's Encrypt 续签文件，
  避免被全站反代截走导致证书续期失败。
- `location ^~ /`：优先级高于宝塔默认的 `.js/.css/.png` 正则规则，避免
  `/sw.js`、`/assets/*` 被当成静态文件返回 404。
- `proxy_buffering off` + 3600 秒读超时：课堂 SSE 不被 Nginx 缓冲或掐断。
- 转发 `X-Forwarded-Proto`：HTTPS 下后端才能正确配合 Secure Cookie。

### 方式 B：直接编辑站点配置

把 `nginx-location.conf` 里的 `location ^~ / { ... }` 放进站点 `server {}`，
删掉原有 `location /` 和用不到的静态目录规则。不要删除 SSL 相关行。

配置完成后访问：

```text
https://rain.example.com
```

如果页面能打开但登录后立刻掉线，优先检查：

- 地址栏是否为 HTTPS；
- `.env` 是否 `YKT_COOKIE_SECURE=true`；
- Nginx 是否转发了 `X-Forwarded-Proto https`；
- 浏览器是否拦截了 Cookie。

---

## 5. 日常开发与上线

### 5.1 本地开发

```bash
./debug.sh                 # 后端 :8000 + Vite :5173
./debug.sh --test          # 后端 ruff/pytest + 前端检查/构建
```

功能开发完：

```bash
git add -A
git commit -m "feat: ..."
git push origin main
```

### 5.2 一条命令上线（推荐）

在开发机执行：

```bash
./deploy/bt/release.sh root@your-server
```

它会：

1. 跑 `./debug.sh --test`（可用 `SKIP_TESTS=1` 跳过，不推荐）；
2. 推送当前分支；
3. SSH 到服务器，进入默认目录 `/www/wwwroot/rainclass`，执行更新脚本。

服务器目录或分支不同：

```bash
REMOTE_DIR=/srv/rainclass DEPLOY_BRANCH=main \
  ./deploy/bt/release.sh root@your-server
```

### 5.3 服务器端手动更新

```bash
cd /www/wwwroot/rainclass
./deploy/bt/update.sh
```

更新脚本顺序：

```text
检查 Git 分支
  -> 更新前备份 data/
  -> 保留 rainclass-web:rollback 镜像
  -> git fetch + 快进合并
  -> docker compose build app
  -> 重建 app 并等待 healthy
  -> /api/health 检查
  -> 失败则自动回滚镜像
```

代码没有变化时脚本直接退出；需要强制重建：

```bash
FORCE_DEPLOY=1 ./deploy/bt/update.sh
```

> 单 worker + SQLite 的结构下，重建容器会有几秒 502，这是预期。不要为了“零停机”
> 启动第二个 app 副本；两个进程会各自持有扫码状态和课堂连接，SQLite 也更容易锁。
> 发布时尽量避开正在签到/答题的课堂。

### 5.4 回滚

脚本健康检查失败会自动把 `rainclass-web:rollback` 重新标记为 `latest` 并启动。
也可以手动：

```bash
docker tag rainclass-web:rollback rainclass-web:latest
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml \
  up -d --no-deps app
```

如果新版本已经改坏数据结构，镜像回滚不一定能恢复数据；此时用更新前备份恢复
`data/`（见第 6 节）。

---

## 6. 备份与恢复

### 6.1 手动备份

```bash
cd /www/wwwroot/rainclass
./deploy/backup.sh
```

备份在 `backups/`，包含 SQLite 一致性快照、`encryption.key`、`secret.key`、
`vapid_private.pem` 和日志。**归档里有密钥，权限是 600，不要公开分享。**

`.env` 不包含在归档里，建议单独安全保存一份。

### 6.2 每日自动备份

宝塔「计划任务」→ Shell 脚本，或用 root crontab：

```cron
15 3 * * * cd /www/wwwroot/rainclass && ./deploy/backup.sh >> /www/wwwlogs/rainclass-backup.log 2>&1
```

至少再把 `backups/` 同步到另一台机器/对象存储；只放在同一块盘上不算备份。

### 6.3 恢复

```bash
cd /www/wwwroot/rainclass
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml stop app
tar -xzf backups/rainclass-YYYYMMDD-HHMMSS.tar.gz -C data
sudo chown -R "$(id -u www):$(id -g www)" data
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml start app
```

恢复后检查 `/api/health` 和课堂 trace 开关。

---

## 7. 课堂 trace 与磁盘

`YKT_CLASSROOM_TRACE=true` 会持续写：

```text
data/classroom-trace/<时间>-account<id>-<lesson>/
├── http.jsonl
├── ws.jsonl
├── frontend.jsonl
├── meta.json
└── meta.jsonl
```

查看占用：

```bash
du -sh data/classroom-trace
find data/classroom-trace -maxdepth 2 -type f | wc -l
```

长期开启时建议每月归档一次，再按需清理旧目录。trace 已脱敏，但仍包含课程/题目
内容和内部 ID，分享前先确认。它不包含官方客户端或浏览器侧 SSE，只覆盖本应用的
后端请求、上游 WS 和前端上报事件。

`deploy/backup.sh` 默认不打包整个 trace 目录；需要分析时单独归档，避免备份膨胀。

---

## 8. 排错

| 现象 | 排查 |
| --- | --- |
| 80/443 被占用、Caddy 抢端口 | 一定带 `-f deploy/bt/docker-compose.bt.yml`；先 `docker compose down` 停掉旧 Caddy |
| Nginx 502 | `curl http://127.0.0.1:8000/api/health`；`docker compose ... logs --tail=100 app` |
| 数据库只读 / 无法写 | `data/` 属主与 `.env` 的 `HOST_UID/HOST_GID` 不一致；按 2.4 chown |
| 登录后马上退出 | 必须 HTTPS；`YKT_COOKIE_SECURE=true`；Nginx 转发 `X-Forwarded-Proto` |
| 课堂不更新、SSE 卡住 | 确认 `proxy_buffering off`、`proxy_read_timeout 3600s`；查看浏览器 Network 里 events 是否 pending |
| `/sw.js` 或 `/assets/*` 404 | 用 `location ^~ /`，不要被宝塔默认静态正则截胡 |
| 构建很慢 | `.env` 设 `PIP_INDEX_URL`、`APT_MIRROR`、镜像源；确认 BuildKit 可用 |
| 报 `--mount` requires BuildKit | 升级 Docker，或构建时设置 `DOCKER_BUILDKIT=1` |
| 构建 OOM | 加 swap；或本地构建镜像后推到 registry，服务器只 pull |
| `database is locked` | 只允许一个 app 实例；不要同时跑两个 compose 项目共用一个 `data/` |
| 扫码登录状态丢失 | 确认没有多副本/多 worker；扫码会话在进程内存 |

查看日志：

```bash
cd /www/wwwroot/rainclass
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml logs -f --tail=200 app
docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml ps
```

---

## 9. 文件说明

| 文件 | 用途 |
| --- | --- |
| `deploy/bt/docker-compose.bt.yml` | 宝塔覆盖：只开 app，绑定 `127.0.0.1`，禁用 Caddy |
| `deploy/bt/nginx-location.conf` | 宝塔 Nginx 反代片段（含 SSE 配置） |
| `deploy/bt/update.sh` | 服务器端备份/构建/发布/健康检查/回滚 |
| `deploy/bt/release.sh` | 开发机测试 + push + SSH 一键发布 |
| `deploy/backup.sh` | SQLite 一致性备份 |

日常只需要记住两条：

```bash
# 开发机
./debug.sh

# 上线
./deploy/bt/release.sh root@your-server
```
