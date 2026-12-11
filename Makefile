PYTHON ?= python3
LOCAL_PORT ?= 8081
COMPOSE = docker compose
VENV_PYTHON = .venv/bin/python

.PHONY: build test run run-local stop certs

build:
	$(COMPOSE) build

test: .venv/.requirements-installed
	$(VENV_PYTHON) -m unittest -v

run: certs
	$(COMPOSE) up --build --force-recreate --wait

run-local: certs .venv/.requirements-installed
	$(VENV_PYTHON) -m uvicorn gist_api.main:app --host 127.0.0.1 --port "$(LOCAL_PORT)" \
		--ssl-certfile .tls/localhost.crt --ssl-keyfile .tls/localhost.key \
		--timeout-graceful-shutdown 6

stop:
	$(COMPOSE) down

certs:
	sh tls/generate-certs.sh

$(VENV_PYTHON):
	$(PYTHON) -m venv .venv

.venv/.requirements-installed: requirements.txt $(VENV_PYTHON)
	$(VENV_PYTHON) -m pip install -r requirements.txt
	touch $@
