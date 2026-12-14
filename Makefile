.DEFAULT_GOAL := help

PYTHON ?= .venv/bin/python
JARVIS ?= .venv/bin/jarvis
CONFIG_DIR ?= config
DATA_DIR ?= data
SOURCE ?= hn_frontpage
LIMIT ?= 10

.PHONY: help install validate supervisor brain brain-once start trigger status records search test lint typecheck check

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
