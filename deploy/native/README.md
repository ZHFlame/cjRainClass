# Debian 13 + 宝塔面板：原生 systemd 部署

不使用 Docker。应用由 systemd 以独立用户 `rainclass` 运行，只监听
`127.0.0.1:8000`；宝塔 Nginx 负责 HTTPS、证书和反向代理。

```text
浏览器
  │ HTTPS 443
  ▼
宝塔 Nginx
  │ http://127.0.0.1:8000
  ▼
systemd: rainclass.service
  ├── .venv + FastAPI
  ├── frontend/dist
  └── data/（SQLite、密钥、日志、trace）
```

适合已经有宝塔环境、不想维护 Docker 的服务器。代码目录可以保持 root 只读，
只有 `data/` 归应用用户所有。

---

## 1. 安装系统依赖

### Python 3.13

```bash
apt-get update
apt-get install -y \
  git curl ca-certificates \
  python3 python3-venv python3-pip python3-dev \
  build-essential libffi-dev libssl-dev

python3 --version
```

项目要求 Python **3.13+**。Debian 13 自带的 `python3` 通常就是 3.13；如果低于
3.13，先安装/切换 `python3.13`，再继续。

### Node.js 20+

```bash
node --version
npm --version
```

如果低于 Node 20，安装 NodeSource 22：

```bash
curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
apt-get install -y nodejs
node --version
```

Node 只在构建前端时需要，运行时不依赖 Node。

### 创建运行用户

```bash
id rainclass >/dev/null 2>&1 || \
  useradd --system --no-create-home \
    --home-dir /www/wwwroot/rainclass \
    --shell /usr/sbin/nologin rainclass
```

不要用 root 跑应用，也不要用 `www` 用户跑应用；`www` 可能还被其他站点使用。

---

## 2. 拉代码

```bash
mkdir -p /www/wwwroot
cd /www/wwwroot
git clone git@github.com:ZHFlame/cjRainClass.git rainclass
cd rainclass
git log -1 --oneline
```

服务器从 Git 拉代码，所以本地未推送的提交要先 `git push origin main`。

如果 `/www/wwwroot/rainclass` 已存在，不要重新 clone，直接进入目录并确认
`git status` 干净。

---

## 3. 创建虚拟环境并构建前端

以下命令用 root 执行。venv 和 `dist` 由 root 拥有，应用用户只读。

```bash
cd /www/wwwroot/rainclass

python3 -m venv .venv
.venv/bin/python -m pip install -U pip
.venv/bin/pip install -e backend

cd frontend
npm ci --no-audit --no-fund
npm run build
cd ..
```

验证：

```bash
.venv/bin/python -c "import app.main; print('app import ok')"
test -f frontend/dist/index.html && echo 'frontend dist ok'
```

> 更新代码后一般只需要重启服务；只有 `backend/pyproject.toml` 变化时才需要重新
> `pip install -e backend`。更新脚本会自动处理。

---

## 4. 配置 `.env`

```bash
cd /www/wwwroot/rainclass
cp .env.example .env
chmod 640 .env
chown root:rainclass .env
```

编辑 `.env`，至少确认：

```dotenv
YKT_HOST=127.0.0.1
YKT_PORT=8000
YKT_COOKIE_SECURE=true
YKT_PUSH_ENABLED=true
YKT_PUSH_SUBJECT=mailto:you@example.com
YKT_CLASSROOM_TRACE=true
```

说明：

- `YKT_COOKIE_SECURE=true`：宝塔已经提供 HTTPS。
- `YKT_PUSH_SUBJECT`：VAPID 联系地址，不是发信邮箱。
- `YKT_DATA_DIR` 默认就是仓库下的 `data/`；如果改了仓库路径再显式设置。
- `YKT_FRONTEND_DIST` 默认就是 `frontend/dist`。
- 不要把 `.env` 放到公开可访问的目录，也不要提交到 Git。

### 数据目录权限

```bash
mkdir -p data
chown -R rainclass:rainclass data
chmod 700 data
```

`data/` 里有 SQLite、`encryption.key`、`secret.key`、`vapid_private.pem`、日志和
课堂 trace。代码目录可以只读，但这个目录必须可写。

如果从 Docker 迁移，先停掉 Docker 应用，再复用同一份 `data/`；**不要让 Docker
版和 systemd 版同时运行**，否则两个进程会同时写 SQLite。

