# Install, lint and test xfce-sysmon.
#
#   make install     copy the script to $(BINDIR) as $(NAME)
#   make uninstall   remove it again
#   make dev         create .venv with the development tools
#   make check       run all linters and the tests

NAME   ?= sysmon-genmon
PREFIX ?= $(HOME)/.local
BINDIR ?= $(PREFIX)/bin

VENV   ?= .venv
PYTHON ?= $(if $(wildcard $(VENV)/bin/python),$(VENV)/bin/python,python3)

SOURCES = sysmon_genmon.py tests

.PHONY: help install uninstall dev lint format test check

help:
	@sed -n 's/^#   //p' $(MAKEFILE_LIST)

install:
	install -Dm755 sysmon_genmon.py $(DESTDIR)$(BINDIR)/$(NAME)
	@echo "Installed $(DESTDIR)$(BINDIR)/$(NAME)"
	@echo "Set it as the Command of a Generic Monitor panel item."

uninstall:
	rm -f $(DESTDIR)$(BINDIR)/$(NAME)

dev:
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install -r requirements-dev.txt

lint:
	$(PYTHON) -m black --check $(SOURCES)
	$(PYTHON) -m flake8 $(SOURCES)
	$(PYTHON) -m mypy
	$(PYTHON) -m pylint $(SOURCES)

format:
	$(PYTHON) -m black $(SOURCES)

test:
	$(PYTHON) -m pytest --cov

check: lint test
