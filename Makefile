.PHONY: install-backend install-frontend backend frontend build test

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
