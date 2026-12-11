# 雨课堂签到台

> [!IMPORTANT]
> **2026 年 12 月 11 日雨课堂更新后，动态码签到功能已不可用。** 相关代码保留在本仓库中，仅供学习研究；技术报告将更新至 [www.fxdev.cn](https://www.fxdev.cn)。

个人自托管的雨课堂签到台：FastAPI + React/TypeScript + SQLite。保留原有 CLI 与协议分析文件，新增的 Web 应用位于 `backend/` 与 `frontend/`。本项目已开源，欢迎学习交流；请勿用于违反学校规定或平台服务协议的用途。

## 功能

- 首次启动创建管理员（姓名、学号/账号、密码）。
- 管理员在“用户”页添加用户，不开放注册；用户用学号/账号 + 密码登录。
- 每个用户登录后只能添加、查看和管理自己的雨课堂账号。
- 网页展示雨课堂登录二维码，微信扫码后自动保存账号。
- **账号归属校验**：扫码后雨课堂返回的学号必须与当前登录学号一致；不一致会拒绝添加并标记未授权，无法签到、进入课堂或参与巡课。
- 雨课堂 Cookie 使用 Fernet 加密后存入 SQLite，接口不会返回 Cookie。
- 按账号查看当前进行中的课堂，支持逐个手动签到；也可自主加入 8 点 / 14 点巡课计划，自动签到未签到课程。
- 每次签到记录请求结果，并回读 `attend_status`（考勤是否真正计入）。
- **8 点 / 14 点巡课计划**：用户可自主加入；到点自动检查所有启用账号的进行中课堂，跳过已签到课程，自动提交未签到课程；所有账号（含不同用户）的签到请求共享全局随机间隔，降低风控风险。动态二维码签到已随 2026-12-11 雨课堂更新失效，巡课遇到此类课堂会记录失败并提醒。
- **考勤自动回读**：签到成功后后台自动回读考勤；若暂未计入，会按退避间隔继续重试，无需手动点击。仪表盘每 30 秒自动刷新进行中课堂和考勤状态。
- 签到默认 `source=21`；历史动态二维码 `source=46` 补签逻辑保留供学习，但 2026-12-11 雨课堂更新后已不可用。
- 签到历史、账号会话校验、登录密码修改。
- **课堂页**：进入课堂时自动签到并获取课堂凭证；在线查看 PPT、导出 PDF；通过 SSE + 轮询同步课堂状态；支持单选/多选/判断/填空/简答，倒计时结束后可在课堂结束前补交。
- **独立答题模块**：课堂页分为“课件 / 答题”两个模块；答题页优先展示题目所在课件，选择题只显示 A/B/C/D 字母（选项内容以课件为准），提交后锁定答案；支持已发布题、未发布题预览、提交状态、失败尝试、每题本地草稿和未提交离开提醒。
- **多课件**：同一课堂老师切换多个课件时，会保留已打开课件，可分别切换查看和导出 PDF。
- **课件增强**：PPT 图片按 presentation 版本缓存、题干图片白名单代理、全屏内退出、缩放/滑动翻页、失败重试和 230+ 页缩略图懒加载。
- PWA：可安装到桌面，支持离线应用外壳和移动端底部答题入口。
- 深色模式：跟随系统 / 浅色 / 深色，切换后持久化。
- 账号 Cookie 每日巡检；失效时写入站内通知，并可通过 Web Push 推送到手机。
- 管理员的用户管理：创建、编辑姓名/学号、重置密码、停用/启用、删除。
- **管理员操作日志**：聚合所有用户的登录、账号操作、签到和答题记录，支持按用户/类型筛选。
- 默认只监听 `127.0.0.1`，适合本机或可信内网使用。

## 使用数据

以下为生产环境从 2026-11-23 到 2026-12-11 的聚合统计，统计截止时间为 **2026-12-11 14:20（北京时间）**。数据来自 SQLite 中的签到、答题、巡课和操作日志，仅保留汇总结果，不包含姓名、学号、Cookie 或密钥。

| 指标 | 数值 |
| --- | --- |
| 统计区间 | 2026-11-23 07:55 — 2026-12-11 14:13 |
| 注册用户 | 24（管理员 1 + 学生 23） |
| 绑定雨课堂账号 | 24（有效 23） |
| 登录次数 | 101 |
| 签到请求 | 216 |
| 成功签到 | 213 次（覆盖 191 个课节，成功率 98.6%） |
| 考勤已计入 | 211 |
| 签到失败 | 3 |
| 巡课计划执行 | 410 次（14 人参与） |
| 巡课自动签到 | 52 |
| 巡课跳过已签 | 21 |
| 答题提交 | 105 次 |
| 答题成功 | 100 次（成功率 95.2%） |
| 超时补交 | 90 次（全部成功） |
| 答题覆盖 | 97 道题 / 39 个课节 / 14 个账号 |
| 活跃天数 | 签到 19 天、答题 15 天 |

> 口径说明：签到成功指签到请求已被雨课堂接受；覆盖课节按 `lesson_id` 去重；巡课自动签到为 `plan_runs.checked` 累计值；超时补交按答题记录中的 `late=true` 统计。

## 技术栈

- 后端：FastAPI、SQLAlchemy 2、SQLite（WAL）、Pydantic v2、httpx、websockets、Pillow、Argon2id、Fernet。
- 前端：React 18、TypeScript、Vite、React Router。
- 测试：pytest + `httpx.MockTransport`（离线，不访问真实雨课堂）。

## 快速开始

要求：Python 3.13+、Node.js 20+。

### 0. 一键调试（推荐）

```bash
./debug.sh
```

脚本会自动检查 Python/Node、创建 `.venv-backend`、安装缺失依赖、启动后端
<http://127.0.0.1:8000> 和前端 <http://127.0.0.1:5173>，等健康检查通过后打开浏览器。
按 `Ctrl+C` 会同时停止两个进程。

```bash
./debug.sh --test      # 后端 ruff + pytest，前端类型检查 + 构建
./debug.sh --backend   # 只启动后端
./debug.sh --frontend  # 只启动前端（后端需已运行）
./debug.sh --no-open   # 不自动打开浏览器
./debug.sh --no-install  # 跳过依赖安装检查
```

调试日志写入 `.debug/backend.log` 和 `.debug/frontend.log`。调试模式默认使用
`YKT_LOG_LEVEL=DEBUG`，并关闭每日巡检，避免启动后自动访问真实雨课堂。需要测试巡检时：

```bash
YKT_INSPECT_ENABLED=true ./debug.sh
```

端口冲突时可换端口（Vite 代理会自动指向新的后端端口）：

```bash
BACKEND_PORT=8010 FRONTEND_PORT=5180 ./debug.sh
```

也可以使用 `make debug` 和 `make check`。

### 1. 后端

```bash
cd /Users/lychee/cjRainClass
python3 -m venv .venv-backend
.venv-backend/bin/pip install -e "backend[dev]"

cp backend/.env.example backend/.env
cd backend
../.venv-backend/bin/python -m app
```

打开 <http://127.0.0.1:8000>。首次访问会进入初始化页面，创建第一个管理员账号（姓名、学号/账号、密码）。

### 2. 前端（开发模式）

```bash
cd frontend
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>。Vite 会把 `/api` 代理到 `127.0.0.1:8000`。

> 如果 `npm install` 报 `~/.npm` 缓存权限错误（本机曾出现），可改用可写缓存：
> `npm install --cache /tmp/rainclass-npm-cache`。

### 3. 生产式本地运行（单端口）

```bash
cd frontend
npm run build
cd ../backend
../.venv-backend/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

FastAPI 会自动托管 `frontend/dist`，访问 <http://127.0.0.1:8000> 即可。

> 扫码会话和登录限流保存在进程内存中，请使用**单个 uvicorn worker**（默认就是单 worker）。不要加 `--workers 2`，否则二维码状态和限流会分散在不同进程里。

## Docker + Caddy 上线

适合一台有公网 IP、域名已解析到它的 VPS。Caddy 负责 80/443、自动 HTTPS 和反向代理；FastAPI 只在 Docker 内网暴露 8000，不直接对公网开放。

前提：

- 安装 Docker 与 Compose 插件。
- 域名 A/AAAA 记录指向服务器。
- 防火墙开放 80/tcp、443/tcp；如需 HTTP/3，再开 443/udp。
- 保留现有 `data/` 目录（里面是 SQLite、密钥和日志）。

### 1. 准备配置

```bash
cp .env.example .env
```

编辑 `.env`：

```dotenv
DOMAIN=your-domain.com
CADDY_EMAIL=you@example.com
HOST_UID=1000
HOST_GID=1000
```

`HOST_UID` / `HOST_GID` 用服务器上的 `id -u` 和 `id -g` 填写。容器会以这个用户运行，以便读写 bind mount 的 `./data`。如果启动后提示数据库没有写权限：

```bash
sudo chown -R "$(id -u):$(id -g)" data
```

### 2. 启动

```bash
docker compose up -d --build
docker compose ps
docker compose logs -f app
```

首次启动 Caddy 会自动申请证书，可能需要几十秒。验证：

```bash
curl https://your-domain.com/api/health
```

返回 `{"status":"ok",...}` 即成功。

### 3. 更新

```bash
git pull
docker compose up -d --build
```

`./data` 是 bind mount，重建容器不会丢账号、Cookie 和签到记录。

### 4. 备份与恢复

```bash
./deploy/backup.sh
# 或 make backup
```

备份文件在 `backups/`，包含 SQLite、`encryption.key`、`secret.key`、`vapid_private.pem` 和日志。**备份包含密钥，请妥善保管。**

恢复：

```bash
docker compose stop app
tar -xzf backups/rainclass-YYYYMMDD-HHMMSS.tar.gz -C data
docker compose start app
```

可以加一条 cron：

```cron
15 3 * * * cd /path/to/cjRainClass && ./deploy/backup.sh >> /var/log/rainclass-backup.log 2>&1
```

### 5. PWA 安装

部署到 HTTPS 后，手机浏览器访问域名，选择“添加到主屏幕 / 安装应用”即可。iPhone 使用 Safari 分享菜单 → “添加到主屏幕”。纯 HTTP 的局域网 IP 通常不能安装 PWA。

### 6. 排错

- 证书申请失败：检查域名解析、80/443 端口和 `docker compose logs caddy`。
- 数据目录权限：检查 `.env` 的 `HOST_UID/HOST_GID`，或执行上面的 `chown`。
- 后端健康检查：`docker compose ps` 中 app 应为 `healthy`。
- 校验 Compose 配置：`docker compose config`。
- 如果 Docker Hub 拉取失败，可在 `.env` 中取消注释 `NODE_IMAGE`、`PYTHON_IMAGE`、`CADDY_IMAGE`，改用可用的镜像站。
- 如果构建时 APT/PyPI 很慢，可在 `.env` 设置 `APT_MIRROR=mirrors.aliyun.com`、`PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple`，然后重新构建。
- 应用必须单 worker；Compose 已固定为 `--workers 1`，不要额外扩容 app 副本。

### Debian 13 + 宝塔面板

如果服务器已经用宝塔管理 Nginx 和 HTTPS，不要再启动上面的 Caddy。使用宝塔覆盖配置，
只让 app 监听 `127.0.0.1:8000`，由宝塔站点反向代理并处理 SSE：

```bash
cp .env.example .env
# 填 DOMAIN、HOST_UID/HOST_GID、APP_PORT、YKT_COOKIE_SECURE=true

docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml up -d --build
```

宝塔反向代理片段和完整步骤见
[deploy/bt/README.md](deploy/bt/README.md)。上线后一条命令更新：

```bash
./deploy/bt/release.sh root@your-server
```

### Debian 13 + 宝塔面板（原生 systemd，不使用 Docker）

如果不想用 Docker，可以直接用系统 Python venv + systemd 运行应用，宝塔 Nginx
继续负责 HTTPS 和反向代理：

```bash
# 详细步骤见
# deploy/native/README.md
```

关键点：

- 应用以独立用户 `rainclass` 运行，只监听 `127.0.0.1:8000`；
- `.venv` 安装 `backend`，`frontend/dist` 由 `npm run build` 生成；
- `rainclass.service` 固定单 worker；
- 更新脚本会备份、拉代码、按需装依赖、构建前端、重启并做健康检查。

完整步骤、systemd 配置和 Nginx 模板见
[deploy/native/README.md](deploy/native/README.md)。

## 配置

后端读取环境变量（前缀 `YKT_`）或 `backend/.env`：

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `YKT_HOST` | `127.0.0.1` | 监听地址 |
| `YKT_PORT` | `8000` | 监听端口 |
| `YKT_DATA_DIR` | 项目根 `data/` | SQLite、日志、密钥目录 |
| `YKT_DATABASE_URL` | `sqlite:///.../app.db` | 可换 PostgreSQL |
| `YKT_SECRET_KEY` | 自动生成 | 会话签名密钥 |
| `YKT_ENCRYPTION_KEY` | 自动生成 | Cookie 加密密钥（Fernet） |
| `YKT_COOKIE_SECURE` | `false` | HTTPS 部署时设为 `true` |
| `YKT_CHECKIN_SOURCE` | `21` | 普通签到来源，默认 21 |
| `YKT_DYNAMIC_CHECKIN_SOURCE` | `46` | 历史参数：动态二维码确认后的签到来源（功能已失效） |
| `YKT_REQUEST_TIMEOUT` | `45` | 上游请求超时秒数 |
| `YKT_UPSTREAM_WS_URL` | 自动推导 | 雨课堂课堂 WebSocket 地址，通常无需修改 |
| `YKT_CLASSROOM_WS_PROXY` | `true` | 课堂 WebSocket 是否跟随系统代理；本机 Mock 可设为 `false` |
| `YKT_CLASSROOM_IDLE_SECONDS` | `1800` | 课堂页无访问后关闭上游连接的时间 |
| `YKT_CLASSROOM_TRACE` | `false` | 记录脱敏后的课堂 HTTP/WS trace，用于真实协议联调 |
| `YKT_CLASSROOM_TRACE_DIR` | `data/classroom-trace` | trace 输出目录（建议绝对路径） |
| `YKT_LOG_LEVEL` | `INFO` | `DEBUG` 会记录脱敏后的上游响应体 |
| `YKT_FRONTEND_DIST` | 项目根 `frontend/dist` | 前端构建产物目录 |
| `YKT_INSPECT_ENABLED` | `true` | 是否开启每日账号巡检 |
| `YKT_INSPECT_INTERVAL_HOURS` | `24` | 巡检周期（小时） |
| `YKT_INSPECT_INITIAL_DELAY_SECONDS` | `60` | 启动后首次巡检延迟 |
| `YKT_PUSH_ENABLED` | `true` | 是否发送 Web Push |
| `YKT_PUSH_SUBJECT` | `mailto:admin@example.com` | VAPID 联系地址 |

密钥会自动生成到 `data/secret.key` 和 `data/encryption.key`，权限为 `0600`。**不要提交 `data/` 目录，也不要更换 `encryption.key`，否则已保存的账号 Cookie 无法解密。**

## 测试

```bash
cd backend
YKT_DATA_DIR=$(mktemp -d) ../.venv-backend/bin/python -m pytest

cd ../frontend
npm test          # Vitest：草稿持久化与安全富文本渲染
```

## 课堂 trace（真实协议联调）

默认关闭。需要确认真实雨课堂的签到、PPT、题目和补交 payload 时：

```bash
YKT_CLASSROOM_TRACE=1 ./debug.sh --backend
```

或者直接启动后端时设置：

```bash
YKT_CLASSROOM_TRACE=1 \
  ../.venv-backend/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

进入真实课堂、答一道题、补交一次后，trace 会写到 `data/classroom-trace/<时间>-account<id>-<lesson>/`：

- `http.jsonl`：签到、presentation/fetch、answer/retry、图片请求的请求/响应；
- `ws.jsonl`：hello、slide、unlockproblem、extendtime、lessonfinished 等 WS 帧；
- `frontend.jsonl`：前端关键事件（选题、草稿恢复、提交、SSE 降级、图片失败等）；
- `meta.json`：课堂和启动信息。

除课堂页外，仪表盘签到、考勤回读、课程列表和账号校验也会写入对应的 trace 会话。

所有 `Cookie`、`set-auth`、`Authorization`、`lessonToken`、`userid`、姓名/学号等字段会替换为 `<redacted>`；答案正文会保留类型/长度但替换文本，仍建议检查后再分享。

## API 概览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 健康检查 |
| GET | `/api/setup/status` | 是否已初始化 |
| POST | `/api/setup` | 首次创建管理员 |
| POST | `/api/auth/login` | 用户登录（学号/账号 + 密码） |
| POST | `/api/auth/logout` | 退出 |
| GET | `/api/auth/me` | 当前用户与 CSRF Token |
| POST | `/api/auth/password` | 修改自己的登录密码 |
| GET | `/api/admin/users` | 用户列表（管理员） |
| POST | `/api/admin/users` | 创建用户（管理员） |
| PATCH | `/api/admin/users/{id}` | 编辑姓名/学号/密码/启用状态（管理员） |
| DELETE | `/api/admin/users/{id}` | 删除用户（管理员） |
| GET | `/api/admin/logs` | 所有用户的操作日志（管理员） |
| GET | `/api/plans` | 我的巡课计划状态 |
| PUT | `/api/plans/{key}` | 加入/退出巡课计划 |
| GET | `/api/accounts` | 账号列表（不含 Cookie） |
| POST | `/api/accounts/qr` | 创建扫码会话 |
| GET | `/api/accounts/qr/{id}` | 轮询扫码状态 |
| GET | `/api/accounts/qr/{id}/image` | 二维码图片 |
| POST | `/api/accounts/{id}/verify` | 校验账号会话 |
| DELETE | `/api/accounts/{id}` | 删除账号 |
| GET | `/api/accounts/{id}/lessons` | 当前进行中的课堂 |
| POST | `/api/accounts/{id}/lessons/{lesson_id}/classroom` | 进入课堂；必要时自动签到并保存课堂凭证 |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/state` | 课堂状态轮询快照 |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/events` | 课堂状态 SSE 推送 |
| POST | `/api/accounts/{id}/lessons/{lesson_id}/classroom/answers` | 提交答案；超时自动走补交接口 |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/answers` | 本次课堂作答记录（含失败尝试） |
| POST | `/api/accounts/{id}/lessons/{lesson_id}/classroom/trace-events` | 前端关键事件写入 trace（仅在开启 trace 时生效） |
| POST | `/api/accounts/{id}/lessons/{lesson_id}/classroom/refresh` | 强制重拉当前课件 |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/image?url=` | 题干/选项图片代理（白名单） |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/slides/{index}/image` | PPT 图片代理（进程内缓存） |
| GET | `/api/accounts/{id}/lessons/{lesson_id}/classroom/export.pdf` | 导出课堂 PPT 为 PDF |
| POST | `/api/checkins` | 单课堂签到 |
| POST | `/api/checkins/{id}/refresh` | 立即回读考勤（调试/兜底；正常无需手动调用） |
| GET | `/api/checkins` | 签到历史 |
| GET | `/api/notifications` | 站内通知列表与未读数 |
| POST | `/api/notifications/{id}/read` | 标记单条通知已读 |
| POST | `/api/notifications/read-all` | 全部标记已读 |
| GET | `/api/push/public-key` | 获取 VAPID 公钥 |
| POST | `/api/push/subscribe` | 保存浏览器推送订阅 |
| POST | `/api/push/unsubscribe` | 删除推送订阅 |
| POST | `/api/push/test` | 发送测试推送 |
| GET | `/api/settings` | 运行参数 |

所有修改类请求都需要 `X-CSRF-Token` 请求头（值来自 `/api/auth/me`）。

## 用户与权限

- **管理员**：初始化时创建；可以进入“用户”页创建、编辑、重置密码、停用、删除用户，并在“日志”页查看所有用户的签到、答题和关键操作记录。
- **普通用户**：只能由管理员创建，不能自行注册；用学号/账号登录。
- **数据隔离**：雨课堂账号、Cookie 和密钥按 `user_id` 隔离；管理员看不到其他用户的 Cookie、密码和密钥。管理员可以查看所有用户的操作日志（登录、账号操作、签到、答题）。
- **停用**：被停用的用户无法登录，但数据保留；重新启用后可继续使用。
- **旧数据库升级**：启动时会自动给旧版 `users` 表补上 `name`、`role`、`is_active`、`last_login_at` 字段；旧管理员会被标记为 `admin`，仍用原来的用户名作为“学号/账号”登录，可在“用户”页改成真实姓名和学号。

## 目录结构

```
backend/
  app/
    api/          # 路由与依赖
    core/         # 配置、加密、安全、日志脱敏
    db/           # SQLAlchemy 模型与会话
    schemas/      # Pydantic 模型
    services/     # 账号、扫码会话、雨课堂适配层
    main.py       # FastAPI 入口
  tests/          # 离线测试
frontend/
  src/            # React 页面与组件
  public/         # PWA manifest、Service Worker、图标
  dist/           # 构建产物（自动生成）
deploy/
  Caddyfile       # Caddy 反向代理与安全响应头
  backup.sh       # SQLite 在线备份脚本
  bt/             # Debian 13 + 宝塔 Nginx 部署（compose/反代/发布脚本）
  native/         # Debian 13 + 宝塔原生 systemd 部署（不使用 Docker）
Dockerfile        # 多阶段构建（前端 + 后端）
docker-compose.yml
data/             # 运行数据（自动生成，已忽略）
```

## PWA 与移动端

- 生产构建会把 `frontend/public/manifest.webmanifest`、图标和 `sw.js` 复制到 `frontend/dist`，由 FastAPI 一起托管。
- 在 Chrome/Edge 中访问 HTTPS 地址后，可通过“设置 → 安装到桌面”或浏览器菜单安装；iPhone 用 Safari 分享菜单 → “添加到主屏幕”。
- 在“设置 → 推送通知”开启 Web Push；巡课结果、账号 Cookie 失效等后台事件可在应用关闭后收到系统通知；课堂新题需要进入课堂并保持监听。PWA 重启或 Service Worker 轮换订阅后会自动恢复，无需反复开启。
- iPhone 的 Web Push 需要先把应用安装到主屏幕，并使用 iOS 16.4+；从 Safari 标签页打开时关闭页面后无法接收推送。权限被拒绝后需要在系统/浏览器设置里重新允许。
- Service Worker 只缓存应用外壳和静态资源，**不缓存 `/api` 请求**；离线时会显示应用外壳，签到和刷新不可用。
- 深色模式可在顶栏一键切换，也可在“设置 → 外观”选择跟随系统/浅色/深色。
- 本机 `127.0.0.1` 属于安全上下文，可以测试 PWA；局域网 IP 的纯 HTTP 地址通常不能安装，需要 HTTPS。
- 新增静态资源或修改 `sw.js` 后，浏览器会在下次访问时更新 Service Worker。
- 移动端使用底部导航、安全区适配、44px 左右触控目标和 16px 输入字号，避免 iOS 自动放大。

## 安全与限制

- 默认关闭公开注册，管理员创建用户；适合个人自托管。
- 二维码由雨课堂服务端下发，本应用不接触微信密码；扫码成功后 Cookie 加密落库。
- 课堂 bearer token 和 lessonToken 同样使用 Fernet 加密保存，不返回给浏览器；PPT 图片通过后端白名单代理加载。
- 课堂房间和扫码会话都在进程内维护，应用必须保持单 worker；不要横向扩容多个 app 副本。
- 答题不会自动填充或批量提交；倒计时结束后的补交仍由用户手动确认，课堂结束后停止补交。
- 8 点 / 14 点巡课计划需要用户主动加入，只处理该用户自己的账号；不提供跨用户批量签到。
- 巡课按账号顺序执行，所有账号（跨用户）的签到请求共享全局随机间隔，默认 5–15 秒；可通过 `YKT_PLAN_ACCOUNT_DELAY_MIN_SECONDS` / `YKT_PLAN_ACCOUNT_DELAY_MAX_SECONDS` 调整。
- 巡课执行时没有进行中的课堂属于正常情况，计划显示“未发现课堂”，操作日志按普通记录显示，不会标记为“需关注”。
- 雨课堂账号必须属于当前登录学号；未授权账号会被拒绝使用，也不会被巡课计划处理。管理员修改用户学号后，需在账号页重新校验或重新扫码。
- 考勤回读在后台自动进行，默认首次等待 20 秒，最多 8 次、45 分钟内退避重试；可通过 `YKT_CHECKIN_READBACK_*` 调整。
- 动态二维码签到已随 2026-12-11 雨课堂更新失效；遇到动态码课堂会记录失败并提醒。位置签到同样不会自动绕过。
- 自动刷新只刷新进行中课堂列表和考勤状态，不会自动提交签到（计划任务除外）。
- 签到默认先使用 `source=21`；动态二维码 `source=46` 逻辑仅作为历史代码保留，2026-12-11 后不再可用。若上游改协议，按错误提示排查。
- 雨课堂接口可能变更，可能触发平台风控或账号风险；请自行确认使用方式符合学校规定与平台协议。
- 若要在局域网或公网访问：必须设置强密码，并通过 HTTPS 反向代理访问，同时设置 `YKT_COOKIE_SECURE=true`。不要在不可信网络直接暴露 `0.0.0.0:8000`。
- 旧版 CLI 的运行日志不纳入版本控制；`data/`、Cookie、密钥和备份均不会提交到公开仓库。`login_qr.jpg` 是已失效的历史登录二维码截图，仅作协议分析留存。
