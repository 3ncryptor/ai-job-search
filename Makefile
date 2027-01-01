# One command to set this repo up on a Mac, and one to check that everything works on it.
#
#   make setup      install what the repo needs (with Homebrew) and create your settings files
#   make check      the test suite and the repo's own checks (no internet needed)
#   make test-mac   the checks only your machine can do: job sources, Claude, Notion, Typst
#                   (make test-mac FULL=1 adds Claude's web search and one Claude-reworded CV)
#   make dashboard  open the dashboard
#   make dry-run    find postings without storing them;  make run  finds and stores them
#   make sync       sync with Notion (needs NOTION_TOKEN)
#   make up / down  start and stop the background worker (make up ALWAYS=1 INTERVAL=30 keeps it running)
#   make now        one worker check straight away (make now SEARCH=1 runs the search too)
#   make deploy     pick where the worker runs (laptop, GitHub Actions, VPS, Claude cloud) or the hosted dashboard
#   make vercel     deploy the hosted dashboard to Vercel (make deploy MODE=vercel lists the steps first)
#
# Nothing here signs in for you, sends an email or applies anywhere. It says what's
# missing, with the line that installs it, instead of failing quietly.

PYTHON ?= python3
UV ?= uv

.DEFAULT_GOAL := help
.PHONY: help tools setup check test-mac dashboard dry-run run sync up down now instant status deploy vercel

help:
	@sed -n '3,13p' Makefile | sed 's/^# \{0,1\}//'

# uv, Bun and Typst, with Homebrew, only when one is missing. Claude Code is yours to install
# and sign in to (npm install -g @anthropic-ai/claude-code, then run claude once).
tools:
	@missing=""; \
	command -v $(UV) >/dev/null || missing="$$missing uv"; \
	command -v bun >/dev/null || missing="$$missing oven-sh/bun/bun"; \
	command -v typst >/dev/null || $(PYTHON) -c "import typst" 2>/dev/null || missing="$$missing typst"; \
	if [ -n "$$missing" ]; then \
	  command -v brew >/dev/null || { echo "Missing:$$missing. Install Homebrew (https://brew.sh) or these tools, then run make setup again."; exit 1; }; \
	  echo "Installing with Homebrew:$$missing"; brew install $$missing; \
	fi

setup: tools
	@$(PYTHON) tools/doctor.py setup --strict || { echo; echo "Install what's missing above, then run make setup again."; exit 1; }
	$(UV) sync --locked
	$(PYTHON) tools/install_portal_clis.py
	@test -f pipeline_settings.json || $(PYTHON) tools/pipeline.py init
	@test -f fit_profile.json || $(PYTHON) tools/fit_score.py init
	@test -f persona.json || $(PYTHON) tools/persona.py init
	@echo
	@$(PYTHON) tools/doctor.py setup || true
	@echo
	@echo "Next: fill in fit_profile.json and persona.json (SETUP.md), then run make test-mac."

check:
	$(UV) run --locked python -m unittest discover -s tests -t .
	$(UV) run --locked tools/lint_skills.py
	$(PYTHON) tools/security_guards.py

test-mac:
	$(PYTHON) tools/doctor.py mac $(if $(FULL),--full,)

dashboard:
	$(PYTHON) tools/dashboard.py --open

dry-run:
	$(PYTHON) tools/pipeline.py run --dry-run

run:
	$(PYTHON) tools/pipeline.py run

sync:
	$(PYTHON) tools/notion_store.py sync

up:
	$(PYTHON) tools/worker.py up $(if $(INTERVAL),--interval $(INTERVAL),) $(if $(ALWAYS),--always,)

down:
	$(PYTHON) tools/worker.py down

now instant:
	$(PYTHON) tools/worker.py once $(if $(SEARCH),--search,)

status:
	$(PYTHON) tools/worker.py status

deploy:
	$(PYTHON) tools/deploy.py $(MODE) $(if $(INTERVAL),--interval $(INTERVAL),) $(if $(ALWAYS),--always,)

vercel:
	$(PYTHON) tools/vercel_build.py
	cd vercel && vercel deploy --prod
