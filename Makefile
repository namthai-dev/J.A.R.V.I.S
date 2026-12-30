.DEFAULT_GOAL := help

PYTHON ?= .venv/bin/python
JARVIS ?= .venv/bin/jarvis
CONFIG_DIR ?= config
DATA_DIR ?= data
SOURCE ?= hn_frontpage
LIMIT ?= 10
PORT ?= 8501
API_PORT ?= 8502
WEB_HOST ?= 0.0.0.0
WEB_DIR ?= web

.PHONY: help install validate supervisor brain brain-once start up down web web-install web-build web-api web-snapshot trigger status records search test lint typecheck check

help: ## Show available targets
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-14s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Create .venv, install dependencies and Chromium
	@test -d .venv || python3.15 -m venv .venv
	$(PYTHON) -m pip install -U pip
	$(PYTHON) -m pip install -e ".[dev]"
	$(PYTHON) -m playwright install chromium

validate: ## Validate settings and source YAML
	$(JARVIS) validate --config-dir $(CONFIG_DIR)

supervisor: ## Start the supervisor (autostarts enabled workers)
	$(JARVIS) supervisor --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

brain: ## Start the autonomous brain loop
	$(JARVIS) brain --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

brain-once: ## Run a single brain cycle and exit
	$(JARVIS) brain --once --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

start: ## Start supervisor and brain together (Ctrl-C stops both)
	@test -x $(JARVIS) || { echo "Run 'make install' first."; exit 1; }
	@if [ -z "$$OPENCODE_API_KEY" ]; then echo "warning: OPENCODE_API_KEY is not set; the brain will fail to start."; fi
	@set -e; \
	sup=; brain=; \
	cleanup() { [ -n "$$sup" ] && kill "$$sup" 2>/dev/null || true; [ -n "$$brain" ] && kill "$$brain" 2>/dev/null || true; }; \
	trap cleanup EXIT INT TERM; \
	$(JARVIS) supervisor --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR) & sup=$$!; \
	i=0; while [ ! -S $(DATA_DIR)/ipc/supervisor.sock ] && [ $$i -lt 100 ]; do i=$$((i+1)); sleep 0.1; done; \
	$(JARVIS) brain --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR) & brain=$$!; \
	while kill -0 "$$sup" 2>/dev/null && kill -0 "$$brain" 2>/dev/null; do sleep 0.5; done; \
	status=0; \
	if ! kill -0 "$$brain" 2>/dev/null; then wait "$$brain" || status=$$?; \
	elif ! kill -0 "$$sup" 2>/dev/null; then wait "$$sup" || status=$$?; fi; \
	cleanup; \
	wait 2>/dev/null || true; \
	exit $$status

up: ## Start supervisor and brain in the background
	@test -x $(JARVIS) || { echo "Run 'make install' first."; exit 1; }
	@mkdir -p $(DATA_DIR)/ipc $(DATA_DIR)/logs
	@if [ -f $(DATA_DIR)/ipc/supervisor.pid ] && kill -0 $$(cat $(DATA_DIR)/ipc/supervisor.pid) 2>/dev/null; then \
		echo "supervisor already running (pid $$(cat $(DATA_DIR)/ipc/supervisor.pid))"; \
	else \
		nohup $(JARVIS) supervisor --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR) >> $(DATA_DIR)/logs/supervisor.log 2>&1 < /dev/null & \
		echo $$! > $(DATA_DIR)/ipc/supervisor.pid; \
		i=0; while [ ! -S $(DATA_DIR)/ipc/supervisor.sock ] && [ $$i -lt 100 ]; do i=$$((i+1)); sleep 0.1; done; \
		if [ -S $(DATA_DIR)/ipc/supervisor.sock ]; then echo "supervisor started (pid $$(cat $(DATA_DIR)/ipc/supervisor.pid))"; \
		else echo "supervisor failed to start; see $(DATA_DIR)/logs/supervisor.log"; exit 1; fi; \
	fi
	@if [ -z "$$OPENCODE_API_KEY" ]; then echo "warning: OPENCODE_API_KEY is not set; the brain will fail to start"; fi
	@if [ -f $(DATA_DIR)/ipc/brain.pid ] && kill -0 $$(cat $(DATA_DIR)/ipc/brain.pid) 2>/dev/null; then \
		echo "brain already running (pid $$(cat $(DATA_DIR)/ipc/brain.pid))"; \
	else \
		nohup $(JARVIS) brain --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR) >> $(DATA_DIR)/logs/brain.log 2>&1 < /dev/null & \
		echo $$! > $(DATA_DIR)/ipc/brain.pid; \
		sleep 0.3; \
		if kill -0 $$(cat $(DATA_DIR)/ipc/brain.pid) 2>/dev/null; then echo "brain started (pid $$(cat $(DATA_DIR)/ipc/brain.pid))"; \
		else echo "brain failed to start; see $(DATA_DIR)/logs/brain.log"; rm -f $(DATA_DIR)/ipc/brain.pid; exit 1; fi; \
	fi