---

## 5. 安装 systemd 服务

```bash
cd /www/wwwroot/rainclass

install -m 644 deploy/native/rainclass.service \
  /etc/systemd/system/rainclass.service

systemctl daemon-reload
systemctl enable --now rainclass
systemctl status rainclass --no-pager -l
```

检查端口和健康接口：

```bash
ss -lntp | grep 8000
curl -fsS http://127.0.0.1:8000/api/health
```

预期：

```json
{"status":"ok","version":"0.1.0","database":"ok","classroom_trace":true}
```

常用命令：

```bash
systemctl restart rainclass
systemctl stop rainclass
systemctl status rainclass --no-pager -l
journalctl -u rainclass -f
journalctl -u rainclass -n 120 --no-pager
```

服务文件启用了基本的 systemd 加固：代码目录只读、只有 `data/` 可写、禁止提权、
私有 `/tmp`。以后如果增加“上传文件”功能，把上传目录放到 `data/` 下，或在
service 里追加 `ReadWritePaths`，不要放开整个仓库的写权限。

服务只监听 `127.0.0.1:8000`，云安全组和宝塔防火墙只需要放行 **80/443**，
不需要对公网开放 8000。

---

## 6. 配置宝塔 Nginx

可以直接把 [nginx-site.conf.example](nginx-site.conf.example) 作为模板：

1. 替换 `YOUR_DOMAIN`（例如 `rain.fxdev.cn`）；
2. 替换站点根目录 `/www/wwwroot/YOUR_DOMAIN`；
3. 核对证书路径；
4. 确认 `include /www/wwwroot/rainclass/deploy/bt/nginx-location.conf;` 路径正确；
5. 把内容放进宝塔站点的「配置文件」。

其中反代/SSE/安全响应头实际来自
[deploy/bt/nginx-location.conf](../bt/nginx-location.conf)，它负责：

- `location ^~ /` 转发到 `127.0.0.1:8000`；
- 关闭 `proxy_buffering`，让课堂 SSE 实时推送；
- `proxy_read_timeout 3600s` 保持课堂长连接；
- 转发 `X-Forwarded-Proto`，配合 Secure Cookie；
- 设置基础安全响应头。

改完必须检查：

```bash
/www/server/nginx/sbin/nginx -t
/www/server/nginx/sbin/nginx -s reload
```

验证：

```bash
# 80 -> 301
curl -sS -o /dev/null -w '%{http_code}\n' http://rain.fxdev.cn

# HTTPS 页面
curl -sS -o /dev/null -w '%{http_code}\n' https://rain.fxdev.cn

# 后端健康检查
curl -fsS https://rain.fxdev.cn/api/health
```

如果 HTTPS 报错，先检查：

- 站点是否真的有 `listen 443 ssl`；
- 证书路径是否存在；
- 域名是否解析到这台服务器；
- 80 端口的 ACME 验证路径是否被宝塔 include 保留；
- `nginx -t` 是否通过。

---

## 7. 日常更新

### 开发机一键发布

```bash
./debug.sh --test
git add -A
git commit -m "feat: ..."
./deploy/native/release.sh root@your-server
```

`release.sh` 会测试、推送当前分支，再 SSH 到服务器执行更新脚本。

### 服务器手动更新

```bash
cd /www/wwwroot/rainclass
./deploy/native/update.sh
```

[update.sh](update.sh) 会：

1. 检查 Git 分支和工作区；
2. 更新前备份 `data/`；
3. 快进合并远端代码；
4. 只有 `pyproject.toml` 变化才重装 Python 依赖；
5. 只有 `package-lock.json` 变化才 `npm ci`；
6. 构建前端，失败时恢复上一份 `dist`；
7. 重启 systemd 服务；
8. 等待 `/api/health` 通过；
9. 失败时输出 `journalctl` 和上一份前端路径。

代码没变化时会直接退出。修改了 `.env`、service 文件或只想强制重建时：

```bash
FORCE_UPDATE=1 ./deploy/native/update.sh
```

如果改的是 `.env` 而不是代码：

```bash
systemctl restart rainclass
```

`systemctl restart` 会重新读取 `EnvironmentFile`。

如果改的是 [rainclass.service](rainclass.service)：

```bash
install -m 644 deploy/native/rainclass.service /etc/systemd/system/rainclass.service
systemctl daemon-reload
systemctl restart rainclass
```

