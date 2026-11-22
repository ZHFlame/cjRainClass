.PHONY: install-backend install-frontend backend frontend build test debug check docker-up docker-down docker-logs docker-ps backup bt-up bt-down bt-status bt-logs bt-update

BT_COMPOSE = docker compose -f docker-compose.yml -f deploy/bt/docker-compose.bt.yml

install-backend:
	python3 -m venv .venv-backend
	.venv-backend/bin/pip install -e "backend[dev]"

install-frontend:
	cd frontend && npm install

backend:
	cd backend && YKT_DATA_DIR=../data ../.venv-backend/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

frontend:
	cd frontend && npm run dev

build:
	cd frontend && npm run build

test:
	cd backend && YKT_DATA_DIR=$$(mktemp -d) ../.venv-backend/bin/python -m pytest

debug:
	./debug.sh

check:
	./debug.sh --test

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down

docker-logs:
	docker compose logs -f app

docker-ps:
	docker compose ps

backup:
	./deploy/backup.sh

# 宝塔 Nginx 反代模式（不启动 Caddy）
bt-up:
	$(BT_COMPOSE) up -d --build app

bt-down:
	$(BT_COMPOSE) down

bt-status:
	$(BT_COMPOSE) ps

bt-logs:
	$(BT_COMPOSE) logs -f app

bt-update:
	./deploy/bt/update.sh
