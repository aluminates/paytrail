# POD-to-Payment. Windows: run the commands after each target by hand, with .venv\Scripts\python.
PY ?= .venv/bin/python

.PHONY: install data seed test validate sim scorecard scorecard-fcm api worker dashboard dashboard-build smoke-sie smoke-llm live-read live-trips live-all up down reset

install:            ## create the venv and install (needs uv: https://docs.astral.sh/uv/)
	uv venv .venv && uv pip install --python $(PY) -e ".[dev]"

data:               ## generate the seed world, Ramesh's gold set and the forward-charge gold set
	$(PY) -m data.generate.build
	$(PY) -m data.generate.build_fcm

seed: data          ## reset the database and load the seed
	$(PY) scripts/seed_db.py

validate:           ## check the knowledge base
	$(PY) knowledge/validate.py

test: validate      ## offline tests (mock SIE + mock LLM)
	$(PY) -m pytest

sim: data           ## replay all 38 trips through the webhook (uses .env modes)
	$(PY) -m sim.timelapse

scorecard: data     ## replay + score against the answer key; writes runs/<ts>/scorecard.md
	$(PY) -m eval.scorecard

scorecard-fcm: data ## the forward-charge operator (Basava Logistics): CGST/SGST, IGST, TDS on GST, GST withheld
	$(PY) -m eval.scorecard --gold data/gold_fcm

api:                ## API + built dashboard on :8000
	$(PY) -m uvicorn podpay.api.main:app --reload --port 8000

worker:             ## job worker + scheduler (use with INLINE_JOBS=false)
	INLINE_JOBS=false $(PY) -m podpay.orchestrator.worker

dashboard:          ## dashboard dev server on :5173 (proxies /api to :8000)
	cd dashboard && npm install && npm run dev

dashboard-build:    ## build the dashboard so the API serves it at /
	cd dashboard && npm install && npm run build

smoke-sie:          ## one real call per SIE role (needs SIE_API_KEY or SIE_BASE_URL)
	$(PY) scripts/smoke_sie.py

smoke-llm:          ## one real Claude tool call (needs ANTHROPIC_API_KEY)
	$(PY) scripts/smoke_llm.py

live-read: data     ## SIE live, Claude mocked: measures reading quality on 4 trips
	SIE_MODE=live LLM_MODE=mock $(PY) -m eval.scorecard --trips T11 T16 T20 T26

live-trips: data    ## SIE + Claude live on 4 trips (retake, detention, TDS, shortage)
	SIE_MODE=live LLM_MODE=live $(PY) -m eval.scorecard --trips T11 T16 T20 T24

live-all: data      ## everything live on all 38 trips
	SIE_MODE=live LLM_MODE=live $(PY) -m eval.scorecard

up:                 ## Postgres + MinIO + API + worker in Docker
	docker compose up -d --build

down:
	docker compose down

reset:
	$(PY) scripts/reset.py