down: ## Stop background supervisor and brain
	@for name in brain supervisor; do \
		pidfile=$(DATA_DIR)/ipc/$$name.pid; \
		if [ -f "$$pidfile" ]; then \
			pid=$$(cat "$$pidfile"); \
			if kill -0 "$$pid" 2>/dev/null; then \
				kill "$$pid" 2>/dev/null || true; \
				i=0; while kill -0 "$$pid" 2>/dev/null && [ $$i -lt 100 ]; do i=$$((i+1)); sleep 0.1; done; \
				if kill -0 "$$pid" 2>/dev/null; then kill -9 "$$pid" 2>/dev/null || true; fi; \
				echo "stopped $$name (pid $$pid)"; \
			else \
				echo "$$name not running"; \
			fi; \
			rm -f "$$pidfile"; \
		else \
			echo "$$name not running"; \
		fi; \
	done

web-install: ## Install Next.js web dependencies
	cd $(WEB_DIR) && npm install

web-build: ## Build the Next.js web app for production
	cd $(WEB_DIR) && npm run build

web-api: ## Run the Python API server backing the web app
	JARVIS_CONFIG_DIR=$(abspath $(CONFIG_DIR)) JARVIS_DATA_DIR=$(abspath $(DATA_DIR)) \
		$(PYTHON) -m uvicorn jarvis.web.api:app --host $(WEB_HOST) --port $(API_PORT)

web-snapshot: ## Regenerate web/public/snapshot.json for Vercel/static read-only mode
	JARVIS_CONFIG_DIR=$(abspath $(CONFIG_DIR)) JARVIS_DATA_DIR=$(abspath $(DATA_DIR)) \
		$(PYTHON) -m jarvis.web.snapshot

web: ## Launch the Next.js web app on http://localhost:$(PORT) (API on :$(API_PORT))
	@test -x $(JARVIS) || { echo "Run 'make install' first."; exit 1; }
	@test -d $(WEB_DIR)/node_modules || (cd $(WEB_DIR) && npm install)
	@set -e; \
	api=; web=; \
	cleanup() { [ -n "$$api" ] && kill "$$api" 2>/dev/null || true; [ -n "$$web" ] && kill "$$web" 2>/dev/null || true; }; \
	trap cleanup EXIT INT TERM; \
	JARVIS_CONFIG_DIR=$(abspath $(CONFIG_DIR)) JARVIS_DATA_DIR=$(abspath $(DATA_DIR)) \
		$(PYTHON) -m uvicorn jarvis.web.api:app --host $(WEB_HOST) --port $(API_PORT) & api=$$!; \
	i=0; while [ $$i -lt 100 ]; do curl -sf http://127.0.0.1:$(API_PORT)/api/health >/dev/null && break; i=$$((i+1)); sleep 0.1; done; \
	NEXT_PUBLIC_API_PORT=$(API_PORT) \
		sh -c "cd $(WEB_DIR) && npm run dev -- --port $(PORT) --hostname $(WEB_HOST)" & web=$$!; \
	while kill -0 "$$api" 2>/dev/null && kill -0 "$$web" 2>/dev/null; do sleep 0.5; done; \
	status=0; \
	if ! kill -0 "$$web" 2>/dev/null; then wait "$$web" || status=$$?; \
	elif ! kill -0 "$$api" 2>/dev/null; then wait "$$api" || status=$$?; fi; \
	cleanup; \
	wait 2>/dev/null || true; \
	exit $$status

trigger: ## Trigger a crawl: make trigger [SOURCE=hn_frontpage] [INSTANCE=n]
	$(JARVIS) trigger $(SOURCE) $(if $(INSTANCE),--instance $(INSTANCE),) --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

status: ## Show supervisor, sources, and recent runs
	$(JARVIS) status --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

records: ## Show stored records: make records [SOURCE=hn_frontpage] [LIMIT=10]
	$(JARVIS) data records $(SOURCE) --limit $(LIMIT) --newest-first --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

search: ## Search records: make search QUERY="keywords"
	@test -n "$(QUERY)" || { echo 'usage: make search QUERY="keywords"'; exit 1; }
	$(JARVIS) data search "$(QUERY)" --config-dir $(CONFIG_DIR) --data-dir $(DATA_DIR)

test: ## Run the test suite
	$(PYTHON) -m pytest tests/ -q

lint: ## Run ruff
	.venv/bin/ruff check src tests

typecheck: ## Run mypy
	.venv/bin/mypy src

check: lint typecheck test ## Run lint, typecheck, and tests
