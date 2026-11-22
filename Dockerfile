ARG NODE_IMAGE=node:22-alpine
ARG PYTHON_IMAGE=python:3.13-slim
# 可选：PyPI 镜像，例如 https://mirrors.aliyun.com/pypi/simple
ARG PIP_INDEX_URL=
# 可选：Debian APT 镜像，例如 mirrors.aliyun.com
ARG APT_MIRROR=

# ---------- 前端构建 ----------
FROM ${NODE_IMAGE} AS frontend-build

WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---------- 运行时 ----------
FROM ${PYTHON_IMAGE} AS runtime

ARG PIP_INDEX_URL
ARG APT_MIRROR

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Shanghai \
    LANG=C.UTF-8

RUN if [ -n "$APT_MIRROR" ]; then \
        for file in /etc/apt/sources.list /etc/apt/sources.list.d/*.sources; do \
            [ -f "$file" ] && sed -i "s|deb.debian.org|$APT_MIRROR|g" "$file"; \
        done; \
    fi \
    && apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tini tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先只复制打包元数据和最小包，安装依赖。这样日常改后端源码不会让 pip
# 依赖层失效；BuildKit 的 pip 缓存也会跨构建复用。
COPY backend/pyproject.toml /app/backend/pyproject.toml
COPY backend/app/__init__.py /app/backend/app/__init__.py
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install \
    ${PIP_INDEX_URL:+--index-url "$PIP_INDEX_URL"} \
    /app/backend
COPY backend/ /app/backend/

COPY --from=frontend-build /build/frontend/dist /app/frontend/dist

RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin appuser \
    && mkdir -p /data \
    && chmod -R a+rX /app \
    && chown -R appuser:appuser /data

ENV YKT_DATA_DIR=/data \
    YKT_FRONTEND_DIST=/app/frontend/dist \
    YKT_HOST=0.0.0.0 \
    YKT_PORT=8000 \
    PYTHONPATH=/app/backend

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips=*"]