### 更新后检查

```bash
systemctl is-active rainclass
curl -fsS http://127.0.0.1:8000/api/health
journalctl -u rainclass -n 50 --no-pager
```

---

## 8. 备份与恢复

```bash
cd /www/wwwroot/rainclass
./deploy/backup.sh
```

备份会生成在 `backups/`，包含 SQLite 一致性快照、`encryption.key`、`secret.key`、
`vapid_private.pem` 和日志。归档里有密钥，**权限 600，不要公开分享**。

建议 root crontab：

```cron
15 3 * * * cd /www/wwwroot/rainclass && ./deploy/backup.sh >> /www/wwwlogs/rainclass-backup.log 2>&1
```

恢复：

```bash
systemctl stop rainclass
tar -xzf backups/rainclass-YYYYMMDD-HHMMSS.tar.gz -C data
chown -R rainclass:rainclass data
systemctl start rainclass
curl -fsS http://127.0.0.1:8000/api/health
```

`data/classroom-trace/` 默认不在备份归档里；需要分析时单独归档，避免备份无限膨胀。

---

## 9. 从 Docker 迁移到原生

1. 先备份 Docker 版数据：

   ```bash
   cd /www/wwwroot/rainclass
   ./deploy/backup.sh
   ```

2. 停止 Docker 版，确保没有进程继续写 `data/app.db`：

   ```bash
   docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml down
   ```

3. 保留原来的 `data/`，按本文第 4 节执行：

   ```bash
   chown -R rainclass:rainclass data
   chmod 700 data
   ```

4. 按第 3、5 节创建 venv、构建前端、安装并启动 systemd 服务。

5. 确认 `127.0.0.1:8000` 是 systemd 版在监听：

   ```bash
   ss -lntp | grep 8000
   ```

6. 验证无误后，Docker 可以不再使用。Docker 安装本身不会影响原生服务，但**不要
   同时启动两个版本**。

迁移后 Cookie、账号、签到记录、VAPID 订阅都还在；前提是 `data/` 整个目录和其中
的密钥文件一起保留。

---

## 10. 排错

| 现象 | 排查 |
| --- | --- |
| 502 Bad Gateway | `systemctl status rainclass`、`journalctl -u rainclass -n 100`，再 `curl 127.0.0.1:8000/api/health` |
| 服务启动即退出 | 看 `journalctl`；常见是 Python 版本低于 3.13、venv 路径不对、`.env` 无法读取 |
| `ModuleNotFoundError: app` | 检查 service 的 `PYTHONPATH` 和 `WorkingDirectory`，以及是否执行过 `pip install -e backend` |
| 数据库只读/无法写 | `data/` 属主必须是 `rainclass:rainclass`；目录权限 700 |
| 前端 404 或旧页面 | `frontend/dist/index.html` 是否存在；重新 `npm run build`；检查 `YKT_FRONTEND_DIST` |
| SSE 不更新 | 确认 Nginx 使用 [deploy/bt/nginx-location.conf](../bt/nginx-location.conf) 的 `proxy_buffering off` 和长超时 |
| 证书申请/续期失败 | 80 服务器的 ACME include 是否保留；不要把所有 80 请求先 301 |
| `npm: command not found` | 安装 Node.js 20+；systemd 运行时不需 Node，只是更新脚本要构建 |
| 8000 被占用 | `ss -lntp | grep 8000`；先停掉 Docker 版或其他 uvicorn |
| 更新后仍旧页面 | 强制刷新/PWA 缓存；确认 `dist` 已更新并重启服务 |

查看日志：

```bash
journalctl -u rainclass -f
tail -f /www/wwwroot/rainclass/data/logs/app.log
```

---

## 11. 文件说明

| 文件 | 用途 |
| --- | --- |
| `rainclass.service` | systemd 服务定义，单 worker、127.0.0.1:8000 |
| `update.sh` | 服务器端备份/拉代码/构建/重启/健康检查 |
| `release.sh` | 开发机测试 + push + SSH 更新 |
| `nginx-site.conf.example` | 宝塔 80/443 站点配置模板 |
| `../backup.sh` | SQLite 在线备份脚本 |

最小日常命令：

```bash
# 本地
./debug.sh

# 上线
./deploy/native/release.sh root@your-server
```
