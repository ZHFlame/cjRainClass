# 雨课堂签到台

个人自托管的雨课堂签到台：FastAPI + React/TypeScript + SQLite。保留原有 CLI 与协议分析文件，新增的 Web 应用位于 `backend/` 与 `frontend/`。

## 功能

- 首次启动创建管理员（姓名、学号/账号、密码）。
- 管理员在“用户”页添加用户，不开放注册；用户用学号/账号 + 密码登录。
- 每个用户登录后只能添加、查看和管理自己的雨课堂账号。
- 网页展示雨课堂登录二维码，微信扫码后自动保存账号。
- 雨课堂 Cookie 使用 Fernet 加密后存入 SQLite，接口不会返回 Cookie。
- 按账号查看当前进行中的课堂，**逐个手动签到**，不做批量或一键签到。
- 每次签到记录请求结果，并回读 `attend_status`（考勤是否真正计入）。
- 支持**重新回读考勤**，不会重复提交签到；仪表盘每 30 秒自动刷新进行中课堂。
- 签到历史、账号会话校验、登录密码修改。
- PWA：可安装到桌面，支持离线应用外壳和移动端底部弹层。
- 管理员的用户管理：创建、编辑姓名/学号、重置密码、停用/启用、删除。
- 默认只监听 `127.0.0.1`，适合本机或可信内网使用。

## 技术栈

- 后端：FastAPI、SQLAlchemy 2、SQLite（WAL）、Pydantic v2、httpx、Argon2id、Fernet。
- 前端：React 18、TypeScript、Vite、React Router。
- 测试：pytest + `httpx.MockTransport`（离线，不访问真实雨课堂）。

## 快速开始

要求：Python 3.13+、Node.js 20+。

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
| `YKT_CHECKIN_SOURCE` | `46` | 签到来源，默认 46 |
| `YKT_REQUEST_TIMEOUT` | `45` | 上游请求超时秒数 |
| `YKT_LOG_LEVEL` | `INFO` | `DEBUG` 会记录脱敏后的上游响应体 |
| `YKT_FRONTEND_DIST` | 项目根 `frontend/dist` | 前端构建产物目录 |

密钥会自动生成到 `data/secret.key` 和 `data/encryption.key`，权限为 `0600`。**不要提交 `data/` 目录，也不要更换 `encryption.key`，否则已保存的账号 Cookie 无法解密。**

## 测试

```bash
cd backend
YKT_DATA_DIR=$(mktemp -d) ../.venv-backend/bin/python -m pytest
```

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
| GET | `/api/accounts` | 账号列表（不含 Cookie） |
| POST | `/api/accounts/qr` | 创建扫码会话 |
| GET | `/api/accounts/qr/{id}` | 轮询扫码状态 |
| GET | `/api/accounts/qr/{id}/image` | 二维码图片 |
| POST | `/api/accounts/{id}/verify` | 校验账号会话 |
| DELETE | `/api/accounts/{id}` | 删除账号 |
| GET | `/api/accounts/{id}/lessons` | 当前进行中的课堂 |
| POST | `/api/checkins` | 单课堂签到 |
| POST | `/api/checkins/{id}/refresh` | 只重新回读考勤，不重复签到 |
| GET | `/api/checkins` | 签到历史 |
| GET | `/api/settings` | 运行参数 |

所有修改类请求都需要 `X-CSRF-Token` 请求头（值来自 `/api/auth/me`）。

## 用户与权限

- **管理员**：初始化时创建；可以进入“用户”页创建、编辑、重置密码、停用、删除用户。
- **普通用户**：只能由管理员创建，不能自行注册；用学号/账号登录。
- **数据隔离**：雨课堂账号、Cookie、课堂和签到历史都按 `user_id` 隔离。管理员看不到其他用户的雨课堂账号和签到记录。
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
  dist/           # 构建产物（自动生成）
data/             # 运行数据（自动生成，已忽略）
```

## PWA 与移动端

- 生产构建会把 `frontend/public/manifest.webmanifest`、图标和 `sw.js` 复制到 `frontend/dist`，由 FastAPI 一起托管。
- 在 Chrome/Edge 中访问 HTTPS 地址后，可通过“设置 → 安装到桌面”或浏览器菜单安装；iPhone 用 Safari 分享菜单 → “添加到主屏幕”。
- Service Worker 只缓存应用外壳和静态资源，**不缓存 `/api` 请求**；离线时会显示应用外壳，签到和刷新不可用。
- 本机 `127.0.0.1` 属于安全上下文，可以测试 PWA；局域网 IP 的纯 HTTP 地址通常不能安装，需要 HTTPS。
- 新增静态资源或修改 `sw.js` 后，浏览器会在下次访问时更新 Service Worker。

## 安全与限制

- 默认关闭公开注册，管理员创建用户；适合个人自托管。
- 二维码由雨课堂服务端下发，本应用不接触微信密码；扫码成功后 Cookie 加密落库。
- 不提供定时自动签到、批量签到、动态码抓取或位置签到。
- 自动刷新只刷新进行中课堂列表，不会自动提交签到。
- 动态码课堂按你确认的方式直接使用 `source=46` 提交；若上游改协议，按错误提示排查。
- 雨课堂接口可能变更，可能触发平台风控或账号风险；请自行确认使用方式符合学校规定与平台协议。
- 若要在局域网或公网访问：必须设置强密码，并通过 HTTPS 反向代理访问，同时设置 `YKT_COOKIE_SECURE=true`。不要在不可信网络直接暴露 `0.0.0.0:8000`。
- 旧版 CLI 的 `logs/rainclass.log`、`login_qr.jpg` 等历史文件按约定保持原样，未做清理。
